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
import asyncio
import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

from config.settings import Settings  # noqa: E402
from core.brain_router import BrainError, BrainRouter  # noqa: E402
from core.memory_engine import MemoryEngine  # noqa: E402
from core.orchestrator import OrchestratorError, SovereignOrchestrator  # noqa: E402
from core.skill_evolver import SkillEvolver  # noqa: E402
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
    """Wire the five Stage 1 pieces together."""
    memory = MemoryEngine(settings.memory_db_path)
    router = BrainRouter(settings)
    skills = SkillEvolver(settings.skills_dir, memory=memory)
    skills.load_skills()
    sandbox = CodeSandboxTool(
        settings.sandbox_dir,
        memory_mb=settings.sandbox_memory_mb,
        cpu_seconds=settings.sandbox_cpu_seconds,
        max_output_bytes=settings.sandbox_max_output_bytes,
    )
    orchestrator = SovereignOrchestrator(
        settings=settings,
        router=router,
        memory=memory,
        skill_evolver=skills,
        sandbox=sandbox,
        session_id=session_id,
    )
    return {
        "settings": settings,
        "memory": memory,
        "router": router,
        "skills": skills,
        "sandbox": sandbox,
        "orchestrator": orchestrator,
    }


def _parse_value(raw: str) -> Any:
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return raw


def _print_run(report: Dict[str, Any]) -> None:
    if report.get("ok"):
        print("\n=== ANSWER ===")
        print(report.get("answer") or "(no text)")
    else:
        print("\n=== STOPPED ===")
        print(report.get("error") or "unknown failure")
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
            report = orchestrator.run_goal_sync(goal)
        except (OrchestratorError, BrainError) as exc:
            print(f"cannot run: {exc}")
            continue
        _print_run(report)


def run_telegram(system: Dict[str, Any]) -> int:
    """Run the Telegram daemon until SIGINT/SIGTERM."""
    from integrations.telegram_bot import TelegramBot

    settings: Settings = system["settings"]
    bot = TelegramBot(system["orchestrator"], settings)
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


def main(argv: Optional[list] = None) -> int:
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
    args = parser.parse_args(argv)

    settings = Settings.load()
    system = build_system(settings, session_id=args.session)

    if args.telegram:
        return run_telegram(system)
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
        try:
            report = system["orchestrator"].run_goal_sync(args.goal)
        except (OrchestratorError, BrainError) as exc:
            print(f"cannot run: {exc}", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(report, indent=2, ensure_ascii=False))
        else:
            _print_run(report)
        return 0 if report.get("ok") else 1

    return repl(system)


if __name__ == "__main__":
    raise SystemExit(main())
