"""
Mimic Logic - endless difficulty (pure Python, no game imports).

Replaces the fixed levels 1-5 with a continuous skill RATING that has no ceiling.

  rating   a float, starts at 1.0. The displayed "level" is int(rating).
  target   rating + STRETCH: how hard the next room should be (measured, see
           endless_generator.measure).
  recipe   a random mix of difficulty AXES whose total cost is the target. Each axis
           is a dial (more chests, more silent chests, tighter clues, hidden count...).
           Which dials turn up, and in what order, is random every room.

Two things are deliberately NOT random:
  * which skills are available: the old level 1-4 teaching order stays (UNLOCK_AT); the
    hidden mimic count and the special chests unlock by rating (EXTRA_UNLOCK_AT), and
    the five statement types from the dataset analysis unlock from the player's skill
    bars (BAR_UNLOCKS);
  * the chest count never exceeds MAX_CHESTS (9, a full 3x3 grid).

Once every dial is at its maximum (rating about CAPACITY), the recipe can't get harder.
From there the generator only gets more selective: it builds more candidate rooms and
keeps the one with the highest measured difficulty (see overflow()).
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

MIN_RATING = 1.0
MAX_CHESTS = 9
STRETCH = 0.3           # aim a little above the player's rating
SHIFT_STEP = 0.5        # one unit of the tracker's difficulty_shift (-1, 0, +1)

# Rating at which each clue type becomes available (the old levels 1-4).
UNLOCK_AT = {
    "is_mimic": 1, "not_mimic": 1,
    "either_one": 2, "same_kind": 2,
    "if_then": 3, "next_to": 3,
    "pattern": 4,
}
COMPOUND = ("either_one", "same_kind", "if_then", "next_to", "pattern",
            "both", "neither", "at_least_one", "not_both", "x_not_y")

# Skills that aren't statement types, by rating.
EXTRA_UNLOCK_AT = {"hidden_count": 4, "betrayer": 5, "confused": 5}
EXTRAS = tuple(EXTRA_UNLOCK_AT)

# New statement types unlock when the player is good at a related type:
# type -> (related types, skill bar needed on any of them). Both / Neither build on
# "exactly one" and "same kind"; At least one / Not both are if-thens in disguise;
# "X is a mimic but Y is not" builds on Both / Neither.
BAR_UNLOCKS = {
    "both":         (("either_one", "same_kind"), 30),
    "neither":      (("either_one", "same_kind"), 30),
    "at_least_one": (("if_then",), 40),
    "not_both":     (("if_then",), 40),
    "x_not_y":      (("both", "neither"), 40),
    # special-chest counts that may be off by 1, once the player handles special chests
    "fuzzy_counts": (("betrayer", "confused"), 40),
}


def types_at(rating: float) -> list[str]:
    """Clue types unlocked at this rating (the rating-only ones)."""
    return [t for t, at in UNLOCK_AT.items() if rating >= at]


def unlocked_skills(rating: float, bars: dict | None = None) -> list[str]:
    """Every skill available at this rating with these skill bars: statement types
    (by rating, then by bars), the hidden mimic count and the special chests."""
    bars = bars or {}
    out = types_at(rating)
    out += [x for x, at in EXTRA_UNLOCK_AT.items() if rating >= at]
    if "betrayer" in out or "confused" in out:   # honesty statements come with special chests
        out += ["truth_teller", "liar"]
    changed = True
    while changed:                      # x_not_y needs both/neither unlocked first
        changed = False
        for t, (needs, bar) in BAR_UNLOCKS.items():
            if t not in out and any(n in out and bars.get(n, 0) >= bar for n in needs):
                out.append(t)
                changed = True
    return out


# --------------------------------------------------------------------------
# Difficulty axes
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Axis:
    name: str
    steps: int          # how many times the dial can be turned up
    cost: float         # rating points one step is worth
    opens_at: float     # rating needed before this dial can turn
    what: str


AXES = [
    Axis("size",      6, 0.55, 1.0, "chest count: 3 + steps, up to 9"),
    Axis("silent",    4, 0.5, 1.0, "chests that give no clue (at most about half)"),
    Axis("compound",  3, 0.4, 2.0, "lean harder on either/same/if-then/next-to/pattern clues"),
    Axis("self_talk", 2, 0.3, 3.0, "chests talk about themselves more often"),
    Axis("decoys",    2, 0.3, 3.0, "quiet rooms and 'I am not a mimic' trap chests"),
    Axis("tight",     2, 0.65, 3.0, "strip spare clues (1: some, 2: down to about 3 clues)"),
    Axis("hidden",    2, 0.65, 4.0, "chance the mimic count is hidden (0, 40%, 80%)"),
]
# The rating at which every dial is at its maximum.
CAPACITY = MIN_RATING + sum(a.steps * a.cost for a in AXES)


def chests_for(levels: dict) -> int:
    return min(MAX_CHESTS, 3 + levels["size"])


def silent_cap(n: int) -> int:
    return max(1, (n - 1) // 2)


def overflow(budget: float) -> float:
    """How far a target is past what the dials can express."""
    return max(0.0, budget - CAPACITY)


def recipe(budget_rating: float, gate_rating: float, rng: random.Random,
           weights: dict | None = None) -> dict:
    """A random mix of axis levels whose cost adds up to (budget_rating - 1).

    Repeatedly turn up a random dial that is open (gate_rating >= opens_at), not at its
    maximum, and affordable. Different calls give different mixes; the cost is the same.
    """
    levels = {a.name: 0 for a in AXES}
    left = max(0.0, budget_rating - MIN_RATING)
    weights = weights or {}
    while True:
        n = chests_for(levels)
        options = [a for a in AXES
                   if gate_rating >= a.opens_at
                   and levels[a.name] < a.steps
                   and a.cost <= left + 1e-9
                   and not (a.name == "silent" and levels["silent"] >= silent_cap(n))]
        if not options:
            break
        a = rng.choices(options, weights=[weights.get(o.name, 1.0) for o in options])[0]
        levels[a.name] += 1
        left -= a.cost
    levels["unspent"] = round(left, 2)
    return levels


def settings_fields(levels: dict, rating: float, rng: random.Random) -> dict:
    """Turn axis levels into plain generator settings (endless_generator builds Settings)."""
    n = chests_for(levels)
    if n <= 4:
        rows, cols = 2, 2
    elif n <= 6:
        rows, cols = (3, 3) if (rating >= 3 and rng.random() < 0.4) else (2, 3)
    else:
        rows, cols = 3, 3
    hidden_p = (0.0, 0.4, 0.8)[levels["hidden"]]
    return {
        "rows": rows, "cols": cols, "num_chests": n,
        "allowed_types": types_at(rating),
        "silent": min(levels["silent"], silent_cap(n)),
        "show_mimic_count": rng.random() >= hidden_p,
        "compound_weight": 1.0 + 2.5 * levels["compound"],
        "self_weight": 0.5 + 0.5 * levels["self_talk"],
        "quiet_chance": 0.2 * levels["decoys"],
        "trap_chance": 0.3 * levels["decoys"],
        "minimize": levels["tight"] >= 1,
        "min_statements": 3 if levels["tight"] >= 2 else None,
    }


# --------------------------------------------------------------------------
# Rating maths (Elo-style, using the tracker's room_score as the outcome)
# --------------------------------------------------------------------------

START_K = 0.8           # how far one room can move the rating at first
MIN_K = 0.3             # ... and once the player's level is well established


def k_factor(rooms_played: int) -> float:
    return max(MIN_K, START_K / (1 + rooms_played / 6))


def expected(rating: float, difficulty: float) -> float:
    """Expected score (0-1) for a room of this difficulty."""
    return 1 / (1 + math.exp(-(rating - difficulty)))


def next_rating(rating: float, score: float, difficulty: float, rooms_played: int,
                correct: bool = True, hints: int = 0) -> float:
    """Rating after a room. A right answer after both hints never raises the rating
    (the game's old rule); the rating never drops below MIN_RATING."""
    new = rating + k_factor(rooms_played) * (score - expected(rating, difficulty))
    if correct and hints >= 2:
        new = min(new, rating)
    return max(MIN_RATING, new)
