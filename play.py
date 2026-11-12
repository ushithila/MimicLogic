"""
Mimic Logic - play in the terminal.

Each round:
  1. the generator makes a room,
  2. the symbolic solver checks it has exactly one answer, and (with the agent) the
     Solver Agent solves it independently as a safety net,
  3. you can mark chests as you think (+A mimic, -A normal) and ask for up to two hints,
  4. you name the mimics, and your answer is checked (and explained if it's wrong),
  5. a right answer moves you up a level, a wrong one moves you down a level
     (a right answer after both hints keeps you where you are).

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
from puzzle import LEVEL_UNLOCKS, count_silent, render, rules_text
from solver import check_answer, solve_all, solve_with_trace, symbolic_hint
from room_bank import RoomBank

MAX_GENERATION_TRIES = 3
MIN_LEVEL, MAX_LEVEL = 1, 5
STREAK_TO_MOVE = 1          # right (or wrong) answers in a row needed to change level
                            # (1 for testing and demos; 2 or 3 makes levels steadier)


# --------------------------------------------------------------------------
# Generators
# --------------------------------------------------------------------------

def symbolic_hints(room, marks, number, previous=None):
    return symbolic_hint(room, marks, number), "symbolic"


def make_generator(mode: str, show_trace: bool, logic: LogicSettings, solver_check: bool = True):
    """Return (name, function level -> room, hint function). Rooms follow the logic
    switches; the switches are read each time, so menu changes apply straight away.
    With the agent, each room is also solved by the Solver Agent (unless solver_check is
    off) and hints come from the hint agent; with --fast, hints are symbolic."""
    if mode == "fast":
        from generator_agent import GeneratorAgent
        gen = GeneratorAgent()
        return ("algorithmic generator",
                lambda level: gen.generate(profile={"level": level}, logic=logic),
                symbolic_hints)

    if mode == "offline":
        os.environ["MIMIC_OFFLINE"] = "1"
    try:
        import mimic_agent
        import solver_agent
    except RuntimeError as e:          # no API key
        print(f"\n{e}\nStarting with the algorithmic generator instead (or use --offline).\n")
        return make_generator("fast", show_trace, logic)
    except ImportError as e:           # packages not installed
        print(f"\nCould not load the agent ({e}).\n"
              "Run `pip install -r requirements.txt`, or use --fast.\n")
        sys.exit(1)

    name = "offline stand-in" if mode == "offline" else f"ReAct agent ({mimic_agent.MODEL})"

    def generate(level):
        room, _ = mimic_agent.generate_room(mimic_agent.agent, level=level,
                                            show_trace=show_trace, logic=logic)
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

    return name, generate, hints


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
    print("\n".join(rules_text(show_patterns=level >= 4 and patterns_on)))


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

    def __init__(self, level: int):
        self.start_level = level
        self.prog = Progression(level)
        self.unlocked: set = set()
        self.rooms = self.played = self.correct = self.streak = self.best_streak = 0
        self.pending = None                     # RoomTurn left with m, shown again

    @property
    def started(self) -> bool:
        return self.rooms > 0

    def score(self) -> str:
        return f"{self.correct}/{self.played} correct" if self.played else "no answers yet"


def home_screen(name: str, logic: LogicSettings, state: GameState) -> str:
    """Show the home screen and return 'play', 'new', 'settings', 'rules' or 'quit'."""
    print("\n" + "=" * 60)
    print("  MIMIC LOGIC")
    print("=" * 60)
    print(f"Rooms are made by the {name}.")
    if state.started:
        print(f"\n  1. Continue (level {state.prog.level}, {state.score()})")
        print(f"  2. New game (back to level {state.start_level}, score reset)")
    else:
        print(f"\n  1. Play (start at level {state.start_level})")
        print("  2. New game")
    print(f"  3. Logic settings ({logic_summary(logic)})")
    print("  4. Rules")
    print("  5. Quit")
    while True:
        raw = ask("\nChoose 1-5: ").lower()
        choice = {"1": "play", "p": "play", "c": "play", "": "play", "2": "new", "n": "new",
                  "3": "settings", "s": "settings", "4": "rules", "r": "rules",
                  "5": "quit", "q": "quit"}.get(raw)
        if choice == "new" and state.started and not yes(
                "  Start over? Your level and score will be reset. [y/N]: ", default=False):
            continue
        if choice:
            return choice
        print("  Type a number from 1 to 5.")


# --------------------------------------------------------------------------
# Game loop
# --------------------------------------------------------------------------

def run(state: GameState, bank, generate, slow: bool, log: GameLog, logic: LogicSettings,
        hint_fn=symbolic_hints):
    """Play rooms until the player goes back to the home screen. Progress is kept in
    `state`, so Continue picks up at the same level, score and streak."""
    prog = state.prog
    if not state.started:
        if STREAK_TO_MOVE == 1:
            print(f"\nYou start at level {prog.level}. Each right answer moves you up a "
                  "level; each wrong answer moves you down one.")
        else:
            print(f"\nYou start at level {prog.level}. Get {STREAK_TO_MOVE} right in a row "
                  f"to level up; {STREAK_TO_MOVE} wrong in a row and you drop a level.")
    else:
        print(f"\nWelcome back. Level {prog.level}, {state.score()}.")
    announce_unlocks(prog.level, state.unlocked, logic)
    if not state.started:
        print("\n" + CONTROLS)

    try:
        while True:
            level = prog.level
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
                bank.want(prog.next_levels(both_hints=len(turn.hints) >= HINTS_PER_ROOM))

            def after_both_hints():             # the next room may now be at this level
                if bank is not None:
                    bank.want(prog.next_levels(both_hints=True))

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
                         num_chests=len(room["chests"]),
                         grid=f"{room['grid']['rows']}x{room['grid']['cols']}",
                         silent=count_silent(room),
                         mimic_positions=[[c["row"], c["col"]] for c in room["chests"]
                                          if c["id"] in mimics],
                         logic_off=logic.changed(),
                         hints_used=len(turn.hints), marks=dict(turn.marks),
                         solver_agent=meta.get("solver_agent", {}).get("verdict"),
                         solution=mimics, seconds=seconds)

            if guess is None:
                print(f"  Skipped. The mimics were: {', '.join(mimics)}.")
                log.write(**entry, answer=None, correct=None, skipped=True, level_after=level)
            else:
                answer = {c: ("mimic" if c in guess else "normal") for c in room["solution"]}
                ok, message = check_answer(room, answer)
                state.played += 1
                if ok:
                    state.correct += 1
                    state.streak += 1
                    state.best_streak = max(state.best_streak, state.streak)
                    print(f"\n  Correct! The mimics were {', '.join(mimics)}.")
                else:
                    state.streak = 0
                    print("\n  Not quite. " + textwrap.fill(message, 76, subsequent_indent="  "))
                    print(f"  The mimics were: {', '.join(mimics)}.")
                    if yes("  See the solver's reasoning? [Y/n]: "):
                        explained = meta.get("solver_agent", {}).get("explanation")
                        if explained:
                            print("\n  The Solver Agent: "
                                  + textwrap.fill(explained, 74, subsequent_indent="  "))
                            print("\n  Step by step:")
                        for line in solve_with_trace(room)["trace"]:
                            print("    " + line)
                change = prog.record(ok, both_hints=len(turn.hints) >= HINTS_PER_ROOM)
                log.write(**entry, answer=sorted(guess), correct=ok, skipped=False,
                          level_after=prog.level)
                if change:
                    print(f"\n  *** {change} ***")
                    announce_unlocks(prog.level, state.unlocked, logic)

            print(f"\nScore: {state.score()}"
                  + (f"  |  streak {state.streak}" if state.streak > 1 else "")
                  + f"  |  Level {prog.level} ({prog.progress()})")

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
              + f". Highest level reached: {state.prog.highest}.")


def play(mode: str, level: int = 1, show_trace: bool = False, use_bank: bool = True,
         log_path: str | None = "game_log.jsonl", solver_check: bool = True):
    logic = LogicSettings.load()
    name, generate, hint_fn = make_generator(mode, show_trace, logic, solver_check)
    slow = not name.startswith("algorithmic")
    bank = None
    if slow and use_bank and not show_trace:
        bank = RoomBank(generate, path=f"room_bank_{mode}.json", accept=logic.fits)
        bank.want([level])                  # the first room; later rooms are built ahead
    log = GameLog(log_path, name)
    state = GameState(level)
    rooms_total = 0

    try:
        while True:
            choice = home_screen(name, logic, state)
            if choice in ("play", "new"):
                if choice == "new" and state.started:
                    final_summary(state)
                    rooms_total += state.rooms
                    state = GameState(level)
                run(state, bank, generate, slow, log, logic, hint_fn)
            elif choice == "settings":
                settings_menu(logic)
                if bank is not None:
                    bank.want([state.prog.level])   # rooms must fit the new switches
            elif choice == "rules":
                print_rules(state.prog.highest if state.started else MAX_LEVEL, logic)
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


def main():
    p = argparse.ArgumentParser(description="Play Mimic Logic in the terminal.")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--fast", action="store_true",
                       help="use the algorithmic generator (instant, no API key)")
    group.add_argument("--offline", action="store_true",
                       help="use the agent harness with the scripted stand-in (no API key)")
    p.add_argument("--level", type=int, default=1, choices=range(MIN_LEVEL, MAX_LEVEL + 1),
                   help="starting level (default 1; for testing and demos)")
    p.add_argument("--trace", action="store_true",
                   help="show the agent's ReAct trace (turns off the room bank)")
    p.add_argument("--no-bank", action="store_true",
                   help="generate every room on demand instead of using the room bank")
    p.add_argument("--no-solver-check", action="store_true",
                   help="don't have the Solver Agent solve each room before it's shown")
    p.add_argument("--log", default="game_log.jsonl", help="results log file")
    p.add_argument("--no-log", action="store_true", help="don't write a results log")
    a = p.parse_args()
    mode = "fast" if a.fast else "offline" if a.offline else "agent"
    play(mode, a.level, a.trace, use_bank=not a.no_bank,
         log_path=None if a.no_log else a.log, solver_check=not a.no_solver_check)


if __name__ == "__main__":
    main()
