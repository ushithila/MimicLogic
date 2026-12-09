"""
Mimic Logic - the Player Tracker (symbolic core), endless-rating version.

Reads what the player has done (the entries play.py writes to game_log.jsonl) and decides,
after each room:

1. The player's RATING (a float with no ceiling; see difficulty.py). The "level" shown to
   the player is int(rating). Each room moves the rating by how much better or worse the
   player did than expected for that room's measured difficulty (an Elo-style update that
   uses room_score as the outcome, so hints and speed count).
2. How to tune the next rooms: which statement types to practise (the ones wrong answers
   keep breaking) and whether to aim a little easier or harder (difficulty_shift).

Plain Python, no language model. The Tracker Agent (tracker_agent.py) reads the same
numbers through its tools; the level move and rating always come from here, and the agent
only chooses focus types, the shift and the message.

Usage:
    tracker = PlayerTracker(level=1)
    tracker.load_history("game_log.jsonl")       # long-term skills from earlier games
    plan = tracker.record(entry)                 # after each room -> Plan
    plan.rating, plan.level, plan.move, plan.focus_types, plan.difficulty_shift, plan.message
"""

from __future__ import annotations

import json
import os
import random
import re
from dataclasses import asdict, dataclass, field

from difficulty import (EXTRAS, MIN_RATING, SHIFT_STEP, STRETCH, k_factor, next_rating,
                        expected, unlocked_skills)
from puzzle import room_skills

MIN_LEVEL = 1
MAX_LEVEL = 10 ** 6          # no ceiling; kept so older imports keep working

TYPE_NAMES = {
    "is_mimic": '"Chest X is a mimic"', "not_mimic": '"Chest X is not a mimic"',
    "either_one": '"Exactly one of..."', "same_kind": '"...are the same kind"',
    "if_then": '"If ... then ..."', "next_to": '"...is next to a mimic"',
    "pattern": "pattern",
    "both": '"...are both mimics"', "neither": '"Neither ... nor ..."',
    "at_least_one": '"At least one of..."', "not_both": '"...are not both mimics"',
    "x_not_y": '"X is a mimic, but Y is not"',
    "truth_teller": '"Chest X is a truth-teller"', "liar": '"Chest X is a liar"',
    # skills that aren't statement types
    "hidden_count": "hidden mimic count", "betrayer": "Betrayers", "confused": "Confused chests",
    "fuzzy_counts": "counts off by 1",
}
# How the practice message names each skill ("The next rooms include more ...").
PRACTICE_NAMES = {"hidden_count": "rooms with a hidden mimic count",
                  "betrayer": "Betrayers", "confused": "Confused chests",
                  "fuzzy_counts": "rooms whose counts may be off by 1"}

WINDOW = 3                 # recent rooms looked at for the difficulty shift
SKILL_GAIN = 25       # points a clean solve spreads over a room's statement types
SKILL_LOSS = 25       # points a wrong answer takes away, spread the same way
UNBLAMED = 0.3        # blame share for types a wrong answer didn't break
PRACTISE_BELOW = 70   # a bar at or above this counts as learned ("bars" mode)
# How the tracker picks what to practise: "performance" (what the player does worse with)
# or "bars" (the lowest skill bars; bars mostly measure how much practice a skill has had).
FOCUS_MODE = "performance"
RECENT = 60           # rooms looked at to judge performance per skill
MIN_ROOMS = 3         # rooms with a skill before its performance is judged
MISREAD_WEIGHT = 0.5  # how much "wrong answers keep breaking it" counts
WEAK_ABOVE = 0.05     # how much worse than usual counts as a weakness
NEW_BELOW = 30        # a skill with a bar under this is new and gets practice

def room_score(entry: dict) -> float | None:
    """0 to 1 for one answered room: a clean solve is 1, hints lower it, a wrong
    answer is 0. Speed nudges it: much faster than expected adds a little, much
    slower takes a little off. Skipped rooms have no score."""
    if entry.get("skipped") or entry.get("correct") is None:
        return None
    if not entry["correct"]:
        return 0.0
    score = {0: 1.0, 1: 0.75}.get(entry.get("hints_used", 0), 0.5)
    expected_secs = expected_seconds(entry)
    secs = entry.get("seconds")
    if secs is not None and expected_secs:
        if secs < 0.5 * expected_secs:
            score += 0.05
        elif secs > 2.5 * expected_secs:
            score -= 0.15
    return max(0.0, min(1.0, score))


def expected_seconds(entry: dict) -> float:
    """A rough time a practised player needs, from the room's difficulty and size."""
    d = entry.get("difficulty") or 2
    return 20 + 20 * d + 5 * (entry.get("num_chests") or 4)


def _dkey(entry: dict) -> int:
    return round(entry.get("difficulty") or 0)


@dataclass
class Plan:
    move: str                          # "up" | "stay" | "down": does the level number change
    level: int                         # int(rating) for the next room
    focus_types: list = field(default_factory=list)   # statement types to practise
    difficulty_shift: int = 0          # -1 easier, 0, +1 harder (SHIFT_STEP rating each)
    message: str = ""                  # one or two sentences for the player
    reasons: list = field(default_factory=list)       # why, for the trace and the log
    source: str = "symbolic"           # "symbolic" or "agent"
    rating: float | None = None        # the rating for the next room
    focus_weight: float | None = None   # how strongly the generator favours focus_types
    unlocked: list | None = None       # skills available in the next room (None: by rating)

    def __post_init__(self):
        if self.rating is None:
            self.rating = float(self.level)

    def target_difficulty(self) -> float:
        """How hard the next room should measure."""
        return max(1.0, self.rating + STRETCH + SHIFT_STEP * self.difficulty_shift)

    def to_dict(self) -> dict:
        return asdict(self)


class PlayerTracker:
    def __init__(self, level: int = 1, allowed_types=None):
        self.last = None
        start = float(level) + (0.5 if level > 1 else 0.0)   # mid-level, so one miss can't
        self.rating = start                                    # change the level straight away
        self.highest = int(level)
        self.history: list[dict] = []          # every answered room, all games
        self.run: list[dict] = []              # this game only
        self.allowed_types = allowed_types     # callable: types switched on, or None
        self.plan = Plan("stay", int(level), rating=start)
        self._rated = None                     # the entry the rating already includes
        self.skills = {t: 0.0 for t in TYPE_NAMES}
        self._streak_base = (0, 0)             # (demo streak, rooms played when it was set)

    @property
    def level(self) -> int:
        return int(self.rating)

    @level.setter
    def level(self, value):                    # play.py's simple mode sets the level directly
        self.rating = float(value)

    # ------------------------------------------------------------- history
    def load_history(self, path: str = "game_log.jsonl", limit: int = 200):
        """Long-term skills come from earlier games too (the rating doesn't)."""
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
        for e in self.history:
            self._update_skills(e)

    # ------------------------------------------------------------- stats
    def type_skill(self, entries=None) -> dict:
        """Per statement type: rooms seen, average score, and 'vs_level': how much better
        or worse the player does in rooms with this type than in other rooms of the same
        level and difficulty (so a type that only appears in harder rooms isn't blamed for
        the difficulty). vs_level is pulled towards 0 when there is little data."""
        entries = [e for e in (self.history if entries is None else entries)
                   if room_score(e) is not None]
        by_level, by_diff = {}, {}
        for e in entries:
            by_level.setdefault(e.get("level"), []).append(room_score(e))
            by_diff.setdefault((e.get("level"), _dkey(e)), []).append(room_score(e))
        out = {}
        for e in entries:
            sc = room_score(e)
            peers = by_diff[(e.get("level"), _dkey(e))]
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
        return {
            "current_level": self.level,
            "current_rating": round(self.rating, 2),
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
            "recent_rooms_this_game": [self._brief_entry(e) for e in self.run[-WINDOW:]],
            "skill_by_statement_type": self.type_skill(),
            "unlocked_types": self._unlocked(self.rating),
            "skill_bars": {t: round(v) for t, v in self.skills.items()},
            "right_in_a_row": self.streak(),
        }
        
    def _update_skills(self, entry: dict):
        """Move each condition's bar by its share of the room: up on a solve (less with
        hints), down on a wrong answer (more for types whose statements it broke)."""
        s = room_score(entry)
        counts = entry.get("skill_counts") or {t: 1 for t in entry.get("statement_types", [])}
        total = sum(counts.values())
        if s is None or not total:
            return
        missed = set(entry.get("misread_types") or [])
        for t, n in counts.items():
            if t not in self.skills:
                continue
            share = n / total
            if entry.get("correct"):
                delta = SKILL_GAIN * s * share
            else:
                blame = 1.0 if (t in missed or not missed) else UNBLAMED
                delta = -SKILL_LOSS * blame * share
            self.skills[t] = max(0.0, min(100.0, self.skills[t] + delta))

    def streak(self) -> int:
        """Right answers in a row, this game (plus a streak set in demo mode, until the
        next wrong answer)."""
        bonus, since = self._streak_base
        n = 0
        for e in reversed(self.run[since:]):    # answers since the demo streak was set
            if not e.get("correct"):
                return n
            n += 1
        if bonus:
            return n + bonus
        for e in reversed(self.run[:since]):
            if not e.get("correct"):
                break
            n += 1
        return n

    def set_streak(self, n: int):
        """Demo: pretend the player has n right answers in a row."""
        self._streak_base = (max(0, int(n)), len(self.run))

    # ------------------------------------------------------------- decisions
    def add(self, entry: dict):
        """Add one room (a game-log entry) without deciding anything yet."""
        self.last = entry
        if room_score(entry) is not None:
            self.history.append(entry)
            self.run.append(entry)
            self._update_skills(entry)

    def record(self, entry: dict) -> Plan:
        """Add one room and decide the next plan with the built-in rules."""
        self.add(entry)
        self.apply(self.decide(entry))
        return self.plan

    def apply(self, plan: Plan):
        """Adopt a plan (from decide(), or from the Tracker Agent after check_plan())."""
        self.plan = plan
        self.rating = plan.rating
        self.highest = max(self.highest, self.level)
        self._rated = self.last

    def decide(self, last: dict | None = None) -> Plan:
        """The symbolic plan. Pure: it doesn't change the tracker until apply()."""
        old = self.rating
        new, reasons = self._rate(last)
        move = "up" if int(new) > int(old) else "down" if int(new) < int(old) else "stay"
        focus, why = self._focus(new)
        shift, why_shift = self._shift()
        plan = Plan(move, int(new), focus, shift, reasons=reasons + why + why_shift,
                    rating=new)
        plan.message = self.message(plan)
        plan.focus_weight = min(8.0, 2.0 + self.streak())
        plan.unlocked = self._unlocked(new)
        return plan

    def possible_levels(self) -> list[int]:
        """Levels the next room could be at (the room bank builds these ahead): this
        level first, since staying can follow any answer, then up, then down."""
        n, d = len(self.run), self.rating + STRETCH
        up = next_rating(self.rating, 1.0, d, n)
        down = next_rating(self.rating, 0.0, d, n, correct=False)
        return list(dict.fromkeys(max(MIN_LEVEL, int(r)) for r in (self.rating, up, down)))

    def check_plan(self, move: str, focus_types, difficulty_shift: int,
                   message: str) -> list[str]:
        """Problems with a proposed plan (empty if it's allowed). The level move comes from
        the rating; the agent chooses at most two focus types unlocked (and switched on) at
        the next rating, a shift of -1, 0 or +1, and a short message."""
        if move not in ("up", "stay", "down"):
            return [f"move must be 'up', 'stay' or 'down', not {move!r}."]
        base = self.decide(self.last)
        problems = []
        if move != base.move:
            problems.append(f"The level move follows from the rating system, which says "
                            f"'{base.move}'. Use that.")
        unlocked = self._unlocked(base.rating)
        bad = [t for t in focus_types or [] if t not in unlocked]
        if bad:
            problems.append(f"focus_types {bad} aren't available yet; choose from {unlocked}.")
        if len(focus_types or []) > 2:
            problems.append("At most two focus_types.")
        if difficulty_shift not in (-1, 0, 1):
            problems.append("difficulty_shift must be -1, 0 or 1.")
        sentences = len(re.findall(r"[.!?](?=\s|$)", re.sub(r"\.\.\.", "", message or "")))
        if not message or len(message) > 300 or sentences > 3:
            problems.append("The message must be one or two short sentences (under 300 characters).")
        return problems

    # ------------------------------------------------------------- rules
    def _rate(self, last):
        """The rating after `last`, and the reasons."""
        if last is None or room_score(last) is None or last is self._rated:
            return self.rating, ["No new answered room to rate."]
        s = room_score(last)
        d = last.get("difficulty") or self.rating
        new = next_rating(self.rating, s, d, max(0, len(self.run) - 1),
                          correct=bool(last.get("correct")), hints=last.get("hints_used", 0))
        why = (f"Rating {self.rating:.2f} -> {new:.2f}: the room scored {s:.2f} where "
               f"{expected(self.rating, d):.2f} was expected at difficulty {d:.1f}.")
        if last.get("correct") and last.get("hints_used", 0) >= 2:
            why += " Both hints were used, so the rating can't rise (game rule)."
        return new, [why]

    def _unlocked(self, rating: float) -> list[str]:
        """Skills available at this rating with the current skill bars, minus anything
        switched off."""
        types = unlocked_skills(rating, self.skills)
        if self.allowed_types is not None:
            on = set(self.allowed_types())
            types = [t for t in types if t in on]
        return types

    def _focus(self, rating: float):
        """What the next rooms practise (at most two skills).
        FOCUS_MODE "performance": first the skills the player does WORSE with than usual
        (rooms with the skill score lower than similar rooms without it, and wrong answers
        keep breaking it), then a new skill that still needs practice (bar under
        NEW_BELOW). "bars": simply the two lowest skill bars."""
        if FOCUS_MODE == "performance":
            return self._focus_performance(rating)
        low = sorted((self.skills[t], t) for t in self._unlocked(rating)
                     if t in self.skills and self.skills[t] < PRACTISE_BELOW)
        focus = [t for _, t in low[:2]]
        if not focus:
            return [], []
        return focus, ["Practise: " + ", ".join(
            f"{t} (skill {self.skills[t]:.0f}/100)" for t in focus) + "."]

    def _focus_performance(self, rating: float):
        unlocked = [t for t in self._unlocked(rating) if t in self.skills]
        stats = self.type_skill(self.history[-RECENT:])
        weak = []
        for t in unlocked:
            d = stats.get(t)
            if not d or d["rooms"] < MIN_ROOMS:
                continue
            score = -d["vs_level"] + MISREAD_WEIGHT * d["misread_rate"]
            if score > WEAK_ABOVE:
                weak.append((score, t))
        weak.sort(reverse=True)
        focus = [t for _, t in weak[:2]]
        why = [f"{t}: scores {-stats[t]['vs_level']:.2f} below usual, misread rate "
               f"{stats[t]['misread_rate']:.2f}" for t in focus]
        new = sorted((self.skills[t], t) for t in unlocked
                     if t not in focus and self.skills[t] < NEW_BELOW)
        for bar, t in new[:2 - len(focus)]:
            focus.append(t)
            why.append(f"{t}: new, skill {bar:.0f}/100")
        if not focus:
            return [], []
        return focus, ["Practise: " + "; ".join(why) + "."]

    def _shift(self):
        """A short-term nudge on top of the rating: a step easier after a rough patch,
        a step harder after a strong one."""
        recent = [room_score(e) for e in self.run[-WINDOW:]]
        if not recent:
            return 0, []
        if len(recent) < 2:
            return 0, []
        avg = sum(recent) / len(recent)
        if avg < 0.4:
            return -1, [f"Average {avg:.2f} lately: aiming a step easier."]
        if avg >= 0.85:
            return 1, [f"Average {avg:.2f} lately: aiming a step harder."]
        return 0, []

    # ------------------------------------------------------------- words
    def message(self, plan: Plan) -> str:
        """One or two sentences for the player."""
        change = plan.rating + SHIFT_STEP * plan.difficulty_shift - self.rating
        if plan.move == "up":
            text = f"Level up! On to level {plan.level}."
        elif plan.move == "down":
            text = f"Back to level {plan.level} to sharpen up."
        elif change > 0.05:
            text = f"Staying at level {plan.level}, but the rooms are getting trickier."
        elif change < -0.05:
            text = f"Staying at level {plan.level}: the next room eases off a little."
        else:
            text = f"Staying at level {plan.level}."
        clues = [TYPE_NAMES.get(t, t) for t in plan.focus_types if t not in PRACTICE_NAMES]
        other = [PRACTICE_NAMES[t] for t in plan.focus_types if t in PRACTICE_NAMES]
        parts = ([" and ".join(clues) + " clues"] if clues else []) + other
        if parts:
            text += f" The next rooms include more {' and '.join(parts)}, to practise them."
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
    """A made-up player. `level_skill` is the rating they can handle; `weak` lists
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
        gap = self.level_skill - d - sum(self.weak.get(t, 0) for t in types)
        p = 1 / (1 + math.exp(-1.5 * gap))
        hints = 0
        if p < 0.75 and self.rng.random() < self.hint_happy + (0.75 - p):
            hints = 1 + (self.rng.random() < 0.5)
            p = min(0.95, p + 0.15 * hints)
        correct = self.rng.random() < p
        entry = {"level": level, "correct": correct, "skipped": False, "hints_used": hints,
                 "statement_types": types, "difficulty": d,
                 "num_chests": len(room["chests"]), "skill_counts": room_skills(room)}
        if not correct:     # which statements the wrong answer breaks: mostly weak types
            weights = [1 + 3 * self.weak.get(t, 0) for t in types]
            k = 1 + (self.rng.random() < 0.4)
            entry["misread_types"] = sorted(set(self.rng.choices(types, weights, k=k)))
        entry["seconds"] = round(expected_seconds(entry) * self.speed
                                 * self.rng.uniform(0.6, 1.4) * (1.6 - 0.8 * p), 1)
        return entry