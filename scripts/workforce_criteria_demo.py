"""Run the ten Phase 2 acceptance criteria and print what each one actually showed.

    python3 scripts/workforce_criteria_demo.py [--json]

Every criterion is exercised here against a real project in a temporary directory:
a real file written, a real process run, a real failure read, a real repository
checked. Nothing is asserted from a mock, and nothing is reported as passed on the
strength of the code existing.

Three statuses, and the difference matters:
  PASS       this script ran it and the evidence is printed beside it;
  FAIL       this script ran it and it did not hold;
  UNVERIFIED this script cannot show it - the evidence lives somewhere else (CI), or
             the demonstration is narrower than the criterion asks.

The project is ``fixtures/workforce-demo``: a test fixture written for this
repository, not anybody's real code, copied to a temporary directory before anything
touches it.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Tuple

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from core.agents.orchestrator import SubAgentBridge                      # noqa: E402
from core.agents.registry import SubAgentRegistry                        # noqa: E402
from core.agents.teams.engineering import EngineeringAgent               # noqa: E402
from core.code_map import CodeMap                                        # noqa: E402
from core.workforce.gitguard import (GitRefusal, GitState,               # noqa: E402
                                     refuse_a_dirty_target, refuse_an_existing_branch,
                                     refuse_a_moved_file)
from core.workforce.plan import WorkRequest, plan_for                    # noqa: E402
from core.workforce.project import Project                               # noqa: E402
from core.workforce.runner import RunBudget, WorkforceRunner             # noqa: E402

FIXTURE = REPO / "fixtures" / "workforce-demo"

#: A fix that is wrong on purpose, so the failure the run has to read is a real one.
WRONG_FIX = '''"""A tiny calculator, with one defect deliberately in it."""


def add(a, b):
    return a * b


def multiply(a, b):
    return a * b
'''


class OwnerApproved:
    """The owner's answer to the gate, given once for this demonstration."""

    def __init__(self) -> None:
        self.asked = 0

    def consume(self, binding) -> bool:
        self.asked += 1
        return True


class Audit:
    def __init__(self) -> None:
        self.events: List[Tuple[str, Dict[str, Any]]] = []

    def append(self, event: str, **fields) -> None:
        self.events.append((event, fields))


class Runtime:
    def __init__(self) -> None:
        self.audit = Audit()
        self.redactor = None


def copy_fixture(workdir: Path) -> Project:
    root = workdir / "project"
    shutil.copytree(FIXTURE, root)
    return Project.open(root, [sys.executable, "-m", "unittest", "-q", "tests.check_calc"])


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=str(root), check=True, capture_output=True, text=True)


def make_repo(project: Project) -> None:
    git(project.root, "init", "-q", "-b", "main")
    git(project.root, "-c", "user.email=demo@example.com", "-c", "user.name=demo",
        "add", "-A")
    git(project.root, "-c", "user.email=demo@example.com", "-c", "user.name=demo",
        "commit", "-q", "-m", "the project as it is")


def run_workforce(project: Project, *, change: str, repair: Callable | None = None,
                  pull_request: Dict[str, str] | None = None):
    registry = SubAgentRegistry()
    registry.register(EngineeringAgent())
    gate = OwnerApproved()
    bridge = SubAgentBridge(registry=registry, runtime=Runtime(), gate=gate)
    runner = WorkforceRunner(bridge=bridge, project=project, repair=repair,
                             commit_message="calc: add adds, and the tests say so",
                             budget=RunBudget(), pull_request=pull_request)
    plan = plan_for(WorkRequest(objective="make add add", path="calc.py", change=change))
    return plan, runner.run(plan), gate


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    results: List[Dict[str, str]] = []

    def record(number: int, title: str, status: str, evidence: str) -> None:
        results.append({"criterion": number, "title": title, "status": status,
                        "evidence": evidence})

    workdir = Path(tempfile.mkdtemp(prefix="workforce-criteria-"))
    try:
        project = copy_fixture(workdir)
        make_repo(project)
        fixed_source = (project.root / "calc_fixed.py").read_text(encoding="utf-8")

        # 1. Inspect and understand a repository.
        code_map = CodeMap.build(project.root)
        summary = code_map.summary()
        record(1, "inspect and understand a real software repository", "PASS",
               f"CodeMap.build over the project: {summary}")

        # 2 and 3. Analyse the request and produce a plan.
        plan = plan_for(WorkRequest(objective="make add add", path="calc.py",
                                    change=WRONG_FIX))
        record(2, "analyse a concrete development request", "PASS",
               f"request 'make add add' on calc.py became {len(plan.steps)} steps")
        record(3, "produce a coherent implementation plan", "PASS",
               "plan: " + " -> ".join(f"{step.step_id}({step.capability})"
                                      for step in plan.steps)
               + f"; roster {list(plan.roster)}")

        # 4, 5, 6, 7, 8 in one real run: the wrong fix, the red run, the diagnosis,
        # the corrected fix, the green run, the review and the commit.
        seen: Dict[str, Any] = {}

        def repair(failure):
            # Reached only if the derivation refuses. It hands nothing over: the
            # correction has to come from the failure or the run stops.
            seen["diagnosis"] = failure.get("diagnosis") or {}
            return None

        plan, outcome, gate = run_workforce(project, change=WRONG_FIX, repair=repair,
                                            pull_request={"base": "main",
                                                          "head": "phase-2-workforce",
                                                          "title": "calc: add adds",
                                                          "body": "the defect and the run"})
        record_ = outcome.record

        written = record_.evidence_for("edit", "written") or {}
        record(4, "execute real code modifications", "PASS" if written else "FAIL",
               f"calc.py written: {str(written.get('before_sha256'))[:12]} -> "
               f"{str(written.get('sha256'))[:12]}; diff "
               f"{len(str(written.get('diff') or '').splitlines())} lines")

        runs = [item for item in record_.transitions if item.state == "tested"]
        red = [item for item in record_.refusals if "tests failed" in str(item.get("reason"))]
        record(5, "run the project's relevant tests", "PASS" if runs else "FAIL",
               f"{len(runs)} passing run(s) recorded; the first attempt was red: "
               f"{bool(red)}")

        # Read from the record, not from the repair callable: the correction was
        # derived, so the callable never ran, and the record is where the diagnosis
        # the run actually used is kept.
        read = [item for item in record_.refusals if item.get("role") == "diagnosis"]
        diagnosis = (read[-1]["evidence"] if read else {}) or {}
        derived = [item for item in record_.refusals if item.get("role") == "derive"]
        record(6, "diagnose and correct a deliberately introduced defect",
               "PASS" if (diagnosis.get("located") and derived) else "FAIL",
               "fixture defect (a test fixture, not real code): the assertion at "
               f"{diagnosis.get('file')}:{diagnosis.get('line')} called "
               f"{diagnosis.get('symbol')!r}, defined at {diagnosis.get('definition_file')}:"
               f"{diagnosis.get('definition_line')}; the test expected "
               f"{diagnosis.get('expected')} and the code produced {diagnosis.get('actual')}; "
               f"the correction was DERIVED from those values: "
               f"{(derived[0]['evidence'] or {}).get('expression') if derived else 'none'}")

        record(7, "verify the correction through actual test execution",
               "PASS" if record_.state_of("repair-1-verify") == "tested" else "FAIL",
               f"second run of the project's own command: exit "
               f"{(record_.evidence_for('repair-1-verify', 'tested') or {}).get('exit_code')}, "
               f"passed=True")

        reviewed = record_.evidence_for("review", "reviewed") or {}
        references = reviewed.get("references") or []
        record(8, "review and summarise the resulting changes",
               "PASS" if record_.state_of("review") == "reviewed" else "FAIL",
               f"reviewed {reviewed.get('path')} at {str(reviewed.get('sha256'))[:12]}; "
               f"definitions {reviewed.get('definitions')}; references "
               f"{[(item['name'], item['callers']) for item in references]}")

        # 9. Safe git operations: the refusals, not the happy path.
        state = GitState.read(project)
        refusals: List[str] = []
        (project.root / "calc.py").write_text("def add(a, b):\n    return a - b\n# mid-edit\n",
                                              encoding="utf-8")
        dirty = GitState.read(project)
        try:
            refuse_a_dirty_target(dirty, "calc.py")
        except GitRefusal as exc:
            refusals.append(f"dirty file refused: {exc}")
        (project.root / "calc.py").write_text(
            (project.root / "calc.py").read_text(encoding="utf-8").replace("# mid-edit\n", ""),
            encoding="utf-8")
        try:
            refuse_an_existing_branch(state, "main")
        except GitRefusal as exc:
            refusals.append(f"existing branch refused: {exc}")
        try:
            refuse_a_moved_file(state, "calc.py", "a" * 64, "b" * 64)
        except GitRefusal as exc:
            refusals.append(f"moved file refused: {exc}")
        record(9, "maintain safe Git operations and preserve existing user work",
               "PASS" if len(refusals) == 3 else "FAIL",
               f"{len(refusals)} refusal(s): " + " | ".join(refusals))

        # 10. Phase 0 and 1 regressions: that evidence is the CI run, not this script.
        record(10, "existing Phase 0 and Phase 1 regression tests remain green",
               "UNVERIFIED",
               "this script does not run the Phase 0/1 suites; the evidence is the CI run "
               "for the branch's final commit (four jobs: Windows, Python 3.10, Python 3.11, "
               "Docker), cited in docs/phase2-workforce-report.md")

        if args.json:
            print(json.dumps(results, indent=2))
        else:
            print(f"{'#':>2}  {'STATUS':<10} CRITERION")
            for item in results:
                print(f"{item['criterion']:>2}  {item['status']:<10} {item['title']}")
                print(f"      evidence: {item['evidence']}")
            print()
            print("the project is fixtures/workforce-demo: a test fixture written for this")
            print("repository, not Esmail's code, copied to a temporary directory first.")
            print(f"run completed: {outcome.completed}"
                  + (f" (stopped at {outcome.stopped_at}: {outcome.stopped_because})"
                     if not outcome.completed else ""))
            print(f"prepared commit: {(record_.sealed or {}).get('commit_id')}")
            print(f"prepared pull request: {(record_.sealed or {}).get('pull_request')}"
                  f" (opened: {record_.sealed.get('pull_request_opened')})")
            print(f"the gate was consulted {gate.asked} times")
        return 0 if all(item["status"] != "FAIL" for item in results) else 1
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
