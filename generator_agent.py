"""
Mimic Logic - Puzzle Generator Agent.

The agent runs a simple loop:
  1. DECIDE  - turn the player profile into generation settings
  2. BUILD   - pick a hidden answer, then write statements that fit it
  3. VERIFY  - ask the solver whether the room has exactly one answer
  4. REVISE  - if ambiguous, rewrite a statement from a chest the competing
               answers disagree on, and verify again
  5. TAG     - record skills used and solver metrics in the room's meta

Usage:
  python generator_agent.py                       # one room, default settings
  python generator_agent.py --chests 5 --grid 3x3 --count 3
  python generator_agent.py --focus if_then --hide-count
  python generator_agent.py --json rooms.json     # also save as JSON
"""

from __future__ import annotations

import argparse
import json
import random
from dataclasses import dataclass, field

from puzzle import (ARITY, DIRECTIONS, INSTRUCTIONS, PATTERNS, RULES, RULES_VERSION,
                    SELF_TYPES, STATEMENT_TYPES, count_silent, is_giveaway, is_trap,
                    make_room_id, pick_layout, render, statement_key, statement_text,
                    statement_fits, NEW_TYPES)
from solver import solve_all, solve_with_trace


@dataclass
class Settings:
    rows: int = 2
    cols: int = 2
    num_chests: int = 4                 # must fit in rows x cols
    allowed_types: list = field(default_factory=lambda: list(STATEMENT_TYPES))
    focus_type: str | None = None       # statement type to lean on (adaptive hook)
    focus_types: list | None = None     # several types to lean on (from the Player Tracker)
    target_difficulty: tuple | None = None   # (lo, hi): make a few rooms, keep the closest
    focus_weight: float = 4.0           # how strongly to prefer the focus type
    show_mimic_count: bool = True
    silent_chests: int = 0              # chests that say nothing
    min_mimics: int = 1
    max_mimics: int | None = None       # default: about half the chests
    minimize: bool = False              # drop statements that aren't needed
    min_statements: int | None = None   # lowest clue count minimize may reach
    mimics: list | None = None          # force these chest ids to be the mimics
    quiet_chance: float = 0.0           # chance of a 'quiet room' (only 2 chests speak)
    trap_chance: float = 0.0            # chance a silent chest says 'I am not a mimic'
    self_weight: float = 0.5            # how often chests talk about themselves
    allow_self: bool = True             # chests may talk about themselves at all
    patterns: list | None = None        # pattern names allowed (None = all)
    directions: bool = True             # "the chest to my right" instead of "Chest B"
    varied_layout: bool = True          # random chest positions (False: fill in order)
    layout: list | None = None          # fixed chest positions [(row, col), ...]
    max_repairs: int = 12
    max_attempts: int = 400
    role_chance: float = 0.0            # chance a room has hidden Betrayer / Confused chests
    roles: list = field(default_factory=lambda: ["betrayer", "confused"])
    max_per_role: int = 2               # most chests of one role in a room
    want_roles: list | None = None      # roles the player is practising: always include
    special_share: float = 0.34         # at most this share of talking chests is special
    max_repairs_roles: int = 8          # greedy repairs for rooms with special chests
    count_slack: int = 0                # how far each count may be off in special-chest rooms


SYMMETRIC_TYPES = {"either_one", "same_kind", "both", "neither", "at_least_one", "not_both"}


class GeneratorAgent:
    def __init__(self, seed: int | None = None):
        self.rng = random.Random(seed)
        self.level = None
        self._giveaway_cache = {}
        self._roles = {}

    # ---------------------------------------------------------------- DECIDE
    def decide_settings(self, profile: dict | None = None, logic=None) -> Settings:
        """
        Map a simple player profile to settings.
        profile = {"level": 1-5, "weak_type": "if_then" | None,
                   "focus_types": [...], "target_difficulty": (lo, hi)}
        (focus_types and target_difficulty come from the Player Tracker's plan)
        logic: a LogicSettings (on/off switches); None means everything is on.
        """
        profile = profile or {}
        level = max(1, min(5, profile.get("level", 1)))
        table = {  # level: (rows, cols, chests, types, show_count, silent, quiet, trap)
            1: (2, 2, 3, ["is_mimic", "not_mimic"], True, 1, 0.0, 0.0),
            2: (2, 2, 4, ["is_mimic", "not_mimic", "either_one", "same_kind"], True, 0, 0.0, 0.0),
            3: (2, 3, 5, ["is_mimic", "not_mimic", "either_one", "same_kind", "if_then",
                          "next_to"], True, 0, 0.2, 0.3),
            4: (3, 3, 5, list(STATEMENT_TYPES), True, 1, 0.2, 0.3),
            5: (3, 3, 6, list(STATEMENT_TYPES), False, 1, 0.0, 0.3),
        }
        rows, cols, n, types, show, silent, quiet, trap = table[level]
        weak = profile.get("weak_type")
        if weak and weak not in types:
            types = types + [weak]
        settings = Settings(rows=rows, cols=cols, num_chests=n, allowed_types=types,
                            focus_type=weak, show_mimic_count=show, silent_chests=silent,
                            quiet_chance=quiet, trap_chance=trap, minimize=level >= 3)
        settings.role_chance = 0.6 if level >= 5 else 0.0
        types = [t for t in types if t not in NEW_TYPES] if level < 5 else types
        focus = [t for t in profile.get("focus_types") or [] if t in types]
        if focus:
            settings.focus_types = focus
        if profile.get("target_difficulty"):
            settings.target_difficulty = tuple(profile["target_difficulty"])
        if logic is not None:                   # apply the on/off switches
            settings.allowed_types = logic.types_for_level(types)
            settings.patterns = logic.patterns()
            settings.allow_self = logic.on["self"]
            settings.directions = logic.on["directions"]
            settings.varied_layout = logic.on["layout"]
            settings.quiet_chance *= logic.on["quiet"]
            settings.trap_chance *= logic.on["trap"]
            settings.role_chance *= logic.on.get("roles", True)
            if not logic.on["hidden_count"]:
                settings.show_mimic_count = True
            if settings.focus_type not in settings.allowed_types:
                settings.focus_type = None
            if settings.focus_types:
                settings.focus_types = [t for t in settings.focus_types
                                        if t in settings.allowed_types] or None
        return settings

    # ---------------------------------------------------------------- BUILD
    def _layout(self, s: Settings):
        if s.layout:                            # positions fixed by a brief
            chosen = sorted(tuple(p) for p in s.layout)
        else:
            chosen = pick_layout(s.rows, s.cols, s.num_chests, self.rng, s.varied_layout)
        ids = [chr(ord("A") + i) for i in range(s.num_chests)]
        return [{"id": i, "row": r, "col": c} for i, (r, c) in zip(ids, chosen)]

    def _pick_answer(self, chests, s: Settings):
        if s.mimics:
            return {c["id"]: c["id"] in s.mimics for c in chests}
        n = len(chests)
        hi = s.max_mimics if s.max_mimics is not None else max(1, n // 2)
        k = self.rng.randint(s.min_mimics, max(s.min_mimics, hi))
        mimics = set(self.rng.sample([c["id"] for c in chests], k))
        return {c["id"]: c["id"] in mimics for c in chests}

    def _candidates(self, speaker, chests, answer, pos, s: Settings, room=None, taken=()):
        """Every statement this speaker could make that fits the answer, skipping
        statements another chest already makes (taken) and giveaways: statements
        whose truth is settled by the mimic count alone."""
        ids = [c["id"] for c in chests]
        others = [i for i in ids if i != speaker]
        by_pos = {(c["row"], c["col"]): c["id"] for c in chests}
        grid = (s.rows, s.cols)
        out = []
        role = self._roles.get(speaker)
        flags = {c: True for c in self._roles}
        for t in s.allowed_types:
            if t in ("truth_teller", "liar") and not self._roles:
                continue                        # honesty statements need special chests
            # chests may name themselves in SELF_TYPES ("Chest B and I are the same kind")
            pool = ids if t in SELF_TYPES and s.allow_self else others
            if t == "pattern":
                options = [[name] for name in PATTERNS
                           if s.patterns is None or name in s.patterns]
            elif ARITY[t] == 1:
                options = [[o] for o in pool]
            else:
                options = [[a, b] for a in pool for b in pool if a != b
                           and not (t in SYMMETRIC_TYPES and a > b)]
            for tg in options:
                stmt = {"speaker": speaker, "type": t, "targets": tg}
                if not statement_fits(stmt, answer, pos, grid, role, flags):
                    continue
                key = statement_key(stmt)
                if key in taken:
                    continue
                if ARITY[t] == 1 and tg[0] != speaker and s.directions:  # neighbour's direction
                    r, c = pos[speaker]
                    for (dr, dc), word in DIRECTIONS.items():
                        if by_pos.get((r + dr, c + dc)) == tg[0]:
                            stmt["phrase"] = word
                if ("words", statement_text(stmt)) in taken:   # same words as another chest
                    continue
                if room is not None:
                    ckey = (speaker, key)          # giveaways depend on who says it
                    if ckey not in self._giveaway_cache:
                        self._giveaway_cache[ckey] = is_giveaway(stmt, room)
                    if self._giveaway_cache[ckey]:
                        continue
                out.append(stmt)
        return out

    def _choose(self, cands, s: Settings):
        focus = set(s.focus_types or []) | ({s.focus_type} if s.focus_type else set())
        # with many types unlocked, a fixed weight barely shows: scale it by their number
        fw = s.focus_weight * max(1.0, len(s.allowed_types) / 5)
        weights = [(fw if c["type"] in focus else 1.0)
                   * (s.self_weight if c["speaker"] in c["targets"] else 1.0)
                   * (3.0 if c["type"] in ("truth_teller", "liar") else 1.0) for c in cands]
        # prefer each type equally, not each target combination
        per_type = {}
        for c in cands:
            per_type[c["type"]] = per_type.get(c["type"], 0) + 1
        weights = [w / per_type[c["type"]] for w, c in zip(weights, cands)]
        return self.rng.choices(cands, weights=weights)[0]

    # ---------------------------------------------------------------- GENERATE
    def generate(self, settings: Settings | None = None, profile: dict | None = None,
                 logic=None) -> dict:
        s = settings or self.decide_settings(profile, logic)
        self.level = (profile or {}).get("level")
        if s.num_chests > s.rows * s.cols:
            raise ValueError("More chests than grid cells.")
        tries = [(s, None)]
        if settings is None and logic is not None:
            tries += self._fallbacks(profile, logic, s)
        for s, note in tries:
            for attempt in range(1, s.max_attempts + 1):
                room = self._attempt(s)
                if room:
                    room["meta"]["attempts"] = attempt
                    if note:
                        room["meta"]["adjusted"] = note
                    return self._aim(room, s) if s.target_difficulty else room
        raise RuntimeError("No uniquely solvable room found; loosen the settings.")

    def _aim(self, room: dict, s: Settings, tries: int = 8) -> dict:
        """Make a few more rooms with the same settings and keep the one closest to the
        target difficulty (rooms take milliseconds, so this is cheap)."""
        lo, hi = s.target_difficulty
        miss = lambda r: max(lo - r["meta"]["difficulty"], r["meta"]["difficulty"] - hi, 0)
        best = room
        for _ in range(tries):
            if miss(best) == 0:
                break
            other = self._attempt(s)
            if other and miss(other) < miss(best):
                other["meta"]["attempts"] = best["meta"]["attempts"]
                if best["meta"].get("adjusted"):
                    other["meta"]["adjusted"] = best["meta"]["adjusted"]
                best = other
        best["meta"]["target_difficulty"] = [lo, hi]
        return best

    def _fallbacks(self, profile, logic, s: Settings):
        """When the logic switches rule out a room at this level (e.g. level 1 with
        'Chest X is a mimic' off), try every statement type that is on, then the
        bigger layouts of the levels above."""
        level = max(1, min(5, (profile or {}).get("level", 1)))
        out = []
        if set(s.allowed_types) != set(logic.statement_types()):
            wide = Settings(**{**s.__dict__, "allowed_types": logic.statement_types(),
                               "max_attempts": 150})
            out.append((wide, "uses other clue types, because your logic settings rule out "
                              f"the usual level {level} ones"))
        for up in range(level + 1, 6):
            bigger = self.decide_settings({**(profile or {}), "level": up}, logic)
            bigger.allowed_types = logic.statement_types()
            bigger.max_attempts = 150
            out.append((bigger, f"uses a level {up} layout, because your logic settings "
                                f"rule out a level {level} room"))
        if not s.show_mimic_count:              # last resort: show the count
            shown = Settings(**{**s.__dict__, "allowed_types": logic.statement_types(),
                                "show_mimic_count": True, "max_attempts": 150})
            out.append((shown, "shows the mimic count, because your logic settings rule out "
                               "a hidden-count room"))
        return out

    def _attempt(self, s: Settings):
        chests = self._layout(s)
        pos = {c["id"]: (c["row"], c["col"]) for c in chests}
        answer = self._pick_answer(chests, s)
        speakers = [c["id"] for c in chests]
        n_silent = s.silent_chests
        quiet = s.show_mimic_count and self.rng.random() < s.quiet_chance
        if quiet:                                   # 'quiet room': only 2 chests speak
            n_silent = len(speakers) - 2

        role_room = bool(s.roles) and (bool(s.want_roles) or self.rng.random() < s.role_chance)
        if role_room:                               # special-chest rooms need every clue
            n_silent = min(n_silent, 1 if len(speakers) >= 7 else 0)
        silent = set(self.rng.sample(speakers, min(n_silent, len(speakers) - 1)))
        # Hidden roles: some talking Mimics are Betrayers (tell the truth), some talking
        # Normal chests are Confused (lie). Nothing marks them; the room shows counts,
        # each possibly off by 1. Silent chests are never special.
        self._roles = {}                            # speaker -> "betrayer" | "confused"
        if role_room:
            talkers = [c for c in speakers if c not in silent]
            # at most about a third of the talking chests are special (1 in small rooms)
            budget = max(1, int(len(talkers) * s.special_share))
            must = self.rng.choice(s.want_roles) if s.want_roles else None   # practise one
            for role, want_mimic in self.rng.sample([("betrayer", True), ("confused", False)], 2):
                if role not in s.roles:
                    continue
                pool = [c for c in talkers if answer[c] == want_mimic]
                lo = 1 if role == must else 0
                hi = min(s.max_per_role, len(pool), budget - len(self._roles)
                         + (1 if lo and len(self._roles) >= budget else 0))
                k = self.rng.randint(min(lo, len(pool), max(hi, 0)), max(hi, 0))
                for c in self.rng.sample(pool, k):
                    self._roles[c] = role
            if not self._roles:                     # a role room has at least one
                pool = [c for c in talkers if (answer[c] and "betrayer" in s.roles)
                        or (not answer[c] and "confused" in s.roles)]
                if not pool:
                    return None
                c = self.rng.choice(pool)
                self._roles[c] = "betrayer" if answer[c] else "confused"

        def shown(true, low=0):                     # a count that may be off by 1
            return max(low, true + self.rng.choice(range(-s.count_slack, s.count_slack + 1)))
        
        room = {
            "id": make_room_id(self.level),
            "grid": {"rows": s.rows, "cols": s.cols},
            "chests": chests,
            "statements": [],
            "hints": {"mimic_count": (shown(sum(answer.values()), 1) if role_room
                                      else sum(answer.values())),
                      "show_mimic_count": s.show_mimic_count},
            "solution": {k: ("mimic" if v else "normal") for k, v in answer.items()},
            "rules_version": RULES_VERSION,
            "rules": RULES,
            "instructions": INSTRUCTIONS,
            "meta": {},
        }
        if role_room:
            room["roles"] = dict(self._roles)
            room["hints"]["slack"] = s.count_slack
            room["hints"]["roles"] = {
                r: shown(sum(v == r for v in self._roles.values())) for r in ("betrayer", "confused")}
        self._giveaway_cache = {}
        stmts = {}
        # Rooms with special chests: the special chests speak first; then each other chest
        # picks, from a sample of its statements, one that rules out the most answers.
        # (Random statements leave dozens of answers: any one can be explained away by
        # calling its speaker special.)
        order_spk = ([c for c in speakers if c in self._roles]
                     + self.rng.sample([c for c in speakers if c not in self._roles],
                                       len(speakers) - len(self._roles))
                     if self._roles else speakers)
        for sp in order_spk:
            if sp in silent:
                continue
            taken = {k for x in stmts.values() for k in (statement_key(x),
                                                          ("words", statement_text(x)))}
            cands = self._candidates(sp, chests, answer, pos, s, room, taken)
            if not cands:
                if sp in self._roles:               # a special chest must speak
                    return None
                continue
            if self._roles and s.count_slack and sp not in self._roles:
                best, best_n = None, None
                for _ in range(12):
                    c = self._choose(cands, s)
                    trial = dict(stmts, **{sp: c})
                    n = len(solve_all({**room, "statements": [trial[k] for k in speakers
                                                              if k in trial]}, limit=200))
                    if n and (best_n is None or n < best_n):
                        best, best_n = c, n
                stmts[sp] = best or self._choose(cands, s)
            else:
                stmts[sp] = self._choose(cands, s)
        order = {c: i for i, c in enumerate(speakers)}

        def assemble():
            return [stmts[k] for k in speakers if k in stmts]
        room["statements"] = assemble()

        # VERIFY + REVISE
        repairs = 0
        while True:
            sols = solve_all(room, limit=2)
            if len(sols) == 1:
                break
            if repairs >= (s.max_repairs_roles if self._roles and s.count_slack
                           else s.max_repairs) or not stmts:
                return None
            repairs += 1
            if self._roles and s.count_slack:   # fuzzy counts: a random rewrite rarely helps, so try a
                best = None     # batch of rewrites and keep the one leaving fewest answers
                now = len(solve_all(room, limit=60))
                tries = [(sp, c) for sp in stmts
                         for c in self._candidates(sp, chests, answer, pos, s, room,
                                                   {k2 for k, x in stmts.items() if k != sp
                                                    for k2 in (statement_key(x),
                                                               ("words", statement_text(x)))})]
                self.rng.shuffle(tries)
                for sp, c in tries[:40]:
                    trial = dict(stmts, **{sp: c})
                    n = len(solve_all({**room, "statements": [trial[k] for k in speakers
                                                              if k in trial]}, limit=60))
                    if n and (best is None or n < best[0]):
                        best = (n, sp, c)
                        if n == 1:
                            break
                if best is None or best[0] >= now:
                    return None
                stmts[best[1]] = best[2]
                room["statements"] = assemble()
                continue
            # rewrite a statement from a chest the two answers disagree on
            a, b = sols[0], sols[1]
            disputed = [c for c in speakers if a[c] != b[c] and c in stmts and c not in silent]
            pick = self.rng.choice(disputed or list(stmts))
            taken = {k2 for k, x in stmts.items() if k != pick
                     for k2 in (statement_key(x), ("words", statement_text(x)))}
            cands = self._candidates(pick, chests, answer, pos, s, room, taken)
            if not cands:
                return None
            stmts[pick] = self._choose(cands, s)
            room["statements"] = assemble()

        if s.minimize and not quiet:
            # never strip a room below "one more silent chest than asked for"
            floor = (s.min_statements if s.min_statements is not None else max(2, s.num_chests - n_silent - 1))
            focus = set(s.focus_types or [])     # keep one statement of each practised type
            keep_focus = {}
            for st in room["statements"]:
                if st["type"] in focus and st["type"] not in keep_focus:
                    keep_focus[st["type"]] = st["speaker"]
            self._minimize(room, floor, protect=set(self._roles) | set(keep_focus.values()))
        if len(chests) >= 4 and len(room["statements"]) <= 2 < len(chests) - n_silent:
            return None                 # an accidental quiet room: try again

        # now and then a silent chest says 'I am not a mimic' instead. Every chest would
        # say that, so it tells you nothing: the chest is still effectively silent.
        quiet_ids = [c for c in speakers
                     if c not in {st["speaker"] for st in room["statements"]}]
        trap = None
        if quiet_ids and self.rng.random() < s.trap_chance:
            sp = self.rng.choice(quiet_ids)
            trap = {"speaker": sp, "type": "not_mimic", "targets": [sp]}
            room["statements"] = sorted(room["statements"] + [trap],
                                        key=lambda st: order[st["speaker"]])

        # TAG
        if self._roles:                             # the answer must imply exactly these roles
            from solver import roles_of
            if roles_of(room, room["solution"]) != self._roles:
                return None
        result = solve_with_trace(room)
        types = sorted({st["type"] for st in room["statements"]})
        room["meta"] = {
            "skills": types,
            "quiet_room": quiet,
            "trap": trap is not None,
            "roles": sorted(set(self._roles.values())),
            "focus_type": s.focus_type,
            "focus_types": s.focus_types,
            "repairs": repairs,
            "assumption_depth": result["max_depth"],
            "case_splits": result["case_splits"],
            "search_nodes": result["nodes"],
            "difficulty": self._difficulty(room, result),
        }
        return room

    def _minimize(self, room, floor: int, protect=()):
        """Drop statements one at a time while the room stays uniquely solvable.
        Statements by chests in `protect` (special chests, which must speak) stay."""
        order = list(range(len(room["statements"])))
        self.rng.shuffle(order)
        keep = list(room["statements"])
        for i in order:
            if len(keep) <= floor:
                break
            if room["statements"][i]["speaker"] in protect:
                continue
            trial = [st for st in keep if st is not room["statements"][i]]
            if len(trial) == len(keep):
                continue
            if len(solve_all({**room, "statements": trial}, limit=2)) == 1:
                keep = trial
        room["statements"] = keep

    @staticmethod
    def _difficulty(room, result) -> int:
        """
        Rough 1-5 score. The main signal is how many nested assumptions
        ("assume A is a mimic... then assume C is...") the solver needed.
        Compound statements, silent chests, a hidden mimic count and
        bigger rooms add a little on top.
        """
        compound = sum(st["type"] in ("either_one", "if_then", "same_kind", "pattern")
                       for st in room["statements"])
        silent = count_silent(room)
        hidden = 0 if room["hints"]["show_mimic_count"] else 1
        big = 1 if len(room["chests"]) >= 5 else 0
        score = (result["max_depth"] + 0.25 * compound + 0.5 * silent
                 + 0.5 * hidden + 0.5 * big)
        return max(1, min(5, round(score)))


# -------------------------------------------------------------------- CLI
def main():
    p = argparse.ArgumentParser(description="Generate Mimic Logic rooms.")
    p.add_argument("--level", type=int, help="1-5; picks grid, chests and statement types")
    p.add_argument("--grid", default=None, help="e.g. 2x2, 2x3, 3x3")
    p.add_argument("--chests", type=int, default=None)
    p.add_argument("--types", default=None,
                   help="comma list from: " + ",".join(STATEMENT_TYPES))
    p.add_argument("--focus", default=None, help="statement type to lean on")
    p.add_argument("--hide-count", action="store_true", help="don't show the mimic count")
    p.add_argument("--silent", type=int, default=None, help="chests that say nothing")
    p.add_argument("--minimize", action="store_true", help="remove unneeded statements")
    p.add_argument("--count", type=int, default=1)
    p.add_argument("--seed", type=int, default=None)
    p.add_argument("--json", default=None, help="save rooms to this JSON file")
    p.add_argument("--answers", action="store_true", help="print answers and solver trace")
    a = p.parse_args()

    agent = GeneratorAgent(seed=a.seed)
    s = agent.decide_settings({"level": a.level or 2, "weak_type": a.focus})
    if a.grid:
        s.rows, s.cols = map(int, a.grid.lower().split("x"))
    if a.chests:
        s.num_chests = a.chests
    if a.types:
        s.allowed_types = a.types.split(",")
    if a.hide_count:
        s.show_mimic_count = False
    if a.silent is not None:
        s.silent_chests = a.silent
    if a.minimize:
        s.minimize = True

    rooms = [agent.generate(s) for _ in range(a.count)]
    for room in rooms:
        print(render(room))
        m = room["meta"]
        print(f"\n  [difficulty {m['difficulty']}/5 | case splits {m['case_splits']} | "
              f"skills: {', '.join(m['skills'])}]")
        if a.answers:
            sol = room["solution"]
            print("  Answer: " + ", ".join(f"{k}={v}" for k, v in sol.items()))
            print("  Solver trace:")
            for line in solve_with_trace(room)["trace"]:
                print("    " + line)
        print("\n" + "=" * 60 + "\n")
    if a.json:
        with open(a.json, "w") as f:
            json.dump(rooms, f, indent=2)
        print(f"Saved {len(rooms)} room(s) to {a.json}")


if __name__ == "__main__":
    main()
