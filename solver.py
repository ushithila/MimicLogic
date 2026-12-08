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

from puzzle import grid_of, statement_text, statement_truth, statement_vars, statement_fits


def _constraints(room: dict):
    """Turn a room into (variables, [constraint(vars, check)])."""
    ids = [c["id"] for c in room["chests"]]
    pos = {c["id"]: (c["row"], c["col"]) for c in room["chests"]}
    grid = grid_of(room)
    cons = []
    for s in room["statements"]:
        def check(m, s=s):  # a statement is true exactly when its speaker is Normal
            return statement_fits(s, m, pos, grid)
        cons.append((statement_vars(s, ids, pos), check, s))
    h = room.get("hints", {})
    if h.get("show_mimic_count"):
        k = h["mimic_count"]
        cons.append((ids, lambda m, k=k: sum(m.values()) == k, None))
    return ids, cons


def solve_all(room: dict, limit: int | None = None) -> list[dict]:
    """Brute force: every assignment that fits. Ground truth for testing."""
    ids, cons = _constraints(room)
    out = []
    for bits in itertools.product((False, True), repeat=len(ids)):
        m = dict(zip(ids, bits))
        if all(check(m) for _, check, _ in cons):
            out.append({c: ("mimic" if v else "normal") for c, v in m.items()})
            if limit and len(out) >= limit:
                break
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
    
    seed = {}
    for s in room["statements"]:
        if s.get("role"):
            seed[s["speaker"]] = s["role"] == "betrayer"      # betrayer = Mimic, confused = Normal
            trace.append(f"{s['speaker']} is tagged {s['role'].title()}, so it is {kind(seed[s['speaker']])}.")

    def label(s):
        return f"{s['speaker']}'s statement" if s else "the mimic-count hint"

    def consistent(assign):
        for vs, check, _ in cons:
            if all(v in assign for v in vs) and not check({v: assign[v] for v in vs}):
                return False
        return True

    def propagate(assign, depth):
        """Repeatedly apply constraints with exactly one unknown chest."""
        changed = True
        while changed:
            changed = False
            # mimic-count hint: once the count is reached (or every unknown
            # chest is needed to reach it), the rest follow at once
            h = room.get("hints", {})
            if h.get("show_mimic_count"):
                k = h["mimic_count"]
                found = sum(assign.get(v, False) for v in ids)
                unknown = [v for v in ids if v not in assign]
                if found > k or found + len(unknown) < k:
                    trace.append("  " * depth + "Contradiction in the mimic-count hint.")
                    return False
                if unknown and (found == k or found + len(unknown) == k):
                    val = found < k
                    for v in unknown:
                        assign[v] = val
                    trace.append("  " * depth + f"From the mimic-count hint: "
                                 f"{', '.join(unknown)} {'is' if len(unknown) == 1 else 'are'} "
                                 f"{'Mimic' if val else 'Normal'}{'s' if val and len(unknown) > 1 else ''}"
                                 ".")
                    changed = True
            for vs, check, s in cons:
                unknown = [v for v in vs if v not in assign]
                if len(unknown) != 1:
                    continue
                u = unknown[0]
                ok = [val for val in (False, True)
                      if check({**{v: assign[v] for v in vs if v in assign}, u: val})]
                if not ok:
                    trace.append("  " * depth + f"Contradiction in {label(s)}.")
                    return False
                if len(ok) == 1:
                    assign[u] = ok[0]
                    trace.append("  " * depth + f"From {label(s)}: {u} is {kind(ok[0])}.")
                    changed = True
            if not consistent(assign):
                trace.append("  " * depth + "Contradiction.")
                return False
        return True

    def search(assign, depth):
        stats["nodes"] += 1
        if not propagate(assign, depth):
            return
        unknown = [v for v in ids if v not in assign]
        if not unknown:
            solutions.append({c: ("mimic" if v else "normal") for c, v in assign.items()})
            trace.append("  " * depth + "Everything fits.")
            return
        # split on the chest that appears in the most constraints
        u = max(unknown, key=lambda v: sum(v in vs for vs, _, _ in cons))
        stats["case_splits"] += 1
        stats["max_depth"] = max(stats["max_depth"], depth + 1)  # nested assumptions
        for val in (True, False):
            trace.append("  " * depth + f"Assume {u} is {kind(val)}:")
            search(dict(assign) | {u: val}, depth + 1)
            if len(solutions) > 1:
                return

    search(dict(seed), 0)
    return {"solutions": solutions, "trace": trace, **stats}


def check_answer(room: dict, answer: dict) -> tuple[bool, str]:
    """Is a player's answer right? If not, name the first rule it breaks."""
    ids, cons = _constraints(room)
    m = {c: answer.get(c) == "mimic" for c in ids}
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


def misread_types(room: dict, answer: dict) -> list[str]:
    """The statement types a wrong answer breaks: the statements that can't fit the
    player's answer, so the ones they most likely misread. Used by the Player Tracker
    to find the types a player finds hard."""
    ids, cons = _constraints(room)
    m = {c: answer.get(c) == "mimic" for c in ids}
    return sorted({s["type"] for vs, check, s in cons
                   if s is not None and not check({v: m[v] for v in vs})})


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
    h = room.get("hints", {})
    if h.get("show_mimic_count"):
        k = h["mimic_count"]
        found = sum(known.get(v, False) for v in ids)
        unknown = [v for v in ids if v not in known]
        if found > k or found + len(unknown) < k:
            contradiction = None, f"the mimic count ({k}) can't be met"
        elif unknown and (found == k or found + len(unknown) == k):
            for v in unknown:
                new[v] = (found < k, None)
    for vs, check, s in cons:
        if s is None or contradiction:
            continue
        unknown = [v for v in vs if v not in known]
        if not unknown:
            if not check({v: known[v] for v in vs}):
                contradiction = s, f"{_label(s)} \"{statement_text(s)}\" can't fit"
        elif len(unknown) == 1:
            u = unknown[0]
            ok = [val for val in (False, True)
                  if check({**{v: known[v] for v in vs if v in known}, u: val})]
            if not ok:
                contradiction = s, f"{_label(s)} \"{statement_text(s)}\" can't fit"
            elif len(ok) == 1 and u not in new:
                new[u] = (ok[0], s)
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
        broken = [s for vs, check, s in cons if all(v in m for v in vs)
                  and not check({v: m[v] for v in vs})]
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
    says = f"{who} says \"{statement_text(clue)}\"" if clue else "Look at the mimic count."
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


_KIND_WORDS = r"(mimic|mimics|normal)"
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
