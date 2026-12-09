"""
Mimic Logic - pull the logic types out of the Knights and Knaves dataset.

The dataset (K-and-K/knights-and-knaves on Hugging Face) stores every person's
statement as a logic tree, for example
    ('->', ('telling-truth', 0), ('lying', 1))     "If 0 is a knight, then 1 is a knave"
using only: telling-truth(k), lying(k), not, and, or, -> (if-then), <=> (if and only if).

This script reads every statement and sorts it by what it MEANS, not how it is written:
it works out the statement's truth table over the people it mentions, so equivalent
statements land together ("if A is a knight then B is a knight" is the same as "if B is
a knave then A is a knave"). Each meaning is then matched to Mimic Logic's statement types
(knight = Normal, knave = Mimic), or reported as NEW, with a suggested chest wording.

It also reports what our game would think of each statement: whether the speaker talks
about itself, and whether it would be a giveaway (settles a chest on its own, whichever
kind the speaker is).

Usage (on your own computer):
    pip install datasets                  # once, only for --download
    python kk_analysis.py --download      # fetch the test files into kk_data/
    python kk_analysis.py                 # analyse kk_data/*.jsonl
    python kk_analysis.py --dir other/ --csv shapes.csv

No other project files are needed.
"""

from __future__ import annotations

import argparse
import ast
import csv
import glob
import itertools
import json
import os
import re
from collections import Counter, defaultdict

# ---------------------------------------------------------------------------
# Reading the dataset
# ---------------------------------------------------------------------------

def download(folder: str):
    """Save the dataset's test (and train) splits as jsonl files in `folder`."""
    from datasets import load_dataset
    os.makedirs(folder, exist_ok=True)
    for subset in ("test", "train"):
        for n in range(2, 9):
            split = f"{n}ppl"
            try:
                data = load_dataset("K-and-K/knights-and-knaves", subset, split=split)
            except Exception as e:                      # a split may not exist
                print(f"  skipped {subset}/{split}: {e}")
                continue
            path = os.path.join(folder, f"{subset}_people{n}.jsonl")
            with open(path, "w") as f:
                for row in data:
                    f.write(json.dumps(row, default=str) + "\n")
            print(f"  saved {path} ({len(data)} puzzles)")


def to_tuple(x):
    """Lists from JSON -> tuples, so trees compare and hash."""
    return tuple(to_tuple(i) for i in x) if isinstance(x, list) else x


def read_puzzles(folder: str) -> list[dict]:
    puzzles = []
    for path in sorted(glob.glob(os.path.join(folder, "*.jsonl"))):
        subset = "train" if "train" in os.path.basename(path) else "test"
        with open(path) as f:
            for line in f:
                if not line.strip():
                    continue
                row = json.loads(line)
                st = row["statements"]
                st = ast.literal_eval(st) if isinstance(st, str) else to_tuple(st)
                puzzles.append({"subset": subset, "people": len(row.get("names") or st),
                                "statements": st, "solution": row.get("solution")})
    return puzzles


# ---------------------------------------------------------------------------
# Meaning of a statement: a truth table over "is a mimic" (knave) for each person
# ---------------------------------------------------------------------------

def people_in(tree) -> list[int]:
    """People mentioned, in order of first appearance."""
    out = []
    def walk(t):
        if t[0] in ("telling-truth", "lying"):
            if t[1] not in out:
                out.append(t[1])
        else:
            for child in t[1:]:
                walk(child)
    walk(tree)
    return out


def evaluate(tree, mimic: dict) -> bool:
    op = tree[0]
    if op == "telling-truth":                           # a knight tells the truth
        return not mimic.get(tree[1], False)            # (people the meaning doesn't
    if op == "lying":                                   #  depend on may be left out)
        return mimic.get(tree[1], False)
    vals = [evaluate(c, mimic) for c in tree[1:]]
    if op == "not":
        return not vals[0]
    if op == "and":
        return all(vals)
    if op == "or":
        return any(vals)
    if op == "->":
        return (not vals[0]) or vals[1]
    if op == "<=>":
        return vals[0] == vals[1]
    raise ValueError(f"unknown operator {op!r}")


def truth_table(tree, people) -> tuple:
    """The statement's truth value for every mimic/normal combination of `people`."""
    return tuple(evaluate(tree, dict(zip(people, bits)))
                 for bits in itertools.product((False, True), repeat=len(people)))


def reduce(tree):
    """Drop people the statement doesn't really depend on (e.g. 'A is a knight or A is
    a knave' depends on nobody). Returns (people, truth table)."""
    people = people_in(tree)
    table = truth_table(tree, people)
    changed = True
    while changed:
        changed = False
        for p in people:
            rest = [q for q in people if q != p]
            ok = True
            for bits in itertools.product((False, True), repeat=len(rest)):
                base = dict(zip(rest, bits))
                if evaluate(tree, {**base, p: False}) != evaluate(tree, {**base, p: True}):
                    ok = False
                    break
            if ok:
                people = rest
                table = truth_table(tree, people)
                changed = True
                break
    return people, table


def canonical(table: tuple, n: int):
    """The same meaning under any naming of the people: the smallest table over all
    orderings, and the ordering that gives it."""
    best = None
    for perm in itertools.permutations(range(n)):
        t = tuple(table[sum(bits[perm[i]] << (n - 1 - i) for i in range(n))]
                  for bits in itertools.product((0, 1), repeat=n))
        if best is None or t < best[0]:
            best = (t, perm)
    return best


# Mimic Logic's statement types, as truth tables over (X) or (X, Y) = "is a mimic"
# Table order: (X, Y) = (N,N), (N,M), (M,N), (M,M)
OURS = {
    (1, (False, True)): ("is_mimic", "Chest X is a mimic."),
    (1, (True, False)): ("not_mimic", "Chest X is not a mimic."),
    (2, (False, True, True, False)): ("either_one", "Exactly one of Chest X and Chest Y is a mimic."),
    (2, (True, False, False, True)): ("same_kind", "Chest X and Chest Y are the same kind."),
    (2, (True, True, False, True)): ("if_then", "If Chest X is a mimic, then Chest Y is a mimic."),
}
# Meanings we don't have yet, with suggested chest wording
NEW = {
    (2, (False, False, False, True)): ("NEW both", "Both Chest X and Chest Y are mimics."),
    (2, (True, False, False, False)): ("NEW neither", "Neither Chest X nor Chest Y is a mimic."),
    (2, (False, True, True, True)): ("NEW at_least_one", "At least one of Chest X and Chest Y is a mimic."),
    (2, (True, True, True, False)): ("NEW not_both", "Chest X and Chest Y are not both mimics."),
    (2, (False, False, True, False)): ("NEW x_not_y", "Chest X is a mimic and Chest Y is not."),
    (0, (True,)): ("always true", "(says nothing useful: true whatever anyone is)"),
    # three chests (table order: (X, Y, Z) from all Normal to all Mimic)
    (3, tuple(bits == (1, 1, 1) for bits in itertools.product((0, 1), repeat=3))):
        ("NEW all_three", "Chests X, Y and Z are all mimics."),
    (3, tuple(bits == (0, 0, 0) for bits in itertools.product((0, 1), repeat=3))):
        ("NEW none_of_three", "None of Chests X, Y and Z is a mimic."),
    (3, tuple(any(bits) for bits in itertools.product((0, 1), repeat=3))):
        ("NEW one_of_three", "At least one of Chests X, Y and Z is a mimic."),
    (3, tuple(not all(bits) for bits in itertools.product((0, 1), repeat=3))):
        ("NEW not_all_three", "Chests X, Y and Z are not all mimics."),
    (3, tuple(sum(bits) == 1 for bits in itertools.product((0, 1), repeat=3))):
        ("NEW exactly_one_of_three", "Exactly one of Chests X, Y and Z is a mimic."),
    (3, tuple(sum(bits) >= 2 for bits in itertools.product((0, 1), repeat=3))):
        ("NEW two_of_three", "At least two of Chests X, Y and Z are mimics."),
    (0, (False,)): ("always false", "(can never be true)"),
}


# look the tables up in the same normalised form as the statements
LOOKUP = {(n, canonical(t, n)[0]): v for (n, t), v in {**OURS, **NEW}.items()}


def classify(people, table):
    n = len(people)
    key = (n, canonical(table, n)[0])
    if key in LOOKUP:
        return LOOKUP[key][0], LOOKUP[key][1]
    return f"NEW {n}-chest logic", f"(a combination of {n} chests)"


# ---------------------------------------------------------------------------
# What Mimic Logic would think of the statement
# ---------------------------------------------------------------------------

def settles_on_its_own(tree, speaker) -> list[int]:
    """People whose kind is fixed by this statement alone, whichever kind the speaker
    is (a giveaway in our game). The speaker's statement must be true iff the speaker
    is normal."""
    people = list(dict.fromkeys([speaker] + people_in(tree)))
    seen = defaultdict(set)
    any_ok = False
    for bits in itertools.product((False, True), repeat=len(people)):
        m = dict(zip(people, bits))
        if evaluate(tree, m) == (not m[speaker]):
            any_ok = True
            for p in people:
                seen[p].add(m[p])
    if not any_ok:
        return ["impossible"]
    return [p for p in people if len(seen[p]) == 1]


def depth(tree) -> int:
    if tree[0] in ("telling-truth", "lying"):
        return 0
    return 1 + max(depth(c) for c in tree[1:])


def surface(tree) -> str:
    """How it's written, with people renamed X, Y, Z (to see the dataset's grammar)."""
    names = {}
    def walk(t):
        if t[0] in ("telling-truth", "lying"):
            names.setdefault(t[1], "XYZWVU"[len(names)])
            return ("knight" if t[0] == "telling-truth" else "knave") + f"({names[t[1]]})"
        return f"{t[0]}(" + ", ".join(walk(c) for c in t[1:]) + ")"
    return walk(tree)


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def analyse(puzzles, csv_path=None):
    rows = []
    for p in puzzles:
        for speaker, tree in enumerate(p["statements"]):
            people, table = reduce(tree)
            kind, wording = classify(people, table)
            settled = settles_on_its_own(tree, speaker)
            rows.append({
                "subset": p["subset"], "people": p["people"], "kind": kind,
                "wording": wording, "chests": len(people),
                "about_self": speaker in people_in(tree),
                "giveaway": bool(settled), "depth": depth(tree), "surface": surface(tree),
            })

    total = len(rows)
    print(f"\n{len(puzzles)} puzzles, {total} statements "
          f"({', '.join(f'{n} people: {c}' for n, c in sorted(Counter(p['people'] for p in puzzles).items()))})")

    by_kind = Counter(r["kind"] for r in rows)
    sizes = sorted({r["people"] for r in rows})
    print("\nWHAT THE STATEMENTS MEAN (knight = Normal, knave = Mimic)\n")
    head = f"{'meaning':<22}{'count':>7}{'share':>7}  " + "".join(f"{n}p".rjust(5) for n in sizes)
    print(head + "   example wording")
    for kind, count in by_kind.most_common():
        per = Counter(r["people"] for r in rows if r["kind"] == kind)
        totals = Counter(r["people"] for r in rows)
        cols = "".join(f"{100 * per[n] / totals[n]:4.0f}%" if totals[n] else "    -" for n in sizes)
        wording = next(r["wording"] for r in rows if r["kind"] == kind)
        print(f"{kind:<22}{count:>7}{100 * count / total:6.1f}%  {cols}   {wording}")

    ours = sum(c for k, c in by_kind.items() if not k.startswith("NEW") and not k.startswith("always"))
    print(f"\nAlready in Mimic Logic: {ours}/{total} ({100 * ours / total:.0f}%). "
          f"New meanings: {total - ours} ({100 * (total - ours) / total:.0f}%).")

    print("\nHOW OUR GAME WOULD SEE THEM")
    self_rows = [r for r in rows if r["about_self"]]
    give = [r for r in rows if r["giveaway"]]
    print(f"  about the speaker itself: {len(self_rows)} ({100 * len(self_rows) / total:.0f}%)")
    print(f"  giveaways (settle a chest on their own): {len(give)} ({100 * len(give) / total:.0f}%)")
    for kind, c in Counter(r["kind"] for r in give).most_common(5):
        print(f"      {kind}: {c}")
    print("  nesting depth: " + ", ".join(f"{d}: {c}" for d, c in sorted(Counter(r['depth'] for r in rows).items())))

    print("\nHOW THEY ARE WRITTEN (most common forms)")
    for form, c in Counter(r["surface"] for r in rows).most_common(15):
        print(f"  {c:>6}  {form}")

    if csv_path:
        with open(csv_path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        print(f"\nEvery statement written to {csv_path}")
    return rows


def main():
    ap = argparse.ArgumentParser(description="Analyse the Knights and Knaves dataset's logic.")
    ap.add_argument("--dir", default="kk_data", help="folder of .jsonl files (default kk_data)")
    ap.add_argument("--download", action="store_true", help="download the dataset first")
    ap.add_argument("--csv", help="also write every statement to this CSV file")
    a = ap.parse_args()
    if a.download:
        download(a.dir)
    puzzles = read_puzzles(a.dir)
    if not puzzles:
        print(f"No .jsonl files in {a.dir}/. Run with --download first, or point --dir at "
              "the dataset files.")
        return
    analyse(puzzles, a.csv)


if __name__ == "__main__":
    main()
