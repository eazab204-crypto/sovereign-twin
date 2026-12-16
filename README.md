# sovereign-twin

A self-owned autonomous agent, written in pure Python. No LangChain, no CrewAI,
no AutoGPT, no LlamaIndex: every part of the loop is code in this repository.

**Stage 1 is the core.** A multi-provider brain router, three-layer SQLite
memory, an isolated code sandbox, a self-evolving skill engine, and a
plan / execute / self-correct orchestrator that learns from its own failures.

**Stage 2 is the studio.** Four tools hang off that core: a document factory
(Word, Excel, PowerPoint, PDF), a Blender + Unity engineering bench, an image
and video bridge to a free Colab GPU worker, and a research + teaching tool.
A creative director gives all four the same taste: directed prompts, coherent
palettes, layout rules, and three-point lit 3D scenes.

```
$ python main.py
you > write a script that counts the words in this paragraph and run it
```

---

## The four stages

| Stage | Scope | State |
|-------|-------|-------|
| **1** | Core brain router, long-term memory, code sandbox, self-evolving skills, self-correction loop | **done** |
| **2** | File factory (Word / Excel / PPT / PDF), Unity C# and Blender `bpy` studio, image + video bridge over a free Colab GPU, research + teaching tool | **done** |
| 3 | Full GitHub connectors, Gmail API, 24/7 Telegram bot, Docker cloud runtime | next |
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
        │  stage 1  CodeSandboxTool   EvolvedSkillTool(s)          │
        │  stage 2  DocArchitectTool  Game3DStudioTool             │
        │           MediaBridgeTool   ResearchTutorTool            │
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
│   ├── creative_director.py palettes, layout rules, prompt and 3D art direction
│   └── orchestrator.py      the thinking loop and its self-healing
├── tools/
│   ├── base_tool.py         the contract every capability implements
│   ├── code_sandbox.py      isolated subprocess execution with a timeout
│   ├── doc_architect.py     docx / xlsx / pptx / pdf: create, edit, read
│   ├── game_3d_studio.py    Blender bpy scenes, Unity C# scripts
│   ├── media_bridge.py      image / edit / video client for the GPU worker
│   └── research_tutor.py    free web research + the four-section tutor
├── colab_worker/
│   ├── gpu_server.py        FastAPI worker: /health, /generate-image,
│   │                        /edit-image, /generate-video (runs on Colab T4)
│   ├── smoke_test.py        end-to-end check against a live worker
│   └── README_COLAB.md      three steps to start it
├── skills/                  evolved skills live here (SKILL_META + run)
├── workspace/
│   ├── sandbox/             one throw-away folder per code run
│   └── outputs/             generated artifacts
│       ├── docs/            documents
│       ├── 3d/              Blender scripts and exports
│       ├── unity/           C# scripts
│       └── media/           images and video
├── data/                    sovereign_memory.db
├── scripts/
│   └── blender_render_check.py  real headless render, then inspects the PNG
├── tests/
│   ├── test_stage1.py       core: 59 unit tests
│   ├── test_stage2.py       studio + creative director: 80 unit tests
│   └── test_review_fixes.py code-review fixes: 44 unit tests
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
| `COLAB_WORKER_URL` | public URL of the Colab GPU worker. Empty = media bridge off |
| `BLENDER_PATH` | Blender executable (default `blender` on PATH) |
| `UNITY_PATH` | Unity executable (default `Unity` on PATH) |
| `SANDBOX_MEMORY_MB` | Address-space cap for one sandboxed run (default 512) |
| `SANDBOX_CPU_SECONDS` | CPU-time cap for one sandboxed run (default 60) |
| `SANDBOX_MAX_OUTPUT_BYTES` | Captured stdout/stderr cap per run (default 65536) |

Any single provider is enough. The router walks the chain: a `429`, a timeout or
a malformed answer on the primary moves the task to the next provider instead of
failing it.

### Console

```
/goal <text>        run a goal through the thinking loop
/tools              every active tool and skill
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

## Stage 2: the studio

Four tools, all inheriting `BaseTool`, all registered automatically at boot.

### `doc_architect` - the document factory

| action | what it does |
|--------|--------------|
| `create_docx` / `edit_docx` | headings, styled paragraphs, bullets, numbered lists, tables, page breaks |
| `create_xlsx` / `edit_xlsx` | sheets, tables, formulas (`"=SUM(B2:B3)"`), column widths, cell edits |
| `create_pptx` | multi-slide decks with bullets, tables and speaker notes |
| `create_pdf` | clean report PDFs: title, sections, bullets, tables |
| `read_document` | text and tables back out of any of the four |

Content is a small block schema, so the planner composes documents without
touching layout code:

```json
{"action": "create_docx", "filename": "hepatitis.docx", "content": {
  "title": "Acute hepatitis",
  "blocks": [
    {"type": "heading", "text": "Q1", "level": 1},
    {"type": "paragraph", "text": "Pre-icteric phase", "bold": true},
    {"type": "bullets", "items": ["fever", "anorexia"]},
    {"type": "table", "headers": ["Virus", "Genome"], "rows": [["HAV", "RNA"]]}
  ]}}
```

Everything lands in `workspace/outputs/docs/`; path traversal is refused.

### `game_3d_studio` - Blender and Unity

* `generate_blender_scene` turns a scene spec into a complete, `ast`-validated
  `bpy` script: procedural primitives, PBR materials with real Principled BSDF
  nodes, lights, camera, world colour, render settings, and `.glb` / `.fbx` /
  `.obj` export.
* `run_blender_script` validates and executes a `bpy` script.
* `generate_unity_script` writes real C#: player movement, rotator, spawner,
  editor menu tool, or a procedural mesh builder, with brace/paren balance and
  class-name checks.
* `run_unity_batch` drives `Unity -batchmode -nographics -quit -executeMethod`.

If Blender or Unity is not installed, the tool still saves the finished script
and returns the exact command to run it. It never fails the goal.

### `media_bridge` - free GPU images and video

`generate_image`, `edit_image` (img2img from a local file), `generate_video`,
and `health`, all against the FastAPI worker in `colab_worker/gpu_server.py`
(diffusers, SDXL-turbo / SD1.5 / FLUX-schnell / AnimateDiff). Results are
decoded and saved under `workspace/outputs/media/`.

No worker yet? The tool returns a plain explanation and a link to
`colab_worker/README_COLAB.md` instead of throwing, and the rest of the system
keeps working. Nothing here is paid: free Colab T4, public models, no keys.

### `research_tutor` - research and teaching

* `deep_research` searches DuckDuckGo's HTML endpoint (no API key), reads the top
  pages, strips them with BeautifulSoup, and has the brain write a report that
  cites `[1]`, `[2]` against the sources it actually read. If the brain is down,
  you still get the sources and excerpts.
* `pro_tutor` explains any topic in four moves: first principles, analogies and
  memory hooks, a comparison table, and a quiz with an answer key.


### `core/creative_director.py` - the artistic sense

One object, shared by all four tools, so the output of any of them looks like it
came from the same studio.

* **Prompt craft.** `enhance_visual_prompt("a liver", style="cinematic")` returns
  a directed prompt: lighting, camera and composition, textures, colour palette,
  quality tags. Five styles (cinematic, medical, editorial, product, concept
  art), each with its own negative prompt. The media bridge sends the directed
  prompt and keeps the original in its result.
* **Design system.** Three palettes (Modern Dark, Clean Medical, Vibrant Tech)
  with real hex codes, plus layout rules the document factory enforces on its
  own: at most four short bullets per slide, clear heading contrast, tables over
  prose. Word and PDF outputs are themed from the same palette.
* **3D aesthetics.** Every Blender scene gets three-point lighting (key, fill,
  rim), bevel modifiers, smooth shading and Principled BSDF materials with
  palette-derived colours. Pass `"raw": true` in the scene to skip it.

The brain has a matching creativity dial: `mode="creative"` runs at
temperature 0.85 (brainstorming, design, analogies), `mode="precise"` at 0.15
(code, tool calls), `balanced` at 0.4. Tool calls and code repair always run
precise; the tutor runs creative; research runs precise.

```json
{"action": "generate_image", "prompt": "a liver", "style": "medical"}
{"action": "create_pptx", "palette": "Modern Dark", "content": {"...": "..."}}
{"action": "generate_blender_scene", "palette": "vibrant_tech", "scene": {"...": "..."}}
```

---

## Test it

```bash
python -m unittest discover -s tests -v
```

183 tests, no network and no API keys: 59 for the core, 80 for the studio and
the creative director, and 44 for the code-review fixes.
The Stage 2 suite runs a stub Colab worker, stub search pages and stub pages,
and a fake Blender binary, so nothing leaves the machine.

Two things the suite cannot prove on its own, because they need a real GPU and
a real Blender. Both ship as scripts you run once on the machine that has them:

```bash
# real headless render, then the PNG is inspected: dimensions, pixel spread,
# luminance. Exits 2 if no Blender is installed, so "not verified" is loud.
python scripts/blender_render_check.py --blender /path/to/blender
python scripts/blender_render_check.py --dry-run     # print the command only

# a live Colab worker: health, text-to-image, image-to-image, text-to-video,
# each response decoded and checked, artifacts and a JSON report written out
python colab_worker/smoke_test.py --url https://your-tunnel.trycloudflare.com
python colab_worker/smoke_test.py --url http://127.0.0.1:8000 --skip-video
```

Stage 1 covers:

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

Stage 2 covers:

* `Settings`: the new folders (`docs`, `3d`, `unity`, `media`), the three new
  env vars, and the Stage 2 packages in `requirements.txt`.
* `DocArchitectTool`: real `.docx` created and read back (text and tables),
  edited, `.xlsx` with a live formula, cell edits, `.pptx` with tables and
  notes, `.pdf` generated and re-read, bad block types, path traversal,
  unsupported types, missing files.
* `Game3DStudioTool`: generated `bpy` script is valid Python and contains the
  real operators; missing Blender returns a command instead of an exception; a
  fake Blender binary is actually executed and its artifact detected; bad
  primitives and broken `bpy` code refused; all five Unity templates produce
  balanced, class-matching C#; parameter overrides applied; unbalanced braces
  and missing classes refused; Unity batch reports its command.
* `MediaBridgeTool`: image, edit and video against a stub worker (PNG magic
  bytes checked on disk, the local file really sent as base64), health, unset
  URL, unreachable worker, HTTP 503, corrupt base64, missing prompt.
* `ResearchTutorTool`: DuckDuckGo redirects unwrapped, pages fetched and fed to
  the brain, report cites sources, explicit URLs skip the search, a dead brain
  still returns the sources, and the tutor's four sections parse out.
* Wiring: all five tools registered in the orchestrator, a document call and a
  Unity call driven through the real loop, `/tools` inventory, and the media
  bridge degrading cleanly with no worker.
* Creative director: prompt enhancement per style with fallbacks, palette
  lookups and aliases, layout rules that trim and shorten, scene aesthetics that
  add exactly one key/fill/rim light and stay idempotent, print-safe text on
  dark palettes, colour conversions, the creative/precise temperatures reaching
  the provider, and the integration itself: a directed prompt leaving for the
  worker, a beveled three-point Blender script, a deck trimmed to four bullets,
  a dark table whose cells carry the palette fill, and the tutor running in
  creative mode.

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

* The sandbox runs each script in its own folder with a hard wall-clock
  timeout, and the child process never inherits API keys or other secrets.
* Each run is also capped with `setrlimit` on POSIX: address space
  (`SANDBOX_MEMORY_MB`, default 512), CPU seconds (`SANDBOX_CPU_SECONDS`,
  default 60) and file size (64 MB), in its own process group so a timeout kills
  the whole tree. Captured output is truncated at `SANDBOX_MAX_OUTPUT_BYTES`
  (default 65536) so a noisy script cannot exhaust the caller.
* The sandbox is process isolation, not a security boundary against hostile
  code. Stage 3 adds the containerised runtime for that.
* Memory lives in `data/sovereign_memory.db`, on your machine, in plain SQLite.
* Documents and media are written only inside `workspace/outputs/`, and file
  names are refused if they try to climb out of it.
* The media worker is a separate process you start yourself; the agent only
  holds its URL. Nothing is uploaded anywhere unless you start that worker.
* Blender and Unity runs are local subprocesses with a timeout, and their
  absence is reported rather than treated as an error.
