"""
Offline stand-in for the language model (NOT an LLM).

It plugs into LangChain's create_agent exactly where ChatOpenAI goes and
plays the agent's side of the ReAct loop with a fixed script: read the
design brief, draft a room with one clue held back, read the checker's report,
ask for options if the room is ambiguous, revise, and submit.

Use it to test the harness without an API key, or as a demo backup.
Its rooms come from the algorithmic generator, so they are valid but not
designed by a model.
"""

from __future__ import annotations

import json
import random
import uuid
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from generator_agent import GeneratorAgent


class OfflineStandInModel(BaseChatModel):
    seed: int | None = None

    @property
    def _llm_type(self) -> str:
        return "offline-stand-in"

    def bind_tools(self, tools: Any, **kwargs: Any):
        return self

    # ------------------------------------------------------------------
    def _reply(self, thought: str, tool: str | None = None, args: dict | None = None):
        calls = ([{"name": tool, "args": args or {}, "id": f"call_{uuid.uuid4().hex[:8]}",
                   "type": "tool_call"}] if tool else [])
        return ChatResult(generations=[ChatGeneration(
            message=AIMessage(content=thought, tool_calls=calls))])

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        tool_msgs = [m for m in messages if isinstance(m, ToolMessage)]
        if not tool_msgs:
            return self._reply("I'll read the design brief first.", "get_design_brief")

        last = tool_msgs[-1]
        obs = json.loads(last.content) if last.content.startswith("{") else {}
        brief = next(json.loads(m.content) for m in tool_msgs if m.name == "get_design_brief")
        state = self._state(messages, brief)

        if last.name == "get_design_brief":
            draft = dict(state["room"])
            draft["statements"] = [s for s in draft["statements"]
                                   if s["speaker"] != state["held_back"]["speaker"]]
            return self._reply(
                f"The brief asks for {brief['num_chests']} chests on a {brief['grid']} grid. "
                f"I'll hide the mimics at {', '.join(draft['mimics'])} and check a first draft.",
                "check_room", draft)

        if last.name == "check_room":
            if obs.get("status") == "ambiguous" and not state["added_back"]:
                sp = state["held_back"]["speaker"]
                return self._reply(f"The room is ambiguous. I'll see what Chest {sp} could say "
                                   f"to tell the answers apart.",
                                   "statement_options", {"speaker": sp})
            full_checked = sum(isinstance(m, ToolMessage) and m.name == "check_room"
                               for m in messages) >= 2
            if obs.get("status") == "unique" and not full_checked:
                return self._reply("Already unique, but the brief wants more chests to speak. "
                                   "I'll add the last clue back and check again.",
                                   "check_room", state["room"])
            lo, hi = obs.get("target_difficulty", (0, 99))
            change = next((c for c in obs.get("suggested_changes", [])
                           if c.get("action") == "replace"), None)
            if (obs.get("status") == "unique" and full_checked and change
                    and not lo <= obs.get("difficulty", lo) <= hi):
                draft = self._last_draft(messages)
                draft["statements"] = [dict(change["statement"], speaker=change["speaker"])
                                       if st["speaker"] == change["speaker"] else st
                                       for st in draft["statements"]]
                return self._reply(f"Unique, but difficulty {obs['difficulty']} is outside "
                                   f"{lo}-{hi}. I'll use a tested change to {change['speaker']}'s "
                                   "statement.", "check_room", draft)
            if obs.get("status") == "unique":
                return self._reply("Exactly one answer. Submitting the room.", "submit_room",
                                   {"design_note": "Rule out the competing answer using the "
                                                   "last clue added."})
            return self._reply("I'll check the full draft.", "check_room", state["room"])

        if last.name == "statement_options":
            return self._reply("I'll give that chest a statement and check again.",
                               "check_room", state["room"])

        if last.name == "submit_room":
            return self._reply("The room has been delivered to the player.")

        return self._reply("I can't continue.")

    @staticmethod
    def _last_draft(messages):
        for m in reversed(messages):
            if isinstance(m, AIMessage) and m.tool_calls and m.tool_calls[0]["name"] == "check_room":
                return json.loads(json.dumps(m.tool_calls[0]["args"]))
        return {}

    def _state(self, messages, brief):
        """Rebuild the scripted plan from the conversation (deterministic per run)."""
        seed = self.seed if self.seed is not None else hash(json.dumps(brief, sort_keys=True))
        rng = random.Random(seed)
        rows, cols = map(int, brief["grid"].split("x"))
        gen = GeneratorAgent(seed=rng.randrange(10 ** 6))
        s = gen.decide_settings({"level": brief["level"]})
        s.rows, s.cols, s.num_chests = rows, cols, brief["num_chests"]
        s.min_mimics = s.max_mimics = brief["num_mimics"]
        s.mimics = brief.get("mimics")
        s.allowed_types = brief["allowed_types"]
        s.show_mimic_count = brief["show_mimic_count"]
        s.silent_chests = brief["silent_chests"]
        s.quiet_chance = 0.0                      # the brief already sets the silent count
        s.trap_chance = 1.0 if brief.get("trap") else 0.0
        s.patterns = brief.get("allowed_patterns")
        s.allow_self = brief.get("self_statements", True)
        s.directions = brief.get("direction_words", True)
        s.focus_types = brief.get("focus_types")
        if brief.get("chest_positions"):
            s.layout = [tuple(p) for p in brief["chest_positions"].values()]
        s.minimize = False
        r = gen.generate(s)
        room = {"grid_rows": rows, "grid_cols": cols, "chests": r["chests"],
                "mimics": [c for c, v in r["solution"].items() if v == "mimic"],
                "statements": [{k: st[k] for k in ("speaker", "type", "targets")}
                               for st in r["statements"]],
                "show_mimic_count": r["hints"]["show_mimic_count"]}
        clues = [st for st in room["statements"] if st["targets"] != [st["speaker"]]
                 or st["type"] != "not_mimic"] or room["statements"]   # never hold back the trap
        held_back = clues[rng.randrange(len(clues))]
        added_back = any(isinstance(m, ToolMessage) and m.name == "statement_options"
                         for m in messages)
        return {"room": room, "held_back": held_back, "added_back": added_back}


# --------------------------------------------------------------------------
# Stand-ins for the Solver Agent and the hint agent (solver_agent.py)
# --------------------------------------------------------------------------

def _call(thought: str, tool: str | None = None, args: dict | None = None) -> ChatResult:
    calls = ([{"name": tool, "args": args or {}, "id": f"call_{uuid.uuid4().hex[:8]}",
               "type": "tool_call"}] if tool else [])
    return ChatResult(generations=[ChatGeneration(
        message=AIMessage(content=thought, tool_calls=calls))])


class OfflineSolverModel(BaseChatModel):
    """Scripted solver (NOT an LLM): repeat `assume` with everything known; when stuck,
    suppose a chest is a mimic; on a contradiction, undo the last supposition and take
    the other kind as a fact. It rebuilds its state from the conversation each turn."""

    @property
    def _llm_type(self) -> str:
        return "offline-solver"

    def bind_tools(self, tools: Any, **kwargs: Any):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        tools = [m for m in messages if isinstance(m, ToolMessage)]
        if not tools:
            return _call("I'll read the room first.", "get_room")
        room = json.loads(next(m.content for m in tools if m.name == "get_room"))
        ids = [c["id"] for c in room["chests"]]
        last = tools[-1]
        obs = json.loads(last.content) if last.content.startswith("{") else {}
        if last.name == "submit_answer":
            return _call("I've submitted my answer.")

        # Replay the assume results to rebuild facts and the supposition stack.
        facts, stack = {}, []          # stack: [(chest, kind, facts before it)]
        for m in tools:
            if m.name != "assume":
                continue
            r = json.loads(m.content)
            facts = dict(r.get("assumed", {}))
            for f in r.get("new_facts", []):
                facts[f["chest"]] = f["is"]
        # the supposition stack is kept in the thoughts ("Suppose X is a mimic")
        for m in messages:
            if isinstance(m, AIMessage) and m.content.startswith("Suppose "):
                stack.append(m.content.split()[1])
            if isinstance(m, AIMessage) and m.content.startswith("Contradiction"):
                stack.pop()

        if last.name == "assume" and obs.get("contradiction"):
            chest = stack[-1] if stack else None
            if chest is None:
                return _call("Contradiction with no supposition to undo; I'll verify.",
                             "verify", {"mimics": sorted(c for c, k in facts.items() if k == "mimic")})
            # undo: facts from before the supposition, plus the other kind
            before = self._facts_before(messages, chest)
            before[chest] = "normal"
            return _call(f"Contradiction: {chest} can't be a mimic, so it is Normal.",
                         "assume", {"assumptions": before})

        if last.name == "verify":
            if obs.get("fits_every_clue"):
                return _call("Every clue fits. Submitting.", "submit_answer",
                             {"mimics": obs["answer"],
                              "explanation": "I followed the clues one round at a time and "
                                             "tested a supposition where the clues ran out; "
                                             "this is the only arrangement where every "
                                             "statement fits."})
            return _call("Something breaks; I'll start over from nothing.", "assume",
                         {"assumptions": {}})

        unknown = [c for c in ids if c not in facts]
        if last.name == "assume" and not obs.get("new_facts") and not unknown:
            return _call("Every chest is decided. I'll verify the answer.", "verify",
                         {"mimics": sorted(c for c, k in facts.items() if k == "mimic")})
        if last.name == "assume" and not obs.get("new_facts") and unknown:
            pick = unknown[0]
            return _call(f"Suppose {pick} is a mimic and follow it.", "assume",
                         {"assumptions": {**facts, pick: "mimic"}})
        return _call("I'll apply what I know.", "assume", {"assumptions": facts})

    @staticmethod
    def _facts_before(messages, chest):
        """The assumptions in the call that introduced the supposition, minus the chest."""
        for m in reversed(messages):
            if isinstance(m, AIMessage) and m.content.startswith(f"Suppose {chest} "):
                return {c: k for c, k in m.tool_calls[0]["args"]["assumptions"].items()
                        if c != chest}
        return {}


class OfflineHintModel(BaseChatModel):
    """Scripted hint giver (NOT an LLM): read the room and the marks analysis, then give
    the example hint that analyze_marks suggests."""

    @property
    def _llm_type(self) -> str:
        return "offline-hint"

    def bind_tools(self, tools: Any, **kwargs: Any):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        tools = [m for m in messages if isinstance(m, ToolMessage)]
        if not tools:
            return _call("I'll look at the room.", "get_room")
        last = tools[-1]
        if last.name == "get_room":
            return _call("Now what the player's marks say.", "analyze_marks")
        if last.name == "analyze_marks":
            return _call("I'll give the suggested hint.", "give_hint",
                         {"hint": json.loads(last.content)["example_hint"]})
        return _call("Hint given.")


class OfflineTrackerModel(BaseChatModel):
    """Scripted Player Tracker (NOT an LLM): read the summary and propose the baseline
    plan with a message built from it."""

    @property
    def _llm_type(self) -> str:
        return "offline-tracker"

    def bind_tools(self, tools: Any, **kwargs: Any):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        tools = [m for m in messages if isinstance(m, ToolMessage)]
        if not tools:
            return _call("I'll look at the player's progress.", "get_player_summary")
        last = tools[-1]
        if last.name == "get_player_summary":
            base = json.loads(last.content)["baseline_plan"]
            from player_tracker import Plan, PlayerTracker
            msg = PlayerTracker.message(PlayerTracker(base["level"]), Plan(
                base["move"], base["level"], base["focus_types"], base["difficulty_shift"]))
            return _call("The baseline plan fits the data; I'll propose it.", "propose_plan",
                         {"move": base["move"], "focus_types": base["focus_types"],
                          "difficulty_shift": base["difficulty_shift"], "message": msg,
                          "reasons": "; ".join(base["reasons"])})
        return _call("Plan proposed.")
