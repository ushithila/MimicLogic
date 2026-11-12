"""
Mimic Logic - check whether some chests are mimics more often than they should be.

Earlier, the ReAct agent put a mimic on Chest B far more often than chance, so a
player could learn to guess B. The brief now picks the mimics in code; this script
checks that it worked.

Rooms differ in chest count, so they are grouped by (level, number of chests). In a
fair group, every chest is a mimic equally often: about (mimics per room / chests).

Usage:
  python check_mimics.py                     # rooms you played (game_log.jsonl)
  python check_mimics.py --log other.jsonl
  python check_mimics.py --sample 200        # make 200 new rooms per level and check them
  python check_mimics.py --sample 20 --agent # same with the ReAct agent (uses API credits)
"""

from __future__ import annotations

import argparse
import json
import os
from collections import Counter, defaultdict


def rooms_from_log(path: str) -> list[dict]:
    """(level, chests, mimic letters) for every room in the game log."""
    out = []
    with open(path) as f:
        for line in f:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if "num_chests" not in e:          # logged before chest counts were recorded
                continue
            out.append({"level": e["level"], "chests": e["num_chests"],
                        "mimics": e["solution"], "source": e.get("source", "?")})
    return out


def rooms_from_sample(per_level: int, agent: bool) -> list[dict]:
    if agent:
        import mimic_agent
        make = lambda lvl: mimic_agent.generate_room(mimic_agent.agent, level=lvl,
                                                     show_trace=False)[0]
    else:
        from generator_agent import GeneratorAgent
        gen = GeneratorAgent()
        make = lambda lvl: gen.generate(profile={"level": lvl})
    out = []
    for lvl in range(1, 6):
        for _ in range(per_level):
            room = make(lvl)
            out.append({"level": lvl, "chests": len(room["chests"]),
                        "mimics": [c for c, v in room["solution"].items() if v == "mimic"],
                        "source": room.get("meta", {}).get("source", "algorithmic")})
        print(f"  level {lvl}: {per_level} rooms made")
    return out


def report(rooms: list[dict], min_rooms: int = 10):
    groups = defaultdict(list)
    for r in rooms:
        groups[(r["level"], r["chests"])].append(r)
    print(f"\n{len(rooms)} rooms. A chest is flagged (!) when it is a mimic over 1.5x as "
          "often as expected.\n")
    for (lvl, n), rs in sorted(groups.items()):
        letters = [chr(ord("A") + i) for i in range(n)]
        counts = Counter(m for r in rs for m in r["mimics"])
        expected = sum(len(r["mimics"]) for r in rs) / n     # mimic appearances per chest
        print(f"Level {lvl}, {n} chests ({len(rs)} room{'s' if len(rs) != 1 else ''}), "
              f"expected about {expected:.1f} each:")
        flagged = []
        for c in letters:
            ratio = counts[c] / expected if expected else 0
            flag = " !" if ratio > 1.5 and len(rs) >= min_rooms else ""
            if flag:
                flagged.append(c)
            print(f"   {c}: {counts[c]:>4}  {'#' * round(10 * ratio)}{flag}")
        if len(rs) < min_rooms:
            print(f"   (fewer than {min_rooms} rooms: too few to judge)")
        elif flagged:
            print(f"   -> {', '.join(flagged)} {'is' if len(flagged) == 1 else 'are'} "
                  "a mimic noticeably more often than chance")
        print()


def main():
    p = argparse.ArgumentParser(description="Check how often each chest is a mimic.")
    p.add_argument("--log", default="game_log.jsonl", help="game log to read")
    p.add_argument("--sample", type=int, help="make this many new rooms per level instead")
    p.add_argument("--agent", action="store_true",
                   help="with --sample: use the ReAct agent (uses API credits)")
    a = p.parse_args()
    if a.sample:
        rooms = rooms_from_sample(a.sample, a.agent)
    elif os.path.exists(a.log):
        rooms = rooms_from_log(a.log)
    else:
        print(f"No {a.log} yet. Play some rooms first, or use --sample 200.")
        return
    if not rooms:
        print("No rooms with chest counts in the log (rooms logged before the update "
              "don't record them). Play some rooms, or use --sample 200.")
        return
    report(rooms)


if __name__ == "__main__":
    main()
