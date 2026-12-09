"""
Mimic Logic - a bank of ready-made rooms, refilled in the background.

The ReAct agent takes 10-30 seconds per room. While the player solves a room, the bank
builds the rooms they can reach next: one for the level they move to if they get it right
(harder), one for the level they stay at or fall to if they get it wrong (easier). Rooms
are saved to a file, so they survive restarts, and a saved room for any level is used
before a new one is built.

Levels have no ceiling any more (the player's rating grows without limit), so the bank
keeps rooms for whichever levels have been asked for.

The agent keeps per-run state in a shared SESSION, so two rooms must never be generated
at once. The bank uses a single worker thread that builds one room at a time; the level
the player is waiting for always goes to the front of the line.

Rooms must also fit the player's logic switches (logic_settings.py): pass accept=logic.fits
and the bank only hands out, and only counts, rooms that fit. Rooms that don't fit are
kept (they fit again if the switch goes back on), up to MAX_KEPT per level.

Saved rooms are stamped with the rules version (puzzle.RULES_VERSION). When a rule changes
what a statement means, rooms saved under the old rules are thrown away.

Usage:
    bank = RoomBank(generate)          # generate: level -> room
    bank.want([1])                     # build a level 1 room in the background
    room = bank.get(1)                 # instant if a level 1 room is ready
    bank.want([2, 1])                  # while they play: the harder and easier next rooms
"""

from __future__ import annotations

import json
import os
import threading
from collections import defaultdict, deque

from puzzle import RULES_VERSION
from solver import solve_all

MAX_KEPT = 4            # rooms kept per level, counting ones that don't fit the switches
MAX_SAVED_LEVELS = 12   # saved levels kept on disk (the ones nearest the most recent request)


def is_valid(room: dict) -> bool:
    """Re-check a room independently: made under the current rules, with exactly one
    answer, equal to the stored one."""
    if room.get("rules_version") != RULES_VERSION:
        return False
    try:
        sols = solve_all(room, limit=2)
        return len(sols) == 1 and sols[0] == room["solution"]
    except Exception:
        return False


class RoomBank:
    def __init__(self, generate, path: str = "room_bank.json", per_level: int = 1,
                 max_tries: int = 3, accept=None):
        self.generate = generate
        self.accept = accept or (lambda room: True)
        self.path = path
        self.per_level = per_level
        self.max_tries = max_tries
        self.rooms: dict[int, list] = defaultdict(list)
        self.errors: dict[int, str] = {}
        self.queue: deque[int] = deque()       # levels waiting to be refilled
        self.building: int | None = None       # level the worker is building now
        self.last_level = 1                    # the level most recently asked for
        self.cond = threading.Condition()
        self.worker: threading.Thread | None = None
        self._load()

    # ----------------------------------------------------------- persistence
    def _load(self):
        if not os.path.exists(self.path):
            return
        try:
            with open(self.path) as f:
                saved = json.load(f)
            for key, rooms in saved.items():
                valid = [r for r in rooms if is_valid(r)]
                if valid:
                    self.rooms[int(key)] = valid
        except (OSError, ValueError):
            pass                                # unreadable file: start empty

    def _save(self):
        try:
            # keep the levels nearest the player; very old levels are dropped
            keep = sorted(self.rooms, key=lambda l: abs(l - self.last_level))[:MAX_SAVED_LEVELS]
            tmp = self.path + ".tmp"
            with open(tmp, "w") as f:
                json.dump({str(l): self.rooms[l] for l in keep if self.rooms[l]}, f)
            os.replace(tmp, self.path)
        except OSError:
            pass                                # saving is a convenience, not required

    # ----------------------------------------------------------- public API
    def _fitting(self, level: int) -> list:
        return [r for r in self.rooms[level] if self.accept(r)]

    def want(self, levels):
        """Make sure each of these levels has a ready room, building any that are missing
        in the given order. Only levels the player can reach next are ever built."""
        with self.cond:
            wanted = [l for l in dict.fromkeys(levels) if l >= 1]
            if wanted:
                self.last_level = wanted[0]
            for lvl in reversed(wanted):
                if len(self._fitting(lvl)) < self.per_level:
                    self._request(lvl, urgent=True)   # reversed + front = given order
        self._start_worker()

    def _start_worker(self):
        if self.worker is None:
            self.worker = threading.Thread(target=self._work, daemon=True)
            self.worker.start()

    def ready(self, level: int) -> bool:
        with self.cond:
            return bool(self._fitting(level))

    def status(self) -> dict[int, int]:
        """Rooms ready per level (only rooms that fit the current switches)."""
        with self.cond:
            return {lvl: len(self._fitting(lvl)) for lvl in sorted(self.rooms)}

    def get(self, level: int) -> dict:
        """Take a room for this level, waiting if none is ready, and queue a replacement."""
        with self.cond:
            self.last_level = level
            if not self._fitting(level):
                self.errors.pop(level, None)
                self._request(level, urgent=True)
                self._start_worker()
                while not self._fitting(level) and level not in self.errors:
                    self.cond.wait()
                if not self._fitting(level):
                    raise RuntimeError(self.errors.pop(level))
            room = self._fitting(level)[0]
            self.rooms[level].remove(room)
            self._save()
            return room

    # ----------------------------------------------------------- worker
    def _request(self, level: int, urgent: bool = False):
        """Queue a refill for this level (caller holds the lock)."""
        if level in self.queue:
            if urgent:                          # move to the front
                self.queue.remove(level)
                self.queue.appendleft(level)
        elif level != self.building:
            (self.queue.appendleft if urgent else self.queue.append)(level)
        self.cond.notify_all()

    def _work(self):
        while True:
            with self.cond:
                while not self.queue:
                    self.cond.wait()
                level = self.queue.popleft()
                if len(self._fitting(level)) >= self.per_level:
                    continue
                self.building = level
            room, error = None, None
            for _ in range(self.max_tries):     # generate outside the lock
                try:
                    candidate = self.generate(level)
                    if is_valid(candidate) and self.accept(candidate):
                        room = candidate
                        break
                    error = "generated room failed verification"
                except Exception as e:          # network, API, anything
                    error = f"{type(e).__name__}: {e}"
            with self.cond:
                self.building = None
                if room is not None:
                    self.rooms[level].append(room)
                    while len(self.rooms[level]) > MAX_KEPT:     # drop old misfits first
                        misfits = [r for r in self.rooms[level] if not self.accept(r)]
                        self.rooms[level].remove(misfits[0] if misfits else self.rooms[level][0])
                    self._save()
                    if len(self._fitting(level)) < self.per_level:
                        self._request(level)
                else:
                    self.errors[level] = error or "generation failed"
                self.cond.notify_all()
