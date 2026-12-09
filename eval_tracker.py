"""
Mimic Logic - how well does the Player Tracker work?

Simulated players with a known skill and a known weak statement type play the game, and
we compare what the tracker concludes with the truth:

  1. Rating     does the rating settle near each player's true skill, and how fast?
  2. Detection  does the tracker find the player's weak type (lowest bars / practice)?
  3. Targeting  how much more often do rooms contain the weak type than without the tracker?
  4. Learning   if players improve at a type by practising it, does the tracker help them
                get past their weakness sooner?

Each test is also run with the tracker's practice choices switched off (the generator then
ignores focus types) as a baseline. No API key needed:
    python eval_tracker.py              # about 5-10 minutes
    python eval_tracker.py --quick      # fewer players, about 2 minutes
"""
from __future__ import annotations

import argparse
import random
import statistics as st

from endless_generator import generate_for_rating
from logic_settings import LogicSettings
from player_tracker import PlayerTracker, SimPlayer

LOGIC = LogicSettings()
WEAK_CHOICES = ["either_one", "same_kind", "if_then", "next_to"]


class LearningPlayer(SimPlayer):
    """A SimPlayer who gets better at a statement type each time a room uses it."""
    learn: float = 0.93                   # weakness x0.93 per room that includes the type

    def play(self, room, level):
        entry = super().play(room, level)
        for t in {s["type"] for s in room["statements"]}:
            if t in self.weak:
                self.weak[t] *= self.learn
        return entry


def run(player, rooms: int, focus_on: bool, start: int = 1):
    """Play `rooms` rooms. Returns the tracker and a per-room history."""
    t = PlayerTracker(start, allowed_types=LOGIC.skills_on)
    hist = []
    for _ in range(rooms):
        p = t.plan
        room = generate_for_rating(p.rating, logic=LOGIC,
                                   focus_types=p.focus_types if focus_on else None,
                                   shift=p.difficulty_shift, focus_weight=p.focus_weight,
                                   unlocked=p.unlocked, seconds=1.0)
        e = player.play(room, t.level)
        hist.append({"rating": t.rating, "correct": e["correct"],
                     "types": set(e["statement_types"]), "focus": list(p.focus_types or [])})
        t.record(e)
    return t, hist


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--mode", choices=["performance", "bars"], default=None,
                    help="how the tracker picks practice (default: player_tracker.FOCUS_MODE)")
    a = ap.parse_args()
    import player_tracker
    if a.mode:
        player_tracker.FOCUS_MODE = a.mode
    print(f"Tracker practice mode: {player_tracker.FOCUS_MODE}")
    seeds = range(3 if a.quick else 6)
    rooms = 30 if a.quick else 40

    print("\n1. RATING: does it settle near the player's true skill?")
    print(f"   {'true skill':>10} {'final rating (mean of runs)':>28} {'rooms to get within 1':>22}")
    for skill in (2, 4, 6):
        finals, reach = [], []
        for seed in seeds:
            t, h = run(SimPlayer("p", skill, seed=seed), rooms, True)
            finals.append(t.rating)
            r = next((i for i, x in enumerate(h) if abs(x["rating"] - skill) <= 1), None)
            reach.append(r if r is not None else rooms)
        print(f"   {skill:>10} {st.mean(finals):>18.2f} (sd {st.pstdev(finals):.2f})"
              f" {st.mean(reach):>16.1f}")

    print("\n2. DETECTION: is the hidden weak type found?")
    found_low2 = found_focus = total = 0
    for seed in seeds:
        rng = random.Random(seed)
        weak = rng.choice(WEAK_CHOICES)
        t, h = run(SimPlayer("p", 5, weak={weak: 1.5}, seed=seed), rooms, True)
        old = [k for k in ("is_mimic", "not_mimic", "either_one", "same_kind", "if_then",
                           "next_to") if k in t._unlocked(t.rating)]
        lowest = sorted(old, key=t.skills.get)[:2]
        practised = [f for x in h[-10:] for f in x["focus"]]
        total += 1
        found_low2 += weak in lowest
        found_focus += practised.count(weak) >= 3
        print(f"   weak at {weak:<11} lowest bars: {', '.join(f'{k} {t.skills[k]:.0f}' for k in lowest):<30}"
              f" practised in last 10 rooms: {practised.count(weak)}")
    print(f"   -> weak type among the 2 lowest clue bars: {found_low2}/{total};"
          f" practised in 3+ of the last 10 rooms: {found_focus}/{total}")

    print("\n3. TARGETING: how often do rooms include the weak type?")
    share = {True: [], False: []}
    for focus_on in (True, False):
        for seed in seeds:
            weak = random.Random(seed).choice(WEAK_CHOICES)
            _, h = run(SimPlayer("p", 5, weak={weak: 1.5}, seed=seed), rooms, focus_on)
            later = h[rooms // 3:]                     # after the tracker has had time to notice
            share[focus_on].append(sum(weak in x["types"] for x in later) / len(later))
    print(f"   with the tracker's practice: {st.mean(share[True]):.0%} of rooms;"
          f" without: {st.mean(share[False]):.0%}")

    print("\n4. LEARNING: players improve at a type each time they meet it")
    res = {True: [], False: []}
    for focus_on in (True, False):
        for seed in seeds:
            weak = random.Random(seed).choice(WEAK_CHOICES)
            p = LearningPlayer("p", 5, weak={weak: 1.5}, seed=seed)
            _, h = run(p, rooms, focus_on)
            res[focus_on].append(p.weak[weak])
    on, off = st.mean(res[True]), st.mean(res[False])
    print(f"   weakness left after {rooms} rooms (started at 1.50):"
          f" with the tracker {on:.2f}, without {off:.2f}")
    print(f"   -> the weakness shrank {1.5 - on:.2f} with the tracker vs {1.5 - off:.2f} without")


if __name__ == "__main__":
    main()
