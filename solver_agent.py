"""
Mimic Logic - the ReAct Solver Agent (and hint agent) as an importable module.

GENERATED from Sections 1-4 of Mimic_Logic_ReAct_Solver.ipynb, so that play.py can use
the same agents as the notebook. If you change an agent in the notebook, make the same
change here (or regenerate this file).

Usage:
    from solver_agent import solve_room, get_hint
    result = solve_room(room, show_trace=False)   # result["verdict"]: agrees, room_rejected, ...
    hint, source, steps = get_hint(room, {"A": "mimic"}, number=1)

Set MIMIC_OFFLINE=1 to use the scripted stand-ins instead of the model (no API key).
"""

import os
from dotenv import load_dotenv

load_dotenv()
USE_OFFLINE_MODEL = os.getenv("MIMIC_OFFLINE") == "1"
if not USE_OFFLINE_MODEL and not os.getenv("OPENROUTER_API_KEY"):
    raise RuntimeError("Missing OPENROUTER_API_KEY. Add it to a .env file next to this "
                       "file, or set MIMIC_OFFLINE=1 to use the offline stand-ins.")

# Standard library
import os
import json
import random
from typing import Literal

# Shared Mimic Logic code (must be next to this notebook)
from puzzle import (PATTERN_RULES, ROLE_RULES, RULES, count_range, count_silent, grid_of,
                    has_roles, neighbours, render, speaker_role, statement_text,
                    statement_truth, statement_vars, statement_fits)
from solver import (_constraints, analyze_marks, check_answer, names_a_kind, one_step,
                    roles_of, solve_all, special, symbolic_hint)
from generator_agent import GeneratorAgent


OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
MODEL = "openai/gpt-4.1-mini"
SOLVE_TEMPERATURE = 0
HINT_TEMPERATURE = 0.5


SOLVER_SESSION = {}
HINT_SESSION = {}

def start_solving(room):
    SOLVER_SESSION.clear()
    SOLVER_SESSION.update(room=room, answer=None, explanation=None)

def _ids(room):
    return [c["id"] for c in room["chests"]]

def _pos(room):
    return {c["id"]: (c["row"], c["col"]) for c in room["chests"]}

def _read_assumptions(room, assumptions):
    # {"A": "mimic"} -> ({"A": True}, errors)
    known, errors = {}, []
    for chest, kind in (assumptions or {}).items():
        chest, kind = str(chest).strip().upper(), str(kind).strip().lower()
        if chest not in _ids(room):
            errors.append(f"There is no chest {chest}.")
        elif kind not in ("mimic", "normal"):
            errors.append(f"{chest}: use 'mimic' or 'normal', not '{kind}'.")
        else:
            known[chest] = kind == "mimic"
    return known, errors

def _clue(s):
    return "the counts" if s is None else f"{s['speaker']}'s statement \"{statement_text(s)}\""


def get_room(session=None):
    room = (session or SOLVER_SESSION)["room"]
    rows, cols = grid_of(room)
    pos = _pos(room)
    speakers = {s["speaker"] for s in room["statements"]}
    h = room["hints"]
    rules = list(RULES)
    if has_roles(room):
        rules += ROLE_RULES
    return {
        "grid": f"{rows} rows x {cols} columns (row 0 is the top, column 0 the left)",
        "chests": [{"id": c["id"], "row": c["row"], "col": c["col"],
                    "next_to": neighbours(c["id"], pos)} for c in room["chests"]],
        "statements": [{"speaker": s["speaker"], "says": statement_text(s)}
                       for s in room["statements"]],
        "silent_chests": [c for c in _ids(room) if c not in speakers],
        "mimic_count": _count_text(room, h["mimic_count"]) if h["show_mimic_count"]
                       else "hidden (at least 1)",
        **({"betrayer_count": _count_text(room, h["roles"]["betrayer"]),
            "confused_count": _count_text(room, h["roles"]["confused"])}
           if has_roles(room) else {}),
        "rules": rules,
    }


def _count_text(room, shown):
    lo, hi = count_range(room, shown)
    return shown if lo == hi else f"{shown} (may be off by 1: {lo} to {hi})"


def check_statement(speaker, assumptions=None, session=None):
    room = (session or SOLVER_SESSION)["room"]
    speaker = str(speaker).strip().upper()
    known, errors = _read_assumptions(room, assumptions)
    if errors:
        return {"error": errors}
    stmt = next((s for s in room["statements"] if s["speaker"] == speaker), None)
    if stmt is None:
        return {"speaker": speaker, "says": None,
                "note": f"{speaker} says nothing, so its statement gives no information."}
    ids, pos, grid = _ids(room), _pos(room), grid_of(room)
    vs = statement_vars(stmt, ids, pos)
    unknown = [v for v in vs if v not in known]
    truths, kinds = set(), set()
    for bits in range(2 ** len(unknown)):
        m = {c: known.get(c, False) for c in ids} | {
            v: bool(bits >> i & 1) for i, v in enumerate(unknown)}

        t = statement_truth(stmt, m, pos, grid)
        truths.add(t)
        if statement_fits(stmt, m, pos, grid):
            kinds.add("mimic" if m[speaker] else "normal")
        elif has_roles(room):           # a special chest says the opposite of its kind
            kinds.add("betrayer" if m[speaker] else "confused")

    out = {"speaker": speaker, "says": statement_text(stmt),
           "statement_is": ("true" if truths == {True} else "false" if truths == {False}
                            else "not settled yet"),
           "depends_on": [v for v in unknown if v != speaker],
           "speaker_can_be": sorted(kinds)}
    if not kinds:
        out["contradiction"] = (f"Under these assumptions {speaker} can't be either kind, "
                                "so at least one assumption is wrong.")
    return out


def assume(assumptions=None, session=None):
    room = (session or SOLVER_SESSION)["room"]
    known, errors = _read_assumptions(room, assumptions)
    if errors:
        return {"error": errors}
    r = one_step(room, known)
    def fact(c, v):
        if c.endswith("*"):
            return {"chest": c[:-1], "is": "special (Betrayer or Confused)" if v
                    else "not special (a plain Normal or Mimic)"}
        return {"chest": c, "is": "mimic" if v else "normal"}
    out = {"assumed": {c: ("mimic" if v else "normal") for c, v in known.items()},
           "new_facts": [{**fact(c, v), "because": _clue(s)} for c, (v, s) in r["new"].items()
                         if not c.endswith("*")],
           **({"role_facts": [{**fact(c, v), "because": _clue(s)}
                              for c, (v, s) in r["new"].items() if c.endswith("*")],
               "role_note": "role_facts are for your reasoning only: assumptions take "
                            "'mimic' or 'normal'."}
              if any(c.endswith("*") for c in r["new"]) else {}),
           "contradiction": None}
    if r["contradiction"]:
        out["new_facts"] = []
        out.pop("role_facts", None)
        out.pop("role_note", None)
        out["contradiction"] = (r["contradiction"][1] + ": at least one assumption is wrong.")
    settled = {c for c, (v, s) in r["new"].items() if not c.endswith("*")} if not r["contradiction"] else set()
    still = [c for c in _ids(room) if c not in known and c not in settled]
    out["still_unknown"] = [c for c in still if not c.endswith("*")]
    if not out["new_facts"] and not out["contradiction"] and still:
        out["note"] = ("Nothing new follows. To go on, suppose one chest's kind, add it to the "
                       "assumptions, and see whether that leads to a contradiction.")
    return out


def count_remaining(assumptions=None, session=None):
    room = (session or SOLVER_SESSION)["room"]
    known, errors = _read_assumptions(room, assumptions)
    if errors:
        return {"error": errors}
    h = room["hints"]
    found = sum(known.values())
    out = {"mimics_so_far": found, "normal_so_far": len(known) - found,
           "unknown": [c for c in _ids(room) if c not in known]}
    if h["show_mimic_count"]:
        lo, hi = count_range(room, h["mimic_count"])
        out["mimic_count"] = _count_text(room, h["mimic_count"])
        out["mimics_still_needed"] = (lo - found if lo == hi
                                      else f"{max(0, lo - found)} to {hi - found}")
    else:
        out["mimic_count"] = "hidden (at least 1)"
    if has_roles(room):
        out["betrayer_count"] = _count_text(room, h["roles"]["betrayer"])
        out["confused_count"] = _count_text(room, h["roles"]["confused"])
    return out

def verify(mimics, session=None):
    room = (session or SOLVER_SESSION)["room"]
    mimics = {str(m).strip().upper() for m in mimics}
    unknown = [m for m in mimics if m not in _ids(room)]
    if unknown:
        return {"error": f"No chest(s) {unknown}."}
    ids, cons = _constraints(room)
    m = {c: c in mimics for c in ids}
    if has_roles(room):     # each speaker's role follows from the answer
        roles = roles_of(room, {c: ("mimic" if v else "normal") for c, v in m.items()})
        for s in room["statements"]:
            m[special(s["speaker"])] = s["speaker"] in roles
    broken = [_clue(s) for vs, check, s in cons if not check({v: m[v] for v in vs})]
    return {"answer": sorted(mimics), "fits_every_clue": not broken, "broken": broken}

def submit_answer(mimics, explanation):
    SOLVER_SESSION["answer"] = sorted({str(m).strip().upper() for m in mimics})
    SOLVER_SESSION["explanation"] = explanation.strip()
    return {"received": True, "answer": SOLVER_SESSION["answer"]}


def start_hint(room, marks, number, previous=None):
    HINT_SESSION.clear()
    HINT_SESSION.update(room=room, marks=dict(marks), number=number,
                        previous=previous, hint=None, rejected=0)

def analyze_marks_tool():
    room, marks = HINT_SESSION["room"], HINT_SESSION["marks"]
    a = analyze_marks(room, marks)
    clue = a.get("clue")
    out = {"status": a["status"], "player_marks": a["marks"] or "none yet",
           "PRIVATE_wrong_marks": a["wrong_marks"],
           "clue": ({"speaker": clue["speaker"], "says": statement_text(clue)} if clue
                    else ("the mimic count" if a["status"] != "complete" else None))}
    for k in ("how", "settles", "kind", "chest", "suppose", "marks_involved"):
        if k in a:
            out[k] = a[k]
    out["note"] = ("PRIVATE fields and 'kind' are for you only: never tell the player which "
                   "mark is wrong or what kind a chest is.")
    out["example_hint"] = symbolic_hint(room, marks, HINT_SESSION["number"])
    return out

def give_hint(hint):
    room = HINT_SESSION["room"]
    hint = hint.strip()
    leaks = names_a_kind(hint, room)
    problems = []
    if leaks:
        problems.append(f"The hint states a chest's kind outright ({leaks}). Point at clues "
                        "and the player's own marks instead; suppositions ('Suppose C is "
                        "Normal...') are fine.")
    import re
    if re.search(r"\b(wrong|incorrect|mistake|mistaken)\b[^.]*\bmark(ed)? (on )?[A-I]\b|"
                 r"\bmark(ed)? (on )?[A-I]\b[^.]*\b(wrong|incorrect|mistake)", hint, re.I):
        problems.append("The hint says which mark is wrong. Say that one of the marks involved "
                        "needs another look instead.")
    if len(hint) > 320:
        problems.append("Keep the hint to one or two sentences.")
    if problems:
        HINT_SESSION["rejected"] += 1
        return {"accepted": False, "problems": problems}
    HINT_SESSION["hint"] = hint
    return {"accepted": True}


from langchain.tools import tool

Kind = Literal["mimic", "normal"]

@tool("get_room")
def get_room_tool() -> dict:
    '''See the room as the player sees it: grid, chests (with their neighbours), every
    statement, silent chests, the mimic count, and the rules. Call this first.'''
    return get_room(SOLVER_SESSION)

@tool("check_statement")
def check_statement_tool(speaker: str, assumptions: dict[str, Kind] | None = None) -> dict:
    '''Read one chest's statement under some assumptions ({"A": "mimic", "C": "normal"}):
    is it true, false or not settled yet, which chests it still depends on, and which kinds
    its speaker can be (Normal chests tell the truth, Mimics lie).'''
    return check_statement(speaker, assumptions, SOLVER_SESSION)

@tool("assume")
def assume_tool(assumptions: dict[str, Kind] | None = None) -> dict:
    '''ONE round of deductions from these assumptions ({"A": "normal"}; {} for none): the
    chests the clues now settle, with the clue each comes from, and any contradiction. Add
    the new facts to your assumptions and call again. A contradiction means at least one
    assumption is wrong.'''
    return assume(assumptions, SOLVER_SESSION)

@tool("count_remaining")
def count_remaining_tool(assumptions: dict[str, Kind] | None = None) -> dict:
    '''Mimics found so far, chests still unknown, and how many mimics are still needed
    (if the mimic count is shown).'''
    return count_remaining(assumptions)

@tool("verify")
def verify_tool(mimics: list[str]) -> dict:
    '''Check a COMPLETE answer (the list of mimics; every other chest is Normal) against
    every clue. Says which clues break. It does not say whether it is the only answer.'''
    return verify(mimics)

@tool("submit_answer")
def submit_answer_tool(mimics: list[str], explanation: str) -> dict:
    '''Submit your final answer: the list of mimics, and an explanation for the player of
    the key deductions in 2 to 5 short sentences.'''
    return submit_answer(mimics, explanation)

# The hint agent gets its own copies of the reading tools, bound to HINT_SESSION. In the game,
# the solver can be checking the next room in the background while the player asks for a
# hint, so the two agents must never share a session.
@tool("get_room")
def hint_get_room_tool() -> dict:
    '''See the room as the player sees it: grid, chests (with their neighbours), every
    statement, silent chests, the mimic count, and the rules. Call this first.'''
    return get_room(HINT_SESSION)

@tool("check_statement")
def hint_check_statement_tool(speaker: str, assumptions: dict[str, Kind] | None = None) -> dict:
    '''Read one chest's statement under some assumptions: is it true, false or not settled
    yet, and which kinds its speaker can be.'''
    return check_statement(speaker, assumptions, HINT_SESSION)

@tool("assume")
def hint_assume_tool(assumptions: dict[str, Kind] | None = None) -> dict:
    '''ONE round of deductions from these assumptions ({} for none): the chests the clues
    now settle, and any contradiction.'''
    return assume(assumptions, HINT_SESSION)

@tool("analyze_marks")
def analyze_marks_tool_() -> dict:
    '''Read the player's marks: whether one clashes with a clue (and which clue), or what
    their next step is. Includes PRIVATE fields that must never be told to the player.'''
    return analyze_marks_tool()

@tool("give_hint")
def give_hint_tool(hint: str) -> dict:
    '''Give the player the hint (one or two sentences). Rejected if it states a chest's kind
    outright or says which mark is wrong; then rephrase and call again.'''
    return give_hint(hint)

SOLVER_TOOLS = [get_room_tool, check_statement_tool, assume_tool, count_remaining_tool,
                verify_tool, submit_answer_tool]
HINT_TOOLS = [hint_get_room_tool, analyze_marks_tool_, hint_check_statement_tool,
              hint_assume_tool, give_hint_tool]


if USE_OFFLINE_MODEL:
    from offline_model import OfflineHintModel, OfflineSolverModel
    solve_model, hint_model = OfflineSolverModel(), OfflineHintModel()
else:
    from langchain_openai import ChatOpenAI
    solve_model, hint_model = (
        ChatOpenAI(model=MODEL, temperature=t, base_url=OPENROUTER_BASE_URL,
                   api_key=os.getenv("OPENROUTER_API_KEY"))
        for t in (SOLVE_TEMPERATURE, HINT_TEMPERATURE))


SOLVER_PROMPT = '''You are an expert player of Mimic Logic, solving a room step by step.
Every chest is Normal (always tells the truth) or a Mimic (always lies). Chests that say
nothing could be either kind. Your job: find which chests are mimics, using only the clues.
You can't see the answer, and you must not guess. Some rooms also have hidden special chests:
a Betrayer is a Mimic that tells the truth, a Confused chest is Normal but lies. Nothing marks
them: get_room gives a Betrayer count and a Confused count, and in those rooms every count may
be off by 1. Silent chests are never special, and the mimic count includes Betrayers. assume
reports when a chest must (or can't) be special.

How to work:
- Before each tool call, write one short sentence saying what you are doing and why.
- Call get_room first.
- Call assume with what you know ({} at the start). It returns ONE round of new facts. Add them to your assumptions and call assume
  again, until nothing new follows.
- When nothing new follows and chests are still unknown, SUPPOSE one chest's kind (pick a
  chest that many statements mention), add it to the assumptions, and keep calling assume.
  If you reach a contradiction, the supposition was wrong: that chest is the other kind,
  which is now a fact. Drop everything that came from the wrong supposition and continue
  from the facts. Keep facts and suppositions apart in your head.
- Use check_statement to read a statement carefully, and count_remaining for the count.
- When every chest is decided, call verify with the mimics. If a clue breaks, find the
  mistake and fix it.
- Then call submit_answer with the mimics and a short explanation for the player: the key
  deductions in order, in plain words (2 to 5 sentences).
- Every reply must call a tool until submit_answer is done. After it, reply with one
  sentence and stop.'''

HINT_PROMPT = '''You help a player who is stuck on a Mimic Logic room. Every chest is Normal
(always tells the truth) or a Mimic (always lies); chests that say nothing could be either.
The player has marked some chests with what they think, and asked for a hint. Some rooms have
hidden special chests (a Betrayer is a Mimic that tells the truth; a Confused chest is Normal
but lies) and give counts that may be off by 1. Never say which chests are special.

How to work:
- Call get_room, then analyze_marks: it tells you what the player's marks show about their
  thinking (a mark that clashes with a clue, or their next step) and includes an
  example_hint. You may use check_statement and assume to understand the situation.
- Then call give_hint with ONE hint of one or two sentences, spoken to the player ("you").
  Hint 1 is subtle: point them at the right clue (and their own marks, if they matter).
  Hint 2 is more direct: say what that clue does, e.g. which marks it clashes with, or
  that it settles a particular chest, or a supposition worth testing ("Suppose C is
  Normal...").
- Base the hint on the player's marks: if a mark clashes with a clue, steer them back to
  that clue without saying which mark is wrong.
- NEVER state a chest's kind outright ("B is a mimic", "C must be Normal") and never say
  which mark is wrong. Quoting a chest's statement is fine.
- If give_hint rejects the hint, rephrase it and call give_hint again. After it is
  accepted, reply with one sentence and stop.'''


from langchain.agents import create_agent
from langchain.agents.middleware import (ModelCallLimitMiddleware, ToolCallLimitMiddleware,
                                         ToolRetryMiddleware, after_model, wrap_model_call)
from langchain_core.messages import HumanMessage

@wrap_model_call
def one_tool_call_at_a_time(request, handler):
    settings = {**(request.model_settings or {}), "parallel_tool_calls": False}
    return handler(request.override(model_settings=settings))

@after_model(can_jump_to=["model"])
def keep_solving(state, runtime):
    last = state["messages"][-1]
    if last.type == "ai" and not last.tool_calls and SOLVER_SESSION.get("answer") is None:
        return {"messages": [HumanMessage(
                    "You haven't submitted an answer yet, so you are not done. Continue "
                    "with assume, and call submit_answer when every chest is decided.")],
                "jump_to": "model"}
    return None

@after_model(can_jump_to=["model"])
def keep_hinting(state, runtime):
    last = state["messages"][-1]
    if last.type == "ai" and not last.tool_calls and HINT_SESSION.get("hint") is None:
        return {"messages": [HumanMessage(
                    "No hint has been accepted yet. Call give_hint with one or two sentences.")],
                "jump_to": "model"}
    return None

solver_agent = create_agent(
    model=solve_model, tools=SOLVER_TOOLS, system_prompt=SOLVER_PROMPT,
    middleware=[one_tool_call_at_a_time, keep_solving,
                ModelCallLimitMiddleware(run_limit=52), ToolCallLimitMiddleware(run_limit=48),
                ToolRetryMiddleware(max_retries=2, initial_delay=0.5)])

hint_agent = create_agent(
    model=hint_model, tools=HINT_TOOLS, system_prompt=HINT_PROMPT,
    middleware=[one_tool_call_at_a_time, keep_hinting,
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


def solve_room(room, show_trace=True):
    # Run the Solver Agent on a room; return its verdict, answer, explanation and trace.
    start_solving(room)
    steps, error = [], None
    try:
        result = solver_agent.invoke({"messages": [{"role": "user", "content":
                    "Solve this room. Call get_room to see it."}]})
        steps = build_trace(result)
    except Exception as e:                     # API failure, limits, anything
        error = f"{type(e).__name__}: {e}"
    if show_trace:
        print_trace(steps)
    answer = SOLVER_SESSION.get("answer")
    truth = sorted(c for c, v in room["solution"].items() if v == "mimic")
    if answer is None:
        verdict = "no_answer"
    elif answer == truth:
        verdict = "agrees"
    elif verify(answer)["fits_every_clue"]:
        verdict = "room_rejected"              # a second answer: the room is broken
    else:
        verdict = "solver_wrong"
    return {"verdict": verdict, "answer": answer, "explanation": SOLVER_SESSION.get("explanation"),
            "tool_calls": sum(s["step"] == "action" for s in steps), "error": error,
            "steps": steps}


def get_hint(room, marks, number, previous=None, show_trace=False):
    # Run the hint agent; returns (hint, source, steps). number is 1 (subtle) or 2 (direct).
    start_hint(room, marks, number, previous)
    shown = {c: k for c, k in marks.items() if k in ("mimic", "normal")} or "none yet"
    question = (f"The player asks for hint {number} of 2. Their marks: {json.dumps(shown)}."
                + (f" Their first hint was: \"{previous}\"" if previous else ""))
    steps = []
    try:
        result = hint_agent.invoke({"messages": [{"role": "user", "content": question}]})
        steps = build_trace(result)
    except Exception:
        pass
    if show_trace:
        print_trace(steps)
    hint = HINT_SESSION.get("hint")
    if hint:
        return hint, "agent", steps
    return symbolic_hint(room, marks, number), "fallback", steps
