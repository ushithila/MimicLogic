# Mimic Logic: Puzzle Generator, Solver and Player Tracker

Generates grid-based Mimic Logic rooms with the basic rules (Normal chests tell the truth, Mimics lie), solves them, gives players hints, and adapts to how each player plays. Every room is checked by the symbolic solver and has exactly one answer.

Three agents, all built with LangChain's `create_agent` on `openai/gpt-4.1-mini` through OpenRouter:

- **The Puzzle Generator** (`Mimic_Logic_ReAct_Generator.ipynb`): designs each room, reads the solver's feedback, and revises. If it fails, the **algorithmic generator** (`generator_agent.py`) makes the room instead.
- **The Puzzle Solver** (`Mimic_Logic_ReAct_Solver.ipynb`): solves each room like a player, one deduction at a time, as a safety net for the generator; and gives players **hints** based on the chests they've marked.
- **The Player Tracker** (`Mimic_Logic_ReAct_Tracker.ipynb`): after each room, decides the level move and tunes the next rooms (statement types to practise, a step easier or harder) from how the player solved: right or wrong, hints, time, and which statements their wrong answers broke.

Under them sit plain-Python cores, no language model: the **symbolic solver** (`solver.py`, always right) and the tracker's built-in rules (`player_tracker.py`). Every agent falls back to these if it fails.

## Files

| File | What it does |
| --- | --- |
| `play.py` | **Play the game in the terminal**: generates a room, verifies it, asks for your answer, checks it, and keeps score |
| `game_log.jsonl` | Created by `play.py`: one line per room played (answer, right or wrong, time taken, level, chests, mimic positions, hints used, marks) |
| `logic_settings.py` | The on/off switches for each kind of logic (statement types, patterns, self-statements, traps, quiet rooms, hidden count), saved to `logic_settings.json` |
| `room_bank.py` | A bank of ready-made rooms: while you solve, it builds the rooms you can reach next, so the game rarely waits for the agent |
| `Mimic_Logic_ReAct_Generator.ipynb` | The ReAct generator agent: tools, agent, trace, and evaluation, in the same structure as the course's LangChain ReAct tutorial |
| `mimic_agent.py` | The generator notebook's agent (Sections 1–4) as an importable module, used by `play.py` |
| `Mimic_Logic_ReAct_Solver.ipynb` | The ReAct solver agent and hint agent: step tools, agents, traces, and evaluation |
| `solver_agent.py` | The solver notebook's agents (Sections 1–4) as an importable module, used by `play.py` |
| `Mimic_Logic_ReAct_Tracker.ipynb` | The ReAct Player Tracker agent: tools, agent, trace, and evaluation with simulated players |
| `tracker_agent.py` | The tracker notebook's agent (Sections 1–4) as an importable module, used by `play.py` |
| `player_tracker.py` | The Player Tracker's core: room scores, skill per statement type, level rules, plan checks, and simulated players for testing |
| `puzzle.py` | Rules and instructions text, the statement types and what they mean, design checks (giveaways, repeats), and the text renderer. Shared by everything. |
| `solver.py` | The **symbolic solvers**: brute force (`solve_all`), step-by-step with a readable trace (`solve_with_trace`), the answer checker, single deduction steps (`one_step`) and the hint analysis (`analyze_marks`, `symbolic_hint`) |
| `check_mimics.py` | Checks whether some chests are mimics more often than chance (from your game log, or a fresh sample) |
| `generator_agent.py` | The algorithmic generator and a command-line tool |
| `offline_model.py` | Optional. Scripted stand-ins for the models (not LLMs), to run both notebooks and the game without an API key or as a demo backup |
| `sample_rooms.json` | One sample room for each level, 1 to 5, from the algorithmic generator |
| `requirements.txt` | The Python packages the notebook needs |

Keep all files in the same folder.

## Getting started

### What you need

- **Python 3.10 or newer** ([python.org](https://www.python.org/downloads/)). On Windows, tick **"Add Python to PATH"** during the install.
- **VS Code** with the **Python** and **Jupyter** extensions (both by Microsoft), or a Google account for Colab.
- An **OpenRouter API key** from [openrouter.ai/settings/keys](https://openrouter.ai/settings/keys). Each room costs a few model calls; with `gpt-4.1-mini` that is well under a cent per room, and the 7-room evaluation costs a few cents.

### Option A: run locally in VS Code

**1. Get the code.**

```bash
git clone https://github.com/ushithila/MimicLogic.git
cd MimicLogic
```

Then open the folder in VS Code (**File → Open Folder**).

**2. Create a virtual environment and install the packages.** Open a terminal (**Terminal → New Terminal**) and run these **one line at a time**:

Windows (PowerShell):
```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

Mac / Linux:
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

The prompt should now start with `(.venv)`. On Windows, if activating says scripts are disabled, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once and try again.

**3. Add your API key.** Create a file named `.env` in the project folder (not `.env.txt`) containing one line, with no quotes or spaces:

```text
OPENROUTER_API_KEY=sk-or-v1-...
```

`.env` is listed in `.gitignore`, so it is never uploaded. **Never commit your key.** If it is ever pushed to GitHub, delete it on OpenRouter and create a new one.

**4. Pick the kernel.** Open `Mimic_Logic_ReAct_Generator.ipynb`, click **Select Kernel** (top right) → **Python Environments** → the one marked `.venv`. If VS Code offers to install the Python and Jupyter extensions instead, accept, reload, and try again.

**5. Run it.** Click **Run All**. The first `!pip install` cell is harmless if everything is already installed. You should see `OPENROUTER_API_KEY is available.` near the top.

### Option B: run in Google Colab

1. Upload `Mimic_Logic_ReAct_Generator.ipynb` (or `Mimic_Logic_ReAct_Solver.ipynb`) to Colab.
2. Open the **Files** panel (📁) and upload `puzzle.py`, `solver.py`, `generator_agent.py`, `logic_settings.py`, `player_tracker.py`, and `offline_model.py` next to it.
3. Open **Secrets** (🔑), add `OPENROUTER_API_KEY` with your key, and toggle notebook access on.
4. In Section 2, uncomment the Colab cell that loads the key.
5. **Runtime → Run all.**

Colab forgets uploaded files when the session ends, so re-upload the `.py` files each time.

### Without an API key

In Section 2, set `USE_OFFLINE_MODEL = True`. Either notebook then runs end to end with scripted stand-ins instead of the model: useful for checking your setup, or as a backup if the internet fails during a demo. Its rooms are valid but not designed by a model, and the LLM judge is skipped.

## Playing the game

After the setup above, run from the project folder (with `.venv` active):

```bash
python play.py                 # rooms designed by the ReAct agent (needs the API key)
python play.py --fast          # instant rooms from the algorithmic generator, no key
python play.py --level 4       # start at level 4 instead of 1 (for testing and demos)
python play.py --trace         # also show the agent's Thought/Action/Observation trace
python play.py --offline       # the agent harness with the scripted stand-in, no key
python play.py --no-bank       # generate every room on demand (see "Room bank" below)
python play.py --no-log        # don't write results to game_log.jsonl
python play.py --no-solver-check   # don't have the Solver Agent solve each room first
```

The game opens on a **home screen**:

```
  1. Continue (level 3, 4/5 correct)
  2. New game (back to level 1, score reset)
  3. Logic settings (all logic on)
  4. Rules
  5. Quit
```

Going to the home screen doesn't lose anything: **Continue** picks up at the same level, score and streak, and a room you left with `m` comes back exactly as it was. **New game** (after a confirmation) starts again from the starting level.

Each round, the generator makes a room and the solver checks it has exactly one answer before you see it. The room shows its number and level ("ROOM 3 · Level 2") and how many mimics it holds ("Mimics: 2"). At level 5 the count is hidden ("The mimics have aggressively taken over the hint system to hide their numbers.").

Type the letters of the chests you think are mimics (`B D`). A wrong answer is explained ("You marked 2 mimic(s), but this room has 1", or "You marked B as a Mimic, but its statement ... would be true"), and you can see the solver's reasoning: the Solver Agent's explanation (with the agent) and the symbolic solver's step-by-step trace.

During a room:

| Type | What it does |
| --- | --- |
| `B D` | answer: B and D are the mimics |
| `+A` | mark A as a mimic (you think) |
| `-B` | mark B as normal (`+A -B` does both) |
| `?A` | clear A's mark |
| `h` | a hint (two per room) |
| `r` | the rules, then the room again (so the question stays on screen) |
| `s` / `m` | skip the room / go to the home screen (the room, your marks and hints are kept for Continue) |

### Hints

Mark chests as you work them out, then type `h`. The hint reads your marks:

- if one of them clashes with a clue, it steers you back to that clue (without saying which mark is wrong);
- if they're right so far, it points at the clue that settles a chest next;
- if nothing settles a chest directly, it suggests something to suppose and test.

**Hint 1** is subtle ("Something in your marks doesn't fit. Take a close look at C's statement."). **Hint 2** is more direct ("Follow your marks through the clues one at a time: you'll reach C's statement, ..., and it stops fitting. One of your marks needs another look."). No hint ever states a chest's kind outright: the hint agent's `give_hint` tool rejects any hint that does ("B is a mimic") and makes it rephrase.

**Using both hints:** a right answer keeps you at the same level instead of moving you up. A wrong answer still moves you down (otherwise hints would be a free way to never drop a level).

With the agent, hints come from the **hint agent** (`solver_agent.py`); with `--fast`, or if the agent fails, from `symbolic_hint` (the same analysis, fixed wording).

### The Solver Agent's check

With the agent (`python play.py` or `--offline`), every room is also solved by the **Solver Agent** before you see it, in the background with the room bank. If it finds a different answer that fits every clue, the room has two answers and is thrown away. The game then says "Verified: this room has exactly one answer, and the Solver Agent solved it independently." `--no-solver-check` turns this off (it roughly doubles the API calls per room, though they are cheap). `--trace` shows both agents' traces. Answering `n` to "Play another?" also goes back to the home screen; Ctrl+C quits. Without an API key, `play.py` starts with the algorithmic generator automatically.

### Logic settings (on/off switches)

**Logic settings** on the home screen lists every kind of logic with a number. Type a number (or several, like `1 15`) to switch them on or off, `a` to switch everything back on, and `b` to go back:

- **Statements:** each of the six chest statements ("Chest X is a mimic", "Exactly one of...", "...next to a mimic", and so on)
- **Patterns:** each of the five patterns (same row, same column, L shape, diagonal, no two side by side)
- **Extras:** chests talking about themselves, direction words ("the chest to my right"), varied chest placement (off: chests fill the grid in order), the "I am not a mimic" trap, quiet rooms, and the hidden mimic count at level 5
- **Game:** the Player Tracker (off: one right answer moves you up a level, one wrong answer moves you down)

Levels still decide *when* each kind of logic appears; a switch decides *whether* it can appear at all. Both generators follow the switches, the agent's `check_room` rejects anything switched off, the room bank only hands out rooms that fit (rooms that don't fit are kept in case you switch it back on), and new-level announcements skip anything that's off. The switches are saved to `logic_settings.json`, so they last between games, and each line in `game_log.jsonl` records which switches were off.

Some combinations rule out the usual room for a level. For example, level 1 with "Chest X is a mimic" off has no possible room: three chests, one mimic and only "is not a mimic" always give the answer away. Then the room uses other clue types that are on, or the layout of a higher level, and the game says so ("This room uses a level 2 layout, because your logic settings rule out a level 1 room"). The agent's brief checks this before the agent starts, so no API calls are spent on an impossible brief. At least one of the six chest statements must stay on: patterns alone can't make a room, because every chest would repeat the same few lines.

In code:

```python
from logic_settings import LogicSettings
logic = LogicSettings.load()             # everything on if there's no saved file
logic.set("next_to", False)
logic.set("pattern:diagonal", False)
room, trace = generate_room(agent, level=3, show_trace=False, logic=logic)
room = GeneratorAgent().generate(profile={"level": 3}, logic=logic)
logic.fits(room)                         # True if the room uses only what's on
```

### Progressive difficulty: the Player Tracker

You start at level 1 (or `--level`). After each room the **Player Tracker** decides what comes next:

- **The level move.** A clean, quick solve moves you up straight away; otherwise you move up once your rooms at the level average well (a clean solve counts 1, one hint 0.75, both hints 0.5, wrong 0, a little more or less for speed). Two misses in your last three rooms at a level move you down; one miss after good rooms doesn't. A right answer with both hints never moves you up.
- **Practice.** When your wrong answers keep breaking statements of one type (the solver checks which statements your answer can't fit), the next rooms include more of that type, and the game tells you: "The next rooms include more "If ... then ..." clues, to practise them."
- **A step easier or harder** inside the level, after a rough patch or when you're cruising.

With the agent, the **Tracker Agent** makes these decisions, using the same numbers through its tools; its plans are checked against the rules above, and the built-in rules decide if it fails. It plans while you read your result, so there is rarely a wait. With `--fast`, the built-in rules decide. Long-term skills (per statement type) also come from earlier games in `game_log.jsonl`; levels start fresh each game.

Switch the tracker off in **Logic settings → Game** to go back to the simple rule: each right answer moves you up, each wrong answer moves you down (`STREAK_TO_MOVE = 1` at the top of `play.py`; set it to 2 or 3 to need that many in a row).

In tests with simulated players (the tracker notebook, Section 6), levels changed about half as often as with the simple rule and settled near each player's real skill, and a weak statement type was found about 3 times in 4.

The first time you reach a level, the game lists what's new there (for example, at level 3: "If ... is a mimic, then ... is a mimic", "... is next to a mimic", and quiet rooms). The pattern definitions only appear in the rules once patterns are unlocked at level 4.

### Results log

Every room played is added to `game_log.jsonl`, one JSON line per room: the room id, level, number of chests, grid, silent chests, the mimics and their positions, the player's answer, whether it was right, how long it took (seconds), whether it was skipped, how many hints were used and the marks at the time, the statement types a wrong answer broke (`misread_types`), the Solver Agent's verdict, the level afterwards, and the Player Tracker's plan (`tracker`: who decided, the move, focus types, difficulty shift, reasons). It is the raw data for playtesting and the Player Tracker. Add `game_log.jsonl` (and `logic_settings.json`, each player's own switches) to `.gitignore` unless you mean to share them.

To check that no chest is a mimic more often than chance (the agent used to favour Chest B):

```bash
python check_mimics.py                 # rooms you've played (game_log.jsonl)
python check_mimics.py --sample 200    # 200 fresh rooms per level from the algorithmic generator
python check_mimics.py --sample 20 --agent   # fresh rooms from the agent (uses API credits)
```

Rooms are grouped by level and number of chests, and a chest is flagged when it is a mimic more than 1.5 times as often as expected.

### Room bank (why most rooms appear without waiting)

The agent takes about 10–30 seconds to design a room, so the game keeps a **bank** of finished, verified rooms (`room_bank.py`):

- While you solve a room, a background worker builds the rooms you can reach next. With the Player Tracker that's up to three (stay, up, down, in that order, since staying can follow any answer); with the simple rule, two (the levels a right and a wrong answer take you to). Nothing else is built, so no API credits go on levels you won't reach, and leftover rooms are kept for later.
- Rooms are built with the tracker's current plan (focus types, difficulty), so a room built ahead may not reflect a plan made after it.
- Whether the next room is ready depends on how fast you solve: a room you finish in a few seconds may beat it.
- The bank is saved to `room_bank_agent.json`, and a saved room for any level is used before a new one is built, so rooms left over from last time are ready straight away.
- Rooms are built **one at a time**: the agent keeps its working state in one shared place (`SESSION`), so two rooms built at once would overwrite each other.
- Every room is re-verified when it is loaded from the file, and rooms saved under older rules are discarded (each room records `rules_version`). If the agent can't build a room (e.g. no internet), the game uses the algorithmic generator for that room.

`--trace` turns the bank off, so background traces don't print over the game. To start with a fresh bank, delete `room_bank_agent.json`. Add `room_bank_*.json` to `.gitignore`: each player's bank is their own. With the Solver Agent's check on, each banked room has already been solved independently too.

The game screen can use the same bank:

```python
from room_bank import RoomBank
from mimic_agent import agent, generate_room

bank = RoomBank(lambda level: generate_room(agent, level=level, show_trace=False)[0])
bank.want([1])               # build a level 1 room in the background
room = bank.get(1)           # straight away when a level 1 room is ready
bank.want([2, 1])            # while the player solves it: the harder and easier next rooms
```

## Running the notebook

| Section | What it does | Time |
| --- | --- | --- |
| 1–2 | Imports, API key, model choice | seconds |
| 3 | The tools, tested directly (a format error, an ambiguous room, a rejected and an accepted submit) | seconds |
| 4 | Builds the agent: `@tool` wrappers, model, system prompt, guardrails | seconds |
| 5 | Generates a level 2 and a level 4 room, with the full **Thought → Action → Observation** trace and the solver's reasoning | about 30 s per room |
| 6 | Evaluates 7 seeded rooms across levels 1–5, runs the LLM judge, and prints a failing trace for error analysis | about 3–4 minutes |
| 7 | Ideas for improving the agent | — |

Results vary between runs (the model's temperature is 0.7), so run Section 6 two or three times before drawing conclusions.

To print the full trace of one evaluation case:

```python
print_trace(next(r for r in baseline_records if r["id"] == "level5_a")["steps"])
```

### The solver notebook (`Mimic_Logic_ReAct_Solver.ipynb`)

| Section | What it does | Time |
| --- | --- | --- |
| 1–2 | Imports, API key, models (temperature 0 for solving, 0.5 for hints) | seconds |
| 3 | The step tools and hint tools, each tried directly | seconds |
| 4 | Builds the solver agent and the hint agent: `@tool` wrappers, prompts, guardrails | seconds |
| 5 | Solves a level 3 room with the full trace, then gives hints with no marks and with a wrong mark | about 30 s |
| 6 | Evaluates solving (10 rooms, levels 1–5) and hints (4 rooms × 3 situations × 2 hints) | a few minutes |
| 7 | Ideas for improving the agents | — |

### The tracker notebook (`Mimic_Logic_ReAct_Tracker.ipynb`)

| Section | What it does | Time |
| --- | --- | --- |
| 1–2 | Imports, API key, model (temperature 0.2) | seconds |
| 3 | The tools: player summary (with the built-in plan as a reference), recent rooms, level guide, `propose_plan` (checked against the rules) | seconds |
| 4 | Builds the agent: `@tool` wrappers, prompt, guardrails, `plan_next` | seconds |
| 5 | A simulated player who misreads if-then statements plays 8 rooms; the agent plans the next, with the full trace | seconds |
| 6 | Evaluates the agent with 5 simulated players × 10 rooms (valid plans, level settles near real skill, steady, finds the weak type, agreement with the built-in plan), and compares with the simple rule | a few minutes |
| 7 | Ideas for improving the agent | — |

## Using the generator in the game

Import the agent from `mimic_agent.py` (the same code as notebook Sections 1–4):

```python
from mimic_agent import agent, generate_room
from solver_agent import solve_room, get_hint
from puzzle import render
from solver import check_answer, solve_with_trace

room, trace = generate_room(agent, level=3, show_trace=False)   # levels 1 to 5
# add logic=LogicSettings.load() to follow the player's on/off switches

print(render(room))                              # the room as text
room["solution"]                                 # {"A": "normal", "B": "mimic", ...}
solve_room(room, show_trace=False)["verdict"]    # "agrees" (or "room_rejected": two answers)
get_hint(room, {"A": "mimic"}, number=1)         # (hint text, "agent" or "fallback", trace)

from player_tracker import PlayerTracker
from tracker_agent import plan_next
tracker = PlayerTracker(level=3)
tracker.add(entry)                               # a game-log entry for the room just played
plan = plan_next(tracker)                        # move, level, focus_types, difficulty_shift, message
room, trace = generate_room(agent, level=plan.level, show_trace=False,
                            plan={"focus_types": plan.focus_types,
                                  "difficulty_shift": plan.difficulty_shift})
check_answer(room, player_answer)                # (False, "You marked A as a Mimic, but ...")
solve_with_trace(room)["trace"]                  # the solver's step-by-step reasoning
```

`play.py` is a complete example of this loop (including marks and hints). `generate_room` always returns a valid room. If the agent fails to deliver one, it falls back to the algorithmic generator and records `"source": "fallback"` in `room["meta"]`.

## Troubleshooting

| Problem | Fix |
| --- | --- |
| Changed an agent in a notebook, but `play.py` behaves the old way | `mimic_agent.py`, `solver_agent.py` and `tracker_agent.py` are copies of Sections 1–4 of the generator, solver and tracker notebooks. Make the same change there. |
| `ImportError: cannot import name 'solve_all' from 'puzzle'` | The solvers moved to `solver.py`. Import them from there (`from solver import solve_all`), and restart the notebook kernel. |
| `play.py` crashes with "No module named 'dotenv'" when you click Run | VS Code is using the wrong Python. Run `.venv\Scripts\activate`, then `python play.py`, or pick the `.venv` interpreter (**Python: Select Interpreter**). |
| `ModuleNotFoundError: No module named 'puzzle'` | The `.py` files aren't in the same folder as the notebook, or VS Code opened a different folder. |
| `ModuleNotFoundError: No module named 'langchain'` | The notebook is using the wrong kernel. Select the `.venv` one. |
| `Missing OPENROUTER_API_KEY` | `.env` is missing, misnamed (`.env.txt`), or not in the notebook's folder. Check the variable name exactly. |
| Pasting several commands shows `>>` and nothing runs | PowerShell is waiting for more input. Press `Ctrl+C`, then run the commands one at a time. |
| Install fails with "access denied" in a OneDrive folder | OneDrive is syncing `.venv`. Pause OneDrive while installing, or keep the project outside OneDrive. |
| Every room shows `(fallback)` | Read a trace (Section 6, Step 4). It shows where the agent got stuck. |
| `git push` is rejected with "fetch first" | Someone pushed first. Run `git pull origin main --no-edit`, then push again. Never use `--force` on a shared repo. |

## How the ReAct agent works

The model designs each room; the solver keeps it honest.

| Tool | What it does |
| --- | --- |
| `get_design_brief` | A random design brief for the chosen level: grid, where each chest goes (random cells, so rooms get gaps, corners and different shapes), which chests are the mimics (picked in code, so every chest is equally likely), allowed statement types, silent chests (sometimes a quiet room or a trap), target difficulty, and a creative twist |
| `check_room` | Validates a draft and reports: format errors; statements that break the intended answer, with **suggested fixes**; duplicate and giveaway statements (`design_problems`); mismatches with the brief; how many answers the room has (with competing answers if ambiguous, and **tested changes** that make it uniquely solvable); and difficulty against the brief (with tested changes that hit the target when a unique room is too easy or too hard) |
| `statement_options` | Suggests valid statements for a chest when the model is stuck |
| `submit_room` | Delivers the room, only if the solver confirmed exactly one answer |

Guardrails (LangChain middleware):

| Guardrail | Why |
| --- | --- |
| `one_tool_call_at_a_time` | Stops the model checking two drafts at once, which made "the last checked draft" ambiguous |
| `keep_going_until_submitted` | Sends the model back if it stops with plain text before a room is accepted |
| `ModelCallLimitMiddleware` (24), `ToolCallLimitMiddleware` (20) | Budgets, so a confused agent can't loop forever |
| `ToolRetryMiddleware` | Retries a tool that raises an exception |

Each one came from a failure found in a trace during evaluation; the notebook explains each next to its code.

## How the Player Tracker works

| Tool | What it does |
| --- | --- |
| `get_player_summary` | Level, recent accuracy and room scores, hints per room, speed, this level's rooms, skill per statement type, the last room, and the **built-in plan** with its reasons (a reference, not an order) |
| `get_recent_rooms` | The last few rooms in detail: right or wrong, hints, time vs. expected, statement types, which types a wrong answer broke |
| `get_level_guide` | What each level unlocks, its usual target difficulty, and the rules a plan must follow |
| `propose_plan` | The decision: move (up / stay / down), up to two focus types, a difficulty shift (-1 / 0 / +1), a message to the player, and reasons. Checked by `PlayerTracker.check_plan`: one level at a time; up only after a right answer without both hints; down only after a wrong answer; focus only on unlocked, switched-on types; shifts only when staying; a short message. A rejected plan comes back with the problems |

What it measures, per statement type: how often it appeared, the average room score, **vs. usual** (how the player does in rooms with that type compared with other rooms at the same level and difficulty, so a type that only appears at hard levels isn't blamed for the level), and **misread** (how often a wrong answer broke a statement of that type: the main signal, since rooms mix 4–6 types and right/wrong alone can't say which one tripped the player).

The plan goes to the generators: the agent's brief gets `focus_types` (soft: `check_room` adds a `focus_note` if none is used) and a shifted `target_difficulty`; the algorithmic generator leans on the focus types and makes a few candidate rooms, keeping the one closest to the target difficulty.

## How the Solver Agent works

The Solver Agent gets the room as the player sees it (never the answer) and the steps a player takes, not a one-shot "solve" tool:

| Tool | What it does |
| --- | --- |
| `get_room` | The room as the player sees it: grid, chests and their neighbours, statements, silent chests, mimic count, rules |
| `check_statement` | One statement under some assumptions: true, false or not settled yet, and which kinds its speaker can be |
| `assume` | **One round** of deductions from the assumptions (and any contradiction). The agent adds the new facts and calls again; when nothing new follows, it has to suppose something |
| `count_remaining` | Mimics found, chests left, mimics still needed |
| `verify` | Whether a complete answer fits every clue (not whether it's the only one) |
| `submit_answer` | The answer, with a short explanation for the player |

`solve_room(room)` returns a verdict: `agrees` (found the room's answer), `room_rejected` (found a *different* answer that fits every clue: the room has two answers), `solver_wrong` (its answer breaks a clue: a reasoning slip), or `no_answer` (ran out of budget). Only `room_rejected` stops a room from being shown, since the symbolic check has already proved the room has one answer. In testing on rooms with a clue removed (so they had two answers), the Solver Agent caught the problem whenever it landed on the answer the room hadn't stored: about 60% of the time, since one solve finds one answer. The symbolic check catches every case; the agent is a second, independent check.

The **hint agent** shares the reading tools and adds `analyze_marks` (the symbolic solver's reading of the player's marks: a clashing clue, the next step, or a supposition to test, plus private notes on which marks are wrong) and `give_hint` (rejects hints that state a chest's kind or say which mark is wrong). Same guardrails as the generator (one tool call at a time, keep going until done, call limits, retries).

The solver notebook's Section 6 evaluates both: solving rooms from every level (solved, budget, step-by-step reasoning, explained) and hints in three situations (no marks, right marks, a wrong mark: delivered, no giveaway, on target, hint 2 differs from hint 1).

### Agent levels

| Level | Grid | Chests | Statement types | Mimic count | Silent chests | Target difficulty |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 2x2 | 3 | direct only | shown | 1 | 1–2 |
| 2 | 2x2 or 2x3 | 4 | + either-one, same kind | shown | 0 | 2–3 |
| 3 | 2x3 or 3x2 | 4–5 | + if-then, next to, self-statements | shown | 0–1 (quiet room: all but 2) | 2–4 |
| 4 | 3x3 or 2x3 | 5–6 | + pattern | shown | 0–1 (quiet room: all but 2) | 3–5 |
| 5 | 3x3 | 5–7 | all | hidden | 1 | 4–5 |

Level 1 has a silent chest because three chests can't all speak without a giveaway (checked by brute force). From level 3, a **quiet room** (20% of the time) has only two chests speaking, and the mimic count does the rest. A **trap** (30% of the time, when a chest is silent) has one silent chest say "I am not a mimic." Every chest would say that, so it tells you nothing; it counts as silent.

## Algorithmic generator

Python 3.10+, no extra packages.

```bash
python generator_agent.py                          # one room at level 2
python generator_agent.py --level 4 --answers      # show the answer and solver trace
python generator_agent.py --grid 3x3 --chests 6 --hide-count --silent 1
python generator_agent.py --count 10 --json rooms.json
```

How it works:

1. **Decide:** turns a level (1–5) into settings: grid size, chest count, statement types, whether the mimic count is shown, and silent chests.
2. **Build:** places the chests in random cells, picks a hidden answer, then gives each chest a statement that is true if it's Normal and false if it's a Mimic. Statements about a neighbor use direction words ("the chest to my right").
3. **Verify:** the brute-force solver checks every assignment and confirms that exactly one fits.
4. **Revise:** if two answers fit, it rewrites the statement of a chest the answers disagree on and checks again, instead of starting over.
5. **Tag:** records the statement types used (`meta.skills`), solver metrics, and a 1–5 difficulty score.

From code:

```python
from generator_agent import GeneratorAgent
from puzzle import render
from solver import solve_with_trace

gen = GeneratorAgent(seed=42)
room = gen.generate(profile={"level": 3})
print(render(room))
print("\n".join(solve_with_trace(room)["trace"]))
```

Its levels are slightly different from the agent's:

| Level | Grid | Chests | Statement types | Mimic count | Silent chests |
| --- | --- | --- | --- | --- | --- |
| 1 | 2x2 | 3 | direct only | shown | 1 |
| 2 | 2x2 | 4 | + either-one, same kind | shown | 0 |
| 3 | 2x3 | 5 | + if-then, next to, self-statements | shown | 0 (quiet room: 3) |
| 4 | 3x3 | 5 | + pattern | shown | 1 (quiet room: 3) |
| 5 | 3x3 | 6 | all | hidden | 1 |

## Statement types

| type | Reads as |
| --- | --- |
| `is_mimic` | Chest X is a mimic. / The chest to my right is a mimic. |
| `not_mimic` | Chest X is not a mimic. |
| `either_one` | Exactly one of Chest X and Chest Y is a mimic. |
| `if_then` | If Chest X is a mimic, then Chest Y is a mimic. |
| `same_kind` | Chest X and Chest Y are the same kind. |
| `next_to` | Chest X is next to a mimic. (directly left, right, above or below) |
| `pattern` | All the mimics are in the same row / column, form an L shape, fill a diagonal line, or no two mimics are next to each other. |

From level 3, chests can talk about themselves in two ways: "If I am a mimic, then Chest C is a mimic" and "I am next to a mimic". Other self-statements are never used because they give a chest away whichever kind the speaker is: "Exactly one of Chest C and me is a mimic" always makes C a mimic, "Chest C and I are the same kind" always makes C Normal, and "If Chest C is a mimic, then I am a mimic" can only come from a Normal chest. No chest ever says "I am a mimic" (neither kind could), and "I am not a mimic" only appears as the trap.

What the patterns mean exactly (these are also shown to players with the rules):

- **Same row / same column:** there are at least 2 mimics, all in one row (or column). Gaps between them are fine.
- **Diagonal:** the mimics fill one complete diagonal, corner to corner or edge to edge (at least 2 chests long), and there are no other mimics. On a 3x3 grid that allows 6 diagonals: the two corner-to-corner lines (3 chests) and four short ones (2 chests). A diagonal with an empty cell can't be filled, so it never counts.
- **L shape:** exactly 3 mimics, filling 3 of the 4 cells of a 2x2 square.
- **No two mimics next to each other:** no mimic is directly left, right, above or below another mimic.

### What every room avoids

- **Duplicate statements:** no two chests say the same thing ("A and B are the same kind" counts as the same as "B and A are the same kind").
- **Giveaways:** statements that settle a chest they name on their own, whichever kind the speaker is: ones the mimic count makes always true or always false (e.g. "The mimics fill a diagonal line" when the room has 1 mimic), ones only one kind of chest could say (e.g. "Chest B is not a mimic" when there is 1 mimic: a Mimic saying it would make B a mimic too), and ones that settle another chest either way (e.g. "Exactly one of Chest C and me is a mimic" makes C a mimic).
- **More than one trap:** at most one chest says "I am not a mimic."

Both generators avoid these, and the agent's `check_room` reports them as `design_problems`. The evaluation's **design** column checks them.

- **Repeated words:** no two chests say the exact same words, even when they mean different things ("I am next to a mimic" from two chests, or "The chest to my right is a mimic" from two chests): it reads like a repeat.

### Room format

Each room is a JSON object with `id` (unique, e.g. `L2-20261104-130712-a3f9c1`: level, time built, random code), `grid`, `chests`, `statements`, `hints` (`mimic_count`, `show_mimic_count`), `solution`, `rules_version`, and `meta` (generator details). `rules_version` (`puzzle.RULES_VERSION`) goes up whenever a rule changes what a statement means, so old saved rooms can be recognised and discarded.

## Difficulty score

Mainly how many nested assumptions the solver needs ("assume E is a mimic... then assume B is..."), plus a little for compound statements, silent chests, a hidden mimic count, and rooms of 5+ chests. It's a starting estimate to compare against playtest results.
