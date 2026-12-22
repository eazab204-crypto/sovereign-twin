#!/usr/bin/env python3
"""Every number the Phase 1 documents state, produced rather than typed.

    python scripts/phase1_numbers.py            # print the block
    python scripts/phase1_numbers.py --check    # exit 1 if a document disagrees

The branch has shipped stale numbers more than once, always the same way: a figure
was typed into prose, the suite changed, and nobody noticed until a reviewer did.
The fix is not another correction but this file - the numbers come from the tests and
from git, and `--check` fails when a document says something else.

What is counted, and where each count comes from:

* tests per module and in total - the `def test_` lines in `tests/test_*.py`;
* the native suite's size - the tests in `tests/test_phase1_uia_windows.py`;
* the scenarios that deliver real Enter - the tests in that module's activation class
  that call `_deliver_enter`;
* commits on this branch - `git rev-list --count 3fc4ab6..HEAD`.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE = "3fc4ab6"
NATIVE = "test_phase1_uia_windows.py"
ACTIVATION_CLASS = "class TestRealEnterActivation"


def test_counts() -> dict:
    pattern = re.compile(r"^\s*(?:async\s+)?def test_")
    return {path.name: len([line for line in path.read_text(encoding="utf-8").splitlines()
                            if pattern.match(line)])
            for path in sorted((ROOT / "tests").glob("test_*.py"))}


def enter_scenarios() -> int:
    source = (ROOT / "tests" / NATIVE).read_text(encoding="utf-8")
    start = source.index(ACTIVATION_CLASS)
    end = source.index("\n@unittest", start)
    body = source[start:end]
    return len(re.findall(r"^\s+def test_", body, flags=re.M)) - 0, body.count("self._deliver_enter()")


def commits():
    """Commits since the Phase 1 base, or None when this checkout cannot say.

    A CI checkout can be shallow or a tarball, in which case the base commit is not
    there and the count is unknowable. That is a fact to report, not a failure: the
    check skips this comparison and says why, rather than pretending the branch has
    zero commits.
    """
    try:
        result = subprocess.run(["git", "rev-list", "--count", f"{BASE}..HEAD"],
                                cwd=ROOT, capture_output=True, text=True)
    except OSError:
        return None
    if result.returncode != 0:
        return None
    text = result.stdout.strip()
    return int(text) if text.isdigit() else None


def numbers() -> dict:
    counts = test_counts()
    scenarios, delivers = enter_scenarios()
    return {"tests": sum(counts.values()), "per_module": counts,
            "native": counts.get(NATIVE, 0), "enter_scenarios": scenarios,
            "send_input_calls": delivers, "commits": commits()}


def check() -> int:
    """Do the documents agree with the code and with git?"""
    data = numbers()
    problems = []
    report = (ROOT / "sovereign-twin-phase1-report.md").read_text(encoding="utf-8")
    document = (ROOT / "docs" / "phase1-host-agent.md").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    for name, text in (("report", report), ("document", document), ("README", readme)):
        for stated in re.findall(r"Ran (\d+) tests", text):
            if int(stated) != data["tests"]:
                problems.append(f"{name}: 'Ran {stated} tests' but the suite has "
                                f"{data['tests']}")
        for stated in re.findall(r"(\d+) tests, no network", text):
            if int(stated) != data["tests"]:
                problems.append(f"{name}: '{stated} tests, no network' but the suite has "
                                f"{data['tests']}")
    for stated in re.findall(r"rev-list --count 3fc4ab6..HEAD\S* on this branch gets (\d+)",
                             report):
        if data["commits"] is None:
            break
        if int(stated) not in (data["commits"], data["commits"] + 1):
            problems.append(f"report: 'gets {stated}' commits, but git says "
                            f"{data['commits']} (or {data['commits'] + 1} once this "
                            "commit lands)")
    for stated in re.findall(r"(\d+) checks: (\d+) against native windows and dialogs, "
                             r"(\d+) that deliver real Enter", report):
        total, native_checks, enter_checks = (int(part) for part in stated)
        if total != data["native"] or enter_checks != data["enter_scenarios"]:
            problems.append(f"report: '{total} checks ... {enter_checks} that deliver real "
                            f"Enter', but the module has {data['native']} tests and "
                            f"{data['enter_scenarios']} in the activation class")

    verdicts = {"PARTIALLY VERIFIED - NATIVE WINDOWS ACCEPTANCE PENDING",
                "TECHNICALLY VERIFIED - READY FOR OWNER LOCAL ACCEPTANCE",
                "NOT ACCEPTED - REMAINING TECHNICAL FINDINGS"}
    stated = {word for word in verdicts for text in (report, document) if word in text}
    if len(stated) != 1:
        problems.append(f"the documents state {len(stated)} different verdicts: {stated}")

    for problem in problems:
        print(f"MISMATCH: {problem}")
    if problems:
        return 1
    commit_note = ("commits not verifiable in this checkout" if data["commits"] is None
                   else f"{data['commits']} commits on this branch")
    print(f"OK: {data['tests']} tests, {data['native']} native checks, "
          f"{data['enter_scenarios']} of them deliver Enter through SendInput, "
          f"{commit_note}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Phase 1 numbers")
    parser.add_argument("--check", action="store_true",
                        help="fail if a document disagrees with the code")
    args = parser.parse_args(argv)
    if args.check:
        return check()
    data = numbers()
    for key in ("tests", "native", "enter_scenarios", "send_input_calls", "commits"):
        print(f"{key}: {data[key]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
