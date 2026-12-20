"""A real run that writes memory and then reads it back into a prompt.

Nothing here is a test double except the model itself. This box has no free
provider configured, so the brain is a recorder that keeps the exact message
list the router would have POSTed and answers with one line. Everything else is
the real thing: the real MemoryEngine on a real SQLite file, the real
SovereignOrchestrator loop, the real MasterAgent and saga store, and the real
context builder the model sees on every step.

    python3 scripts/memory_live_run.py [--state-dir DIR]

It prints, in order: what the saga wrote to memory, the memory block that goes
into the next prompt, and whether that block and the session summary are in the
messages the model was handed.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.settings import Settings  # noqa: E402
from core.master_agent import MasterAgent  # noqa: E402
from core.memory_engine import MemoryEngine  # noqa: E402
from core.orchestrator import SovereignOrchestrator  # noqa: E402
from core.saga import SagaSpec, SagaStep  # noqa: E402
from core.workflows import nothing_to_undo  # noqa: E402


class RecordingBrain:
    """Stands in for the model and keeps the messages it was given."""

    def __init__(self) -> None:
        self.seen: List[List[Dict[str, str]]] = []

    def require_provider(self) -> None:
        return None

    async def aplan_tool_call(self, *, goal: str, context: str, tools: Any,
                              observations: Any, history: Any = None) -> Dict[str, Any]:
        messages = [{"role": "system", "content": context}]
        messages.extend(history or [])
        messages.append({"role": "user", "content": goal})
        self.seen.append(messages)
        return {"type": "final", "content": "noted"}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--state-dir", default="/tmp/sovereign-memory-live")
    args = parser.parse_args()
    state = Path(args.state_dir)
    state.mkdir(parents=True, exist_ok=True)
    memory = MemoryEngine(state / "memory.db")

    # 1. A real saga, through the real MasterAgent, writes real run lines.
    spec = SagaSpec("memory_probe", (
        SagaStep(name="note", execute=lambda context: {"noted": True}, idempotent=True,
                 max_retries=0, compensate=nothing_to_undo),
    ))
    agent = MasterAgent.open(state / "saga", specs={"memory_probe": spec}, memory=memory)
    try:
        agent.submit("memory_probe", "live-memory-1", {"workflow_id": "live-memory-1"})
        status = agent.run_or_resume("live-memory-1")["status"]
    finally:
        agent.close()
    print(f"saga memory_probe -> {status}")

    # A learned fix for this project, and a row belonging to another project that
    # must not appear in this one's prompt.
    memory.record_error("the delivery folder push failed", "git push", "fatal: rejected",
                        "pull --rebase, then push again", project="repo-a")
    memory.record_run("saga", "repo-a-run", "FAILED", detail="delivery folder push failed",
                      project="repo-a")
    memory.record_run("saga", "other-project-run", "COMPLETED",
                      detail="delivery folder push ok", project="repo-b")

    # 2. A long session, so turns actually fall out of the six-turn window.
    for index in range(6):
        memory.add_message("live", "user", f"goal {index}: check the delivery folder")
        memory.add_message("live", "assistant", f"step {index}: checked, nothing to send")

    # 3. The real loop, on the real memory, with the recording brain.
    settings = Settings()
    brain = RecordingBrain()
    orch = SovereignOrchestrator(settings=settings, router=brain, memory=memory,
                                 session_id="live", project="repo-a")
    report = asyncio.run(orch.run_goal("the delivery folder push failed, what now?"))
    print(f"loop ok={report.get('ok')} steps={len(report.get('steps') or [])}")

    messages = brain.seen[0] if brain.seen else []
    joined = "\n".join(message["content"] for message in messages)
    summary = memory.get_summary("live")
    runs = memory.format_recent_runs(limit=8)

    print("\n--- what memory held before the prompt ---")
    print(runs or "(no runs)")
    print(memory.format_retrieval("the delivery folder push failed", limit=4, project="repo-a"))
    print(f"session summary lines: {len(summary.splitlines())}")

    print("\n--- the prompt the model was handed ---")
    for message in messages:
        body = message["content"]
        print(f"[{message['role']}] {body[:120].replace(chr(10), ' | ')}"
              f"{' ...' if len(body) > 120 else ''}")

    checks = {
        "the saga was recorded": bool(runs) and "live-memory-1" in runs,
        "a run line for this project is in the prompt": "repo-a-run" in joined,
        "summary in the prompt": bool(summary) and summary.splitlines()[0] in joined,
        "recent turns in the prompt": "goal 5: check the delivery folder" in joined,
        "old turn folded, not dropped": "goal 0: check the delivery folder" in joined,
        "the learned fix is retrieved": "pull --rebase, then push again" in joined,
        "another project's row is kept out": "other-project-run" not in joined,
    }
    print("\n--- checks ---")
    for name, ok in checks.items():
        print(f"{'PASS' if ok else 'FAIL'}  {name}")
    memory.close()
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
