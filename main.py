#!/usr/bin/env python3
"""sovereign-twin :: Stage 1 console.

Run it, type a goal, watch the twin plan, execute, heal itself and remember.

    python main.py                     # interactive
    python main.py --goal "..."        # one goal, then exit
    python main.py --facts             # what it knows about you
    python main.py --skills            # installed skills
    python main.py --telegram          # 24/7 Telegram bot daemon (Stage 3)
"""

from __future__ import annotations

import argparse
import atexit
import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

from config.settings import Settings  # noqa: E402
from core.brain_router import BrainError, BrainRouter  # noqa: E402
from core.memory_engine import MemoryEngine  # noqa: E402
from core.memory_home import MemoryHome  # noqa: E402
from core.secrets import SecretRedactor  # noqa: E402
from core.orchestrator import OrchestratorError, SovereignOrchestrator  # noqa: E402
from core.skill_book import SkillBook  # noqa: E402
from core.skill_evolver import SkillEvolver  # noqa: E402
from core.files.delivery import engine_from_settings  # noqa: E402
from tools.files_tool import FilesTool  # noqa: E402
from tools.memory_tool import MemoryTool  # noqa: E402
from tools.code_sandbox import CodeSandboxTool  # noqa: E402

BANNER = r"""
   ___  ___ _   _ ___ ___ ___  ___ _____   _____ ___ _  _
  / __|/ _ \ \ / / _ \ __| _ \/ _ \_   _| |_   _|_ _| \| |
  \__ \ (_) \ V /  __/ _||   / (_) || |     | |  | || .` |
  |___/\___/ \_/ \___|___|_|_\\___/ |_|     |_| |___|_|\_|

  sovereign-twin :: stage 1 core + stage 2 studio + stage 3 connectors
"""

HELP_TEXT = """commands
  /goal <text>        run a goal through the thinking loop
  /fact set <k> <v>   teach a durable fact (v is parsed as JSON when it can be)
  /fact get <k>       read one fact back
  /profile            everything the twin knows about you
  /tools              every active tool and skill
  /skills             installed skills
  /history            this session's transcript
  /stats              brain, memory and skill counts
  /clear              clear this session's history
  /quit               leave

anything you type that is not a command is treated as a goal."""


def build_system(settings: Settings, session_id: str = "default") -> Dict[str, Any]:
    """Wire the core, the studio and the connectors together."""
    # One redactor for the whole process: it filters the logs and every payload
    # that leaves for a model, so a key cannot reach either by accident.
    redactor = SecretRedactor.from_settings(settings)
    redactor.add_many(os.getenv(name, "") for name in CHECK_VARIABLES)
    # Any other secret-named variable (a .env entry neither the settings model
    # nor CHECK_VARIABLES knows) is registered too, because the browser reads
    # secrets at run time and a value it never learned cannot be redacted.
    redactor.add_from_environment()
    redactor.install_logging_filter()
    memory = MemoryEngine(settings.memory_db_path)
    router = BrainRouter(settings, redactor=redactor)
    skills = SkillEvolver(settings.skills_dir, memory=memory)
    skills.load_skills()
    sandbox = CodeSandboxTool(
        settings.sandbox_dir,
        memory_mb=settings.sandbox_memory_mb,
        cpu_seconds=settings.sandbox_cpu_seconds,
        max_output_bytes=settings.sandbox_max_output_bytes,
    )
    tools, tool_errors = _build_connector_clients(settings, redactor)
    orchestrator = SovereignOrchestrator(
        settings=settings,
        router=router,
        memory=memory,
        skill_evolver=skills,
        sandbox=sandbox,
        session_id=session_id,
        # The browser client built above, so the planner can drive it directly
        # rather than only through the research team's one-page fetch.
        browser=tools.get("browser"),
    )
    # The brain that owns a conversation: one per session, holding the history,
    # deciding, handing work to a worker, and composing what the person hears.
    # This is the door a message comes through now; the single-goal loop is still
    # there for the scripts that drive one goal directly.
    from core.brain import ConversationBrain

    # Keyed by each tool's own schema name, so the name the planner sees is the
    # name the brain hands work to.
    # Resolved from the orchestrator, so the brain is handed the same tool objects
    # the planner is offered - by the name in their own schema. Keying them off the
    # client objects instead gave the brain no browser at all: the client has no
    # `name`, so the model was told its only worker was a code sandbox.
    brain_tools = {}
    for name in ("browser", "code_sandbox"):
        tool = orchestrator._resolve_tool(name)
        if tool is not None:
            brain_tools[name] = tool
    # The worker that hands him a file: a download that lands in a scratch folder
    # is not an outcome until it has been verified and put where he can take it.
    brain_tools["files"] = FilesTool(engine_from_settings(settings, redactor))
    root = Path(__file__).resolve().parent
    memory_home = MemoryHome(getattr(settings, "memory_dir", None)
                            or (Path.home() / ".sovereign-twin" / "memory"))
    skills = SkillBook(getattr(settings, "procedures_dir", None) or (root / "procedures"))
    brain_tools["memory"] = MemoryTool(memory_home)
    brain = ConversationBrain(session_id=settings.session_id if hasattr(settings, "session_id") else "default",
                              router=router, memory=memory,
                              tools={name: tool for name, tool in brain_tools.items() if tool is not None},
                              memory_home=memory_home, skills=skills)
    orchestrator.brain = brain
    # The closers live in their own list rather than being reached through the
    # dict: a close() that captured the system would make the system reference
    # itself, and a reference cycle is collected whenever the collector feels like
    # it - which is after a Windows test has already tried to delete the folder.
    closers: list = []
    system = {
        "settings": settings,
        "redactor": redactor,
        "memory": memory,
        "router": router,
        "brain": brain,
        "skills": skills,
        "sandbox": sandbox,
        "orchestrator": orchestrator,
        # The clients the outward-facing teams and the workflow adapters reach
        # through. Built here rather than per command, because a team whose whole
        # job is talking to a connector could never install when nothing built one.
        "tools": tools,
        "tool_errors": tool_errors,
        # Anything wired later - a gate, a runtime - registers its own close here,
        # so releasing the system releases what it created too.
        "_closers": closers,
    }
    # Release what this call opened. A long-running console holds these for its
    # whole life, which is right; a caller that builds the system for one job - a
    # test, a one-shot command - has to be able to let go, or Windows cannot
    # remove the folder underneath it.
    system["close"] = lambda: _close_system(closers, memory, sandbox)
    return system


def _close_system(closers: list, memory: Any, sandbox: Any) -> None:
    for part in (memory, sandbox):
        closer = getattr(part, "close", None)
        if callable(closer):
            try:
                closer()
            except Exception:  # noqa: BLE001 - closing twice is not an error
                pass
    for closer in list(closers):
        try:
            closer()
        except Exception:  # noqa: BLE001 - closing twice is not an error
            pass
    del closers[:]


def _build_connector_clients(settings: Settings, redactor: Any) -> tuple:
    """The connector clients this installation can build, and the ones it cannot.

    A bad token must leave a recorded gap, not a client that silently cannot
    authenticate and not a boot that dies: each construction is caught, and the
    failure is carried in ``tool_errors`` so ``--check`` can say it out loud.
    """
    tools: Dict[str, Any] = {}
    errors: list = []
    # The browser is a client now, not a session: constructing it launches
    # nothing, so a boot that never reads a page never starts a browser, and a
    # team that reads pages can install without one having been launched.
    # The delivery engine, rooted at the workspace: media stages a file into its
    # own root under that workspace, so the engine's own allowlist covers it. It
    # is only handed to the teams when a stage root was resolved - the gate stays
    # in workflow_adapters, where a directory nobody chose is still not a root.
    try:
        from core.connectors import FileDeliveryAdapter
        from core.files.delivery import engine_from_settings

        tools["delivery"] = FileDeliveryAdapter(engine_from_settings(settings, redactor))
    except Exception as exc:  # noqa: BLE001
        errors.append({"tool": "delivery", "error": str(exc)})
    try:
        from tools.browser_tool import BrowserTool

        tools["browser"] = BrowserTool(settings, redactor=redactor)
        # A daemon that started without a browser and never used one has nothing
        # to close; one that did launch is closed on the way out, because a
        # Chromium that outlives the process is a leaked process.
        atexit.register(tools["browser"].close)
    except Exception as exc:  # noqa: BLE001
        errors.append({"tool": "browser", "error": str(exc)})
    if getattr(settings, "github_token", ""):
        try:
            from tools.github_connector import GitHubConnectorTool

            tools["github"] = GitHubConnectorTool(settings)
        except Exception as exc:  # noqa: BLE001 - a recorded gap, not a dead boot
            errors.append({"tool": "github", "error": str(exc)})
    if getattr(settings, "gmail_credentials_path", "") and getattr(settings, "gmail_token_path", ""):
        try:
            from tools.gmail_connector import GmailConnectorTool

            tools["gmail"] = GmailConnectorTool(settings)
        except Exception as exc:  # noqa: BLE001
            errors.append({"tool": "gmail", "error": str(exc)})
    if getattr(settings, "telegram_configured", lambda: False)():
        try:
            from integrations.telegram_bot import TelegramAPI

            tools["telegram"] = TelegramAPI(
                settings.telegram_bot_token,
                getattr(settings, "telegram_api_url", "https://api.telegram.org"))
        except Exception as exc:  # noqa: BLE001
            errors.append({"tool": "telegram", "error": str(exc)})
    return tools, errors


def _parse_value(raw: str) -> Any:
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return raw


def _print_run(report: Dict[str, Any]) -> None:
    if report.get("ok"):
        print("\n=== ANSWER ===")
        print(report.get("answer") or "(no text)")
    elif str(report.get("status") or "") == "awaiting_approval":
        # A run that stopped to ask has not failed. Printing "unknown failure"
        # over a question he is about to be asked reads as a crash.
        print("\n=== WAITING FOR APPROVAL ===")
        print(report.get("answer") or report.get("error") or "waiting for the owner's approval")
    else:
        answer = str(report.get("answer") or "").strip()
        if answer:
            # A blocked worker, a thin report or a busy model still produced words
            # he should read. "unknown failure" printed over them hides the answer.
            print("\n=== ANSWER (not finished) ===")
            print(answer)
        else:
            print("\n=== STOPPED ===")
            print(report.get("error") or "unknown failure")
        if answer and "Still open:" not in answer:
            # `_finish` already wrote the open items into the answer; printing
            # them again makes the same list appear twice.
            for line in report.get("open_items") or []:
                print(f"  - {line}")
        for line in report.get("errors") or []:
            print(f"  - {line}")
    for step in report.get("steps") or []:
        mark = "ok" if step.get("ok") else "fail"
        healed = " (self-healed)" if step.get("healed") else ""
        print(f"  [{mark}] step {step.get('step')} {step.get('tool')}{healed}")
        if step.get("self_heal"):
            for attempt in step["self_heal"]:
                print(f"        retry {attempt.get('attempt')}: ok={attempt.get('ok')}")
        promotion = step.get("promotion") or {}
        if promotion.get("promoted"):
            print(f"        new skill installed: {promotion.get('skill_name')}")
    print()


def describe_tools(system: Dict[str, Any]) -> str:
    """Human-readable inventory of the active tools and skills."""
    orchestrator = system["orchestrator"]
    lines = ["active tools"]
    for tool in orchestrator.core_tools:
        lines.append(f"  - {tool.name}: {tool.description}")
    for failure in orchestrator.tool_errors:
        lines.append(f"  ! {failure['tool']} failed to load: {failure['error']}")
    for failure in system.get("tool_errors", []):
        lines.append(f"  ! {failure['tool']} connector failed to build: {failure['error']}")
    browser = (system.get("tools") or {}).get("browser")
    if browser is not None and hasattr(browser, "describe"):
        lines.append(f"  - {browser.describe()}")
    brief = orchestrator.director.brief()
    lines.append(
        "creative director: palettes "
        + ", ".join(brief["palettes"])
        + " | styles "
        + ", ".join(brief["styles"])
        + f" | max {brief['layout_rules']['max_bullets_per_slide']} bullets per slide"
    )
    skills = orchestrator.skills.list_skills()
    lines.append("active skills")
    if not skills:
        lines.append("  (none installed yet)")
    for skill in skills:
        lines.append(f"  - {skill['name']}: {skill['description']}")
    for failure in orchestrator.skills.load_errors:
        lines.append(f"  ! {failure['file']} failed to load: {failure['error']}")
    return "\n".join(lines)


def _warn_if_brainless(system: Dict[str, Any]) -> None:
    router: BrainRouter = system["router"]
    if router.providers:
        print(f"brain: {', '.join(router.available_providers)}")
        return
    print("brain: NONE. Copy .env.example to .env and add at least one key")
    print("       (GEMINI_API_KEY / GROQ_API_KEY / OPENROUTER_API_KEY / LOCAL_LLM_URL).")
    print("       Memory, skills and the sandbox still work; goals cannot run.\n")


def repl(system: Dict[str, Any]) -> int:
    settings: Settings = system["settings"]
    memory: MemoryEngine = system["memory"]
    skills: SkillEvolver = system["skills"]
    orchestrator: SovereignOrchestrator = system["orchestrator"]

    print(BANNER)
    print(f"workspace : {settings.workspace_dir}")
    print(f"memory    : {settings.memory_db_path}")
    print(f"skills    : {settings.skills_dir} ({len(skills.list_skills())} loaded)")
    print(f"tools     : {', '.join(tool.name for tool in orchestrator.core_tools)}")
    print(f"session   : {orchestrator.session_id}")
    _warn_if_brainless(system)
    print("type /help for commands.\n")

    while True:
        try:
            line = input("you > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not line:
            continue

        if line in ("/quit", "/exit", "quit", "exit"):
            return 0
        if line == "/help":
            print(HELP_TEXT)
            continue
        if line == "/profile":
            print(memory.get_all_profile_context() or "(nothing stored yet)")
            continue
        if line == "/tools":
            print(describe_tools(system))
            continue
        if line == "/skills":
            installed = skills.list_skills()
            if not installed:
                print("(no skills installed yet)")
            for item in installed:
                print(f"- {item['name']}: {item['description']}")
            for failure in skills.load_errors:
                print(f"  ! {failure['file']}: {failure['error']}")
            continue
        if line == "/history":
            for turn in memory.get_recent_messages(orchestrator.session_id, limit=20):
                print(f"[{turn['role']}] {turn['content'][:300]}")
            continue
        if line == "/stats":
            print(json.dumps(orchestrator.stats(), indent=2, ensure_ascii=False))
            continue
        if line == "/clear":
            removed = memory.clear_session(orchestrator.session_id)
            print(f"cleared {removed} turns")
            continue
        if line.startswith("/fact"):
            parts = line.split(maxsplit=3)
            if len(parts) >= 4 and parts[1] == "set":
                memory.set_fact(parts[2], _parse_value(parts[3]))
                print(f"saved {parts[2]}")
            elif len(parts) >= 3 and parts[1] == "get":
                print(json.dumps(memory.get_fact(parts[2]), ensure_ascii=False))
            else:
                print("usage: /fact set <key> <value> | /fact get <key>")
            continue

        goal = line[6:].strip() if line.startswith("/goal ") else line
        if not goal:
            print("usage: /goal <text>")
            continue
        try:
            report = orchestrator.brain_report(goal)
        except (OrchestratorError, BrainError) as exc:
            print(f"cannot run: {exc}")
            continue
        _print_run(report)


def run_telegram(system: Dict[str, Any], *, state_dir: Any = None,
                 args: Any = None) -> int:
    """Run the Telegram daemon until SIGINT/SIGTERM."""
    from integrations.telegram_bot import TelegramBot

    settings: Settings = system["settings"]
    bot = TelegramBot(system["orchestrator"], settings)
    # The one process that polls Telegram is also the one that can hear an answer
    # to a workflow's approval question. Without this the daemon asks nothing and
    # the question a workflow delivered is answerable only from the shell.
    bot.approval_channel = telegram_approval_channel(system, state_dir)
    # The daemon is the one process that can hear an approval answer, so it is the
    # one that must hand its channel to the tool that asks the question.
    wire_teams(system, args, channel=bot.approval_channel, state_dir=state_dir)
    if not bot.configured():
        print("telegram: TELEGRAM_BOT_TOKEN and TELEGRAM_ALLOWED_USER_IDS must both be set.")
        print("          The daemon will not start with an open allowlist.")
        return 2
    print(f"telegram: polling as {len(bot.allowed_user_ids)} allowed user id(s); ctrl-c to stop")

    async def _serve() -> Dict[str, Any]:
        bot.install_signal_handlers()
        try:
            me = bot.api.get_me()
            print(f"telegram: connected as @{me.get('username') or me.get('id')}")
        except Exception as exc:  # noqa: BLE001 - a bad token should not look like a crash
            print(f"telegram: could not reach the Bot API: {exc}")
            return {"ok": False, "error": str(exc)}
        return await bot.run()

    try:
        state = asyncio.run(_serve())
    except KeyboardInterrupt:
        print("\ntelegram: stopped")
        return 0
    print(json.dumps(state, indent=2, ensure_ascii=False, default=str))
    return 0 if state.get("configured") else 1


# --------------------------------------------------------------- vault CLI
VAULT_USAGE = """vault commands
  python main.py vault init              create the vault (needs VAULT_MASTER_KEY)
  python main.py vault list              names and metadata, never a value
  python main.py vault get <KEY>         print one value, for you to copy
  python main.py vault set <KEY>         store a value read from stdin
  python main.py vault export [--out F]  encrypted backup (same master key)
  python main.py vault import <FILE>     restore a backup on this machine
  python main.py vault migrate-env       copy secret-looking env vars into it
  python main.py vault status            path, cipher, entry count
"""

#: The variables the check mode reports on. Status only, never a value.
CHECK_VARIABLES = (
    "VAULT_MASTER_KEY",
    "GEMINI_API_KEY",
    "GROQ_API_KEY",
    "OPENROUTER_API_KEY",
    "LOCAL_LLM_URL",
    "COLAB_WORKER_URL",
    "GITHUB_TOKEN",
    "GMAIL_CREDENTIALS_PATH",
    "GMAIL_TOKEN_PATH",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_ALLOWED_USER_IDS",
    "SANDBOX_BACKEND",
)


def _open_vault(system: Dict[str, Any]):
    """The vault for CLI use: the person at the keyboard is the approver."""
    from core.vault import EncryptedCredentialVault

    settings: Settings = system["settings"]
    return EncryptedCredentialVault(
        settings.vault_path,
        master_key=settings.vault_master_key,
        iterations=settings.vault_kdf_iterations,
        redactor=system.get("redactor"),
    )


def vault_command(system: Dict[str, Any], args: List[str]) -> int:
    """`main.py vault ...`. Values are printed only by `get`, and only to you."""
    from core.approval import AllowAllGate
    from core.vault import VaultError

    if not args or args[0] in ("help", "-h", "--help"):
        print(VAULT_USAGE)
        return 0
    action = args[0]
    rest = args[1:]
    try:
        vault = _open_vault(system)
        if action == "init":
            if not vault.master_key:
                print("vault: VAULT_MASTER_KEY is not set. Generate one with:")
                print('  python -c "from core.vault import generate_master_key as g; print(g())"')
                print("and put it in .env as VAULT_MASTER_KEY (never commit .env).")
                return 2
            vault.load(create=True)
            print(f"vault: ready at {vault.path}")
            print(f"vault: {len(vault.list_entries())} credential(s), mode "
                  f"{oct(vault.path.stat().st_mode & 0o777)}")
            return 0
        if action == "list":
            entries = vault.list_entries()
            if not entries:
                print("vault: no credentials stored yet")
                return 0
            for entry in entries:
                print(f"  {entry['name']:<28} set  "
                      f"updated {time.strftime('%Y-%m-%d %H:%M', time.localtime(entry['updated_at']))}")
            return 0
        if action == "get":
            if not rest:
                print("usage: python main.py vault get <KEY>")
                return 2
            value = vault.get(rest[0], purpose="operator request", gate=AllowAllGate())
            print(value)
            return 0
        if action == "set":
            if not rest:
                print("usage: python main.py vault set <KEY>   (value on stdin)")
                return 2
            value = sys.stdin.readline().rstrip("\n")
            if not value:
                print("vault: nothing on stdin, nothing stored")
                return 2
            entry = vault.put(rest[0], value, source="cli")
            print(f"vault: stored {entry['name']}")
            return 0
        if action == "export":
            out = system.get("_out")
            info = vault.export(path=out)
            print(f"vault: wrote an encrypted backup to {info['path']} (mode 600)")
            print(f"vault: {info['entries']} credential(s), {info['cipher']}, "
                  f"restorable with the same VAULT_MASTER_KEY")
            return 0
        if action == "import":
            if not rest:
                print("usage: python main.py vault import <FILE>")
                return 2
            report = vault.import_from(rest[0], overwrite="--overwrite" in rest)
            print(f"vault: imported {len(report['imported'])}: "
                  f"{', '.join(report['imported']) or '(none)'}")
            print(f"vault: skipped {len(report['skipped'])}: "
                  f"{', '.join(report['skipped']) or '(none)'}")
            print(f"vault: {report['entries']} credential(s) now stored")
            return 0
        if action == "migrate-env":
            report = vault.migrate_from_env()
            print(f"vault: imported {len(report['imported'])}: {', '.join(report['imported']) or '(none)'}")
            print(f"vault: skipped {len(report['skipped'])}: {', '.join(report['skipped']) or '(none)'}")
            print(f"vault: missing {len(report['missing'])}: {', '.join(report['missing']) or '(none)'}")
            return 0
        if action == "status":
            print(json.dumps(vault.status(), indent=2))
            return 0
        print(f"vault: unknown command {action!r}")
        print(VAULT_USAGE)
        return 2
    except VaultError as exc:
        print(str(exc))
        return 1
    except KeyError as exc:
        print(str(exc).strip("'\""))
        return 1


def check_environment(system: Dict[str, Any]) -> int:
    """`main.py --check`: report readiness without revealing a single value."""
    from core.vault import VaultError

    settings: Settings = system["settings"]
    # Every variable is reported as SET or MISSING. A path is not a secret, but
    # this line is the one people paste into a bug report, so it stays status
    # only too: `vault status` prints the path when you want it.
    print("environment (status only, no values)")
    for name in CHECK_VARIABLES:
        print(f"  {name:<28} {'SET' if os.getenv(name, '') else 'MISSING'}")

    problems = 0
    print("\nvault")
    try:
        vault = _open_vault(system)
        status = vault.status()
        print(f"  master key                   {status['master_key']}")
        print(f"  file                         {'present' if status['exists'] else 'absent'}")
        print(f"  cipher                       {status['cipher']} / {status['kdf']}")
        if status.get("readable"):
            print(f"  credentials                  {status.get('entries', 0)}")
        elif status["exists"] and status["master_key"] == "SET":
            print(f"  readable                     NO ({status.get('error', 'unknown error')})")
            problems += 1
    except VaultError as exc:
        print(f"  vault error                  {exc}")
        problems += 1

    print("\nmemory")
    memory = system["memory"]
    try:
        memory.set_fact("_check", "ok")
        print(f"  sqlite                       writable ({memory.db_path})")
    except Exception as exc:  # noqa: BLE001 - the check reports, never raises
        print(f"  sqlite                       FAILED: {exc}")
        problems += 1

    print("\nsecret redaction")
    redactor = system.get("redactor")
    print(f"  registered values            {redactor.count if redactor else 0}")
    print(f"  token patterns               {len(__import__('core.secrets', fromlist=['TOKEN_PATTERNS']).TOKEN_PATTERNS)}")

    print("\nconnectors")
    tools = system.get("tools") or {}
    browser = tools.get("browser")
    if browser is not None and hasattr(browser, "describe"):
        # The browser is a client that starts nothing until it is used, so what
        # matters here is whether it has launched, and why not if it cannot.
        print(f"  browser                      {browser.describe().split(': ', 1)[-1]}")
    for name in sorted(tools):
        if name != "browser":
            print(f"  {name:<28} built")
    for failure in system.get("tool_errors", []):
        print(f"  {failure['tool']:<28} FAILED: {failure['error']}")
        problems += 1
    if not tools:
        print("  (none)                       no connector client could be built")

    print("\nresult")
    print(f"  {'OK' if problems == 0 else f'{problems} problem(s)'}")
    return 0 if problems == 0 else 1


AGENT_COMMANDS = frozenset({"list", "run", "validate"})


def resolve_team_roots(system: dict, args: Any = None, *,
                       overrides: Optional[dict] = None) -> Dict[str, Any]:
    """Where each team's root is. One answer, for installing and for dispatching.

    There used to be two: `discover_agents` fell back to the settings while
    `wire_teams` read the command line alone, so a team could install against
    `workspace/teams/office` and then be dispatched with `office_root=None` and
    refuse every call. A flag still wins, a setting whose directory is really
    there comes second, and nothing else is a root - a team pointed at a path
    that does not exist is not installed, and says why.
    """
    settings = system.get("settings")
    overrides = overrides or {}

    def pick(key: str, flag: str, setting: str) -> Any:
        given = overrides.get(key)
        if given is None and args is not None:
            given = getattr(args, flag, None)
        if given is not None:
            return given
        path = getattr(settings, setting, None) if settings is not None else None
        if path is None:
            return None
        try:
            return path if Path(path).is_dir() else None
        except TypeError:
            return path

    roots = {
        "stage": pick("stage", "stage_root", "stage_dir"),
        "workspace": pick("workspace", "workspace_root", "workspace_dir"),
        "education": pick("education", "education_root", "education_dir"),
        "office": pick("office", "office_root", "office_dir"),
        "marketing": pick("marketing", "marketing_root", "marketing_dir"),
        "business": pick("business", "business_root", "business_dir"),
    }
    # The bridge looks a Wave-2 team's root up by team name, so the resolved
    # defaults have to travel with the dispatch, not only with the install.
    roots["extra"] = {team: roots[team] for team, _flag in _WAVE2_ROOTS
                      if roots.get(team) is not None}
    return roots


def discover_agents(system: dict, *, stage_root: Any = None,
                    workspace_root: Any = None, education_root: Any = None,
                    office_root: Any = None, marketing_root: Any = None,
                    business_root: Any = None) -> Any:
    """The sub-agents this installation can actually build, and nothing invented.

    The same rule as ``workflow_adapters``: a plugin that needs a directory is
    registered only when that directory was given explicitly, and never with the
    working directory standing in for one. ``comms`` is registered only when at
    least one connector client is present, and it declares only the adapters that
    are.
    """
    from core.agents.registry import SubAgentRegistry
    from core.agents.teams.comms import CommsAgent, MANIFEST as COMMS
    from core.agents.teams.engineering import EngineeringAgent
    from core.agents.teams.gamedev_3d import GameDev3DAgent
    from core.agents.teams.media import MediaAgent
    from core.agents.teams.research import ResearchAgent

    registry = SubAgentRegistry()
    tools = system.get("tools") or {}
    # One resolver, shared with wire_teams: a team must not be installed against
    # one root and dispatched against another.
    roots = resolve_team_roots(system, overrides={
        "stage": stage_root, "workspace": workspace_root,
        "education": education_root, "office": office_root,
        "marketing": marketing_root, "business": business_root,
    })
    stage_root = roots["stage"]
    workspace_root = roots["workspace"]
    education_root = roots["education"]
    office_root = roots["office"]
    marketing_root = roots["marketing"]
    business_root = roots["business"]
    if stage_root is not None:
        registry.register(MediaAgent())
        registry.register(GameDev3DAgent())
        # Research needs a browser client as well as a root: registering it without
        # one advertised a plugin whose every run was "no browser adapter here".
        if isinstance(tools, dict) and tools.get("browser") is not None:
            registry.register(ResearchAgent())
    if workspace_root is not None:
        registry.register(EngineeringAgent())
    # A Wave-2 team appears only when the root it works inside was given, exactly
    # like the first wave: none of these falls back to the working directory.
    if education_root is not None:
        from core.agents.teams.education import EducationAgent

        registry.register(EducationAgent())
    if office_root is not None:
        from core.agents.teams.office import OfficeAgent

        registry.register(OfficeAgent())
    if marketing_root is not None:
        from core.agents.teams.marketing import MarketingAgent, MarketingHandoffAgent

        registry.register(MarketingAgent())
        registry.register(MarketingHandoffAgent())
    if business_root is not None:
        from core.agents.teams.business import BusinessAgent

        registry.register(BusinessAgent())
    present = tuple(name for name in ("github", "gmail", "telegram")
                    if isinstance(tools, dict) and tools.get(name) is not None)
    if present:
        # A comms plugin that declares an adapter this runtime lacks would fail at
        # the first call; declaring only what is here is the honest registration.
        import dataclasses

        manifest = dataclasses.replace(
            COMMS, allowed_adapters=present,
            capabilities=tuple(capability for capability in COMMS.capabilities
                               if _comms_capability_is_reachable(capability, present)))
        agent = CommsAgent()
        agent.manifest = manifest
        registry.register(agent)
    return registry


def _comms_capability_is_reachable(capability: str, present: Any) -> bool:
    """Whether a comms capability has a client behind it.

    Derived from the plugin's own tables: a capability is reachable when at least
    one operation that belongs to it uses an adapter this runtime holds. A second
    hardcoded map here is how a Telegram-only runtime came to advertise
    ``comms_read`` with nothing behind it.
    """
    from core.agents.teams.comms import OPERATIONS, OPERATION_CAPABILITIES

    present = tuple(present or ())
    for operation, required in OPERATION_CAPABILITIES.items():
        if required != capability:
            continue
        adapter_name = OPERATIONS[operation][0]
        if adapter_name in present:
            return True
    return False


class _CliAudit:
    """Where a CLI dispatch is recorded when there is no state directory.

    This is the in-memory fallback, used only when ``--state-dir`` is omitted.
    With a state directory the runtime opens the Phase 4 hash-chained ``AuditLog``
    in ``agents-audit.db`` and this class is not used at all.

    A gated action is only allowed when its record can be written, so the CLI needs
    somewhere to write it. This class is the fallback for a run with no
    ``--state-dir``: the entries live in memory for the one command that made them.
    With a state dir the runtime opens the Phase 4 hash-chained ``AuditLog``
    instead, in ``agents-audit.db``, which is the record that gets verified.
    """

    def __init__(self) -> None:
        self.events: list = []

    def append(self, event: str, **fields: Any) -> None:
        self.events.append({"event": event, **fields})


class _CliRuntime:
    """The two things a sub-agent bridge needs: an audit log and a state lock.

    With ``--state-dir`` the log is the Phase 4 hash-chained ``AuditLog``, the
    same one the rest of the runtime writes, so a CLI dispatch lands in the record
    whose chain is verified rather than in a second file nothing checks. Without a
    state dir there is nowhere durable to write, and ``_CliAudit`` keeps the
    entries in memory for the length of one command - which is said out loud here
    because a gated action is only allowed when its record can be written.
    """

    def __init__(self, state_dir: Any = None) -> None:
        self.state_dir = Path(state_dir) if state_dir else None
        self.audit = _CliAudit()
        if self.state_dir is not None:
            from core.approval import AuditLog
            from core.state_lock import StateLock

            self.audit = AuditLog(self.state_dir / "agents-audit.db")
            self.state_lock = StateLock(self.state_dir)
        else:
            self.state_lock = None

#: Which payload field names the operation each team routes on, and where its
#: resolver lives. One entry per team that has more than a name-to-name table.
_OPERATION_FIELDS = {
    "comms": ("operation", "core.agents.teams.comms", "resolve_comms_capability"),
    "education": ("action", "core.agents.teams.education", "resolve_education_capability"),
    "office": ("action", "core.agents.teams.office", "resolve_office_capability"),
    "marketing": ("action", "core.agents.teams.marketing", "resolve_marketing_capability"),
    "business": ("action", "core.agents.teams.business", "resolve_business_capability"),
}


#: The root each Wave-2 team works inside, and the CLI flag that sets it.
_WAVE2_ROOTS = (("education", "education_root"), ("office", "office_root"),
                ("marketing", "marketing_root"), ("business", "business_root"))


def _operation_resolver(manifest: Any) -> Any:
    """The resolver for this team's operation table, or None for a single-capability team."""
    entry = _OPERATION_FIELDS.get(getattr(manifest, "team", ""))
    if entry is None:
        return None
    _field, module_name, attribute = entry
    if tuple(manifest.capabilities) == ("marketing_handoff",):
        return None
    import importlib

    return getattr(importlib.import_module(module_name), attribute)


def _capability_for(manifest: Any, payload: dict, requested: Any) -> str:
    """Which of the plugin's capabilities this run is for.

    The capability is what the dispatch is audited under and what an approval is
    issued for, so it is not cosmetic: taking the alphabetically first one
    recorded a GitHub post as ``comms_read``. ``--capability`` says it outright;
    otherwise the payload's own ``operation`` decides when it names one of them,
    and a plugin with a single capability needs no help.
    """
    from core.agents.contract import ContractError

    declared = tuple(sorted(manifest.capabilities))
    field = (_OPERATION_FIELDS.get(getattr(manifest, "team", "")) or ("operation",))[0]
    operation = str((payload or {}).get(field) or "")
    resolver = _operation_resolver(manifest)
    if resolver is not None:
        # One table per team decides this for the CLI, the bridge and the plugin.
        # The generic rule below only knows capabilities, and a team with
        # operations that are not one-to-one with its capabilities needs its own.
        return resolver(operation, requested=requested or None, allowed=declared)
    if requested:
        if str(requested) not in declared:
            raise ContractError(
                f"{manifest.name} does not declare {requested!r}; it declares {list(declared)}")
        if operation in declared and operation != str(requested):
            # The operation is what the plugin will actually do, and the capability
            # is what the dispatch is audited and approved under. Letting them
            # disagree records a write as a read: --capability comms_read with
            # {"operation": "post_github"} was accepted and audited as a read.
            raise ContractError(
                f"{manifest.name} was asked for the capability {requested!r} and the operation "
                f"{operation!r}: the capability has to be the one the operation belongs to")
        return str(requested)
    if operation in declared:
        return operation
    if len(declared) == 1:
        return declared[0]
    raise ContractError(
        f"{manifest.name} declares {list(declared)}; pass --capability to say which one this "
        "run is for")


def agent_command(system: dict, command: str, argv: list, args: Any) -> int:
    """The sub-agent subcommands. Every refusal exits non-zero."""
    import json as _json

    from core.agents.contract import ContractError
    from core.agents.orchestrator import SubAgentBridge, build_handoff_spec

    resolved = resolve_team_roots(system, args)
    extra_roots = dict(resolved["extra"])
    registry = discover_agents(system, stage_root=resolved["stage"],
                               workspace_root=resolved["workspace"],
                               education_root=resolved["education"],
                               office_root=resolved["office"],
                               marketing_root=resolved["marketing"],
                               business_root=resolved["business"])
    tools = system.get("tools") or {}
    if command == "list":
        for manifest in registry.manifests():
            print(f"{manifest.name}\t{manifest.team}\t{manifest.side_effects}\t"
                  f"approval={manifest.needs_approval}\t"
                  f"capabilities={','.join(sorted(manifest.capabilities))}")
        if not len(registry):
            print("no sub-agents are registered: pass --stage-root or --workspace-root")
        return 0
    if command == "run":
        if not argv:
            print("usage: agents run <agent> <json-input>", file=sys.stderr)
            return 2
        name = argv[0]
        try:
            payload = _json.loads(argv[1]) if len(argv) > 1 else {}
        except ValueError as exc:
            print(f"the input is not JSON: {exc}", file=sys.stderr)
            return 2
        if not isinstance(payload, dict):
            print("the input must be a JSON object", file=sys.stderr)
            return 2
        state_dir = getattr(args, "state_dir", None)
        runtime = _CliRuntime(state_dir)
        gate = None
        bridge = None
        token = None
        if getattr(args, "token_stdin", False):
            token = sys.stdin.readline().strip() or None
        # The gate and the bridge are opened inside the try, so the finally that
        # closes them runs whatever happens while they are being built.
        try:
            if state_dir:
                from core.approval import DurableApprovalGate

                # The gate is opened on the audit log's own file, with that log, so
                # a spend and the entry that records it commit together. On two
                # files they are two transactions, and a crash between them leaves
                # either a spend nobody recorded or a record of a spend that did
                # not happen - the combination the saga store refuses for itself.
                gate = DurableApprovalGate(runtime.audit.path, audit=runtime.audit,
                                           redactor=system.get("redactor"),
                                           clock=runtime.audit.clock)
            bridge = SubAgentBridge(registry=registry, runtime=runtime, gate=gate,
                                    redactor=system.get("redactor"),
                                    memory=system.get("memory"))
            manifest = registry.get(name).manifest
            capability = _capability_for(manifest, payload,
                                         getattr(args, "capability", None))
            result = bridge.run(capability, payload, agent=name, approval_token=token,
                                adapters={key: value for key, value in tools.items()
                                          if key in manifest.allowed_adapters},
                                stage_root=getattr(args, "stage_root", None),
                                workspace_root=getattr(args, "workspace_root", None),
                                extra_roots=extra_roots)
        except (ContractError, LookupError) as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 1
        finally:
            if gate is not None:
                gate.close()
            close = getattr(runtime.audit, "close", None)
            if callable(close):
                close()
        print(_json.dumps(result.as_dict(), indent=2, sort_keys=True))
        return 0 if result.status == "completed" else 1
    if command == "validate":
        if not argv:
            print("usage: agents validate <json-pipeline>", file=sys.stderr)
            return 2
        try:
            plan = _json.loads(argv[0])
        except ValueError as exc:
            print(f"the pipeline is not JSON: {exc}", file=sys.stderr)
            return 2
        steps = plan.get("steps") if isinstance(plan, dict) else plan
        if not isinstance(steps, list) or not steps:
            print("a pipeline needs a non-empty steps list", file=sys.stderr)
            return 2
        if any(not isinstance(step, dict) for step in steps):
            print("every step must be a JSON object", file=sys.stderr)
            return 2
        bridge = SubAgentBridge(registry=registry, runtime=None,
                                redactor=system.get("redactor"))
        try:
            for step in steps:
                bridge.router.route(str(step.get("task_type") or ""), agent=step.get("agent"))
            build_handoff_spec("validated", steps, bridge=bridge,
                               stage_root=getattr(args, "stage_root", None),
                               extra_roots=extra_roots)
        except (ContractError, LookupError) as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 1
        print(f"{len(steps)} step(s) validated")
        return 0
    print(f"unknown agents command {command!r}", file=sys.stderr)
    return 2


WORKFLOW_COMMANDS = frozenset({"run", "resume", "approve", "deny", "resolve",
                              "retry-comp", "status", "verify-audit"})


def workflow_adapters(system: dict, *, stage_root: Any = None) -> dict:
    """The adapters this installation can actually build, and nothing invented.

    Each one is wrapped only if its client is present; a missing client means the
    workflow that needs it is simply not registered, and asking for it fails with
    the list of what this runtime knows.

    The delivery adapter is discovered the same way as the three service ones,
    but only when a stage root is given: it needs a directory somebody chose, and
    the stage root is that choice. Without one it is absent, which is the same
    answer a missing client gives - never a directory this code picked for itself.
    The browser is the exception, and the reason is that it is not a directory: it
    launches on its own first use, so holding it back until a stage root was named
    kept the team that reads pages from installing at all.
    """
    from core.connectors import GmailAdapter, GitHubAdapter, TelegramAdapter

    adapters: dict = {}
    tools = system.get("tools") or {}
    for name, key, factory in (
        ("github", "github", lambda client: GitHubAdapter(client)),
        ("gmail", "gmail", lambda client: GmailAdapter(client)),
        ("telegram", "telegram", lambda client: TelegramAdapter(
            client, redactor=system.get("redactor"))),
    ):
        client = tools.get(key) if isinstance(tools, dict) else None
        if client is not None:
            try:
                adapters[name] = factory(client)
            except Exception:  # noqa: BLE001 - an unusable client is simply absent
                continue
    if stage_root is not None:
        delivery = tools.get("delivery") if isinstance(tools, dict) else None
        if delivery is not None:
            adapters["delivery"] = delivery
    # Not a directory, so it does not wait for one: the browser launches on its
    # own first use. Without this a team that reads pages could still only install
    # when the operator named a stage directory at startup.
    browser = tools.get("browser") if isinstance(tools, dict) else None
    if browser is not None:
        adapters["browser"] = browser
    return adapters


def telegram_approval_channel(system: dict, state_dir: Any) -> Any:
    """The owner's own approval channel, or None when it is not configured.

    Two rules decide whether this can exist at all, and both are refusals rather
    than warnings:

    - the bot token and exactly one allowlisted owner id, because the channel
      answers one person and a shared inbox is not an owner;
    - the approval database inside the same state directory the workflow runs
      from. The gate, the saga store and the audit log are one file by
      construction, so a channel pointed at another directory would ask a
      question whose answer the saga could never spend.
    """
    from core.approval import AuditLog, DurableApprovalGate
    from core.connectors import TelegramOwnerApprovalChannel
    from integrations.telegram_bot import TelegramAPI

    settings = system.get("settings")
    if settings is None or not getattr(settings, "telegram_configured", lambda: False)():
        return None
    owners = sorted({int(value) for value in (settings.telegram_allowed_user_ids or [])})
    if len(owners) != 1:
        print("telegram approvals: exactly one allowlisted owner id is required, "
              f"this has {len(owners)}; approvals stay on the command line.",
              file=sys.stderr)
        return None
    owner = owners[0]
    directory = Path(state_dir) if state_dir else Path("state")
    database = directory / "saga.db"
    gate = DurableApprovalGate(database, redactor=system.get("redactor"))
    return TelegramOwnerApprovalChannel(
        TelegramAPI(settings.telegram_bot_token,
                    getattr(settings, "telegram_api_url", "https://api.telegram.org")),
        owner_chat_id=owner, owner_user_id=owner, gate=gate,
        audit=AuditLog(database, redactor=system.get("redactor")),
        redactor=system.get("redactor"),
        state_path=directory / "telegram-approvals.json",
        memory=system.get("memory"),
    )


def wire_teams(system: dict, args: Any = None, *, channel: Any = None,
               state_dir: Any = None) -> int:
    """Hand the planner the teams this installation can actually build.

    The dispatch tool is registered at boot with nothing in it, because the roots
    are arguments and the gate lives on the state file. Without this call the
    model is shown a tool that can only refuse, which costs a round trip and
    teaches it nothing - so this runs on every path that can reach the loop.
    """
    from core.approval import DurableApprovalGate

    orchestrator = system.get("orchestrator")
    if orchestrator is None:
        return 0
    resolved = resolve_team_roots(system, args)
    # The tool gets the roots the registry was built from - the same dict, not a
    # second reading of the command line, or a team installs and then cannot run.
    roots = {"stage": resolved["stage"], "workspace": resolved["workspace"],
             "extra": dict(resolved["extra"])}
    registry = discover_agents(
        system,
        stage_root=resolved["stage"],
        workspace_root=resolved["workspace"],
        education_root=resolved["education"],
        office_root=resolved["office"],
        marketing_root=resolved["marketing"],
        business_root=resolved["business"],
    )
    directory = Path(state_dir) if state_dir else Path("state")
    if channel is None:
        # A gated team dispatched from the shell still has to be able to ask. The
        # question goes out through the Bot API from this process; the answer comes
        # back through whichever process is polling, which is the daemon.
        channel = telegram_approval_channel(system, state_dir)
    gate = getattr(channel, "gate", None) if channel is not None else None
    if gate is None:
        gate = DurableApprovalGate(directory / "saga.db",
                                   redactor=system.get("redactor"))
        # This gate opened its own connection to saga.db; the system owns it now,
        # so releasing the system releases the file.
        closers = system.setdefault("_closers", [])
        closers.append(gate.close)
    # The browser's critical actions answer to the same gate the teams do, so a
    # form submit or an upload is one approval away rather than impossible.
    browser = (system.get("tools") or {}).get("browser")
    if browser is not None and hasattr(browser, "set_approval_channel"):
        # The browser asks the same owner, through the same channel, that the
        # teams ask - and remembers the question on disk so a resumed run can
        # collect the answer instead of asking again.
        browser.set_approval_channel(channel, gate=gate)
    # The host agent's destructive actions answer to the same gate: a deletion or
    # a forced close is one approval away, in the same audit chain as the rest.
    host_tool = orchestrator._resolve_tool("host")
    if host_tool is not None and hasattr(host_tool, "set_approval_channel"):
        host_tool.set_approval_channel(channel, gate=gate)
    orchestrator.configure_teams(registry=registry, roots=roots, channel=channel, gate=gate,
                                 adapters=workflow_adapters(system, stage_root=roots["stage"]))
    tool = orchestrator._resolve_tool("dispatch_team")
    if tool is not None:
        tool.notes = _teams_not_installed(system, registry)
    return len(registry)


def _teams_not_installed(system: dict, registry: Any) -> Dict[str, str]:
    """Which of the ten teams are not installed here, and the reason.

    discover_agents registers a team only when the root or the client it works
    with was given, and it says nothing about the ones it skipped. A planner shown
    seven of ten teams has no way to know the other three exist, so the reasons
    are recorded next to the list.
    """
    installed = {manifest.name for manifest in registry.manifests()}
    tools = system.get("tools") or {}
    reasons: Dict[str, str] = {}
    if "engineering" not in installed:
        reasons["engineering"] = "needs a workspace root"
    if "media" not in installed or "gamedev_3d" not in installed:
        for name in ("media", "gamedev_3d"):
            if name not in installed:
                reasons[name] = "needs a stage root"
    if "research" not in installed:
        reasons["research"] = ("needs a stage root and a browser client"
                               if not (isinstance(tools, dict) and tools.get("browser"))
                               else "needs a stage root")
    for name, label in (("education", "education root"), ("office", "office root"),
                        ("marketing", "marketing root"), ("business", "business root")):
        if name not in installed:
            reasons[name] = f"needs a {label}"
    if "comms" not in installed:
        reasons["comms"] = ("no connector credential is set; set GITHUB_TOKEN, the Gmail "
                            "credentials and token paths, or TELEGRAM_BOT_TOKEN and "
                            "restart, and this team installs")
    return reasons


def workflow_agent(system: dict, *, state_dir: Any = None, stage_root: Any = None,
                   adapters: Optional[dict] = None, channel: Any = None) -> Any:
    """A MasterAgent over the workflows this runtime can run.

    ``stage_root`` is required for the browser workflow and has no default: the
    process's working directory is not a delivery root, and a compensator that
    unlinks a file under it would be deleting inside a directory nobody chose.
    """
    from core.master_agent import MasterAgent
    from core.workflows import build_workflows

    adapters = (workflow_adapters(system, stage_root=stage_root)
                if adapters is None else adapters)
    specs = build_workflows(stage_root=stage_root, **adapters)
    directory = Path(state_dir) if state_dir else Path("state")
    return MasterAgent.open(directory, specs=specs,
                            redactor=system.get("redactor"), approval_channel=channel,
                            memory=system.get("memory"))


def _workflow_exit_code(snapshot: dict) -> int:
    """What the shell should see for a workflow that was just advanced.

    ``agents run`` returns 0 only when the pipeline completed, and the workflow
    commands used to return 0 whatever the saga ended as: a run that ended in
    FAILED_AFTER_PIVOT looked exactly like a run that worked. Three answers:

    0  the saga completed, or it paused for an approval that this command has
       just printed the token for - a pause is not an ending, and the operator
       still has an action to take;
    3  the saga halted for a person to say whether a step's work happened;
    1  anything else, which is every ending that is not a success.
    """
    status = str((snapshot or {}).get("status") or "")
    if status in ("COMPLETED", "AWAITING_APPROVAL"):
        return 0
    if status == "NEEDS_MANUAL_REVIEW":
        return 3
    return 1


def workflow_command(system: dict, command: str, argv: list, args: Any) -> int:
    """The workflow subcommands. Every failure exits non-zero and prints no secret."""
    from core.saga import SagaError

    opened: list = []

    def agent() -> Any:
        runner = workflow_agent(system, state_dir=args.state_dir, stage_root=args.stage_root,
                            channel=telegram_approval_channel(system, args.state_dir))
        opened.append(runner)
        return runner

    try:
        if command == "run":
            if not argv:
                print("usage: run <spec> --workflow-id <id> --context-file <path>",
                      file=sys.stderr)
                return 2
            spec_name = argv[0]
            if not args.workflow_id:
                print("run needs --workflow-id", file=sys.stderr)
                return 2
            context = _read_context(args.context_file)
            context.setdefault("workflow_id", args.workflow_id)
            if args.stage_root:
                context.setdefault("stage_root", args.stage_root)
            runner = agent()
            runner.submit(spec_name, args.workflow_id, context)
            snapshot = runner.run_or_resume(args.workflow_id)
            print(json.dumps(snapshot, indent=2, ensure_ascii=False, default=str))
            return _workflow_exit_code(snapshot)
        if command == "resume":
            runner = agent()
            snapshot = runner.run_or_resume(_require_id(args))
            print(json.dumps(snapshot, indent=2, ensure_ascii=False, default=str))
            return _workflow_exit_code(snapshot)
        if command in ("approve", "deny"):
            token = _read_token(args)
            runner = agent()
            if command == "approve":
                return 0 if runner.approve_by_token(token) else 1
            return 0 if runner.deny_by_token(token, args.reason) else 1
        if command == "resolve":
            if len(argv) < 3:
                print("usage: resolve <workflow_id> <step_index> <succeeded|failed>",
                      file=sys.stderr)
                return 2
            runner = agent()
            runner.resolve_manual(argv[0], int(argv[1]), argv[2], args.note)
            return 0
        if command == "retry-comp":
            runner = agent()
            runner.retry_compensation(_require_id(args))
            return 0
        if command == "status":
            runner = agent()
            print(json.dumps(runner.status(_require_id(args)), indent=2,
                             ensure_ascii=False, default=str))
            return 0
        if command == "verify-audit":
            runner = agent()
            report = runner.verify_integrity()
            print(json.dumps(report, indent=2, ensure_ascii=False, default=str))
            return 0
    except SagaError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    finally:
        # One agent per invocation holds three SQLite connections; a CLI that
        # never closes them leaves the next command waiting on a lock.
        for runner in opened:
            runner.close()
    print(f"unknown workflow command {command!r}", file=sys.stderr)
    return 2


def _require_id(args: Any) -> str:
    if not args.workflow_id:
        raise ValueError("this subcommand needs --workflow-id")
    return str(args.workflow_id)


def _read_context(path: Optional[str]) -> dict:
    if not path:
        raise ValueError("run needs --context-file (a JSON file, or '-' for stdin)")
    if path == "-":
        return json.loads(sys.stdin.read() or "{}")
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _read_token(args: Any) -> str:
    """The approval token, from stdin only.

    There is no flag for it on purpose: ``ps`` shows every argument to every user
    on the machine, and an approval token is a bearer credential.
    """
    if not getattr(args, "token_stdin", False):
        raise ValueError("read the approval token from stdin: pass --token-stdin")
    token = sys.stdin.readline().strip()
    if not token:
        raise ValueError("no token arrived on stdin")
    return token


def main(argv: Optional[list] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # Refused before argparse sees it: argparse echoes an unrecognised value back
    # in its error message, which would put the token itself on stderr.
    if any(str(item) == "--token" or str(item).startswith("--token=") for item in argv):
        print("refused: read the approval token from stdin with --token-stdin,"
              " never as an argument", file=sys.stderr)
        return 2
    parser = argparse.ArgumentParser(description="sovereign-twin Stage 1 console")
    parser.add_argument("--goal", help="run one goal and exit")
    parser.add_argument("--session", default="default", help="session id for the transcript")
    parser.add_argument("--facts", action="store_true", help="print the user profile memory")
    parser.add_argument("--skills", action="store_true", help="print installed skills")
    parser.add_argument("--tools", action="store_true", help="print every active tool and skill")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument(
        "--telegram", action="store_true", help="run the 24/7 Telegram bot daemon"
    )
    parser.add_argument(
        "--check", action="store_true",
        help="report environment and vault readiness (no values are printed)",
    )
    parser.add_argument(
        "--out", help="destination file for `vault export`",
    )
    parser.add_argument(
        "command", nargs="*",
        help="`vault ...` or `run|resume|approve|deny|resolve|retry-comp|status|verify-audit`",
    )
    # Workflow flags. There is deliberately no --token: an approval token is read
    # from stdin only, because argv is visible to every process on the machine.
    parser.add_argument("--workflow-id", help="the workflow id a subcommand acts on")
    parser.add_argument("--context-file",
                        help="JSON file with the workflow context (or '-' for stdin)")
    parser.add_argument("--state-dir", help="directory holding the saga database")
    parser.add_argument("--stage-root", help="the delivery root a workflow may write inside")
    parser.add_argument("--education-root", default=None,
                        help="the root the education team may read and write inside")
    parser.add_argument("--office-root", default=None,
                        help="the root the office team may read and write inside")
    parser.add_argument("--marketing-root", default=None,
                        help="the root the marketing team may read and write inside")
    parser.add_argument("--business-root", default=None,
                        help="the root the business team may read and write inside")
    parser.add_argument("--workspace-root",
                        help="the directory a sub-agent may inspect; never defaults to the cwd")
    # One flag, shared: the workflow approve command and a gated sub-agent run both
    # read a token from stdin, and a second definition of it made argparse refuse
    # to build the parser at all.
    parser.add_argument("--token-stdin", action="store_true",
                        help="read an approval token from stdin")
    parser.add_argument("--capability",
                        help="which of the plugin's capabilities this run is for")
    parser.add_argument("--reason", default="", help="why an approval was denied")
    parser.add_argument("--note", default="", help="an operator note for resolve")

    args = parser.parse_args(argv)

    settings = Settings.load()
    system = build_system(settings, session_id=args.session)

    if args.command and args.command[0] in WORKFLOW_COMMANDS:
        return workflow_command(system, args.command[0], args.command[1:], args)
    if args.command and args.command[0] == "agents":
        return agent_command(system, args.command[1] if len(args.command) > 1 else "list",
                             args.command[2:], args)
    if args.command and args.command[0] == "vault":
        system["_out"] = args.out
        return vault_command(system, args.command[1:])
    if args.check:
        return check_environment(system)
    if args.telegram:
        return run_telegram(system, state_dir=args.state_dir, args=args)
    if args.facts:
        print(system["memory"].get_all_profile_context() or "(nothing stored yet)")
        return 0
    if args.skills:
        print(json.dumps(system["skills"].list_skills(), indent=2, ensure_ascii=False))
        return 0
    if args.tools:
        print(describe_tools(system))
        return 0
    if args.goal:
        wire_teams(system, args, state_dir=args.state_dir)
        try:
            report = system["orchestrator"].brain_report(args.goal)
        except (OrchestratorError, BrainError) as exc:
            print(f"cannot run: {exc}", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(report, indent=2, ensure_ascii=False))
        else:
            _print_run(report)
        return 0 if report.get("ok") else 1

    wire_teams(system, args, state_dir=args.state_dir)
    return repl(system)


if __name__ == "__main__":
    raise SystemExit(main())
