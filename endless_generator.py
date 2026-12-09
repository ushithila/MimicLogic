"""
Mimic Logic - the endless room generator.

generate_for_rating(rating) builds a room for a player at that rating:
  1. target = rating + STRETCH (+ the tracker's shift)
  2. for each candidate room, sample a RANDOM MIX of difficulty axes that costs about
     `target` (difficulty.recipe), turn it into Settings, and let GeneratorAgent build
     a uniquely solvable room from them
  3. MEASURE how hard the room really is (measure()), from solver metrics
  4. keep the candidate whose measured difficulty is closest to the target

Past difficulty.CAPACITY every dial is maxed, so the target can't be reached; the
"closest" candidate is then the hardest one, and more candidates are tried the further
past capacity the rating is. So the challenge keeps growing, but not forever: the
limit is the 9-chest, 3x3 room, and the clue types that exist.

Calibrate the weights in W with:
    python endless_generator.py --ratings 1 2 3 5 8 12 16 --samples 6
"""

from __future__ import annotations

import argparse
import time

from difficulty import (COMPOUND, EXTRAS, SHIFT_STEP, STRETCH, MAX_CHESTS, overflow, recipe,
                        settings_fields, unlocked_skills)
from generator_agent import GeneratorAgent, Settings
from puzzle import STATEMENT_TYPES, count_silent, is_trap, render

# How much each ingredient adds to a room's measured difficulty. Tune with the CLI.
W = {"base": 0.3, "chest": 0.6, "silent": 0.4, "depth": 1.0, "splits": 0.1,
     "types": 0.5, "hidden": 0.6, "special": 0.3}
TYPE_WEIGHT = {"is_mimic": 0.0, "not_mimic": 0.0, "either_one": 0.15, "same_kind": 0.15,
               "next_to": 0.25, "if_then": 0.3, "pattern": 0.35,
               "both": 0.1, "neither": 0.1, "x_not_y": 0.2, "at_least_one": 0.3,
               "not_both": 0.3, "truth_teller": 0.2, "liar": 0.2}
ROLE_CHANCE = 0.5       # share of rooms with special chests once they are unlocked
FOCUS_HIDDEN = 0.8      # chance the count is hidden while the player practises it
FUZZY_MIN = 5           # fewest chests in a room whose counts may be off by 1
FOCUS_MISS = 1.0        # penalty per practised statement type missing from a candidate

BASE_TRIES = 6          # candidate rooms per request ...
EXTRA_TRIES = 4         # ... plus this many per rating point past CAPACITY
MAX_TRIES = 40
ATTEMPTS = 25           # GeneratorAgent._attempt calls per candidate before giving up on it
MAX_FAILS = 6           # failed candidates before the recipe is made easier by 1 point
TOLERANCE = 0.25        # a candidate this close to the target is accepted at once

_AGENT = None


def measure(room: dict) -> float:
    """Unbounded difficulty of a built room, from what the solver had to do (nested
    assumptions, case splits) plus size, silent chests, clue types and a hidden count."""
    m = room["meta"]
    spoken = [s for s in room["statements"] if not is_trap(s)]
    score = (W["base"]
             + W["chest"] * (len(room["chests"]) - 3)
             + W["silent"] * count_silent(room)
             + W["depth"] * m.get("assumption_depth", 0)
             + W["splits"] * m.get("case_splits", 0)
             + W["types"] * sum(TYPE_WEIGHT.get(s["type"], 0.0) for s in spoken)
             + (0.0 if room["hints"]["show_mimic_count"] else W["hidden"])
             + W["special"] * len(room.get("roles") or {}))
    return round(score, 2)


def build_settings(fields: dict, focus_types, logic, focus_weight=None, rating=0.0,
                   unlocked=None, rng=None, role_room=None, fuzzy_roll=None) -> Settings:
    """Generator settings from the dials. unlocked: the player's unlocked skills (from
    the Player Tracker; None means what the rating alone unlocks). focus_types may
    include statement types and the extra skills (hidden_count, betrayer, confused)."""
    unlocked = list(unlocked) if unlocked is not None else unlocked_skills(rating)
    fields = dict(fields, allowed_types=[t for t in unlocked if t in STATEMENT_TYPES]
                  or list(fields["allowed_types"]))
    focus_types = list(focus_types or [])
    s = Settings(rows=fields["rows"], cols=fields["cols"], num_chests=fields["num_chests"],
                 allowed_types=list(fields["allowed_types"]),
                 silent_chests=fields["silent"], show_mimic_count=fields["show_mimic_count"],
                 minimize=fields["minimize"], min_statements=fields["min_statements"],
                 quiet_chance=fields["quiet_chance"], trap_chance=fields["trap_chance"],
                 self_weight=fields["self_weight"])
    if logic is not None:                       # same switches as GeneratorAgent.decide_settings
        s.allowed_types = logic.types_for_level(s.allowed_types)
        s.patterns = logic.patterns()
        s.allow_self = logic.on["self"]
        s.directions = logic.on["directions"]
        s.varied_layout = logic.on["layout"]
        s.quiet_chance *= logic.on["quiet"]
        s.trap_chance *= logic.on["trap"]
        if not logic.on["hidden_count"]:
            s.show_mimic_count = True
    roles_on = logic is None or logic.on.get("roles", True)
    hidden_on = logic is None or logic.on.get("hidden_count", True)
    s.roles = [r for r in ("betrayer", "confused") if r in unlocked] if roles_on else []
    s.role_chance = ROLE_CHANCE if s.roles else 0.0
    s.want_roles = [r for r in s.roles if r in focus_types] or None
    if "fuzzy_counts" in focus_types and "fuzzy_counts" in unlocked and s.roles:
        s.want_roles = s.want_roles or list(s.roles)     # practising fuzzy counts
    if role_room is not None and s.roles and not s.want_roles:
        # decided once per room (not per candidate), so the closest-difficulty pick
        # can't keep choosing plain candidates over special-chest ones
        if role_room:
            s.want_roles = list(s.roles)
        else:
            s.roles, s.role_chance = [], 0.0
    # counts off by 1: a skill of its own, only in rooms of FUZZY_MIN+ chests (in smaller
    # rooms counts that may be off by 1 barely pin anything down)
    if ("fuzzy_counts" in focus_types and "fuzzy_counts" in unlocked and s.roles
            and s.num_chests < FUZZY_MIN):     # practising fuzzy counts: a big enough room
        s.num_chests = FUZZY_MIN
        if s.rows * s.cols < s.num_chests:
            s.rows, s.cols = 2, 3
        s.silent_chests = min(s.silent_chests, 1)
    fuzzy = ("fuzzy_counts" in unlocked and s.num_chests >= FUZZY_MIN and rng is not None
             and ("fuzzy_counts" in focus_types
                  or (fuzzy_roll if fuzzy_roll is not None else rng.random() < 0.5)))
    s.count_slack = 1 if fuzzy else 0
    if fuzzy:                                   # fuzzy counts need the (fuzzy) mimic count
        s.show_mimic_count = True
    if "fuzzy_counts" in focus_types and s.roles:
        s.want_roles = s.want_roles or list(s.roles)
    if "hidden_count" not in unlocked or not hidden_on:
        s.show_mimic_count = True
    elif "hidden_count" in focus_types and rng is not None and rng.random() < FOCUS_HIDDEN:
        s.show_mimic_count = False              # the player is practising hidden counts
    focus = [t for t in focus_types if t in s.allowed_types]
    if focus:                                   # the Player Tracker's practice types
        s.focus_types = focus
        if focus_weight:                        # stronger after a streak of right answers
            s.focus_weight = focus_weight
    elif fields["compound_weight"] > 1:         # the "compound" dial
        s.focus_types = [t for t in COMPOUND if t in s.allowed_types] or None
        s.focus_weight = fields["compound_weight"]
    return s


def generate_for_rating(rating: float, logic=None, focus_types=None, shift: int = 0,
                        agent: GeneratorAgent | None = None, seconds: float = 3.0,
                        focus_weight: float | None = None, unlocked=None) -> dict:
    """A uniquely solvable room for a player at `rating`. `seconds` is a soft time limit
    once a first room exists (a single candidate is never cut short)."""
    global _AGENT
    agent = agent or _AGENT or GeneratorAgent()
    _AGENT = _AGENT or agent
    rng = agent.rng
    agent.level = max(1, int(rating))           # only used in the room id
    target = max(1.0, rating + STRETCH + SHIFT_STEP * shift)
    budget = target                             # lowered if the dials can't be built
    tries = min(MAX_TRIES, BASE_TRIES + int(EXTRA_TRIES * overflow(target)))
    start = time.monotonic()
    deadline = start + seconds
    hard = start + 3 * seconds                  # even a first room is abandoned after this

    best = best_levels = best_miss = None
    built = fails = 0
    role_room = rng.random() < ROLE_CHANCE
    fuzzy_roll = rng.random() < 0.5            # once per room, like role_room
    while built < tries and fails < MAX_FAILS * 4:
        if time.monotonic() > (deadline if best is not None else hard):
            break
        levels = recipe(budget, rating, rng)
        s = build_settings(settings_fields(levels, rating, rng), focus_types, logic,
                           focus_weight, rating, unlocked, rng, role_room, fuzzy_roll)
        if not s.allowed_types:
            raise RuntimeError("No clue types are switched on.")
        room = None
        for _ in range(ATTEMPTS):
            room = agent._attempt(s)
            if room or time.monotonic() > (deadline if best is not None else hard):
                break
        if room is None:
            fails += 1
            if fails % MAX_FAILS == 0:
                budget = max(1.0, budget - 1.0)
            continue
        built += 1
        # a practised statement type missing from the room counts like a difficulty miss
        missing = [t for t in (s.focus_types or [])
                   if t not in {st["type"] for st in room["statements"]}]
        miss = abs(measure(room) - target) + FOCUS_MISS * len(missing)
        if best is None or miss < best_miss:
            best, best_levels, best_miss = room, levels, miss
            if miss <= TOLERANCE or s.count_slack:  # fuzzy-count rooms are slow: take the first
                break

    if best is None:                            # last resort: the old level tables
        best = agent.generate(profile={"level": min(5, max(1, int(rating)))}, logic=logic)
        best_levels = {"fallback": True}
    score = measure(best)
    best["meta"].update(difficulty=score, difficulty_score=score, target=round(target, 2),
                        rating=round(rating, 2), recipe=best_levels, candidates=built)
    return best


# --------------------------------------------------------------------------
# Calibration
# --------------------------------------------------------------------------

def main():
    p = argparse.ArgumentParser(description="Build rooms at given ratings and show how hard "
                                            "they measure.")
    p.add_argument("--ratings", type=float, nargs="+", default=[1, 2, 3, 5, 8, 12, 16])
    p.add_argument("--samples", type=int, default=5)
    p.add_argument("--show", action="store_true", help="print one room per rating")
    p.add_argument("--seed", type=int, default=None)
    a = p.parse_args()
    agent = GeneratorAgent(seed=a.seed)
    print(f"{'rating':>6} {'target':>6} {'measured':>9} {'chests':>7} {'depth':>6} "
          f"{'hidden':>7} {'secs/room':>10}")
    for r in a.ratings:
        rooms, t0 = [], time.perf_counter()
        for _ in range(a.samples):
            rooms.append(generate_for_rating(r, agent=agent))
        secs = (time.perf_counter() - t0) / a.samples
        avg = lambda f: sum(f(x) for x in rooms) / len(rooms)
        print(f"{r:>6.1f} {r + STRETCH:>6.1f} {avg(lambda x: x['meta']['difficulty']):>9.2f} "
              f"{avg(lambda x: len(x['chests'])):>7.1f} "
              f"{avg(lambda x: x['meta'].get('assumption_depth', 0)):>6.1f} "
              f"{avg(lambda x: not x['hints']['show_mimic_count']):>7.0%} {secs:>10.2f}")
        if a.show:
            print(render(rooms[0], show_rules=False), "\n")
    print(f"\nmax chests {MAX_CHESTS}. Measured should track target; if it runs well "
          "above or below, adjust W.")


if __name__ == "__main__":
    main()