"""
Mimic Logic - core puzzle model and rules: statement types, what each statement means,
design checks (giveaways, duplicates), and the text renderer. The solvers live in
solver.py.

Shared by the generators, the solver agent and the game screen.
Basic rules only: Normal chests tell the truth, Mimics lie.

A room follows the format in the team's Demo Plan:
{
  "id": ..., "grid": {"rows", "cols"},
  "chests": [{"id", "row", "col"}],
  "statements": [{"speaker", "type", "targets", "phrase"?}],
  "hints": {"mimic_count", "show_mimic_count"},
  "solution": {chest_id: "normal" | "mimic"},
  "rules_version": RULES_VERSION,
  "meta": {...}
}
"""

from __future__ import annotations

import itertools
import secrets
import time
from typing import Callable

# Bump this whenever a rule changes what a statement means. Rooms saved under an
# older version (e.g. in the room bank) are discarded instead of being shown.
#   1: first version
#   2: "diagonal" means a complete edge-to-edge diagonal; no giveaway or duplicate statements
RULES_VERSION = 5
#   5: hidden Betrayer/Confused roles with counts; five new statement types


def make_room_id(level: int | None = None) -> str:
    """A unique room id, e.g. 'L2-20261104-130712-a3f9c1' (level, time built, random)."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    prefix = f"L{level}-" if level else ""
    return f"{prefix}{stamp}-{secrets.token_hex(3)}"

# FOR EXPERIENCE TRACKING (counts condition in a room)
def room_skills(room: dict) -> dict:
    """How much of each condition a room has: statements per type (the trap says
    nothing, so it doesn't count), plus the extra skills: a hidden mimic count and
    each Betrayer or Confused chest."""
    out = {}
    for s in room["statements"]:
        if not is_trap(s):
            out[s["type"]] = out.get(s["type"], 0) + 1
    if not room["hints"].get("show_mimic_count"):
        out["hidden_count"] = 2                    # weighs like two statements
    for role in (room.get("roles") or {}).values():
        out[role] = out.get(role, 0) + 1.5
    if room["hints"].get("slack"):
        out["fuzzy_counts"] = 1.5
    return out

# --------------------------------------------------------------------------
# Rules and instructions shown with every room
# --------------------------------------------------------------------------

RULES = [
    "Every chest is either a Normal chest or a Mimic.",
    "Normal chests always tell the truth.",
    "Mimics always lie.",
    "Chests that say nothing could be either kind.",
    "'Next to' means directly left, right, above or below (not diagonal).",
    "When a chest says 'I' or 'me', it means itself.",
    "Every room has exactly one solution.",
]

# Exact meaning of each pattern statement, shown with the rules.
PATTERN_RULES = [
    "Same row / same column: there are at least 2 mimics, all in one row (or column). "
    "Gaps between them are fine.",
    "Diagonal: the mimics fill one complete diagonal, corner to corner or edge to edge "
    "(at least 2 chests long), and there are no other mimics.",
    "L shape: exactly 3 mimics, filling 3 of the 4 cells of a 2x2 square.",
    "No two mimics next to each other: no mimic is directly left, right, above or below "
    "another mimic.",
]

# Special chests (Betrayer / Confused). They are NOT marked: the room only says how
# many there are, and every count may be off by 1.
ROLE_RULES = [
    "Some rooms have special chests. Nothing marks them; the room only gives counts.",
    "A Betrayer is a Mimic that tells the truth. It counts as a mimic: don't open it.",
    "A Confused chest is Normal (safe to open) but lies.",
    "Silent chests are never special: they are Normal or Mimic.",
    "The Mimics count includes Betrayers.",
    "When a room says \"each may be off by 1\", every count is right or 1 too high or too low.",
    "A truth-teller is a Normal chest or a Betrayer; a liar is a Mimic or a Confused chest.",
]
ROLES = ("betrayer", "confused")

INSTRUCTIONS = [
    "Read every chest's statement.",
    "Use the rules to work out which chests must be Mimics.",
    "Mark each chest as Normal or Mimic.",
    "Submit your answer. Open only the Normal chests to claim the loot!",
]

# --------------------------------------------------------------------------
# Patterns (statement type "pattern"); each takes the set of mimic
# positions {(row, col)} and the grid size (rows, cols), and returns True/False.
# --------------------------------------------------------------------------

def _same_row(cells, grid):
    return len(cells) >= 2 and len({r for r, _ in cells}) == 1


def _same_col(cells, grid):
    return len(cells) >= 2 and len({c for _, c in cells}) == 1


def _l_shape(cells, grid):
    """Exactly 3 mimics filling 3 cells of a 2x2 block (any rotation)."""
    if len(cells) != 3:
        return False
    rows = {r for r, _ in cells}
    cols = {c for _, c in cells}
    return (len(rows) == 2 and len(cols) == 2
            and max(rows) - min(rows) == 1 and max(cols) - min(cols) == 1)


def full_diagonals(grid) -> list[set]:
    """Every complete diagonal of the grid (edge to edge, 2+ cells), both directions."""
    rows, cols = grid
    lines = []
    for k in range(-(cols - 1), rows):             # down-right: row - col == k
        lines.append({(r, r - k) for r in range(rows) if 0 <= r - k < cols})
    for k in range(rows + cols - 1):               # down-left: row + col == k
        lines.append({(r, k - r) for r in range(rows) if 0 <= k - r < cols})
    return [d for d in lines if len(d) >= 2]


def _diagonal(cells, grid):
    """The mimics fill one complete diagonal (edge to edge, 2+ long) and nothing else.
    A diagonal with an empty grid cell can never be filled, so it never counts."""
    return any(set(cells) == d for d in full_diagonals(grid))


def _none_adjacent(cells, grid):
    return all(abs(r1 - r2) + abs(c1 - c2) != 1
               for (r1, c1), (r2, c2) in itertools.combinations(cells, 2))


PATTERNS: dict[str, tuple[Callable, str]] = {
    "same_row":     (_same_row,      "All the mimics are in the same row."),
    "same_col":     (_same_col,      "All the mimics are in the same column."),
    "l_shape":      (_l_shape,       "The mimics form an L shape."),
    "diagonal":     (_diagonal,      "The mimics fill a diagonal line."),
    "none_adjacent": (_none_adjacent, "No two mimics are next to each other."),
}

# --------------------------------------------------------------------------
# Statement types
# --------------------------------------------------------------------------

STATEMENT_TYPES = ["is_mimic", "not_mimic", "either_one", "if_then", "same_kind",
                   "next_to", "pattern",
                   # from the Knights and Knaves dataset analysis (analysis/kk_analysis.py)
                   "both", "neither", "at_least_one", "not_both", "x_not_y",
                   # only in rooms with special chests: about honesty, not kind
                   "truth_teller", "liar"]
NEW_TYPES = ["both", "neither", "at_least_one", "not_both", "x_not_y"]
HONESTY_TYPES = ["truth_teller", "liar"]   # "Chest X is a truth-teller." / "... a liar."

# How many chest targets each type takes (pattern takes a shape name instead).
ARITY = {"is_mimic": 1, "not_mimic": 1, "either_one": 2,
         "if_then": 2, "same_kind": 2, "next_to": 1, "pattern": 0,
         "both": 2, "neither": 2, "at_least_one": 2, "not_both": 2, "x_not_y": 2,
         "truth_teller": 1, "liar": 1}

# A chest may name itself in these types ("Chest B and I are the same kind",
# "I am next to a mimic"). "I am a mimic" is impossible for Normal and Mimic chests,
# so is_mimic never targets the speaker; "I am not a mimic" is the trap below.
SELF_TYPES = {"if_then", "next_to"}
# Chests can only name themselves where it makes a real clue. "Exactly one of Chest C and
# me is a mimic" always means C is a mimic, and "Chest C and I are the same kind" always
# means C is Normal, whichever kind the speaker is, so those are never used.

# New clue types announced to the player when a level is first reached:
# (text, the logic switch it depends on, or None). Switched-off items aren't announced.
LEVEL_UNLOCKS = {
    2: [("Exactly one of ... is a mimic", "either_one"),
        ("... are the same kind", "same_kind")],
    3: [("If ... is a mimic, then ... is a mimic", "if_then"),
        ("... is next to a mimic", "next_to"),
        ("Chests can talk about themselves (\"If I am a mimic, then Chest B is a mimic\")",
         "self"),
        ("Quiet rooms: sometimes only two chests speak", "quiet")],
    4: [("Patterns (rows, columns, diagonals, L shapes, no two side by side)", "pattern")],
}
# Skills unlocked by the Player Tracker (rating or skill bars), announced when first reached.
SKILL_UNLOCKS = {
    "both": "\"Chest X and Chest Y are both mimics\"",
    "neither": "\"Neither Chest X nor Chest Y is a mimic\"",
    "at_least_one": "\"At least one of Chest X and Chest Y is a mimic\"",
    "not_both": "\"Chest X and Chest Y are not both mimics\"",
    "x_not_y": "\"Chest X is a mimic, but Chest Y is not\"",
    "hidden_count": "Sometimes the mimic count is hidden",
    "betrayer": "Betrayers: Mimics that tell the truth (unmarked; the room gives a count)",
    "confused": "Confused chests: Normal chests that lie (unmarked; the room gives a count)",
    "fuzzy_counts": "Counts that may be off by 1 in rooms with special chests",
    "truth_teller": "\"Chest X is a truth-teller\" (a Normal chest or a Betrayer)",
    "liar": "\"Chest X is a liar\" (a Mimic or a Confused chest)",
}

DIRECTIONS = {(0, 1): "right", (0, -1): "left", (1, 0): "below", (-1, 0): "above"}
DIRECTION_WORDS = {"right": "the chest to my right", "left": "the chest to my left",
                   "below": "the chest below me", "above": "the chest above me"}


def pick_layout(rows: int, cols: int, n: int, rng, varied: bool = True) -> list:
    """Cells for n chests, in reading order (so letters run left to right, top to
    bottom). varied=True picks random cells, so rooms get different shapes: gaps,
    corners, checkerboards. varied=False fills cells in order (the old behaviour)."""
    cells = [(r, c) for r in range(rows) for c in range(cols)]
    return sorted(rng.sample(cells, n)) if varied else cells[:n]


def grid_of(room: dict) -> tuple[int, int]:
    return room["grid"]["rows"], room["grid"]["cols"]


def statement_truth(stmt: dict, is_mimic: dict, pos: dict, grid=None, special=None) -> bool:
    """Is this statement true, given is_mimic {chest_id: bool}?
    grid = (rows, cols); needed by the diagonal pattern (inferred from pos if omitted).
    special {chest_id: bool}: which chests are Betrayer/Confused (for truth_teller / liar;
    a truth-teller is a Normal or a Betrayer, a liar a Mimic or a Confused chest)."""
    t, tg = stmt["type"], stmt["targets"]
    if t in ("truth_teller", "liar"):
        honest = (not is_mimic[tg[0]]) != bool((special or {}).get(tg[0]))
        return honest if t == "truth_teller" else not honest
    if t == "is_mimic":
        return is_mimic[tg[0]]
    if t == "not_mimic":
        return not is_mimic[tg[0]]
    if t == "either_one":
        return is_mimic[tg[0]] != is_mimic[tg[1]]
    if t == "if_then":
        return (not is_mimic[tg[0]]) or is_mimic[tg[1]]
    if t == "same_kind":
        return is_mimic[tg[0]] == is_mimic[tg[1]]
    if t == "next_to":
        return any(is_mimic[n] for n in neighbours(tg[0], pos))
    if t == "both":
        return is_mimic[tg[0]] and is_mimic[tg[1]]
    if t == "neither":
        return not is_mimic[tg[0]] and not is_mimic[tg[1]]
    if t == "at_least_one":
        return is_mimic[tg[0]] or is_mimic[tg[1]]
    if t == "not_both":
        return not (is_mimic[tg[0]] and is_mimic[tg[1]])
    if t == "x_not_y":
        return is_mimic[tg[0]] and not is_mimic[tg[1]]
    if t == "pattern":
        cells = {pos[c] for c, m in is_mimic.items() if m}
        if grid is None:
            grid = (max(r for r, _ in pos.values()) + 1, max(c for _, c in pos.values()) + 1)
        return PATTERNS[tg[0]][0](cells, grid)
    raise ValueError(f"unknown statement type {t}")


def neighbours(chest: str, pos: dict) -> list:
    """Chests directly left, right, above or below this one."""
    r, c = pos[chest]
    at = {p: i for i, p in pos.items()}
    return [at[(r + dr, c + dc)] for dr, dc in DIRECTIONS if (r + dr, c + dc) in at]


def statement_vars(stmt: dict, chest_ids: list, pos: dict | None = None) -> list:
    """Chests whose type this statement's truth depends on (speaker included)."""
    if stmt["type"] == "pattern" or (stmt["type"] == "next_to" and pos is None):
        return list(chest_ids)
    if stmt["type"] == "next_to":
        return list(dict.fromkeys([stmt["speaker"]] + neighbours(stmt["targets"][0], pos)))
    return list(dict.fromkeys([stmt["speaker"]] + list(stmt["targets"])))


def is_trap(stmt: dict) -> bool:
    """'I am not a mimic': any chest can say it, so it tells the player nothing.
    Used now and then in place of a silent chest, to tempt players."""
    return stmt["type"] == "not_mimic" and stmt["targets"] == [stmt["speaker"]]


def count_silent(room: dict) -> int:
    """Chests that give no clue: silent ones plus 'I am not a mimic' traps."""
    clues = {s["speaker"] for s in room["statements"] if not is_trap(s)}
    return len(room["chests"]) - len(clues)


def statement_text(stmt: dict) -> str:
    """Readable wording, e.g. 'The chest to my right is a mimic.', 'Chest B and I are
    the same kind.'"""
    t, tg, phrase, me = stmt["type"], stmt["targets"], stmt.get("phrase"), stmt["speaker"]

    def name(i):
        if i == 0 and phrase and ARITY[t] == 1:
            return DIRECTION_WORDS[phrase]
        return f"Chest {tg[i]}"

    def cap(s):
        return s[0].upper() + s[1:]

    if t == "is_mimic":
        return cap(f"{name(0)} is a mimic.")
    if t == "truth_teller":
        return cap(f"{name(0)} is a truth-teller.")
    if t == "liar":
        return cap(f"{name(0)} is a liar.")
    if t == "not_mimic":
        return "I am not a mimic." if tg[0] == me else cap(f"{name(0)} is not a mimic.")
    if t == "next_to":
        return "I am next to a mimic." if tg[0] == me else cap(f"{name(0)} is next to a mimic.")
    if me in tg:                                    # two-target statements about the speaker
        other = f"Chest {tg[1] if tg[0] == me else tg[0]}"
        if t == "either_one":
            return f"Exactly one of {other} and me is a mimic."
        if t == "same_kind":
            return f"{other} and I are the same kind."
        if t == "if_then":
            return (f"If I am a mimic, then {other} is a mimic." if tg[0] == me
                    else f"If {other} is a mimic, then I am a mimic.")
    if t == "either_one":
        return f"Exactly one of Chest {tg[0]} and Chest {tg[1]} is a mimic."
    if t == "if_then":
        return f"If Chest {tg[0]} is a mimic, then Chest {tg[1]} is a mimic."
    if t == "same_kind":
        return f"Chest {tg[0]} and Chest {tg[1]} are the same kind."
    if t == "both":
        return f"Chest {tg[0]} and Chest {tg[1]} are both mimics."
    if t == "neither":
        return f"Neither Chest {tg[0]} nor Chest {tg[1]} is a mimic."
    if t == "at_least_one":
        return f"At least one of Chest {tg[0]} and Chest {tg[1]} is a mimic."
    if t == "not_both":
        return f"Chest {tg[0]} and Chest {tg[1]} are not both mimics."
    if t == "x_not_y":
        return f"Chest {tg[0]} is a mimic, but Chest {tg[1]} is not."
    if t == "pattern":
        return PATTERNS[tg[0]][1]
    raise ValueError(t)


# --------------------------------------------------------------------------
# Statement quality: duplicates and giveaways
# --------------------------------------------------------------------------

SYMMETRIC = {"either_one", "same_kind", "both", "neither", "at_least_one", "not_both"}


def statement_key(stmt: dict) -> tuple:
    """What a statement says, ignoring who says it ('A and B' == 'B and A').
    A chest naming itself ('I', 'me') is stored by its id, so 'B and I are the same
    kind' said by A equals 'A and B are the same kind' said by anyone. One-chest
    statements about the speaker ('I am next to a mimic') are kept apart."""
    if stmt["targets"] == [stmt["speaker"]]:     # 'I am ...' differs from 'Chest B is ...'
        return (stmt["type"], "self", stmt["speaker"])
    tg = sorted(stmt["targets"]) if stmt["type"] in SYMMETRIC else list(stmt["targets"])
    return (stmt["type"], tuple(tg))

# For confused + betrayed roles

def statement_fits(stmt, is_mimic, pos, grid=None, role=None, special=None):
    """Does what the speaker says fit its kind? Normal tells the truth, a Mimic lies;
    a Betrayer is a Mimic that tells the truth; a Confused chest is Normal but lies.
    role: the speaker's hidden role ("betrayer" / "confused"), or None."""
    mimic = is_mimic[stmt["speaker"]]
    truth = statement_truth(stmt, is_mimic, pos, grid, special)
    if role == "betrayer":
        return mimic and truth
    if role == "confused":
        return not mimic and not truth
    return truth == (not mimic)


def speaker_role(stmt, is_mimic, pos, grid=None, special=None):
    """Once every chest's kind is known, a speaker's role follows from its statement:
    None (plain Normal or Mimic), "betrayer" (a Mimic telling the truth) or "confused"
    (a Normal chest lying)."""
    mimic = is_mimic[stmt["speaker"]]
    truth = statement_truth(stmt, is_mimic, pos, grid, special)
    if truth == (not mimic):
        return None
    return "betrayer" if mimic else "confused"


def has_roles(room: dict) -> bool:
    """A room with Betrayer/Confused counts (and slack on every count)."""
    return bool(room.get("hints", {}).get("roles"))


def count_range(room: dict, shown: int) -> tuple[int, int]:
    """The true value a shown count allows: exact, or +-1 in a room with roles."""
    slack = room.get("hints", {}).get("slack", 0)
    return max(0, shown - slack), shown + slack

def giveaway_reveals(stmt: dict, room: dict) -> list[str]:
    """The chests a statement settles on its own (with the mimic-count hint), whichever
    kind its speaker is. Empty if it settles nothing, which is what a clue should do.
    Examples of giveaways:
    - its truth is fixed by the count alone ('The mimics fill a diagonal line' with
      1 mimic is always false, so the speaker is obviously a Mimic);
    - only one kind of speaker can say it ('If Chest B is a mimic, then I am a mimic'
      can only come from a Normal chest);
    - it settles another chest either way ('Exactly one of Chest C and me is a mimic':
      a Normal speaker means C is the mimic, and a Mimic speaker means both are, so C
      is a mimic whatever the speaker is).
    'I am not a mimic' (the trap) is never a giveaway: any chest can say it.
    In rooms with special chests the same holds, with Betrayers and Confused chests as
    possible speakers when the counts allow them."""
    if is_trap(stmt):
        return []
    h = room.get("hints", {})
    roles = h.get("roles") or {}
    if roles and stmt["type"] in HONESTY_TYPES:
        return []                       # these depend on hidden roles, not on kinds alone
    # In a room with special chests, a speaker may also be a Betrayer (a Mimic telling the
    # truth) or Confused (a Normal chest lying), but only if the counts allow one at all.
    # With "Betrayers: 0", a statement that is always true can only come from an honest
    # Normal chest, so it still gives the speaker away.
    betrayer_ok = bool(roles) and count_range(room, roles.get("betrayer", 0))[1] > 0
    confused_ok = bool(roles) and count_range(room, roles.get("confused", 0))[1] > 0
    ids = [c["id"] for c in room["chests"]]
    pos = {c["id"]: (c["row"], c["col"]) for c in room["chests"]}
    grid = grid_of(room)
    if h.get("show_mimic_count"):
        lo, hi = count_range(room, h["mimic_count"]) if roles else (h["mimic_count"],) * 2
        sets = (combo for k in range(lo, min(hi, len(ids)) + 1)
                for combo in itertools.combinations(ids, k))
    else:
        sets = (combo for k in range(1, len(ids) + 1)
                for combo in itertools.combinations(ids, k))
    sp = stmt["speaker"]
    named = list(dict.fromkeys([sp] + [t for t in stmt["targets"] if t in pos]))
    seen = {c: set() for c in named}           # kinds each named chest can be
    truths = set()
    for mimics in sets:
        m = {c: c in mimics for c in ids}
        truth = statement_truth(stmt, m, pos, grid)
        truths.add(truth)
        if (truth == (not m[sp])            # this arrangement lets the speaker say it
                or (betrayer_ok and m[sp] and truth)
                or (confused_ok and not m[sp] and not truth)):
            for c in named:
                seen[c].add(m[c])
        if len(truths) == 2 and all(len(v) == 2 for v in seen.values()):
            return []
    if len(truths) < 2 and not roles:
        return [sp]
    return [c for c in named if len(seen[c]) < 2]


def is_giveaway(stmt: dict, room: dict) -> bool:
    """True if the statement settles some chest on its own (see giveaway_reveals)."""
    return bool(giveaway_reveals(stmt, room))


def design_problems(room: dict) -> list[str]:
    """Statements that make a room worse without making it wrong."""
    problems, said, words = [], {}, {}
    for s in room["statements"]:
        key, text = statement_key(s), statement_text(s)
        if key in said:
            problems.append(f"{s['speaker']} and {said[key]} make the same statement "
                            f"(\"{text}\").")
        elif text in words and not is_trap(s):
            # same words, different meaning ("I am next to a mimic" from two chests):
            # it reads like a repeat, so avoid it
            problems.append(f"{s['speaker']} and {words[text]} say the same words "
                            f"(\"{text}\"), which reads like a repeat.")
        said.setdefault(key, s["speaker"])
        words.setdefault(text, s["speaker"])
        revealed = giveaway_reveals(s, room)
        if revealed:
            problems.append(f"{s['speaker']}'s statement \"{statement_text(s)}\" settles "
                            f"whether {' and '.join(revealed)} "
                            f"{'is a mimic' if len(revealed) == 1 else 'are mimics'} on its "
                            "own, whichever kind the speaker is, which gives the answer away.")
    if sum(is_trap(s) for s in room["statements"]) > 1:
        problems.append("More than one chest says \"I am not a mimic.\" Use the trap at most once.")
    return problems


HIDDEN_COUNT_LINES = [
    "The mimics have aggressively taken over the hint system to hide their numbers.",
    "The mimics chewed up the hint board. You're on your own.",
    "Someone (something?) has scratched out the mimic count.",
    "The mimic count was here. It has been eaten.",
]


def mimic_label(room: dict) -> str:
    """The count line shown above the grid."""
    h = room.get("hints", {})
    if h.get("show_mimic_count"):
        text = f"Mimics: {h['mimic_count']}"
    else:
        text = "Mimics: ???"
    if h.get("roles"):
        text += f"   Betrayers: {h['roles']['betrayer']}   Confused: {h['roles']['confused']}"
        if h.get("slack"):
            text += "   (each may be off by 1)"
    if not h.get("show_mimic_count"):
        line = HIDDEN_COUNT_LINES[sum(map(ord, str(room.get("id", "")))) % len(HIDDEN_COUNT_LINES)]
        text += f"\n({line})"
    return text


def rules_text(show_patterns: bool = True, show_roles: bool = False) -> list[str]:
    """The rules shown to players. Pattern definitions only once patterns are unlocked."""
    lines = ["RULES"] + [f"  - {r}" for r in RULES]
    if show_patterns:
        lines += ["", "PATTERNS"] + [f"  - {r}" for r in PATTERN_RULES]
    if show_roles:
        lines += ["", "SPECIAL CHESTS"] + [f"  - {r}" for r in ROLE_RULES]
    lines += ["", "HOW TO PLAY"] + [f"  {i}. {s}" for i, s in enumerate(INSTRUCTIONS, 1)]
    return lines


def render(room: dict, show_rules: bool = True, title: str | None = None) -> str:
    """Plain-text view of a room for the terminal.
    show_rules: include the rules first. title: header line (default 'ROOM <id>')."""
    rows, cols = room["grid"]["rows"], room["grid"]["cols"]
    at = {(c["row"], c["col"]): c["id"] for c in room["chests"]}
    show_roles = has_roles(room)
    lines = rules_text(show_roles=show_roles) + [""] if show_rules else []
    lines += [title or f"ROOM {room['id']}", mimic_label(room), ""]
    for r in range(rows):
        lines.append("    " + "   ".join(f"[{at[(r, c)]}]" if (r, c) in at else " . "
                                          for c in range(cols)))
    lines.append("")
    said = {s["speaker"]: s for s in room["statements"]}
    for c in room["chests"]:
        s = said.get(c["id"])
        lines.append(f"  {c['id']}: " + (f"\"{statement_text(s)}\"" if s else "(says nothing)"))
    return "\n".join(lines)
