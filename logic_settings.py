"""
Mimic Logic - on/off switches for each kind of logic.

Every statement type, pattern and room variation has a switch. Both generators (the
ReAct agent and the algorithmic generator) only use what is switched on, and the room
bank only serves rooms that fit the current switches. Levels still decide WHEN a kind
of logic appears; a switch decides WHETHER it can appear at all.

The switches are saved to logic_settings.json, so they last between games. Change them
from the home screen of play.py (2. Logic settings), or in code:

    from logic_settings import LogicSettings
    logic = LogicSettings.load()
    logic.set("pattern:diagonal", False)
    logic.save()
"""

from __future__ import annotations

import json
import os

from puzzle import ARITY, PATTERNS, STATEMENT_TYPES, is_trap

SETTINGS_FILE = "logic_settings.json"

# key, label shown in the menu, section
SWITCHES = [
    ("is_mimic",   'Chest X is a mimic.',                               "Statements"),
    ("not_mimic",  'Chest X is not a mimic.',                           "Statements"),
    ("either_one", 'Exactly one of Chest X and Chest Y is a mimic.',    "Statements"),
    ("same_kind",  'Chest X and Chest Y are the same kind.',            "Statements"),
    ("if_then",    'If Chest X is a mimic, then Chest Y is a mimic.',   "Statements"),
    ("next_to",    'Chest X is next to a mimic.',                       "Statements"),
    ("both",       'Chest X and Chest Y are both mimics.',              "Statements"),
    ("neither",    'Neither Chest X nor Chest Y is a mimic.',           "Statements"),
    ("at_least_one", 'At least one of Chest X and Chest Y is a mimic.', "Statements"),
    ("not_both",   'Chest X and Chest Y are not both mimics.',          "Statements"),
    ("x_not_y",    'Chest X is a mimic, but Chest Y is not.',           "Statements"),
    ("truth_teller", 'Chest X is a truth-teller. (rooms with special chests)', "Statements"),
    ("liar",       'Chest X is a liar. (rooms with special chests)',    "Statements"),
] + [
    (f"pattern:{name}", desc, "Patterns") for name, (_, desc) in PATTERNS.items()
] + [
    ("self",         'Chests talk about themselves ("If I am a mimic, then...")', "Extras"),
    ("directions",   'Direction words ("the chest to my right")',               "Extras"),
    ("layout",       "Varied chest placement (off: chests fill the grid in order)", "Extras"),
    ("trap",         'Trap: a silent chest says "I am not a mimic."',           "Extras"),
    ("quiet",        "Quiet rooms: only two chests speak",                      "Extras"),
    ("roles",        "Special chests: hidden Betrayers and Confused chests",        "Extras"),
    ("hidden_count", "Hidden mimic count",                                          "Extras"),
    ("tracker",      "Player Tracker decides levels and practice (off: one answer moves a level)",
                     "Game"),
]

KEYS = [k for k, _, _ in SWITCHES]
BASIC_TYPES = [t for t in STATEMENT_TYPES if t != "pattern"]


class LogicSettings:
    def __init__(self, on: dict | None = None):
        self.on = {k: True for k in KEYS}
        for k, v in (on or {}).items():
            if k in self.on:
                self.on[k] = bool(v)

    # ------------------------------------------------------------ load / save
    @classmethod
    def load(cls, path: str = SETTINGS_FILE) -> "LogicSettings":
        try:
            with open(path) as f:
                return cls(json.load(f))
        except (OSError, ValueError):
            return cls()                       # missing or unreadable: everything on

    def save(self, path: str = SETTINGS_FILE):
        try:
            with open(path, "w") as f:
                json.dump(self.on, f, indent=2)
        except OSError:
            pass

    # ------------------------------------------------------------ switches
    def set(self, key: str, value: bool) -> str | None:
        """Turn a switch on or off. Returns a message if the change was refused."""
        if key not in self.on:
            raise KeyError(key)
        old = self.on[key]
        self.on[key] = value
        if not any(self.on[t] for t in BASIC_TYPES):
            self.on[key] = old
            # patterns alone can't make a room: every chest would repeat the same few lines
            return "At least one chest statement (not a pattern) has to stay on."
        return None

    def toggle(self, key: str) -> str | None:
        return self.set(key, not self.on[key])

    def all_on(self):
        self.on = {k: True for k in KEYS}

    def changed(self) -> list[str]:
        """Labels of the switches that are off (for a one-line summary)."""
        return [k for k in KEYS if not self.on[k]]

    # ------------------------------------------------------------ what's allowed
    def patterns(self) -> list[str]:
        return [p for p in PATTERNS if self.on[f"pattern:{p}"]]

    def statement_types(self) -> list[str]:
        types = [t for t in BASIC_TYPES if self.on[t]]
        if self.patterns():
            types.append("pattern")
        return types

    def skills_on(self) -> list[str]:
        """Every skill that can appear: statement types that are on, plus the hidden
        mimic count and the special chests if their switches are on."""
        out = self.statement_types()
        if self.on["hidden_count"]:
            out.append("hidden_count")
        if self.on["roles"]:
            out += ["betrayer", "confused", "fuzzy_counts"]
        return out

    def types_for_level(self, level_types: list[str]) -> list[str]:
        """A level's statement types, minus the ones switched off. If that leaves
        nothing (e.g. both level 1 types are off), use every type that is on."""
        allowed = [t for t in level_types if t in self.statement_types()]
        return allowed or self.statement_types()

    # ------------------------------------------------------------ rooms
    def problems(self, room: dict) -> list[str]:
        """Ways a room breaks the current switches (empty if it fits)."""
        out = []
        pos = {c["id"]: (c["row"], c["col"]) for c in room["chests"]}
        for s in room["statements"]:
            t, sp, tg = s["type"], s["speaker"], s["targets"]
            if is_trap(s):
                if not self.on["trap"]:
                    out.append(f"{sp} says \"I am not a mimic.\" (the trap is off)")
                continue
            if t == "pattern":
                if tg[0] not in self.patterns():
                    out.append(f"{sp} uses the {tg[0]} pattern, which is off")
                continue
            if not self.on.get(t, False):
                out.append(f"{sp} uses a {t} statement, which is off")
            if sp in tg and not self.on["self"]:
                out.append(f"{sp} talks about itself (self-statements are off)")
            if s.get("phrase") and not self.on["directions"]:
                out.append(f"{sp} uses a direction word (direction words are off)")
        speakers = {s["speaker"] for s in room["statements"] if not is_trap(s)}
        if (not self.on["quiet"] and len(room["chests"]) >= 4 and len(speakers) <= 2
                and room["hints"].get("show_mimic_count")):
            out.append("only two chests speak (quiet rooms are off)")
        if not self.on["layout"]:
            rows, cols = room["grid"]["rows"], room["grid"]["cols"]
            filled = [(r, c) for r in range(rows) for c in range(cols)][:len(room["chests"])]
            if sorted((c["row"], c["col"]) for c in room["chests"]) != filled:
                out.append("chests aren't placed in order (varied placement is off)")
        if not room["hints"].get("show_mimic_count") and not self.on["hidden_count"]:
            out.append("the mimic count is hidden, which is off")
        if room["hints"].get("roles") and not self.on["roles"]:
            out.append("the room has special chests, which are off")
        return out

    def fits(self, room: dict) -> bool:
        return not self.problems(room)
