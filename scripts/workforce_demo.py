"""Run the workforce end to end on a copy of the demo fixture, and print the record.

    python3 scripts/workforce_demo.py [--keep]

What it does, in order: copies ``fixtures/workforce-demo`` to a temporary
directory, plans a change to ``calc.py``, and runs the plan through the real
registry, the real bridge and the real approval gate. The first change it writes
is deliberately wrong, so the project's own tests come back red, the failure is
read, a second change is written, and the tests come back green. Then the file is
read back, and a commit is prepared inside the project.

The fixture is a fixture: it is this repository's own test project, not anybody's
real code, and it is copied before anything runs so the tree is never modified.

Nothing here is handed over. The correction is derived from the failure: the
traceback names the function the assertion called, the map says which file defines
it, the assertion's two values say what the expression should have produced, and the
correct expression is found by evaluating the arithmetic combinations of the
function's parameters over the values the call actually used. When the body is not a
single return expression, or no combination produces the expected value, or two of
them do, the derivation refuses and the run stops with the reason.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from core.agents.orchestrator import SubAgentBridge            # noqa: E402
from core.approval import AuditLog                             # noqa: E402
from core.agents.registry import SubAgentRegistry              # noqa: E402
from core.agents.teams.engineering import EngineeringAgent     # noqa: E402
from core.workforce.plan import WorkRequest, plan_for          # noqa: E402
from core.workforce.project import Project                     # noqa: E402
from core.workforce.runner import WorkforceRunner              # noqa: E402

FIXTURE = REPO / "fixtures" / "workforce-demo"
WRONG_FIX = '''"""A tiny calculator, with one defect deliberately in it."""


def add(a, b):
    return a * b


def multiply(a, b):
    return a * b
'''


class OwnerApproved:
    """The gate, with the owner's approval already given for this run.

    The workforce never approves itself: a dispatch that needs the gate goes
    through ``consume`` exactly as it would with a person on the other end. This
    class is the owner's answer, supplied by whoever started the demo.
    """

    def __init__(self) -> None:
        self.asked = []

    def consume(self, binding) -> bool:
        self.asked.append(binding)
        return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", action="store_true",
                        help="keep the temporary project and print where it is")
    parser.add_argument("--json", action="store_true", help="print the record as JSON")
    args = parser.parse_args()

    workdir = Path(tempfile.mkdtemp(prefix="workforce-demo-"))
    project_root = workdir / "project"
    shutil.copytree(FIXTURE, project_root)
    project = Project.open(project_root, [sys.executable, "-m", "unittest", "-q",
                                          "tests.check_calc"])

    registry = SubAgentRegistry()
    registry.register(EngineeringAgent())
    gate = OwnerApproved()
    # A gated dispatch is a critical audit record: the bridge refuses to run one
    # with nowhere to write it, so the demo gives it the real hash-chained log,
    # in the temporary folder, and checks the chain afterwards.
    audit = AuditLog(workdir / "audit.sqlite3")

    class Runtime:
        pass

    runtime = Runtime()
    runtime.audit = audit
    runtime.redactor = None
    bridge = SubAgentBridge(registry=registry, runtime=runtime, gate=gate)

    def repair(failure):
        """Report what the failure was read as. The correction itself is derived.

        This callable is only reached when the derivation refuses, and it refuses to
        correct anything here: it prints what the failure said and returns None, so a
        run that cannot derive a correction stops with the failure in the record
        instead of being handed one.
        """
        diagnosis = failure.get("diagnosis") or {}
        print(f"  the failure it read: {failure.get('reason')}")
        if diagnosis.get("located"):
            print(f"  the assertion: {diagnosis['file']}:{diagnosis['line']}  "
                  f"{diagnosis['source_line'].strip()}")
            print(f"  it called {diagnosis['symbol']!r}, defined at "
                  f"{diagnosis['definition_file']}:{diagnosis['definition_line']}")
            print(f"  the test expected {diagnosis['expected']}, the code produced "
                  f"{diagnosis['actual']}")
        return None

    runner = WorkforceRunner(bridge=bridge, project=project, repair=repair,
                             commit_message="calc: add adds, and the tests say so")
    plan = plan_for(WorkRequest(objective="make add add", path="calc.py", change=WRONG_FIX))

    print(f"project:  {project_root}")
    print(f"objective: {plan.objective}")
    print(f"roster:   {', '.join(plan.roster)}")
    print("plan:     " + " -> ".join(f"{step.step_id}({step.capability})"
                                     for step in plan.steps))
    print()

    outcome = runner.run(plan)
    print("steps, and which role held each one:")
    for line in outcome.record.summary():
        states = " -> ".join(line["states"])
        print(f"  {line['step_id']:<16} {line['capability']:<16} held by {line['held_by']:<16}"
              f" {states}")
    if outcome.record.refusals:
        print()
        print("refused, and why:")
        for refusal in outcome.record.refusals:
            print(f"  {refusal['step_id']}: {refusal['reason']}")
    print()
    committed = outcome.record.evidence_for("commit", "committed")
    if committed:
        print(f"prepared commit: {committed['commit_id'][:12]}")
        print(f"  stored at:     {committed['path']} -> "
              f"{project_root / '.workforce' / 'commits' / (committed['commit_id'][:12] + '.md')}")
        print(f"  message:       {committed['message']}")
    print(f"the gate was consulted {len(gate.asked)} times")
    chain = audit.verify_chain() if hasattr(audit, "verify_chain") else None
    print(f"the audit chain: {chain}")
    print(f"run completed: {outcome.completed}"
          + (f" (stopped at {outcome.stopped_at}: {outcome.stopped_because})"
             if not outcome.completed else ""))

    if args.json:
        print(outcome.record.to_json())

    if args.keep:
        print(f"\nkept: {project_root}")
    else:
        shutil.rmtree(workdir, ignore_errors=True)
    return 0 if outcome.completed else 1


if __name__ == "__main__":
    raise SystemExit(main())
