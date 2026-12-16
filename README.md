# sovereign-twin

A self-owned autonomous agent, written in pure Python. No LangChain, no CrewAI,
no AutoGPT, no LlamaIndex: every part of the loop is code in this repository.

**Stage 1 is the core.** A multi-provider brain router, three-layer SQLite
memory, an isolated code sandbox, a self-evolving skill engine, and a
plan / execute / self-correct orchestrator that learns from its own failures.

```
$ python main.py
you > write a script that counts the words in this paragraph and run it
```

---

## The four stages

| Stage | Scope | State |
|-------|-------|-------|
| **1** | Core brain router, long-term memory, code sandbox, self-evolving skills, self-correction loop | **done, this repository** |
| 2 | File factory (Word / Excel / PPT / PDF), Unity C# and Blender `bpy` studio, image + video generation bridge over Colab GPU, research and explanation engine | next |
| 3 | Full GitHub connectors, Gmail API, 24/7 Telegram bot, Docker cloud runtime | planned |
| 4 | Encrypted account vault, universal browser operator (Set-of-Mark DOM + vision) for any site, file delivery of every format and size | planned |

Stage 1 is built so the later stages bolt on without touching the core: every
capability is a `BaseTool` subclass, and the orchestrator discovers it through
the same registry the evolved skills use.

---

## Architecture

```
                        ┌──────────────────────────────┐
   goal ───────────────►│      SovereignOrchestrator   │
                        │  analyze → recall → plan →   │
                        │  execute → observe → heal    │
                        └───────┬──────────────┬───────┘
                                │              │
              ┌─────────────────▼──┐      ┌────▼─────────────────┐
              │    BrainRouter     │      │     MemoryEngine     │
              │ gemini → groq →    │      │ user_profile         │
              │ openrouter → local │      │ episodic_errors      │
              │ JSON tool calling  │      │ conversation_history │
              └────────────────────┘      └────┬─────────────────┘
                                               │
        ┌──────────────────────────────────────▼───────────────────┐
        │                     Tool registry                        │
        │  CodeSandboxTool            EvolvedSkillTool(s)          │
        │  subprocess + timeout       skills/*.py, hot-reloaded     │
        └──────────────────────────────────────────────────────────┘
                                               ▲
                                    ┌──────────┴──────────┐
                                    │    SkillEvolver     │
                                    │ ast check → write → │
                                    │ import → register   │
                                    └─────────────────────┘
```

### The loop

1. **Analyze** the goal.
2. **Recall**: profile facts, past fixes for similar failures, installed skills,
   recent transcript.
3. **Plan** and select a tool. The brain answers with one JSON object:
   `{"type": "tool_call", ...}` or `{"type": "final", ...}`.
4. **Execute** the tool.
5. **Observe** the result (stdout, stderr, exit code, files created).
6. **Self-correct**: a failed script goes back to the brain with its error and
   every similar past fix, up to `MAX_SELF_HEAL_RETRIES` times. The winning fix
   is written to episodic memory. A script that solved a general problem can be
   promoted into a permanent skill on the spot.

---

## Folder structure

```
sovereign-twin/
├── config/
│   └── settings.py          central settings, creates every runtime folder
├── core/
│   ├── brain_router.py      Gemini / Groq / OpenRouter / local, fallback chain,
│   │                        safe JSON extraction, tool calling, code repair
│   ├── memory_engine.py     SQLite: profile, episodic errors, transcript
│   ├── skill_evolver.py     load, validate, promote and hot-register skills
│   └── orchestrator.py      the thinking loop and its self-healing
├── tools/
│   ├── base_tool.py         the contract every capability implements
│   └── code_sandbox.py      isolated subprocess execution with a timeout
├── skills/                  evolved skills live here (SKILL_META + run)
├── workspace/
│   ├── sandbox/             one throw-away folder per code run
│   └── outputs/             generated artifacts
├── data/                    sovereign_memory.db
├── tests/
│   └── test_stage1.py       59 unit tests, no API keys needed
├── main.py                  interactive console
├── requirements.txt
└── .env.example
```

---

## Install and run

Requires Python 3.11+ (the code also runs on 3.10).

```bash
git clone https://github.com/eazab204-crypto/sovereign-twin.git
cd sovereign-twin
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # then add at least one provider key
python main.py
```

The folders `workspace/`, `workspace/sandbox/`, `workspace/outputs/`, `skills/`
and `data/` are created automatically on first start.

### Configuration

| Variable | Purpose |
|----------|---------|
| `GEMINI_API_KEY` | Google Gemini (free tier works) |
| `GROQ_API_KEY` | Groq, OpenAI-compatible |
| `OPENROUTER_API_KEY` | OpenRouter, OpenAI-compatible |
| `LOCAL_LLM_URL` | Ollama or llama.cpp server, e.g. `http://127.0.0.1:11434`. Empty = off |
| `LOCAL_LLM_MODEL` | model name for the local server |
| `PRIMARY_PROVIDER` | first provider tried: `gemini`, `groq`, `openrouter`, `local` |
| `MAX_SELF_HEAL_RETRIES` | repair attempts before giving up on a broken script (default 3) |
| `REQUEST_TIMEOUT_SECONDS` | per-request timeout (default 60) |

Any single provider is enough. The router walks the chain: a `429`, a timeout or
a malformed answer on the primary moves the task to the next provider instead of
failing it.

### Console

```
/goal <text>        run a goal through the thinking loop
/fact set <k> <v>   teach a durable fact (values parse as JSON when they can)
/fact get <k>       read one fact back
/profile            everything the twin knows about you
/skills             installed skills
/history            this session's transcript
/stats              brain, memory and skill counts
/clear              clear this session
/quit               leave
```

Anything that is not a command is treated as a goal. One-shot runs:
`python main.py --goal "..."`, `python main.py --facts`, `python main.py --skills`.

---

## Test it

```bash
python -m unittest tests/test_stage1.py -v
```

59 tests, no network and no API keys. They cover:

* `Settings` creating every folder and deriving paths from an overridden root.
* `MemoryEngine`: typed facts, profile context, episodic errors with fixes,
  relevance-ranked `find_past_fixes`, transcript ordering and limits, stats.
* `CodeSandboxTool`: stdout on success, stderr and exit code on failure, files
  created (including nested), timeout kill, run isolation, secrets stripped from
  the child environment, argument validation.
* `SkillEvolver`: promotion writes a documented module, the skill is callable
  immediately (hot reload), `ast` validation rejects broken code and missing
  `run`, bad names are refused, hand-written skills load, one broken file does
  not stop boot, removal works, async skills work.
* `BrainRouter`: JSON extraction from bare, fenced, prose-wrapped and nested
  output; provider ordering; payload shapes; the fallback chain moving past a
  429; `AllProvidersFailed` when everything is down.
* `SovereignOrchestrator`: answer round trip, tool call then answer, self-heal
  with the fix written to memory, retry budget exhaustion, skill promotion from
  a working script, unknown tool handled, step budget, memory reaching the
  planner.

---

## Adding a capability (Stage 2, 3, 4)

```python
from tools.base_tool import BaseTool

class ExcelFactoryTool(BaseTool):
    name = "excel_factory"
    description = "Build a formatted .xlsx from a table spec."
    parameters_schema = {
        "type": "object",
        "properties": {"spec": {"type": "object"}},
        "required": ["spec"],
    }

    async def execute(self, **kwargs):
        ...                      # returns a dict
        return {"ok": True, "path": "/workspace/outputs/report.xlsx"}
```

Register it and the orchestrator will plan with it on the next step. Nothing in
`core/` changes.

## Notes on safety

* The sandbox runs each script in its own folder with a hard timeout, and the
  child process never inherits API keys or other secrets.
* The sandbox is process isolation, not a security boundary against hostile
  code. Stage 3 adds the containerised runtime for that.
* Memory lives in `data/sovereign_memory.db`, on your machine, in plain SQLite.
