"""
Mimic Logic - quick checks for the endless rating, skill bars, special chests and the
new statement types. No API key needed. Run:  python check_endless.py
"""
from collections import Counter

from logic_settings import LogicSettings
from endless_generator import generate_for_rating
from player_tracker import PlayerTracker, SimPlayer
from solver import check_answer, roles_of, solve_all, solve_with_trace, symbolic_hint
from puzzle import NEW_TYPES, count_range, design_problems, render
from difficulty import unlocked_skills

logic = LogicSettings()
results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""))


def play_games(player, rooms=40, start=1):
    """A simulated player plays `rooms` rooms; returns the tracker, counts and rooms."""
    t = PlayerTracker(start, allowed_types=logic.skills_on)
    seen, played = Counter(), []
    for _ in range(rooms):
        p = t.plan
        room = generate_for_rating(p.rating, logic=logic, focus_types=p.focus_types,
                                   shift=p.difficulty_shift, focus_weight=p.focus_weight,
                                   unlocked=p.unlocked)
        sols = solve_all(room, limit=2)
        seen["rooms"] += 1
        seen["unique"] += len(sols) == 1 and sols[0] == room["solution"]
        seen["trace agrees"] += solve_with_trace(room)["solutions"] == [room["solution"]]
        seen["no design problems"] += not design_problems(room)
        symbolic_hint(room, {}, 1)
        played.append((room, p.unlocked, p.focus_types))
        t.record(player.play(room, t.level))
    return t, seen, played


print("\n1. Every room is valid")
strong, s, strong_rooms = play_games(SimPlayer("strong", 9, seed=1), rooms=60)
for key in ("unique", "trace agrees", "no design problems"):
    check(f"{key}: {s[key]}/{s['rooms']} rooms", s[key] == s["rooms"])

print("\n2. Ratings follow skill")
weak, _, _ = play_games(SimPlayer("beginner", 2.5, seed=3))
check("strong player ends higher than beginner",
      strong.rating > weak.rating + 2, f"{strong.rating:.1f} vs {weak.rating:.1f}")
check("strong player gets past level 5", strong.level >= 5, f"level {strong.level}")
big = max(len(generate_for_rating(12, logic=logic)["chests"]) for _ in range(5))
check("rooms reach the full 3x3 grid at high ratings", big == 9, f"max {big} chests at rating 12")

print("\n3. Skill bars find a weakness")
t, _, played = play_games(SimPlayer("weak at if-then", 5, weak={"if_then": 1.5}, seed=2))
last = played[-10:]
practised = sum("if_then" in (focus or []) for _, _, focus in last)
check("the tracker practises the player's weak type (if-then)", practised >= 6,
      f"in {practised} of the last 10 rooms")
check("...and those rooms really contain it",
      sum(any(st["type"] == "if_then" for st in r["statements"]) for r, _, _ in last) >= 6)
check("every unlocked skill has a bar", all(k in t.skills for k in t._unlocked(t.rating)))

print("\n4. New statement types unlock from skill bars")
check("not unlocked by rating alone", not set(NEW_TYPES) & set(unlocked_skills(20)))
check("Both/Neither unlock at either_one 30",
      {"both", "neither"} <= set(unlocked_skills(2, {"either_one": 30})))
check("X-not-Y needs Both or Neither first",
      "x_not_y" not in unlocked_skills(3, {"if_then": 90})
      and "x_not_y" in unlocked_skills(3, {"either_one": 50, "both": 40}))
used = Counter(st["type"] for r, unl, _ in strong_rooms for st in r["statements"])
early = [st["type"] for r, unl, _ in strong_rooms for st in r["statements"]
         if st["type"] in NEW_TYPES and st["type"] not in (unl or [])]
check("new types appear in the strong player's rooms", any(used[x] for x in NEW_TYPES),
      ", ".join(f"{x} {used[x]}" for x in NEW_TYPES))
check("...and never before they are unlocked", not early)

print("\n5. Special chests are hidden, with counts")
check("honesty statements only in special-chest rooms",
      not any(st["type"] in ("truth_teller", "liar") for r, _, _ in strong_rooms
              if not r.get("roles") for st in r["statements"]))
role_rooms = [r for r, _, _ in strong_rooms if r.get("roles")]
check("some rooms have Betrayer/Confused chests", bool(role_rooms), f"{len(role_rooms)} rooms")
check("no chest is tagged", not any("role" in st for r, _, _ in strong_rooms
                                    for st in r["statements"]))
ok = True
for r in role_rooms:
    speakers = {st["speaker"] for st in r["statements"]}
    ok &= all(c in speakers for c in r["roles"])                 # silent chests aren't special
    ok &= roles_of(r, r["solution"]) == r["roles"]                # the answer implies them
    for role in ("betrayer", "confused"):
        lo, hi = count_range(r, r["hints"]["roles"][role])
        ok &= lo <= sum(v == role for v in r["roles"].values()) <= hi
    ok &= check_answer(r, r["solution"])[0]
check("counts fit, special chests always speak, answers check out", ok)
off = LogicSettings(); off.set("roles", False)
rooms = [generate_for_rating(7.5, logic=off, unlocked=unlocked_skills(7.5)) for _ in range(10)]
check("switching roles off removes them", not any(r.get("roles") for r in rooms))
focus = [generate_for_rating(6, logic=logic, focus_types=["confused"]) for _ in range(6)]
check("practising Confused gives rooms with a Confused chest",
      all("confused" in (r.get("roles") or {}).values() for r in focus))

print("\n6. Counts off by 1 are a skill")
check("not before a Betrayer/Confused bar reaches 40",
      "fuzzy_counts" not in unlocked_skills(6, {"betrayer": 39})
      and "fuzzy_counts" in unlocked_skills(6, {"confused": 40}))
exact = [r for r, unl, _ in strong_rooms if r.get("roles") and not r["hints"].get("slack")]
fuzzy = [generate_for_rating(6, logic=logic, focus_types=["fuzzy_counts"],
                             unlocked=unlocked_skills(6, {"betrayer": 50})) for _ in range(5)]
check("special-chest rooms start with exact counts", bool(exact), f"{len(exact)} rooms")
check("practising it gives fuzzy-count rooms",
      sum(bool(r["hints"].get("slack")) for r in fuzzy) >= 3,
      f"{sum(bool(r['hints'].get('slack')) for r in fuzzy)}/5")
check("...which are still uniquely solvable",
      all(len(solve_all(r, limit=2)) == 1 for r in fuzzy))
big = [generate_for_rating(11, logic=logic, focus_types=["fuzzy_counts"],
                           unlocked=unlocked_skills(11, {"betrayer": 50})) for _ in range(3)]
check("fuzzy counts work in big rooms too (2 of 3; a big one can occasionally time out)",
      sum(bool(r["hints"].get("slack")) and len(r["chests"]) >= 7 for r in big) >= 2,
      ", ".join(f"{len(r['chests'])} chests" for r in big))
check("never in rooms under 5 chests",
      not any(r["hints"].get("slack") and len(r["chests"]) < 5 for r, _, _ in strong_rooms))

print("\n7. Hidden mimic count is a skill")
check("unlocks at rating 4", "hidden_count" in unlocked_skills(4)
      and "hidden_count" not in unlocked_skills(3.9))
hid = [generate_for_rating(4.5, logic=logic, focus_types=["hidden_count"]) for _ in range(10)]
n = sum(not r["hints"]["show_mimic_count"] for r in hid)
check("practising it hides the count most of the time", n >= 6, f"{n}/10 hidden")
low = [generate_for_rating(3, logic=logic) for _ in range(10)]
check("never hidden before it unlocks", all(r["hints"]["show_mimic_count"] for r in low))

print(f"\n{sum(results)}/{len(results)} checks passed.")
if role_rooms:
    print("\nA room with special chests:\n")
    print(render(role_rooms[-1], show_rules=False))
