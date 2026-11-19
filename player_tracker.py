"""
Mimic Logic - the Player Tracker (symbolic core).

Reads what the player has done (the same entries play.py writes to game_log.jsonl)
and decides two things after each room:

1. The level move: up, stay or down. Instead of "one answer moves a level", it looks
   at the last few rooms at this level, how many hints they needed and how long they
   took. A clean solve moves you up; a lucky one after two misses may not.
2. How to tune the next rooms inside the level: which statement types to practise
   (the ones you get wrong most) and whether to aim a little easier or harder.

This file is plain Python, no language model, so it is fast and always available. The
Tracker Agent (tracker_agent.py) reads the same numbers through its tools, and its
plans are checked against the same rules; if it fails, this plan is used.

Usage:
    tracker = PlayerTracker(level=1)
    tracker.load_history("game_log.jsonl")       # long-term skills from earlier games
    plan = tracker.record(entry)                 # after each room -> Plan
    plan.move, plan.level, plan.focus_types, plan.difficulty_shift, plan.message
"""

from __future__ import annotations

import json
import os
import random
from dataclasses import asdict, dataclass, field

MIN_LEVEL, MAX_LEVEL = 1, 5

# Statement types each level can use (the same as the generators' level tables).
LEVEL_TYPES = {
    1: ["is_mimic", "not_mimic"],
    2: ["is_mimic", "not_mimic", "either_one", "same_kind"],
    3: ["is_mimic", "not_mimic", "either_one", "same_kind", "if_then", "next_to"],
    4: ["is_mimic", "not_mimic", "either_one", "same_kind", "if_then", "next_to", "pattern"],
    5: ["is_mimic", "not_mimic", "either_one", "same_kind", "if_then", "next_to", "pattern"],
}
# Each level's usual target difficulty; the tracker can shift it by one step.
LEVEL_TARGET = {1: (1, 2), 2: (2, 3), 3: (2, 4), 4: (3, 5), 5: (4, 5)}

TYPE_NAMES = {
    "is_mimic": '"Chest X is a mimic"', "not_mimic": '"Chest X is not a mimic"',
    "either_one": '"Exactly one of..."', "same_kind": '"...are the same kind"',
    "if_then": '"If ... then ..."', "next_to": '"...is next to a mimic"',
    "pattern": "pattern statements",
}

WINDOW = 3                 # rooms at the current level considered for a move
UP_SCORE = 0.75            # average room score needed to move up
FAST_UP_SCORE = 0.95       # one room this good moves you up straight away
DOWN_MISSES = 2            # wrong answers among the last WINDOW rooms to move down


def room_score(entry: dict) -> float | None:
    """0 to 1 for one answered room: a clean solve is 1, hints lower it, a wrong
    answer is 0. Speed nudges it: much faster than expected adds a little, much
    slower takes a little off. Skipped rooms have no score."""
    if entry.get("skipped") or entry.get("correct") is None:
        return None
    if not entry["correct"]:
        return 0.0
    score = {0: 1.0, 1: 0.75}.get(entry.get("hints_used", 0), 0.5)
    expected = expected_seconds(entry)
    secs = entry.get("seconds")
    if secs is not None and expected:
        if secs < 0.5 * expected:
            score += 0.05
        elif secs > 2.5 * expected:
            score -= 0.15
    return max(0.0, min(1.0, score))


def expected_seconds(entry: dict) -> float:
    """A rough time a practised player needs, from the room's difficulty and size."""
    d = entry.get("difficulty") or 2
    return 20 + 20 * d + 5 * (entry.get("num_chests") or 4)


@dataclass
class Plan:
    move: str                          # "up" | "stay" | "down"
    level: int                         # the level for the next room
    focus_types: list = field(default_factory=list)   # statement types to practise
    difficulty_shift: int = 0          # -1 easier, 0, +1 harder (inside the level)
    message: str = ""                  # one or two sentences for the player
    reasons: list = field(default_factory=list)       # why, for the trace and the log
    source: str = "symbolic"           # "symbolic" or "agent"

    def target_difficulty(self) -> tuple[int, int]:
        lo, hi = LEVEL_TARGET[self.level]
        lo, hi = lo + self.difficulty_shift, hi + self.difficulty_shift
        return max(1, lo), min(5, max(hi, max(1, lo)))

    def to_dict(self) -> dict:
        return asdict(self)


class PlayerTracker:
    def __init__(self, level: int = 1, allowed_types=None):
        self.last = None
        self.level = level
        self.highest = level
        self.history: list[dict] = []          # every answered room, all games
        self.run: list[dict] = []              # this game only
        self.allowed_types = allowed_types     # callable: types switched on, or None
        self.plan = Plan("stay", level)

    # ------------------------------------------------------------- history
    def load_history(self, path: str = "game_log.jsonl", limit: int = 200):
        """Long-term skills come from earlier games too (levels don't)."""
        if not path or not os.path.exists(path):
            return
        with open(path) as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if room_score(e) is not None and e.get("statement_types"):
                    self.history.append(e)
        self.history = self.history[-limit:]

    # ------------------------------------------------------------- stats
    def type_skill(self, entries=None) -> dict:
        """Per statement type: rooms seen, average score, and 'vs_level': how much better
        or worse the player does in rooms with this type than in other rooms at the same
        level (so a type that only appears at harder levels isn't blamed for the level).
        vs_level is pulled towards 0 when there is little data."""
        entries = [e for e in (self.history if entries is None else entries)
                   if room_score(e) is not None]
        by_level, by_diff = {}, {}
        for e in entries:
            by_level.setdefault(e.get("level"), []).append(room_score(e))
            by_diff.setdefault((e.get("level"), e.get("difficulty")), []).append(room_score(e))
        out = {}
        for e in entries:
            sc = room_score(e)
            # compare with rooms of the same level and difficulty when there are enough
            peers = by_diff[(e.get("level"), e.get("difficulty"))]
            if len(peers) < 3:
                peers = by_level[e.get("level")]
            others = (sum(peers) - sc) / (len(peers) - 1) if len(peers) > 1 else sc
            missed = e.get("misread_types") or []
            for t in e.get("statement_types", []):
                d = out.setdefault(t, {"rooms": 0, "total": 0.0, "diff": 0.0, "misread": 0.0})
                d["rooms"] += 1
                d["total"] += sc
                d["diff"] += sc - others
                if t in missed:                 # a wrong answer broke a statement of this type
                    d["misread"] += 1 / len(missed)
        for t, d in out.items():
            d["average"] = round(d["total"] / d["rooms"], 2)
            d["vs_level"] = round(d["diff"] / (d["rooms"] + 2), 2)
            d["misread_rate"] = round(d["misread"] / (d["rooms"] + 1), 2)
            d["misread"] = round(d["misread"], 1)
            del d["total"], d["diff"]
        return out

    def summary(self) -> dict:
        """Everything the Tracker Agent's get_player_summary tool shows."""
        answered = [e for e in self.history if room_score(e) is not None]
        recent = answered[-10:]
        here = self._at_level()
        return {
            "current_level": self.level,
            "highest_level": self.highest,
            "rooms_answered": len(answered),
            "rooms_this_game": len(self.run),
            "recent_accuracy": (round(sum(e["correct"] for e in recent) / len(recent), 2)
                                if recent else None),
            "recent_average_score": (round(sum(room_score(e) for e in recent) / len(recent), 2)
                                     if recent else None),
            "hints_per_room_recent": (round(sum(e.get("hints_used", 0) for e in recent)
                                            / len(recent), 2) if recent else None),
            "speed_recent": self._speed(recent),
            "at_this_level": [self._brief_entry(e) for e in here],
            "skill_by_statement_type": self.type_skill(),
            "unlocked_types": self._unlocked(self.level),
        }

    # ------------------------------------------------------------- decisions
    def add(self, entry: dict):
        """Add one room (a game-log entry) without deciding anything yet."""
        self.last = entry
        if room_score(entry) is not None:
            self.history.append(entry)
            self.run.append(entry)

    def record(self, entry: dict) -> Plan:
        """Add one room and decide the next plan with the built-in rules."""
        self.add(entry)
        self.apply(self.decide(entry))
        return self.plan

    def apply(self, plan: Plan):
        """Adopt a plan (from decide(), or from the Tracker Agent after check_plan())."""
        self.plan = plan
        self.level = plan.level
        self.highest = max(self.highest, self.level)

    def check_plan(self, move: str, focus_types, difficulty_shift: int,
                   message: str) -> list[str]:
        """Problems with a proposed plan (empty if it's allowed). The game's rules:
        moves are one level; up only after a right answer without both hints; down only
        after a wrong answer; focus only on types unlocked (and switched on) at the next
        level; difficulty shifts of one step, and only when staying."""
        last = getattr(self, "last", None)
        problems = []
        if move not in ("up", "stay", "down"):
            return [f"move must be 'up', 'stay' or 'down', not {move!r}."]
        answered = last is not None and room_score(last) is not None
        if move == "up":
            if not answered or not last["correct"]:
                problems.append("Can't move up: the last room wasn't answered correctly.")
            elif last.get("hints_used", 0) >= 2:
                problems.append("Can't move up: the last room used both hints (game rule).")
            elif self.level >= MAX_LEVEL:
                problems.append("Already at the top level.")
        if move == "down":
            if not answered or last["correct"]:
                problems.append("Can't move down: the last room wasn't answered wrongly.")
            elif self.level <= MIN_LEVEL:
                problems.append("Already at level 1.")
        level = max(MIN_LEVEL, min(MAX_LEVEL, self.level + {"up": 1, "down": -1}.get(move, 0)))
        bad = [t for t in focus_types or [] if t not in self._unlocked(level)]
        if bad:
            problems.append(f"focus_types {bad} aren't available at level {level}; choose from "
                            f"{self._unlocked(level)}.")
        if len(focus_types or []) > 2:
            problems.append("At most two focus_types.")
        if difficulty_shift not in (-1, 0, 1):
            problems.append("difficulty_shift must be -1, 0 or 1.")
        elif difficulty_shift and move != "stay":
            problems.append("Only shift difficulty when staying: a new level starts at its "
                            "usual difficulty.")
        import re
        sentences = len(re.findall(r"[.!?](?=\s|$)", re.sub(r"\.\.\.", "", message or "")))
        if not message or len(message) > 300 or sentences > 3:
            problems.append("The message must be one or two short sentences (under 300 characters).")
        return problems

    def decide(self, last: dict | None = None) -> Plan:
        """The symbolic plan: level move, focus types and difficulty shift."""
        move, reasons = self._move(last)
        level = self.level + {"up": 1, "down": -1}.get(move, 0)
        level = max(MIN_LEVEL, min(MAX_LEVEL, level))
        if level == self.level:
            move = "stay" if move != "stay" else move
        focus, why = self._focus(level)
        shift, why_shift = self._shift(move)
        plan = Plan(move, level, focus, shift, reasons=reasons + why + why_shift)
        plan.message = self.message(plan)
        return plan

    def possible_levels(self) -> list[int]:
        """Levels the next room could be at (the room bank builds these ahead): this
        level first, since staying can follow any answer, then up, then down."""
        return list(dict.fromkeys(max(MIN_LEVEL, min(MAX_LEVEL, self.level + d))
                                  for d in (0, 1, -1)))

    # ------------------------------------------------------------- rules
    def _at_level(self) -> list[dict]:
        """This game's rooms since arriving at the current level."""
        out = []
        for e in reversed(self.run):
            if e.get("level") != self.level:
                break
            out.append(e)
        return list(reversed(out))[-WINDOW:]

    def _move(self, last):
        here = self._at_level()
        if last is None or room_score(last) is None or not here:
            return "stay", ["No answered room yet at this level."]
        scores = [room_score(e) for e in here]
        s = scores[-1]
        avg = sum(scores) / len(scores)
        misses = sum(1 for e in here if not e["correct"])
        if last["correct"]:
            if last.get("hints_used", 0) >= 2:
                return "stay", ["Right, but with both hints: no level up (game rule)."]
            if s >= FAST_UP_SCORE:
                return "up", [f"A clean solve (score {s:.2f}) moves you up straight away."]
            if len(here) >= 2 and avg >= UP_SCORE:
                return "up", [f"Average score {avg:.2f} over the last {len(here)} rooms here."]
            return "stay", [f"Right (score {s:.2f}), but not yet solid at this level "
                            f"(average {avg:.2f} over {len(here)} room(s); "
                            f"{UP_SCORE} needed over 2+ rooms)."]
        if misses >= DOWN_MISSES:
            return "down", [f"{misses} misses in the last {len(here)} rooms at this level."]
        return "stay", ["One miss: staying to try another room at this level."]

    def _unlocked(self, level: int) -> list[str]:
        types = LEVEL_TYPES[level]
        if self.allowed_types is not None:
            on = set(self.allowed_types())
            types = [t for t in types if t in on]
        return types

    def _focus(self, level: int):
        """Up to two unlocked statement types the player does clearly worse on than
        usual: wrong answers often break their statements (2+ times in 4+ rooms), so
        the next rooms practise them."""
        skills = self.type_skill()
        unlocked = self._unlocked(level)
        if not skills:
            return [], []
        # main signal: how often wrong answers broke statements of this type; backed up
        # by doing worse than usual in rooms with this type
        mean_rate = sum(d["misread_rate"] for d in skills.values()) / len(skills)
        weak = sorted((-(d["misread_rate"] - mean_rate) + d["vs_level"], t)
                      for t, d in skills.items()
                      if t in unlocked and d["rooms"] >= 4 and d["misread"] >= 2
                      and d["misread_rate"] >= mean_rate + 0.15 and d["vs_level"] < 0)
        focus = [t for _, t in weak[:2]]
        if not focus:
            return [], []
        return focus, ["Practise: " + ", ".join(
            f"{t} (wrong answers broke it {skills[t]['misread']} times in "
            f"{skills[t]['rooms']} rooms; {skills[t]['vs_level']:+.2f} vs. usual)"
            for t in focus) + "."]

    def _shift(self, move: str):
        """Aim a step easier after a rough patch, a step harder after a strong one
        (only when staying at the level: a new level starts at its usual target)."""
        if move != "stay":
            return 0, []
        recent = [room_score(e) for e in self._at_level()]
        if not recent:
            return 0, []
        avg = sum(recent) / len(recent)
        if avg < 0.4:
            return -1, [f"Average {avg:.2f} here: aiming a step easier inside the level."]
        if avg >= 0.85 and len(recent) >= 2:
            return 1, [f"Average {avg:.2f} here: aiming a step harder inside the level."]
        return 0, []

    # ------------------------------------------------------------- words
    def message(self, plan: Plan) -> str:
        """One or two sentences for the player."""
        if plan.move == "up":
            text = f"Level up! On to level {plan.level}."
        elif plan.move == "down":
            text = f"Back to level {plan.level} to sharpen up."
        elif plan.level == MAX_LEVEL and self.run and self.run[-1].get("correct"):
            text = "You're at the top level."
        else:
            text = f"Staying at level {plan.level}."
            if self.run and not self.run[-1].get("correct"):
                text = f"Staying at level {plan.level} for another try."
            elif self.run and self.run[-1].get("correct"):
                if self.run[-1].get("hints_used", 0) >= 2:
                    text += " A solve without both hints will move you up."
                else:
                    text += " One more clean solve should move you up."
        if plan.focus_types:
            names = " and ".join(TYPE_NAMES.get(t, t) for t in plan.focus_types)
            text += f" The next rooms include more {names} clues, to practise them."
        return text

    @staticmethod
    def _brief_entry(e: dict) -> dict:
        return {k: e.get(k) for k in ("level", "correct", "hints_used", "seconds",
                                      "difficulty", "statement_types")}

    @staticmethod
    def _speed(entries) -> str | None:
        timed = [(e["seconds"], expected_seconds(e)) for e in entries
                 if e.get("correct") and e.get("seconds") is not None]
        if not timed:
            return None
        ratio = sum(s for s, _ in timed) / sum(x for _, x in timed)
        return ("fast" if ratio < 0.6 else "steady" if ratio < 1.5 else "slow") + \
               f" ({ratio:.1f}x the expected time)"


# --------------------------------------------------------------------------
# Simulated players, for testing the tracker without playing hundreds of rooms
# --------------------------------------------------------------------------

@dataclass
class SimPlayer:
    """A made-up player. `level_skill` is the level they can handle; `weak` lists
    statement types they get wrong more often; `hint_happy` makes them ask for hints."""
    name: str
    level_skill: float
    weak: dict = field(default_factory=dict)      # type -> penalty (e.g. 1.5)
    hint_happy: float = 0.2
    speed: float = 1.0                            # 1 = expected time
    seed: int = 0

    def __post_init__(self):
        self.rng = random.Random(self.seed)

    def play(self, room: dict, level: int) -> dict:
        """Answer one room; returns a game-log style entry."""
        import math
        types = sorted({s["type"] for s in room["statements"]})
        d = room.get("meta", {}).get("difficulty") or 2
        gap = self.level_skill - (level + 0.3 * (d - 2)) - sum(
            self.weak.get(t, 0) for t in types)
        p = 1 / (1 + math.exp(-1.5 * gap))
        hints = 0
        if p < 0.75 and self.rng.random() < self.hint_happy + (0.75 - p):
            hints = 1 + (self.rng.random() < 0.5)
            p = min(0.95, p + 0.15 * hints)
        correct = self.rng.random() < p
        entry = {"level": level, "correct": correct, "skipped": False, "hints_used": hints,
                 "statement_types": types, "difficulty": d,
                 "num_chests": len(room["chests"])}
        if not correct:     # which statements the wrong answer breaks: mostly weak types
            weights = [1 + 3 * self.weak.get(t, 0) for t in types]
            k = 1 + (self.rng.random() < 0.4)
            entry["misread_types"] = sorted(set(self.rng.choices(types, weights, k=k)))
        entry["seconds"] = round(expected_seconds(entry) * self.speed
                                 * self.rng.uniform(0.6, 1.4) * (1.6 - 0.8 * p), 1)
        return entry
