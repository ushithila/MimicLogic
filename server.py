"""Mimic Logic - web API. Put this next to play.py; run: uvicorn server:app --reload --port 8000"""
import os
import time

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import endless_generator
from logic_settings import SWITCHES, LogicSettings
from player_tracker import PlayerTracker
from puzzle import count_silent, has_roles, rules_text, statement_text
from solver import check_answer, misread_types, solve_with_trace, symbolic_hint

try:
    from puzzle import room_skills          # only if you added the skill bars
except ImportError:
    room_skills = None

app = FastAPI()
logic = LogicSettings.load()


class Game:
    def __init__(self):
        self.tracker = PlayerTracker(1, allowed_types=logic.statement_types)
        self.room, self.hints = None, []
        self.seen_roles = False
        self.rooms = self.played = self.correct = self.streak = 0


G = Game()


def stats():
    t = G.tracker
    return {"played": G.played, "correct": G.correct, "streak": G.streak,
            "rating": round(t.rating, 2),
            "skills": {k: round(v) for k, v in getattr(t, "skills", {}).items()}}


def public(room):
    """The room as the player may see it: never the solution."""
    h = room["hints"]
    return {"id": room["id"], "number": G.rooms, "grid": room["grid"], "chests": room["chests"],
            "statements": [{"speaker": s["speaker"], "text": statement_text(s)}
                           for s in room["statements"]],
            "mimic_count": h["mimic_count"] if h["show_mimic_count"] else None,
            "roles": h.get("roles"), "slack": h.get("slack", 0),
            "hints_left": 2 - len(G.hints)}


def need_room():
    if G.room is None:
        raise HTTPException(400, "No room in play. Start one first.")
    return G.room


@app.get("/api/state")
def state():
    return stats()


@app.post("/api/new-game")
def new_game():
    global G
    G = Game()
    return stats()


@app.post("/api/room/next")
def next_room():
    p = G.tracker.plan
    try:
        room = endless_generator.generate_for_rating(
            G.tracker.rating, logic=logic, focus_types=p.focus_types, shift=p.difficulty_shift)
    except RuntimeError as e:               # the switches rule out every room
        raise HTTPException(400, f"Couldn't build a room with these logic settings ({e}).")
    G.room, G.hints = room, []
    G.seen_roles = G.seen_roles or has_roles(room)
    G.rooms += 1
    return public(room)


class Marks(BaseModel):
    marks: dict[str, str] = {}


@app.post("/api/room/hint")
def hint(body: Marks):
    room = need_room()
    if len(G.hints) >= 2:
        raise HTTPException(400, "No hints left for this room.")
    text = symbolic_hint(room, body.marks, len(G.hints) + 1)
    G.hints.append(text)
    return {"hint": text, "hints_left": 2 - len(G.hints)}


class Answer(BaseModel):
    mimics: list[str] | None = None         # None = skip the room
    seconds: float | None = None


@app.post("/api/room/answer")
def answer(body: Answer):
    room = need_room()
    mimics = sorted(c for c, v in room["solution"].items() if v == "mimic")
    if body.mimics is None:
        return {"skipped": True, "mimics": mimics}
    guess = set(body.mimics)
    ans = {c: ("mimic" if c in guess else "normal") for c in room["solution"]}
    ok, message = check_answer(room, ans)
    entry = dict(room_number=G.rooms, room_id=room["id"], level=G.tracker.level,
                 difficulty=room["meta"].get("difficulty"),
                 statement_types=sorted({s["type"] for s in room["statements"]}),
                 num_chests=len(room["chests"]), silent=count_silent(room),
                 hints_used=len(G.hints), seconds=body.seconds, solution=mimics,
                 answer=sorted(guess), correct=ok, skipped=False,
                 misread_types=[] if ok else misread_types(room, ans))
    if room_skills:
        entry["skill_counts"] = room_skills(room)
    plan = G.tracker.record(entry)
    G.played += 1
    G.correct += ok
    G.streak = G.streak + 1 if ok else 0
    G.room = None
    return {"correct": ok, "message": message, "mimics": mimics,
            "trace": [] if ok else solve_with_trace(room)["trace"],
            "plan": {"message": plan.message, "focus_types": plan.focus_types},
            "stats": stats(), "roles": room.get("roles") or {},}


@app.get("/api/rules")
def rules():
    return rules_text(show_roles=G.seen_roles)


def settings_list():
    return [{"key": k, "label": label, "section": sec, "on": logic.on[k]}
            for k, label, sec in SWITCHES]


@app.get("/api/settings")
def settings():
    return settings_list()


@app.post("/api/settings/{key}")
def toggle(key: str):
    if key not in logic.on:
        raise HTTPException(404, f"No switch {key}.")
    message = logic.toggle(key)
    logic.save()
    return {"message": message, "settings": settings_list()}


if os.path.isdir("frontend/dist"):          # after `npm run build`: one server, one URL
    app.mount("/", StaticFiles(directory="frontend/dist", html=True), name="web")