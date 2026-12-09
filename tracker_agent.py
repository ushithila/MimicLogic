"""
Mimic Logic - the ReAct Player Tracker Agent as an importable module.

GENERATED from Sections 1-4 of Mimic_Logic_ReAct_Tracker.ipynb, so that play.py can use
the same agent as the notebook. If you change the agent in the notebook, make the same
change here (or regenerate this file).

Usage:
    from player_tracker import PlayerTracker
    from tracker_agent import plan_next
    tracker.add(entry)                      # a game-log entry for the room just played
    plan = plan_next(tracker)               # the agent's plan (adopted by the tracker)

Set MIMIC_OFFLINE=1 to use the scripted stand-in instead of the model (no API key).
"""

import os
from dotenv import load_dotenv
from difficulty import BAR_UNLOCKS, EXTRA_UNLOCK_AT, UNLOCK_AT
from player_tracker import Plan, PlayerTracker, SimPlayer, expected_seconds, room_score

load_dotenv()
USE_OFFLINE_MODEL = os.getenv("MIMIC_OFFLINE") == "1"
if not USE_OFFLINE_MODEL and not os.getenv("OPENROUTER_API_KEY"):
    raise RuntimeError("Missing OPENROUTER_API_KEY. Add it to a .env file next to this "
                       "file, or set MIMIC_OFFLINE=1 to use the offline stand-in.")

# Standard library
import os
import json
import random
from typing import Literal

# Shared Mimic Logic code (must be next to this notebook)
from player_tracker import (Plan, PlayerTracker, SimPlayer,
                            expected_seconds, room_score)
from generator_agent import GeneratorAgent


OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
MODEL = "openai/gpt-4.1-mini"
TEMPERATURE = 0.2


TRACKER_SESSION = {}

def start_tracking(tracker):
    TRACKER_SESSION.clear()
    TRACKER_SESSION.update(tracker=tracker, plan=None, rejected=0)


def get_player_summary():
    tracker = TRACKER_SESSION["tracker"]
    summary = tracker.summary()
    last = tracker.last
    summary["last_room"] = None if last is None else {
        k: last.get(k) for k in ("level", "correct", "skipped", "hints_used", "seconds",
                                 "difficulty", "statement_types", "misread_types")}
    if last is not None and last.get("seconds") is not None:
        summary["last_room"]["expected_seconds"] = round(expected_seconds(last))
    base = tracker.decide(last)
    summary["baseline_plan"] = {"move": base.move, "level": base.level,
                                "rating": round(base.rating, 2), "focus_types": base.focus_types,
                                "difficulty_shift": base.difficulty_shift,
                                "reasons": base.reasons}
    return summary

RULES_FOR_PLANS = [
    "The level move comes from the rating system: copy baseline_plan's move. There is no top level.",
    "focus_types (at most 2) must be unlocked at the next rating.",
    "difficulty_shift is -1, 0 or +1 (half a rating point each) and may be used with any move.",
    "The message is one or two short sentences to the player, about their progress.",
]

def get_recent_rooms(n=6):
    tracker = TRACKER_SESSION["tracker"]
    out = []
    for e in tracker.history[-max(1, min(int(n), 20)):]:
        out.append({"level": e.get("level"), "correct": e.get("correct"),
                    "hints_used": e.get("hints_used", 0), "seconds": e.get("seconds"),
                    "expected_seconds": round(expected_seconds(e)),
                    "difficulty": e.get("difficulty"),
                    "statement_types": e.get("statement_types"),
                    "misread_types": e.get("misread_types"),
                    "score": room_score(e)})
    return out

def get_level_guide():
    tracker = TRACKER_SESSION["tracker"]
    return {"rating": round(tracker.rating, 2),
            "unlocks_at_level": {**UNLOCK_AT, **EXTRA_UNLOCK_AT},
            "unlocks_from_skill_bars": {t: f"any of {list(n)} at {bar}+"
                                        for t, (n, bar) in BAR_UNLOCKS.items()},
            "unlocked_now": tracker._unlocked(tracker.rating),
            "rules": RULES_FOR_PLANS}


def propose_plan(move, focus_types, difficulty_shift, message, reasons):
    tracker = TRACKER_SESSION["tracker"]
    problems = tracker.check_plan(move, focus_types, difficulty_shift, message)
    if problems:
        TRACKER_SESSION["rejected"] += 1
        return {"accepted": False, "problems": problems}
    base = tracker.decide(tracker.last)
    TRACKER_SESSION["plan"] = Plan(base.move, base.level, list(focus_types or []),
                                   difficulty_shift, message.strip(), reasons=[reasons],
                                   source="agent", rating=base.rating,
                                   focus_weight=base.focus_weight, unlocked=base.unlocked)
    return {"accepted": True, "next_level": base.level}


from langchain.tools import tool

StatementType = Literal["is_mimic", "not_mimic", "either_one", "same_kind", "if_then",
                        "next_to", "pattern", "both", "neither", "at_least_one", "not_both",
                        "x_not_y", "truth_teller", "liar", "hidden_count", "betrayer",
                        "confused", "fuzzy_counts"]

@tool("get_player_summary")
def get_player_summary_tool() -> dict:
    '''The player's progress: level, recent accuracy and scores, hints, speed, this level's
    rooms, skill per statement type (vs_level: compared with usual at the same level;
    misread: times wrong answers broke it), the last room, and the built-in baseline_plan
    with its reasons. Call this first.'''
    return get_player_summary()

@tool("get_recent_rooms")
def get_recent_rooms_tool(n: int = 6) -> list:
    '''The last n rooms in detail (newest last): right or wrong, hints, time vs expected,
    statement types, and which types a wrong answer broke.'''
    return get_recent_rooms(n)

@tool("get_level_guide")
def get_level_guide_tool() -> dict:
    '''What each level unlocks, its usual target difficulty, and the rules a plan must follow.'''
    return get_level_guide()

@tool("propose_plan")
def propose_plan_tool(move: Literal["up", "stay", "down"], focus_types: list[StatementType],
                      difficulty_shift: Literal[-1, 0, 1], message: str, reasons: str) -> dict:
    '''Propose the plan for the next room: the level move, up to two statement types to
    practise (or []), a difficulty shift (-1, 0, +1).),
    a one- or two-sentence message to the player, and your reasons (for the log). Rejected
    plans come back with problems: fix them and propose again.'''
    return propose_plan(move, focus_types, difficulty_shift, message, reasons)

TRACKER_TOOLS = [get_player_summary_tool, get_recent_rooms_tool, get_level_guide_tool,
                 propose_plan_tool]


if USE_OFFLINE_MODEL:
    from offline_model import OfflineTrackerModel
    model = OfflineTrackerModel()
else:
    from langchain_openai import ChatOpenAI
    model = ChatOpenAI(model=MODEL, temperature=TEMPERATURE, base_url=OPENROUTER_BASE_URL,
                       api_key=os.getenv("OPENROUTER_API_KEY"))


TRACKER_PROMPT = '''You are the Player Tracker for Mimic Logic, a logic puzzle game. After each
room you decide what comes next for this player, like a good coach: challenge them when
they are ready, give them room to practise when they struggle, and keep levels from
flipping back and forth on luck.

How to work:
- Before each tool call, write one short sentence saying what you are checking and why.
- Call get_player_summary first. It includes a baseline_plan from simple rules: use it as a
  reference. Agree with it unless the data gives you a clear reason not to, and say why.
- Look at get_recent_rooms if you need detail (time, hints, which types were misread), and
  get_level_guide for what each level unlocks and the rules a plan must follow.
- Weigh: right/wrong, hints (both hints = not ready to move up), speed (much slower than
  expected = still working it out), and patterns over several rooms, not just the last one.
- focus_types: at most two, unlocked at the next rating. Besides statement types they can
  be "hidden_count" (rooms that hide the mimic count), "betrayer" or "confused" (rooms with
  hidden special chests). The summary's skill_bars (0-100 per skill) show what the player
  has practised; the baseline plan already picks
  the two lowest unlocked bars, so keep them unless the recent rooms give you a clear
  reason to swap one. [] if every bar is high.
- difficulty_shift: -1 after a rough patch, +1 when they're cruising, else 0.
- The level move and rating are computed by the rating system; copy baseline_plan's move. 
  Your judgement goes into focus_types, difficulty_shift and the message
- message: one or two friendly sentences to the player about their progress and what's
  next (e.g. what they'll practise). Don't mention scores or internal numbers.
- Then call propose_plan. If it is rejected, fix the problems and propose again. After it
  is accepted, reply with one sentence and stop.'''


from langchain.agents import create_agent
from langchain.agents.middleware import (ModelCallLimitMiddleware, ToolCallLimitMiddleware,
                                         ToolRetryMiddleware, after_model, wrap_model_call)
from langchain_core.messages import HumanMessage

@wrap_model_call
def one_tool_call_at_a_time(request, handler):
    settings = {**(request.model_settings or {}), "parallel_tool_calls": False}
    return handler(request.override(model_settings=settings))

@after_model(can_jump_to=["model"])
def keep_going_until_planned(state, runtime):
    last = state["messages"][-1]
    if last.type == "ai" and not last.tool_calls and TRACKER_SESSION.get("plan") is None:
        return {"messages": [HumanMessage(
                    "No plan has been accepted yet. Call propose_plan.")],
                "jump_to": "model"}
    return None

tracker_agent = create_agent(
    model=model, tools=TRACKER_TOOLS, system_prompt=TRACKER_PROMPT,
    middleware=[one_tool_call_at_a_time, keep_going_until_planned,
                ModelCallLimitMiddleware(run_limit=10), ToolCallLimitMiddleware(run_limit=8),
                ToolRetryMiddleware(max_retries=2, initial_delay=0.5)])


def build_trace(result):
    steps = []
    seen_question = False
    for message in result["messages"]:
        if message.type == "human":
            steps.append({"step": "harness" if seen_question else "question", "text": message.text})
            seen_question = True
        elif message.type == "ai" and message.tool_calls:
            if message.text:
                steps.append({"step": "thought", "text": message.text})
            for call in message.tool_calls:
                steps.append({"step": "action", "tool": call["name"], "args": call["args"]})
        elif message.type == "ai":
            steps.append({"step": "final", "text": message.text})
        elif message.type == "tool":
            steps.append({"step": "observation", "tool": message.name, "text": message.text})
    for s in steps[:-1]:
        if s["step"] == "final":
            s["step"] = "thought"
    return steps

def compact_json(text, limit=300):
    try:
        text = json.dumps(json.loads(text))
    except (ValueError, TypeError):
        pass
    return text if len(text) <= limit else text[:limit] + " ..."

def print_trace(steps):
    labels = {"question": "Question", "thought": "Thought", "action": "Action",
              "observation": "Observation", "final": "Final answer", "harness": "Harness"}
    for s in steps:
        if s["step"] == "action":
            detail = f"{s['tool']}({json.dumps(s['args'])})"
        elif s["step"] == "observation":
            detail = compact_json(s["text"])
        else:
            detail = s["text"]
        print(f"{labels[s['step']] + ':':<14}{detail}")


def plan_next(tracker, show_trace=False):
    # Ask the agent for the next plan after tracker.add(entry); adopt and return it.
    start_tracking(tracker)
    steps = []
    try:
        result = tracker_agent.invoke({"messages": [{"role": "user", "content":
                    "The player just finished a room. Decide the plan for their next room."}]})
        steps = build_trace(result)
    except Exception:
        pass
    if show_trace:
        print_trace(steps)
    plan = TRACKER_SESSION.get("plan") or tracker.decide(tracker.last)
    plan.calls = sum(s["step"] == "action" for s in steps)
    tracker.apply(plan)
    return plan
