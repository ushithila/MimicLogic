"""
Mimic Logic - play in the terminal.

Each round:
  1. the generator makes a room,
  2. the symbolic solver checks it has exactly one answer, and (with the agent) the
     Solver Agent solves it independently as a safety net,
  3. you can mark chests as you think (+A mimic, -A normal) and ask for up to two hints,
  4. you name the mimics, and your answer is checked (and explained if it's wrong),
  5. the Player Tracker decides the next level from how you solved (right or wrong,
     hints, time) and tunes the next rooms to what you find hard; with its switch off
     in Logic settings, one right answer moves you up and one wrong answer moves you down.

The game opens on a home screen: play, change which kinds of logic appear (saved to
logic_settings.json), read the rules, or quit.

Usage:
  python play.py                 # ReAct agent (needs OPENROUTER_API_KEY in .env)
  python play.py --fast          # instant algorithmic generator, no API key
  python play.py --offline       # agent harness with the scripted stand-in, no API key
  python play.py --level 3       # start at level 3 instead of 1 (for testing and demos)
  python play.py --trace         # show the agent's Thought/Action/Observation trace
  python play.py --no-bank       # don't use the room bank (generate each room on demand)
  python play.py --no-solver-check   # skip the Solver Agent's check of each room
  python play.py --no-log        # don't write results to game_log.jsonl
  python play.py --demo          # Experience screen can set the level and skill bars

With the agent, rooms come from a bank of ready-made rooms (room_bank.py), refilled in
the background while you play. Every room played is logged to game_log.jsonl.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import textwrap
import time
import uuid

from logic_settings import SWITCHES, LogicSettings
from puzzle import LEVEL_UNLOCKS, SKILL_UNLOCKS, count_silent, render, room_skills, rules_text
from player_tracker import PlayerTracker, TYPE_NAMES
from solver import check_answer, misread_types, solve_all, solve_with_trace, symbolic_hint
from room_bank import RoomBank


MAX_GENERATION_TRIES = 3
MIN_LEVEL, MAX_LEVEL = 1, 10 ** 6  # no ceiling
STREAK_TO_MOVE = 1          # right (or wrong) answers in a row needed to change level
                            # (1 for testing and demos; 2 or 3 makes levels steadier)



# --------------------------------------------------------------------------
# Generators
# --------------------------------------------------------------------------

def symbolic_hints(room, marks, number, previous=None):
    return symbolic_hint(room, marks, number), "symbolic"


def plan_for(plan_ref: dict, level: int) -> dict:
    """Generator settings from the Player Tracker's plan. `level` is int(rating); a room
    built ahead for another level uses the middle of that level."""
    plan = plan_ref.get("plan")
    out = {"rating": level + 0.5}
    if plan is not None:
        out["focus_types"] = plan.focus_types
        if plan.level == level:
            out["rating"] = plan.rating
            out["difficulty_shift"] = plan.difficulty_shift
            out["focus_weight"] = plan.focus_weight
            out["unlocked"] = plan.unlocked
    return out


def make_generator(mode: str, show_trace: bool, logic: LogicSettings, solver_check: bool = True,
                   plan_ref: dict | None = None):
    """Return (name, function level -> room, hint function, tracker planner or None).
    Rooms follow the logic switches and the Player Tracker's current plan (plan_ref
    holds it; both are read each time a room is built). With the agent, each room is
    also solved by the Solver Agent (unless solver_check is off), hints come from the
    hint agent and plans from the Tracker Agent; with --fast, all three are symbolic."""
    plan_ref = plan_ref if plan_ref is not None else {}
    if mode == "fast":
        import endless_generator

        def fast(level):
            p = plan_for(plan_ref, level)
            return endless_generator.generate_for_rating(
                p["rating"], logic=logic, focus_types=p.get("focus_types"),
                shift=p.get("difficulty_shift", 0), focus_weight=p.get("focus_weight"),
                unlocked=p.get("unlocked"))
        return "algorithmic generator", fast, symbolic_hints, None

    if mode == "offline":
        os.environ["MIMIC_OFFLINE"] = "1"
    try:
        import mimic_agent
        import solver_agent
        import tracker_agent
    except RuntimeError as e:          # no API key
        print(f"\n{e}\nStarting with the algorithmic generator instead (or use --offline).\n")
        return make_generator("fast", show_trace, logic, plan_ref=plan_ref)
    except ImportError as e:           # packages not installed
        print(f"\nCould not load the agent ({e}).\n"
              "Run `pip install -r requirements.txt`, or use --fast.\n")
        sys.exit(1)

    name = "offline stand-in" if mode == "offline" else f"ReAct agent ({mimic_agent.MODEL})"

    def generate(level):
        p = plan_for(plan_ref, level)
        room, _ = mimic_agent.generate_room(
            mimic_agent.agent, level=level, show_trace=show_trace, logic=logic,
            plan={k: p[k] for k in ("focus_types", "difficulty_shift", "unlocked")
                  if k in p} or None,
            rating=p["rating"])
        
        if solver_check:
            if show_trace:
                print("\n--- The Solver Agent checks the room ---")
            r = solver_agent.solve_room(room, show_trace=show_trace)
            room.setdefault("meta", {})["solver_agent"] = {
                k: r[k] for k in ("verdict", "answer", "explanation", "tool_calls")}
            if r["verdict"] == "room_rejected":
                # the Solver Agent found a second answer that fits every clue
                raise RuntimeError(f"the Solver Agent found a second answer {r['answer']}")
        return room

    def hints(room, marks, number, previous=None):
        hint, source, _ = solver_agent.get_hint(room, marks, number, previous,
                                                show_trace=show_trace)
        return hint, "Solver Agent" if source == "agent" else "symbolic"

    def planner(tracker):
        if show_trace:
            print("\n--- The Player Tracker plans the next room ---")
        return tracker_agent.plan_next(tracker, show_trace=show_trace)

    return name, generate, hints, planner


def new_room(generate, level: int) -> dict:
    """Generate a room and verify it independently before showing it."""
    for attempt in range(1, MAX_GENERATION_TRIES + 1):
        try:
            room = generate(level)
        except RuntimeError as e:          # e.g. the Solver Agent rejected the room
            print(f"  Room rejected ({e}); trying again...")
            continue
        solutions = solve_all(room, limit=2)
        if len(solutions) == 1 and solutions[0] == room["solution"]:
            return room
        print(f"  Generated room failed verification (attempt {attempt}); trying again...")
    raise RuntimeError("Could not generate a verified room.")


def next_room(bank, generate, level: int, slow: bool, logic: LogicSettings) -> dict:
    """Get the next room: from the bank if one is ready, otherwise build it now."""
    if bank is None:
        print(f"\nGenerating a level {level} room"
              + ("... (the agent takes about 10-30 seconds)" if slow else "..."))
        return new_room(generate, level)
    if bank.ready(level):
        print(f"\nLevel {level} room ready.")
    else:
        print(f"\nBuilding a level {level} room... (the agent takes about 10-30 seconds)")
    try:
        return bank.get(level)
    except RuntimeError as e:
        print(f"  The agent couldn't build a room ({e}).\n"
              "  Using the algorithmic generator for this one.")
        from generator_agent import GeneratorAgent
        return GeneratorAgent().generate(profile={"level": level}, logic=logic)


# --------------------------------------------------------------------------
# Progressive difficulty
# --------------------------------------------------------------------------

class Progression:
    """Up a level after STREAK_TO_MOVE right answers in a row, down after
    STREAK_TO_MOVE wrong answers in a row. Runs reset whenever the level changes."""

    def __init__(self, level: int = 1):
        self.level = level
        self.right_run = 0
        self.wrong_run = 0
        self.highest = level

    def record(self, correct: bool, both_hints: bool = False) -> str | None:
        """Update after an answer; return a message if the level changed. A right answer
        after both hints keeps the level (a wrong one still moves it down)."""
        if correct and both_hints:
            return f"You used both hints, so you stay at level {self.level}."
        if correct:
            self.right_run, self.wrong_run = self.right_run + 1, 0
            if self.right_run >= STREAK_TO_MOVE and self.level < MAX_LEVEL:
                self.level += 1
                self.right_run = 0
                self.highest = max(self.highest, self.level)
                return f"Level up! On to level {self.level}."
        else:
            self.right_run, self.wrong_run = 0, self.wrong_run + 1
            if self.wrong_run >= STREAK_TO_MOVE and self.level > MIN_LEVEL:
                self.level -= 1
                self.wrong_run = 0
                return f"Back to level {self.level} to sharpen up."
        return None

    def next_levels(self, both_hints: bool = False) -> list[int]:
        """The levels the next room can be at: after a right answer, then after a wrong one.
        The room bank builds these while the player solves the current room."""
        out = []
        for correct in (True, False):
            trial = Progression(self.level)
            trial.right_run, trial.wrong_run = self.right_run, self.wrong_run
            trial.record(correct, both_hints)
            out.append(trial.level)
        return list(dict.fromkeys(out))

    def progress(self) -> str:
        if self.level == MAX_LEVEL:
            return "top level"
        left = STREAK_TO_MOVE - self.right_run
        if left == 1:
            return f"next right answer reaches level {self.level + 1}"
        return f"{left} more right answers in a row to reach level {self.level + 1}"


class Coach:
    """Decides levels and how the next rooms are tuned. With the 'Player Tracker' switch
    on (the default), the Player Tracker does it: the Tracker Agent with the agent, or the
    tracker's built-in rules with --fast or if the agent fails. With the switch off, the
    simple rule: one right answer moves you up, one wrong answer moves you down.

    The Tracker Agent plans in the background while the player reads their result:
    begin() starts it, finish() waits for it and returns the message to show."""

    def __init__(self, level: int, logic: LogicSettings, planner=None,
                 plan_ref: dict | None = None, history: str | None = None):
        self.logic = logic
        self.simple = Progression(level)
        self.tracker = PlayerTracker(level, allowed_types=logic.skills_on)
        if history:
            self.tracker.load_history(history)        # long-term skills from earlier games
        self.planner = planner
        self.plan_ref = plan_ref if plan_ref is not None else {}
        self.plan_ref["plan"] = None
        self.highest = level
        self._thread = None
        self._result = None

    @property
    def on(self) -> bool:
        return self.logic.on.get("tracker", True)

    @property
    def level(self) -> int:
        return self.tracker.level

    def next_levels(self, both_hints: bool = False) -> list[int]:
        """Levels the next room could be at, for the room bank to build ahead."""
        if self.on:
            return self.tracker.possible_levels()
        return self.simple.next_levels(both_hints)

    def begin(self, entry: dict, both_hints: bool):
        """Record a room and start deciding what's next."""
        if not self.on:
            change = self.simple.record(entry["correct"], both_hints)
            self.tracker.add(entry)
            self.tracker.level = self.simple.level
            self.tracker.plan.level = self.simple.level
            self._result = (change, None)
            return
        self.tracker.add(entry)
        if self.planner is None:
            plan = self.tracker.decide(entry)
            self.tracker.apply(plan)
            self._result = (plan.message, plan)
            return

        def work():
            try:
                plan = self.planner(self.tracker)
            except Exception:                       # never let planning stop the game
                plan = self.tracker.decide(entry)
                self.tracker.apply(plan)
            self._result = (plan.message, plan)
        import threading
        self._thread = threading.Thread(target=work, daemon=True)
        self._thread.start()

    def finish(self) -> tuple[str | None, object]:
        """Wait for the decision; returns (message, plan or None)."""
        if self._thread is not None:
            if self._thread.is_alive():
                print("\n  The Player Tracker is planning your next room...")
            self._thread.join()
            self._thread = None
        message, plan = self._result or (None, None)
        self._result = None
        if plan is not None:
            self.plan_ref["plan"] = plan
        self.simple.level = self.level             # keep both in step
        self.highest = max(self.highest, self.level)
        return message, plan

    def progress(self) -> str:
        if self.on:
            return "Player Tracker"
        return self.simple.progress()


# --------------------------------------------------------------------------
# Results log (for the Player Tracker and playtest data)
# --------------------------------------------------------------------------

class GameLog:
    """Appends one JSON line per room to a .jsonl file."""

    def __init__(self, path: str | None, generator: str):
        self.path = path
        self.session = uuid.uuid4().hex[:8]
        self.generator = generator

    def write(self, **entry):
        if not self.path:
            return
        entry = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "session": self.session,
                 "generator": self.generator, **entry}
        try:
            with open(self.path, "a") as f:
                f.write(json.dumps(entry) + "\n")
        except OSError:
            pass                        # logging must never stop the game


# --------------------------------------------------------------------------
# Input helpers
# --------------------------------------------------------------------------

class BackToMenu(Exception):
    """Raised when the player types m during a room."""


def ask(prompt: str) -> str:
    try:
        return input(prompt).strip()
    except EOFError:                   # input stream closed
        raise KeyboardInterrupt


def yes(prompt: str, default: bool = True) -> bool:
    raw = ask(prompt).lower()
    return default if raw == "" else raw.startswith("y")


def print_rules(level: int = MAX_LEVEL, logic: LogicSettings | None = None):
    """Rules for this level. Pattern definitions only appear once patterns are
    unlocked (level 4) and while at least one pattern is switched on."""
    patterns_on = logic is None or bool(logic.patterns())
    print()
    print("\n".join(rules_text(show_patterns=level >= 4 and patterns_on,
                                 show_roles=level >= 5 and (logic is None or logic.on.get("roles", True)))))


HINTS_PER_ROOM = 2


class RoomTurn:
    """One room in play: the player's marks and the hints given so far. Kept when the
    player goes to the menu, so Continue brings back the room exactly as they left it."""

    def __init__(self, room: dict, title: str):
        self.room, self.title = room, title
        self.marks: dict[str, str] = {}         # chest -> "mimic" | "normal"
        self.hints: list[str] = []

    def show(self):
        print("\n" + render(self.room, show_rules=False, title=self.title))
        if self.marks:
            ids = [c["id"] for c in self.room["chests"]]
            mimics = [c for c in ids if self.marks.get(c) == "mimic"]
            normal = [c for c in ids if self.marks.get(c) == "normal"]
            print("  Your marks: "
                  + "   ".join(p for p in (f"mimic: {' '.join(mimics)}" if mimics else "",
                                           f"normal: {' '.join(normal)}" if normal else "") if p))
        for i, h in enumerate(self.hints, 1):
            print(f"  Hint {i}: {h}")


CONTROLS = ("  Type the mimics' letters to answer (e.g. B D). While you think: +A marks A as a "
            "mimic,\n  -A marks it normal, ?A clears it; h = hint (2 per room), r = rules, "
            "s = skip, m = menu.")


def ask_mimics(turn: RoomTurn, level: int, logic: LogicSettings, hint_fn,
               on_both_hints=None) -> set[str] | None:
    """Ask which chests are mimics, handling marks and hints along the way. Returns a
    set of ids, or None to skip the room."""
    room = turn.room
    ids = [c["id"] for c in room["chests"]]
    while True:
        left = HINTS_PER_ROOM - len(turn.hints)
        raw = ask(f"\nWhich chests are mimics? [+A/-A mark, h = hint ({left} left), "
                  "r, s, m]: ").upper().strip()
        if raw == "M":
            raise BackToMenu
        if raw == "S":
            return None
        if raw == "R":
            print_rules(level, logic)
            print(CONTROLS)
            turn.show()          # show the room again, so the question stays on screen
            continue
        if raw in ("H", "HINT"):
            if not left:
                print("  No hints left for this room.")
                continue
            number = len(turn.hints) + 1
            print("  Thinking of a hint..." if number == 1 else "  Thinking of a stronger hint...")
            hint, source = hint_fn(room, turn.marks, number,
                                   turn.hints[-1] if turn.hints else None)
            turn.hints.append(hint)
            print(f"\n  Hint {number}: " + textwrap.fill(hint, 74, subsequent_indent="  "))
            if number == HINTS_PER_ROOM:
                print("  (That was your last hint: a right answer now keeps you at this level.)")
                if on_both_hints:
                    on_both_hints()
            continue
        tokens = raw.replace(",", " ").split()
        if tokens and all(t[0] in "+-?" for t in tokens):          # marking chests
            bad = []
            for t in tokens:
                for c in t[1:]:
                    if c not in ids:
                        bad.append(c)
                    elif t[0] == "?":
                        turn.marks.pop(c, None)
                    else:
                        turn.marks[c] = "mimic" if t[0] == "+" else "normal"
            if bad:
                print(f"  No chest {', '.join(bad)} in this room. Chests: {', '.join(ids)}.")
            turn.show()
            continue
        letters = [l for part in tokens for l in (list(part) if len(part) > 1 else [part])]
        unknown = [l for l in letters if l not in ids]
        if not letters:
            print("  Type at least one chest letter. Every room has at least one mimic.")
        elif unknown:
            print(f"  No chest {', '.join(unknown)} in this room. Chests: {', '.join(ids)}."
                  "\n  (To mark a chest, put + or - in front: +A.)")
        else:
            return set(letters)


def announce_skills(tracker, seen: set):
    """Announce skills unlocked by rating or skill bars (new statement types, the hidden
    mimic count, special chests) the first time they become available."""
    new = [t for t in tracker._unlocked(tracker.rating) if t in SKILL_UNLOCKS and t not in seen]
    if new:
        print("\n  New skills unlocked:")
        for t in new:
            seen.add(t)
            print(f"    + {SKILL_UNLOCKS[t]}")
        if "betrayer" in new or "confused" in new:
            print("  (Type r to see the rules for special chests.)")


def announce_unlocks(level: int, seen: set, logic: LogicSettings):
    """Tell the player what's new the first time they reach a level (skipping
    anything switched off)."""
    for lvl in range(2, level + 1):
        if lvl in seen or lvl not in LEVEL_UNLOCKS:
            continue
        seen.add(lvl)
        items = [text for text, key in LEVEL_UNLOCKS[lvl]
                 if key is None or (key == "pattern" and logic.patterns())
                 or logic.on.get(key, False)]
        if items:
            print(f"\n  New at level {lvl}:")
            for item in items:
                print(f"    + {item}")
            if lvl == 4 and logic.patterns():
                print("  (Type r to see what each pattern means.)")


# --------------------------------------------------------------------------
# Home screen and logic settings
# --------------------------------------------------------------------------

def logic_summary(logic: LogicSettings) -> str:
    off = logic.changed()
    if not off:
        return "all logic on"
    return f"{len(off)} switch{'es' if len(off) > 1 else ''} off"


def settings_menu(logic: LogicSettings):
    """Numbered on/off list. Changes are saved straight away."""
    while True:
        print("\n" + "=" * 60)
        print("  LOGIC SETTINGS")
        print("=" * 60)
        print("Type a number to switch it on or off. Switched-off logic never appears.")
        section = None
        for i, (key, label, sec) in enumerate(SWITCHES, 1):
            if sec != section:
                section = sec
                print(f"\n  {sec}")
            mark = "on " if logic.on[key] else "off"
            print(f"   {i:>2}. [{mark}] {label}")
        raw = ask("\n[number = switch, a = all on, b = back]: ").lower()
        if raw in ("b", "", "q", "m"):
            return
        if raw == "a":
            logic.all_on()
            logic.save()
            continue
        nums = [p for p in raw.replace(",", " ").split()]
        for p in nums:
            if not p.isdigit() or not 1 <= int(p) <= len(SWITCHES):
                print(f"  '{p}' isn't on the list.")
                continue
            msg = logic.toggle(SWITCHES[int(p) - 1][0])
            if msg:
                print(f"  {msg}")
        logic.save()


class GameState:
    """Everything that should survive a trip to the home screen: level, score, streak,
    which levels have been announced, and a room left unanswered."""

    def __init__(self, level: int, coach: "Coach"):
        self.start_level = level
        self.coach = coach
        self.unlocked: set = set()
        self.rooms = self.played = self.correct = self.streak = self.best_streak = 0
        self.pending = None                     # RoomTurn left with m, shown again

    @property
    def started(self) -> bool:
        return self.rooms > 0

    def score(self) -> str:
        return f"{self.correct}/{self.played} correct" if self.played else "no answers yet"


# --------------------------------------------------------------------------
# Experience screen (and demo controls)
# --------------------------------------------------------------------------

# Demo presets: (rating, skill bars). Missing bars are 0.
PRESETS = {
    "beginner": ("Just started", 1.5, {}),
    "learning": ("Knows the basics, shaky on if-then", 3.5,
                 {"is_mimic": 70, "not_mimic": 65, "either_one": 45, "same_kind": 40,
                  "if_then": 15, "next_to": 25}),
    "skilled": ("Solid on clues; new to special chests", 5.5,
                {"is_mimic": 90, "not_mimic": 85, "either_one": 80, "same_kind": 75,
                 "if_then": 70, "next_to": 65, "pattern": 50, "both": 45, "neither": 40,
                 "at_least_one": 30, "not_both": 35, "hidden_count": 30}),
    "expert": ("Everything unlocked, fuzzy counts included", 8.5,
               {t: 80 for t in TYPE_NAMES}),
}


def _unlock_rule(skill: str) -> str:
    """How a locked skill unlocks, in words."""
    from difficulty import BAR_UNLOCKS, EXTRA_UNLOCK_AT, UNLOCK_AT
    if skill in UNLOCK_AT:
        return f"unlocks at level {UNLOCK_AT[skill]}"
    if skill in EXTRA_UNLOCK_AT:
        return f"unlocks at level {EXTRA_UNLOCK_AT[skill]}"
    if skill in ("truth_teller", "liar"):
        return "unlocks with special chests (level 5)"
    if skill in BAR_UNLOCKS:
        needs, bar = BAR_UNLOCKS[skill]
        return f"unlocks when {' or '.join(TYPE_NAMES[n] for n in needs)} reaches {bar}"
    return ""


def show_experience(tracker, logic: LogicSettings):
    """The player's level, every skill bar (unlocked ones first), what unlocks the rest,
    and what the next rooms will practise."""
    unlocked = tracker._unlocked(tracker.rating)
    on = set(logic.skills_on())
    print("\n" + "=" * 60)
    print("  EXPERIENCE")
    print("=" * 60)
    print(f"Level {tracker.level}   (rating {tracker.rating:.2f}; the level is the whole number)")
    streak = tracker.streak()
    print(f"Right answers in a row: {streak}   (practice strength x{min(8, 2 + streak)})")
    print("\nSkills (0-100; they rise when you solve rooms that use them)")
    for i, (t, name) in enumerate(TYPE_NAMES.items(), 1):
        if t in unlocked:
            v = tracker.skills.get(t, 0)
            print(f"  {i:>2}. {name:<30} [{'#' * int(v // 10):.<10}] {v:3.0f}")
    locked = [(i, t, name) for i, (t, name) in enumerate(TYPE_NAMES.items(), 1)
              if t not in unlocked]
    if locked:
        print("\nLocked")
        for i, t, name in locked:
            why = "switched off in Logic settings" if t not in on else _unlock_rule(t)
            print(f"  {i:>2}. {name:<30} {why}")
    focus = tracker.plan.focus_types if tracker.plan else []
    if focus:
        print("\nThe next rooms practise: " + ", ".join(TYPE_NAMES.get(t, t) for t in focus))


def _replan(coach):
    """After a manual change: recompute the plan (unlocks, practice) and use it next."""
    coach.tracker._rated = coach.tracker.last          # don't re-rate the last room
    plan = coach.tracker.decide(None)
    coach.tracker.apply(plan)
    coach.plan_ref["plan"] = plan
    coach.simple.level = coach.tracker.level
    coach.highest = max(coach.highest, coach.tracker.level)


def experience_menu(coach, logic: LogicSettings, demo: bool, bank=None):
    """The Experience screen. With --demo, the level and bars can be set by hand."""
    tracker = coach.tracker
    keys = list(TYPE_NAMES)
    while True:
        show_experience(tracker, logic)
        if not demo:
            ask("\nPress Enter to go back.")
            return
        print("\nDEMO CONTROLS")
        print("  l 7.5      set the level (rating)       s 5    set the win streak")
        print("  3 80       set skill 3 to 80        a 50   set every skill to 50")
        print("  p NAME     load a preset:")
        for k, v in PRESETS.items():
            print(f"               {k:<9} {v[0]}")
        print("  b          back")
        raw = ask("\nDemo: ").lower().split()
        if not raw or raw[0] in ("b", "q", "m"):
            return
        try:
            cmd = raw[0]
            if cmd == "l":
                tracker.rating = max(1.0, float(raw[1]))
            elif cmd == "s":
                tracker.set_streak(int(raw[1]))
            elif cmd == "a":
                v = max(0.0, min(100.0, float(raw[1])))
                tracker.skills = {t: v for t in tracker.skills}
            elif cmd == "p":
                _, rating, bars = PRESETS[raw[1]]
                tracker.rating = rating
                tracker.skills = {t: float(bars.get(t, 0)) for t in tracker.skills}
            elif cmd.isdigit():
                t = keys[int(cmd) - 1]
                tracker.skills[t] = max(0.0, min(100.0, float(raw[1])))
            else:
                print("  Not a demo command.")
                continue
        except (IndexError, ValueError, KeyError):
            print("  Couldn't read that. Examples: l 6   s 5   3 80   a 50   p expert")
            continue
        if cmd in ("a", "p") or cmd.isdigit():
            # hand-set bars should decide what's practised: forget the play history the
            # tracker judges performance from (real play builds it up again)
            tracker.history = []
        _replan(coach)
        if bank is not None:
            bank.want([coach.level])
        print("  Updated. The next room uses this level and these skills.")


def home_screen(name: str, logic: LogicSettings, state: GameState, demo: bool = False) -> str:
    """Show the home screen and return 'play', 'new', 'settings', 'rules', 'experience'
    or 'quit'."""
    print("\n" + "=" * 60)
    print("  MIMIC LOGIC")
    print("=" * 60)
    print(f"Rooms are made by the {name}.")
    if state.started:
        print(f"\n  1. Continue (level {state.coach.level}, {state.score()})")
        print(f"  2. New game (back to level {state.start_level}, score reset)")
    else:
        print(f"\n  1. Play (start at level {state.start_level})")
        print("  2. New game")
    print(f"  3. Logic settings ({logic_summary(logic)})")
    print("  4. Rules")
    print("  5. Experience" + (" (demo: set it by hand)" if demo else ""))
    print("  6. Quit")
    while True:
        raw = ask("\nChoose 1-6: ").lower()
        choice = {"1": "play", "p": "play", "c": "play", "": "play", "2": "new", "n": "new",
                  "3": "settings", "s": "settings", "4": "rules", "r": "rules",
                  "5": "experience", "e": "experience", "x": "experience",
                  "6": "quit", "q": "quit"}.get(raw)
        if choice == "new" and state.started and not yes(
                "  Start over? Your level and score will be reset. [y/N]: ", default=False):
            continue
        if choice:
            return choice
        print("  Type a number from 1 to 6.")


# --------------------------------------------------------------------------
# Game loop
# --------------------------------------------------------------------------

def run(state: GameState, bank, generate, slow: bool, log: GameLog, logic: LogicSettings,
        hint_fn=symbolic_hints):
    """Play rooms until the player goes back to the home screen. Progress is kept in
    `state`, so Continue picks up at the same level, score and streak."""
    coach = state.coach
    if not state.started and coach.on:
        print(f"\nYou start at level {coach.level}. The Player Tracker decides when you move "
              "up or down, from how you solve (right or wrong, hints, time), and picks clues "
              "for you to practise.")
    elif not state.started:
        if STREAK_TO_MOVE == 1:
            print(f"\nYou start at level {coach.level}. Each right answer moves you up a "
                  "level; each wrong answer moves you down one.")
        else:
            print(f"\nYou start at level {coach.level}. Get {STREAK_TO_MOVE} right in a row "
                  f"to level up; {STREAK_TO_MOVE} wrong in a row and you drop a level.")
    else:
        print(f"\nWelcome back. Level {coach.level}, {state.score()}.")
    announce_unlocks(coach.level, state.unlocked, logic)
    if coach.on:
        announce_skills(coach.tracker, state.unlocked)
    if not state.started:
        print("\n" + CONTROLS)

    try:
        while True:
            level = coach.level
            if state.pending and logic.fits(state.pending.room):
                turn = state.pending                # the room they left, marks and hints too
                print()
            else:
                room = next_room(bank, generate, level, slow, logic)
                state.rooms += 1
                turn = RoomTurn(room, f"ROOM {state.rooms}  ·  Level {level}")
            state.pending = None
            room = turn.room
            meta = room.get("meta", {})
            if meta.get("source") == "fallback":
                print("  (The agent didn't finish this room, so the algorithmic generator made it.)")
            if meta.get("adjusted"):
                print(f"  (This room {meta['adjusted']}.)")
            checked = meta.get("solver_agent", {}).get("verdict") == "agrees"
            print("Verified: this room has exactly one answer"
                  + (", and the Solver Agent solved it independently." if checked else "."))
            turn.show()
            if bank is not None:                # build the next rooms while they solve this one
                bank.want(coach.next_levels(both_hints=len(turn.hints) >= HINTS_PER_ROOM))

            def after_both_hints():             # the next room may now be at this level
                if bank is not None:
                    bank.want(coach.next_levels(both_hints=True))

            shown = time.time()
            try:
                guess = ask_mimics(turn, level, logic, hint_fn, after_both_hints)
            except BackToMenu:
                state.pending = turn                # keep it for Continue
                raise
            seconds = round(time.time() - shown, 1)
            mimics = sorted(c for c, v in room["solution"].items() if v == "mimic")
            entry = dict(room_number=state.rooms, room_id=room.get("id"), level=level,
                         source=meta.get("source", "algorithmic"),
                         difficulty=meta.get("difficulty"),
                         statement_types=sorted({s["type"] for s in room["statements"]}),
                         skill_counts=room_skills(room),
                         num_chests=len(room["chests"]),
                         grid=f"{room['grid']['rows']}x{room['grid']['cols']}",
                         silent=count_silent(room),
                         mimic_positions=[[c["row"], c["col"]] for c in room["chests"]
                                          if c["id"] in mimics],
                         logic_off=logic.changed(),
                         hints_used=len(turn.hints), marks=dict(turn.marks),
                         solver_agent=meta.get("solver_agent", {}).get("verdict"),
                         solution=mimics, seconds=seconds,)

            if guess is None:
                print(f"  Skipped. The mimics were: {', '.join(mimics)}.")
                if room.get("roles"):
                    print("  Special chests: " + ", ".join(
                        f"{c} ({r.title()})" for c, r in sorted(room["roles"].items())) + ".")
                log.write(**entry, answer=None, correct=None, skipped=True, level_after=level)
            else:
                answer = {c: ("mimic" if c in guess else "normal") for c in room["solution"]}
                ok, message = check_answer(room, answer)
                entry.update(answer=sorted(guess), correct=ok, skipped=False,
                             misread_types=[] if ok else misread_types(room, answer))
                # the Player Tracker starts planning now, while the player reads the result
                coach.begin(entry, both_hints=len(turn.hints) >= HINTS_PER_ROOM)
                state.played += 1
                specials = room.get("roles") or {}
                reveal = "".join(
                    f" {word}: {', '.join(sorted(c for c, r in specials.items() if r == role))}."
                    for role, word in (("betrayer", "Betrayers"), ("confused", "Confused"))
                    if role in specials.values())
                if ok:
                    state.correct += 1
                    state.streak += 1
                    state.best_streak = max(state.best_streak, state.streak)
                    print(f"\n  Correct! The mimics were {', '.join(mimics)}." + reveal)
                else:
                    state.streak = 0
                    print("\n  Not quite. " + textwrap.fill(message, 76, subsequent_indent="  "))
                    print(f"  The mimics were: {', '.join(mimics)}." + reveal)
                    if yes("  See the solver's reasoning? [Y/n]: "):
                        explained = meta.get("solver_agent", {}).get("explanation")
                        if explained:
                            print("\n  The Solver Agent: "
                                  + textwrap.fill(explained, 74, subsequent_indent="  "))
                            print("\n  Step by step:")
                        for line in solve_with_trace(room)["trace"]:
                            print("    " + line)
                change, plan = coach.finish()
                log.write(**entry, level_after=coach.level,
                          tracker=None if plan is None else {
                              "source": plan.source, "move": plan.move,
                              "rating": round(plan.rating, 2),
                              "focus_types": plan.focus_types,
                              "difficulty_shift": plan.difficulty_shift,
                              "reasons": plan.reasons})
                if change:
                    moved = plan is None or plan.move != "stay"
                    print(f"\n  *** {change} ***" if moved else "\n  " + textwrap.fill(
                        change, 76, subsequent_indent="  "))
                    announce_unlocks(coach.level, state.unlocked, logic)
                if coach.on:
                    announce_skills(coach.tracker, state.unlocked)

            print(f"\nScore: {state.score()}"
                  + (f"  |  streak {state.streak}" if state.streak > 1 else "")
                  + f"  |  Level {coach.level}"
                  + ("" if coach.on else f" ({coach.progress()})"))
            
            if coach.on:
                print("\nSkills:\n" + skill_bars(coach.tracker))
                
            raw = ask("\nPlay another? [Y/n]: ").lower()
            if raw.startswith("n") or raw in ("q", "m"):
                break
    except BackToMenu:
        pass
    except RuntimeError as e:                   # the switches rule out every room
        print(f"\n  Couldn't build a room with these logic settings ({e}).\n"
              "  Switch more logic on from the home screen and try again.")


def final_summary(state: GameState):
    if state.played:
        print(f"Final score: {state.correct}/{state.played} correct "
              f"({100 * state.correct // state.played}%)"
              + (f", best streak {state.best_streak}" if state.best_streak > 1 else "")
              + f". Highest level reached: {state.coach.highest}.")


def play(mode: str, level: int = 1, show_trace: bool = False, use_bank: bool = True,
         log_path: str | None = "game_log.jsonl", solver_check: bool = True,
         demo: bool = False):
    logic = LogicSettings.load()
    plan_ref = {"plan": None}                   # the Player Tracker's current plan
    name, generate, hint_fn, planner = make_generator(mode, show_trace, logic, solver_check,
                                                      plan_ref)
    slow = not name.startswith("algorithmic")
    bank = None
    if slow and use_bank and not show_trace:
        bank = RoomBank(generate, path=f"room_bank_{mode}.json", accept=logic.fits)
        bank.want([level])                  # the first room; later rooms are built ahead
    log = GameLog(log_path, name)

    def new_game():
        return GameState(level, Coach(level, logic, planner, plan_ref, history=log_path))

    state = new_game()
    rooms_total = 0

    try:
        while True:
            choice = home_screen(name, logic, state, demo)
            if choice in ("play", "new"):
                if choice == "new" and state.started:
                    final_summary(state)
                    rooms_total += state.rooms
                    state = new_game()
                run(state, bank, generate, slow, log, logic, hint_fn)
            elif choice == "settings":
                settings_menu(logic)
                if bank is not None:
                    bank.want([state.coach.level])  # rooms must fit the new switches
            elif choice == "experience":
                experience_menu(state.coach, logic, demo, bank)
            elif choice == "rules":
                print_rules(state.coach.highest if state.started else MAX_LEVEL, logic)
                ask("\nPress Enter to go back.")
            else:
                break
    except KeyboardInterrupt:
        print()

    print("\n" + "=" * 60)
    final_summary(state)
    if log.path and rooms_total + state.rooms:
        print(f"Results saved to {log.path}.")
    print("Thanks for playing Mimic Logic!")
    
# Adding the bars 

def skill_bars(tracker) -> str:
    unlocked = tracker._unlocked(tracker.rating)
    return "\n".join(
        f"  {TYPE_NAMES[t]:<30} [{'#' * int(v // 10):.<10}] {v:3.0f}"
        for t, v in tracker.skills.items() if t in unlocked)


def main():
    p = argparse.ArgumentParser(description="Play Mimic Logic in the terminal.")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--fast", action="store_true",
                       help="use the algorithmic generator (instant, no API key)")
    group.add_argument("--offline", action="store_true",
                       help="use the agent harness with the scripted stand-in (no API key)")
    p.add_argument("--level", type=int, default=1, 
               help="starting level (for testing)")
    p.add_argument("--trace", action="store_true",
                   help="show the agent's ReAct trace (turns off the room bank)")
    p.add_argument("--no-bank", action="store_true",
                   help="generate every room on demand instead of using the room bank")
    p.add_argument("--no-solver-check", action="store_true",
                   help="don't have the Solver Agent solve each room before it's shown")
    p.add_argument("--log", default="game_log.jsonl", help="results log file")
    p.add_argument("--no-log", action="store_true", help="don't write a results log")
    p.add_argument("--demo", action="store_true",
                   help="let the Experience screen set the level and skill bars by hand")
    a = p.parse_args()
    mode = "fast" if a.fast else "offline" if a.offline else "agent"
    play(mode, a.level, a.trace, use_bank=not a.no_bank,
         log_path=None if a.no_log else a.log, solver_check=not a.no_solver_check,
         demo=a.demo)


if __name__ == "__main__":
    main()
