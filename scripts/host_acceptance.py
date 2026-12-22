#!/usr/bin/env python3
"""One command that says what the host layer can actually do on this machine.

Run it on the Windows machine the agent will drive:

    python scripts/host_acceptance.py --workspace C:\\Users\\<you>\\host-acceptance

It prints one line per capability and a summary, and it exits non-zero if
anything failed. Every line is meant to be readable on its own: if one fails, the
last line tells you which capability and why, in one sentence, so you can paste
that line instead of reading a stack trace.

Two flags matter:

``--yes``
    The script is running as you, so it may answer its own approval prompts for the
    destructive checks (deleting a file it created, closing a Notepad it opened,
    running a shell command). Without it those checks are skipped and said to be
    skipped, never passed.

``--simulated``
    Run against the desktop that exists in memory instead of the real one. This is
    for a machine with no interactive session (a build runner), and every result
    is labelled with the backend it came from, because a pass on a simulated
    desktop is not evidence about a real one.

Nothing here is a substitute for the test suite; this is the part that needs a
real desktop, which no hosted runner has.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.settings import Settings  # noqa: E402
from core.host import acceptance  # noqa: E402
from core.host.agent import agent_from_settings  # noqa: E402
from core.host.errors import HostError  # noqa: E402
from core.host.simulated import simulated_host  # noqa: E402


def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(description="Host layer acceptance checks")
    parser.add_argument("--workspace", default="", help="where the checks may write")
    parser.add_argument("--yes", action="store_true",
                        help="answer this script's own approval prompts (destructive checks)")
    parser.add_argument("--simulated", action="store_true",
                        help="run against the in-memory desktop instead of this machine")
    parser.add_argument("--only", default="", help="comma separated capability numbers, e.g. 1,4,6")
    parser.add_argument("--json", action="store_true", help="print the results as JSON")
    args = parser.parse_args(argv)

    settings = Settings.load()
    workspace = Path(args.workspace) if args.workspace else (
        Path(str(getattr(settings, "workspace_dir", "."))) / "host-acceptance")
    workspace.mkdir(parents=True, exist_ok=True)

    # The policy allows the workspace this script was pointed at, whatever the
    # deployment's own allowlist says: the script's job is to test the layer, and a
    # check that is refused for the wrong reason is a false failure.
    backend = simulated_host(windows=["Notepad"]) if args.simulated else None
    # --yes is the owner answering his own script, and the answer goes through the
    # real approval store so it is recorded like any other yes, rather than being a
    # boolean the script holds in its hand.
    gate = None
    if args.yes:
        from core.approval import DurableApprovalGate

        gate = DurableApprovalGate(workspace / "acceptance-approvals.db")
    try:
        agent = agent_from_settings(settings, backend=backend, gate=gate)
    except HostError as exc:
        print(f"FAIL host: the host layer is not available here - {exc}")
        print("RESULT: 0 passed, 1 failed, 0 skipped")
        print(f"FIRST FAILURE: host: not available: {exc}")
        return 1

    policy = agent.policy
    policy.paths.roots = [str(workspace)]
    policy.paths.__post_init__()

    only = [item.strip() for item in args.only.split(",") if item.strip()] or None
    results = acceptance.run(agent, workspace, allow_destructive=args.yes, only=only)
    summary = acceptance.summarise(results)

    if args.json:
        print(json.dumps({"backend": agent.backend.name, "interactive": agent.backend.interactive,
                          "results": [item.as_dict() for item in results],
                          "summary": summary}, indent=2))
    else:
        print(f"host backend: {agent.backend.name} "
              f"(interactive={agent.backend.interactive})")
        for limitation in agent.backend.limitations:
            print(f"  limitation: {limitation}")
        for item in results:
            print(item.line())
        print(f"RESULT: {summary['passed']} passed, {summary['failed']} failed, "
              f"{summary['skipped']} skipped")
        if summary["first_failure"]:
            print(f"FIRST FAILURE: {summary['first_failure']}")
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
