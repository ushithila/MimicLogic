"""
Mimic Logic - the symbolic solvers.

No language model here: plain logic, so the answers are always right.

- solve_all(room): brute force. Tries every arrangement of Normal and Mimic and keeps
  the ones where every statement fits. The ground truth: a room is only accepted when
  this finds exactly one answer.
- solve_with_trace(room): step-by-step, like a person. Applies what's known until it is
  stuck, then supposes something and follows it. Gives a readable trace (shown after a
  wrong answer) and the difficulty score (how many nested suppositions it needed).
- check_answer(room, answer): is a player's answer right, and if not, which clue breaks.

The step tools used by the Solver Agent (solver_agent.py) are built from these.
"""

from __future__ import annotations

import itertools

from puzzle import (count_range, grid_of, has_roles, speaker_role, statement_text,
                    statement_truth, statement_vars, statement_fits)


def _constraints(room: dict):
    """Turn a room into (variables, [constraint(vars, check, statement)]).

    Plain rooms: one constraint per statement (true exactly when its speaker is Normal)
    and the mimic count. Rooms with hidden Betrayer/Confused chests: any single statement
    can fit (its speaker might be special), so the statements work through the counts:
    once the chests a statement mentions are known, its speaker's role follows from it.
    Count constraints have check.partial = True: they can be checked on a partial
    assignment (False means it can no longer be met)."""
    ids = [c["id"] for c in room["chests"]]
    pos = {c["id"]: (c["row"], c["col"]) for c in room["chests"]}
    grid = grid_of(room)
    h = room.get("hints", {})
    cons = []
    roles = has_roles(room)
    talking = {s["speaker"] for s in room["statements"]}
    for s in room["statements"]:
        vs = statement_vars(s, ids, pos)
        if roles:                   # the speaker's hidden flag: is it special?
            flag = special(s["speaker"])
            extra = [special(t) for t in s["targets"]
                     if s["type"] in ("truth_teller", "liar") and t in talking
                     and special(t) != flag]

            def check(m, s=s, flag=flag):
                kinds = {k: v for k, v in m.items() if not k.endswith("*")}
                flags = {k[:-1]: v for k, v in m.items() if k.endswith("*")}
                role = (("betrayer" if m[s["speaker"]] else "confused") if m[flag] else None)
                return statement_fits(s, kinds, pos, grid, role, flags)
            cons.append((vs + [flag] + extra, check, s))
        else:
            def check(m, s=s):  # a statement is true exactly when its speaker is Normal
                return statement_fits(s, m, pos, grid)
            cons.append((vs, check, s))
    lo, hi = (count_range(room, h["mimic_count"]) if h.get("show_mimic_count")
              else (0, len(ids)))
    if roles:   # the counts limit each other: Betrayers are mimics, Confused chests aren't
        lo = max(lo, count_range(room, h["roles"]["betrayer"])[0])
        hi = min(hi, len(ids) - count_range(room, h["roles"]["confused"])[0])
    if h.get("show_mimic_count") or roles:

        def mimic_check(m, lo=lo, hi=hi):
            known = [v for k, v in m.items() if not k.endswith("*")]
            found = sum(known)
            return found <= hi and found + (len(ids) - len(known)) >= lo
        mimic_check.partial = True
        cons.append((ids, mimic_check, None))
    if roles:
        speakers = [s["speaker"] for s in room["statements"]]
        flags = [special(c) for c in speakers]
        for r, want in (("betrayer", True), ("confused", False)):
            lo, hi = count_range(room, h["roles"][r])
            if want and h.get("show_mimic_count"):      # no more Betrayers than mimics
                hi = min(hi, count_range(room, h["mimic_count"])[1])

            def role_check(m, want=want, lo=lo, hi=hi):
                sure = maybe = 0
                for c in speakers:
                    f = special(c)
                    if m.get(f) is False or m.get(c, want) != want:
                        continue            # not special, or the wrong kind for this role
                    maybe += 1
                    if m.get(f) and c in m:
                        sure += 1
                return sure <= hi and maybe >= lo
            role_check.partial = True
            cons.append((list(dict.fromkeys(speakers + flags)), role_check, None))
    return ids, cons


def special(chest: str) -> str:
    """Name of a chest's hidden 'is it special?' flag (rooms with roles only)."""
    return chest + "*"


def all_vars(room: dict, ids, cons) -> list:
    """Every variable: the chests, then the speakers' special flags (if any)."""
    extra = [v for vs, _, _ in cons for v in vs if v not in ids]
    return list(ids) + list(dict.fromkeys(extra))


def _fits(check, assign: dict, vs) -> bool | None:
    """Check a constraint on what is known. None: can't tell yet."""
    if getattr(check, "partial", False):
        return check({v: assign[v] for v in vs if v in assign})
    if all(v in assign for v in vs):
        return check({v: assign[v] for v in vs})
    return None


def _forced(check, assign: dict, vs):
    """For a constraint, the unknown chests it settles: {chest: value}. Normal
    constraints settle their last unknown chest; count constraints can settle any."""
    unknown = [v for v in vs if v not in assign]
    if not getattr(check, "partial", False) and len(unknown) != 1:
        return {}, False
    out = {}
    for u in unknown:
        ok = [val for val in (False, True) if _fits(check, {**assign, u: val}, vs) is not False]
        if not ok:
            return {}, True                        # contradiction
        if len(ok) == 1:
            out[u] = ok[0]
    return out, False


def role_options(room: dict, answer: dict) -> list[dict]:
    """Every way of choosing the special chests that makes each statement fit this
    answer ({chest: "mimic"|"normal"}), ignoring the counts. Usually one: a speaker's
    role follows from its statement, except that truth-teller / liar statements make
    roles depend on each other."""
    pos = {c["id"]: (c["row"], c["col"]) for c in room["chests"]}
    grid = grid_of(room)
    m = {c: answer.get(c) == "mimic" for c in pos}
    speakers = [s["speaker"] for s in room["statements"]]
    out = []
    for bits in itertools.product((False, True), repeat=len(speakers)):
        flags = dict(zip(speakers, bits))
        roles = {c: ("betrayer" if m[c] else "confused") for c, f in flags.items() if f}
        if all(statement_fits(s, m, pos, grid, roles.get(s["speaker"]), flags)
               for s in room["statements"]):
            out.append(roles)
    return out


def _role_counts_fit(room, roles) -> bool:
    h = room["hints"]
    for r in ("betrayer", "confused"):
        lo, hi = count_range(room, h["roles"][r])
        if not lo <= sum(v == r for v in roles.values()) <= hi:
            return False
    return True


def roles_of(room: dict, answer: dict) -> dict:
    """The Betrayer/Confused chests an answer implies (the choice that fits the counts,
    or else the one closest to them)."""
    if not has_roles(room):
        return {}
    opts = role_options(room, answer)
    if not opts:
        return {}
    fitting = [o for o in opts if _role_counts_fit(room, o)]
    return (fitting or sorted(opts, key=len))[0]


def _role_solutions(room: dict, limit: int | None = None) -> list[dict]:
    """solve_all for rooms with special chests, fast: try every Mimic/Normal assignment;
    each speaker's role then follows from its statement, except truth-teller / liar
    statements, which depend on their target's role (settled in rounds, then by trying
    both ways for any left). One result per consistent (kinds, roles) assignment."""
    ids = [c["id"] for c in room["chests"]]
    pos = {c["id"]: (c["row"], c["col"]) for c in room["chests"]}
    grid = grid_of(room)
    h = room["hints"]
    lo_m, hi_m = (count_range(room, h["mimic_count"]) if h.get("show_mimic_count")
                  else (0, len(ids)))
    rb, rc = count_range(room, h["roles"]["betrayer"]), count_range(room, h["roles"]["confused"])
    lo_m, hi_m = max(lo_m, rb[0]), min(hi_m, len(ids) - rc[0])
    stmts = room["statements"]
    plain = [s for s in stmts if s["type"] not in ("truth_teller", "liar")]
    honesty = [s for s in stmts if s["type"] in ("truth_teller", "liar")]
    out = []
    for bits in itertools.product((False, True), repeat=len(ids)):
        k = sum(bits)
        if not lo_m <= k <= hi_m:
            continue
        m = dict(zip(ids, bits))
        flags = {}
        for s in plain:
            flags[s["speaker"]] = statement_truth(s, m, pos, grid) == m[s["speaker"]]
        # honesty statements: settle those whose target's flag is known (silent = False)
        left = list(honesty)
        progress = True
        while left and progress:
            progress = False
            for s in list(left):
                t = s["targets"][0]
                if t in flags or t not in {x["speaker"] for x in stmts}:
                    flags[s["speaker"]] = (statement_truth(s, m, pos, grid, flags)
                                           == m[s["speaker"]])
                    left.remove(s)
                    progress = True
        free = [s["speaker"] for s in left]
        for extra in itertools.product((False, True), repeat=len(free)):
            f = dict(flags, **dict(zip(free, extra)))
            if free and not all((statement_truth(s, m, pos, grid, f) == m[s["speaker"]])
                                == f[s["speaker"]] for s in left):
                continue
            nb = sum(1 for c, v in f.items() if v and m[c])
            nc = sum(1 for c, v in f.items() if v and not m[c])
            if rb[0] <= nb <= rb[1] and rc[0] <= nc <= rc[1]:
                out.append({c: ("mimic" if m[c] else "normal") for c in ids})
                if limit and len(out) >= limit:
                    return out
    return out


def solve_all(room: dict, limit: int | None = None) -> list[dict]:
    """Brute force: every assignment that fits. Ground truth for testing."""
    if has_roles(room):
        return _role_solutions(room, limit)
    ids, cons = _constraints(room)
    order = all_vars(room, ids, cons)
    out = []

    def go(i, m):
        if limit and len(out) >= limit:
            return
        if i == len(order):
            if all(check({v: m[v] for v in vs}) for vs, check, _ in cons):
                out.append({c: ("mimic" if m[c] else "normal") for c in ids})
            return
        for val in (False, True):
            m[order[i]] = val
            if all(_fits(check, m, vs) is not False for vs, check, _ in cons):
                go(i + 1, m)
            del m[order[i]]

    go(0, {})
    return out


def solve_with_trace(room: dict) -> dict:
    """
    Human-style solver: forced deductions first, case split only when stuck.
    Returns solution(s), a readable trace and metrics (nodes, case splits).
    """
    ids, cons = _constraints(room)
    stats = {"nodes": 0, "case_splits": 0, "max_depth": 0}
    trace: list[str] = []
    solutions: list[dict] = []

    def kind(v):
        return "a Mimic" if v else "Normal"

    def say(var, v):
        """'B is a Mimic' or, for a special flag, 'B is special' / 'B is not special'."""
        if var.endswith("*"):
            return f"{var[:-1]} is {'special' if v else 'not special'}"
        return f"{var} is {kind(v)}"
    order = all_vars(room, ids, cons)
    
    seed = {}
    roles = has_roles(room)

    def label(s):
        if s:
            return f"{s['speaker']}'s statement"
        return "the counts" if roles else "the mimic-count hint"

    def consistent(assign):
        return all(_fits(check, assign, vs) is not False for vs, check, _ in cons)

    def propagate(assign, depth):
        """Repeatedly apply constraints with exactly one unknown chest."""
        changed = True
        while changed:
            changed = False
            # mimic-count hint: once the count is reached (or every unknown
            # chest is needed to reach it), the rest follow at once
            for vs, check, s in cons:
                if _fits(check, assign, vs) is False:
                    trace.append("  " * depth + f"Contradiction in {label(s)}.")
                    return False
                new, contra = _forced(check, assign, vs)
                if contra:
                    trace.append("  " * depth + f"Contradiction in {label(s)}.")
                    return False
                if new:
                    assign.update(new)
                    chests = {c: v for c, v in new.items() if not c.endswith("*")}
                    groups = {}
                    for c, v in chests.items():
                        groups.setdefault(v, []).append(c)
                    for v, cs in groups.items():
                        trace.append("  " * depth + f"From {label(s)}: {', '.join(cs)} "
                                     f"{'is' if len(cs) == 1 else 'are'} "
                                     f"{kind(v) if len(cs) == 1 else ('Mimics' if v else 'Normal')}.")
                    for c, v in new.items():
                        if c.endswith("*"):
                            trace.append("  " * depth + f"From {label(s)}: {say(c, v)}.")
                    changed = True
            if not consistent(assign):
                trace.append("  " * depth + "Contradiction.")
                return False
        return True

    def search(assign, depth):
        stats["nodes"] += 1
        if not propagate(assign, depth):
            return
        unknown = [v for v in order if v not in assign]
        if not unknown:
            solutions.append({c: ("mimic" if assign[c] else "normal") for c in ids})
            found = roles_of(room, solutions[-1])
            if found:
                trace.append("  " * depth + "So " + ", ".join(
                    f"{c} is {'a Betrayer' if r == 'betrayer' else 'Confused'}"
                    for c, r in sorted(found.items())) + ".")
            trace.append("  " * depth + "Everything fits.")
            return
        # split on the chest that the most statements mention (with roles, a speaker's
        # "is it special?" flag counts like one more mention of it)
        u = max(unknown, key=lambda v: sum(v in vs for vs, _, s in cons if s is not None)
                - (0.1 if v.endswith("*") else 0))
        stats["case_splits"] += 1
        stats["max_depth"] = max(stats["max_depth"], depth + 1)  # nested assumptions
        for val in ((False, True) if u.endswith("*") else (True, False)):
            trace.append("  " * depth + f"Assume {say(u, val)}:")
            search(dict(assign) | {u: val}, depth + 1)
            if len(solutions) > 1:
                return

    search(dict(seed), 0)
    return {"solutions": solutions, "trace": trace, **stats}


def check_answer(room: dict, answer: dict) -> tuple[bool, str]:
    """Is a player's answer right? If not, name the first rule it breaks."""
    ids, cons = _constraints(room)
    m = {c: answer.get(c) == "mimic" for c in ids}
    if has_roles(room):
        return _check_answer_roles(room, answer, m)
    # the mimic count first: "you marked 2, but this room has 1" is the clearest feedback
    cons = sorted(cons, key=lambda con: con[2] is not None)
    for vs, check, s in cons:
        if not check({v: m[v] for v in vs}):
            if s is None:
                return False, (f"You marked {sum(m.values())} mimic(s), but this room has "
                               f"{room['hints']['mimic_count']}.")
            if s.get("role"):
                return False, (f"{s['speaker']} is a {s['role']}, and its statement "
                               f"\"{statement_text(s)}\" doesn't fit your marks.")
            who = "Normal" if not m[s["speaker"]] else "a Mimic"
            truth = "false" if not m[s["speaker"]] else "true"
            return False, (f"You marked {s['speaker']} as {who}, but its statement "
                           f"\"{statement_text(s)}\" would be {truth}.")
    if answer != room["solution"]:
        return False, "This fits the clues, but it isn't the room's answer."
    return True, "Correct!"


def _check_answer_roles(room, answer, m):
    h = room["hints"]
    n = sum(m.values())
    if h.get("show_mimic_count"):
        lo, hi = count_range(room, h["mimic_count"])
        if not lo <= n <= hi:
            return False, (f"You marked {n} mimic(s), but the count says {h['mimic_count']}"
                           + (f" (so {lo} to {hi})." if lo != hi else "."))
    if not role_options(room, answer):
        return False, ("With your answer, the statements about truth-tellers and liars "
                       "can't all fit, whichever chests are special.")
    implied = roles_of(room, answer)
    for r, word in (("betrayer", "Betrayers"), ("confused", "Confused chests")):
        k = sum(v == r for v in implied.values())
        lo, hi = count_range(room, h["roles"][r])
        if not lo <= k <= hi:
            who = [c for c, v in sorted(implied.items()) if v == r]
            return False, (f"With your answer, {k} chest(s) would have to be {word}"
                           + (f" ({', '.join(who)})" if who else "")
                           + f", but the count says {h['roles'][r]}"
                           + (f" (so {lo} to {hi})." if lo != hi else "."))
    if answer != room["solution"]:
        return False, "This fits the clues, but it isn't the room's answer."
    return True, "Correct!"


def misread_types(room: dict, answer: dict) -> list[str]:
    """What a wrong answer most likely misread, for the Player Tracker: the statement
    types it breaks (plain rooms), or, with hidden roles, the types of the statements
    whose speaker's role it gets wrong, plus 'betrayer' / 'confused' for special chests
    it misses. Also 'hidden_count' when the count was hidden and the answer's number of
    mimics is wrong."""
    ids, cons = _constraints(room)
    m = {c: answer.get(c) == "mimic" for c in ids}
    out = set()
    if has_roles(room):
        mine, truth = roles_of(room, answer), room.get("roles") or {}
        for s in room["statements"]:
            sp = s["speaker"]
            if mine.get(sp) != truth.get(sp):
                out.add(s["type"])
                if truth.get(sp):
                    out.add(truth[sp])
    else:
        out = {s["type"] for vs, check, s in cons
               if s is not None and not check({v: m[v] for v in vs})}
    sol = room.get("solution", {})
    if (not room["hints"].get("show_mimic_count")
            and sum(m.values()) != sum(v == "mimic" for v in sol.values())):
        out.add("hidden_count")
    if room["hints"].get("slack") and out:
        out.add("fuzzy_counts")
    return sorted(out)


# --------------------------------------------------------------------------
# Single steps (the Solver Agent's tools are built from these)
# --------------------------------------------------------------------------

def _label(s) -> str:
    return f"{s['speaker']}'s statement" if s else "the mimic-count hint"


def one_step(room: dict, known: dict) -> dict:
    """ONE round of deductions from what is known ({chest: True if mimic}). Unlike
    solve_with_trace, it does not repeat or suppose anything: a caller has to add the
    new facts and call again. Returns new facts (with the clue each comes from) and the
    first contradiction, if any."""
    ids, cons = _constraints(room)
    new, contradiction = {}, None
    # counts first (as before), then statements
    for vs, check, s in sorted(cons, key=lambda con: con[2] is not None):
        if contradiction:
            break
        what = (f"{_label(s)} \"{statement_text(s)}\" can't fit" if s
                else "the counts can't be met" if has_roles(room)
                else f"the mimic count ({room['hints']['mimic_count']}) can't be met")
        if _fits(check, known, vs) is False:
            contradiction = s, what
            break
        forced, contra = _forced(check, known, vs)
        if contra:
            contradiction = s, what
            break
        for u, val in forced.items():
            if u not in new:
                new[u] = (val, s)
    return {"new": new, "contradiction": contradiction}


def _run_to_end(room: dict, known: dict):
    """Repeat one_step until nothing changes. Returns (known, contradiction clue or None)."""
    known = dict(known)
    while True:
        r = one_step(room, known)
        if r["contradiction"]:
            return known, r["contradiction"]
        if not r["new"]:
            return known, None
        known.update({c: v for c, (v, _) in r["new"].items()})


# --------------------------------------------------------------------------
# Hints: read the player's marks, never say a chest's kind outright
# --------------------------------------------------------------------------

def analyze_marks(room: dict, marks: dict) -> dict:
    """What the player's marks ({chest: "mimic" | "normal"}) say about their thinking.
    For the hint giver only: it includes which marks are wrong, which a hint must
    never reveal directly.
    status:
      mark_conflict - some mark is wrong; 'clue' is a statement (or the count) that
                      shows it, 'marks_involved' the marked chests that clue depends on
      next_step     - the marks are right so far; 'clue' settles 'settles' next
      try_supposing - nothing settles a chest directly; suppose 'chest' is 'suppose'
                      (the wrong kind) and 'clue' breaks
      complete      - every chest is marked correctly
    """
    ids, cons = _constraints(room)
    sol = {c: v == "mimic" for c, v in room["solution"].items()}
    m = {c: v == "mimic" for c, v in marks.items() if v in ("mimic", "normal") and c in sol}
    wrong = sorted(c for c in m if m[c] != sol[c])
    out = {"marks": {c: ("mimic" if v else "normal") for c, v in sorted(m.items())},
           "wrong_marks": wrong}

    def involved(s):
        if s is None:
            return sorted(m)
        return sorted(v for v in statement_vars(s, ids, {c["id"]: (c["row"], c["col"])
                                                         for c in room["chests"]}) if v in m)

    if wrong:
        # 1. a statement already broken by the marks alone (prefer one with a wrong mark)
        broken = [s for vs, check, s in cons if _fits(check, m, vs) is False]
        broken.sort(key=lambda s: not any(w in involved(s) for w in wrong))
        how = "direct"          # the marks alone break the clue
        if broken:
            clue = broken[0]
        else:
            # 2. follow the marks until something breaks
            _, contra = _run_to_end(room, m)
            how = "chain"       # following the marks leads to the clue breaking
            if contra:
                clue = contra[0]
            else:
                how = "suspect"     # nothing breaks yet; a clue about a wrong mark
                # 3. no contradiction yet: point at a clue about a wrongly marked chest
                pos = {c["id"]: (c["row"], c["col"]) for c in room["chests"]}
                about = [s for s in room["statements"]
                         if any(w in statement_vars(s, ids, pos) for w in wrong)]
                clue = about[0] if about else None
        return {**out, "status": "mark_conflict", "how": how, "clue": clue,
                "marks_involved": involved(clue)}

    if len(m) == len(ids):
        return {**out, "status": "complete"}

    step = one_step(room, m)["new"]
    known = dict(m)
    for _ in range(len(ids)):          # with roles, follow special flags to a chest fact
        if not step or any(not c.endswith("*") for c in step):
            break
        known.update({c: v for c, (v, _) in step.items()})
        step = one_step(room, known)["new"]
    step = {c: f for c, f in step.items() if not c.endswith("*")}
    if step:
        # prefer a deduction that uses the player's marks, then one from a statement
        def rank(item):
            c, (v, s) = item
            return (not (s is not None and involved(s)), s is None)
        chest, (val, clue) = sorted(step.items(), key=rank)[0]
        return {**out, "status": "next_step", "clue": clue, "settles": chest,
                "kind": "mimic" if val else "normal", "marks_involved": involved(clue)}

    # stuck: suppose the wrong kind for a chest and show where it breaks
    unknown = [c for c in ids if c not in m]
    chest = max(unknown, key=lambda v: sum(v in vs for vs, _, _ in cons))
    wrong_kind = not sol[chest]
    _, contra = _run_to_end(room, {**m, chest: wrong_kind})
    return {**out, "status": "try_supposing", "chest": chest,
            "suppose": "mimic" if wrong_kind else "normal",
            "clue": contra[0] if contra else None}


def _kind(k: str) -> str:
    return "a Mimic" if k == "mimic" else "Normal"


def _marks_text(chests: list, marks: dict) -> str:
    parts = [f"{c} as {_kind(marks[c])}" for c in chests if c in marks]
    return " and ".join(parts) if len(parts) < 3 else ", ".join(parts[:-1]) + ", and " + parts[-1]


def symbolic_hint(room: dict, marks: dict, number: int) -> str:
    """A hint built from analyze_marks with fixed wording. number 1 is subtle, number 2
    is more direct. Used without the Solver Agent and as its fallback."""
    a = analyze_marks(room, marks)
    clue = a.get("clue")
    who = clue["speaker"] if clue else None
    says = (f"{who} says \"{statement_text(clue)}\"" if clue else
            "Look at the counts." if has_roles(room) else "Look at the mimic count.")
    if a["status"] == "complete":
        return ("You've marked every chest. Check each statement against your marks, "
                "then type your answer.")
    if a["status"] == "mark_conflict":
        if number == 1:
            if clue:
                return f"Something in your marks doesn't fit. Take a close look at {who}'s statement."
            if a["how"] == "direct":
                return "Something in your marks doesn't fit. Count them against the mimic count."
            return ("Something in your marks doesn't fit. Follow them through the clues and "
                    "keep an eye on the mimic count.")
        inv = a["marks_involved"]
        if not clue:
            if a["how"] == "direct":
                return ("You've marked a different number of mimics than the mimic count "
                        "allows. One of your marks needs another look.")
            if a["how"] == "suspect":
                return ("Your marks can't all be right. Try following each one through the "
                        "clues and see which one leads somewhere that doesn't fit.")
            return ("Follow your marks through the clues one at a time: the mimic count "
                    "stops adding up. One of your marks needs another look.")
        if a["how"] == "direct":
            return (f"{says} With {_marks_text(inv, a['marks'])}, that statement can't fit, "
                    f"whichever kind {who} is. One of those marks needs another look."
                    if who not in inv else
                    f"{says} With {_marks_text(inv, a['marks'])}, that statement doesn't fit. "
                    "One of those marks needs another look.")
        if a["how"] == "chain":
            return (f"Follow your marks through the clues one at a time: you'll reach {who}'s "
                    f"statement, \"{statement_text(clue)}\", and it stops fitting. One of your "
                    "marks needs another look.")
        return (f"{says} Work out what that would mean if all your marks were right: "
                "something won't add up.")
    if a["status"] == "next_step":
        inv = a["marks_involved"]
        if number == 1:
            if clue is None:
                return "Look at the mimic count and how many chests are left."
            return (f"Look at {who}'s statement"
                    + (f", together with your marks on {' and '.join(inv)}." if inv else "."))
        lead = f"With {_marks_text(inv, a['marks'])}, " if inv else ""
        if clue is None:
            return (f"{lead}the mimic count settles whether {a['settles']} is a mimic. "
                    "Count what's left.")
        return (f"{says} {lead}that settles whether {a['settles']} is a mimic: "
                f"try each kind for {who} and see which one fits.")
    # try_supposing
    if number == 1:
        return (f"No clue settles a chest on its own yet. Try supposing something about "
                f"{a['chest']} and follow it through the statements.")
    return (f"Suppose {a['chest']} is {_kind(a['suppose'])}. "
            + (f"Follow that through to {who}'s statement and see whether it still holds up."
               if clue else "Follow it through and see whether every statement still fits."))


_KIND_WORDS = r"(mimic|mimics|normal|betrayer|confused)"
_SAFE_BEFORE = ("whether", "suppose", "supposing", "assume", "assuming", "if ", "marked",
                "marking", "as ", "imagine", "say ")


def names_a_kind(text: str, room: dict) -> list[str]:
    """Phrases in a hint that state a chest's kind outright ("B is a mimic", "C must be
    Normal"). Quoted statements, suppositions ("Suppose B is Normal") and questions
    ("whether B is a mimic") are allowed. Returns the offending phrases."""
    import re
    ids = [c["id"] for c in room["chests"]]
    plain = re.sub(r"\"[^\"]*\"|“[^”]*”", "\"\"", text)          # drop quoted statements
    pattern = re.compile(
        rf"\b(?:chest\s+)?([{''.join(ids)}])\b\s+(?:is|are|must be|has to be|should be|"
        rf"has got to be|can only be|is definitely|is actually|isn't|is not|can't be|"
        rf"cannot be|must not be)\s+(?:a\s+|an\s+)?{_KIND_WORDS}\b", re.I)
    bad = []
    for match in pattern.finditer(plain):
        before = plain[max(0, match.start() - 14):match.start()].lower()
        if not any(w in before for w in _SAFE_BEFORE):
            bad.append(match.group(0))
    bad += re.findall(rf"\bthe\s+mimics?\s+(?:is|are)\s+(?:chests?\s+)?[{''.join(ids)}]\b",
                      plain, re.I)
    return bad
