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


NATIVE_CLASSES = ("class TestRealUiAutomation", "class TestRealComApartment",
                  ACTIVATION_CLASS)


def _class_body(source: str, header: str) -> str:
    start = source.index(header)
    ends = [source.find("\n@unittest", start), source.find("\nclass ", start + 10),
            source.find("\ndef ", start + 10)]
    ends = [end for end in ends if end != -1]
    return source[start:min(ends)] if ends else source[start:]


def enter_scenarios() -> int:
    source = (ROOT / "tests" / NATIVE).read_text(encoding="utf-8")
    body = _class_body(source, ACTIVATION_CLASS)
    return len(re.findall(r"^\s+def test_", body, flags=re.M)), body.count("self._deliver_enter()")


def native_checks() -> int:
    """The checks that need a Windows desktop - not every test in the file."""
    source = (ROOT / "tests" / NATIVE).read_text(encoding="utf-8")
    return sum(len(re.findall(r"^\s+def test_", _class_body(source, header), flags=re.M))
               for header in NATIVE_CLASSES)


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


def commit_list():
    """Every commit on the branch except the one that carries the document.

    The report cannot contain the sha of the commit that adds it - the sha does not
    exist until the file is committed - so the list is taken to ``HEAD^``. Comparing
    against ``HEAD`` made the check fail on every full clone at the tip, and pass in
    CI only because a shallow checkout returns nothing; that is the wrong way round
    for a drift check.
    """
    try:
        result = subprocess.run(["git", "log", "--pretty=%h %s", f"{BASE}..HEAD^"],
                                cwd=ROOT, capture_output=True, text=True)
    except OSError:
        return None
    if result.returncode != 0:
        return None
    return [line for line in result.stdout.splitlines() if line.strip()]


def ordinal(number: int) -> str:
    """72 -> '72nd'. A count written as a word cannot be checked; a digit can."""
    if 10 <= number % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return f"{number}{suffix}"


def write_report(data) -> int:
    """Rewrite the report's commit list and count from git, rather than by hand."""
    report = ROOT / "sovereign-twin-phase1-report.md"
    text = report.read_text(encoding="utf-8")
    listing = commit_list()
    if listing is None:
        print("cannot read the branch's commits in this checkout")
        return 1
    block = "```\n" + "\n".join(
        ["this commit  The report's numbers are this run's numbers"] + listing) + "\n```"
    start = text.index("```\nthis commit")
    end = text.index("```", start + 3) + 3
    text = text[:start] + block + text[end:]
    commits = len(listing)
    text = re.sub(r"(?:[A-Z][a-z-]+|\d+) commits, then this document, which is the "
                  r"(?:[a-z-]+|\d+(?:st|nd|rd|th)),?\.",
                  f"{commits} commits, then this document, which is the "
                  f"{ordinal(commits + 1)}.", text, count=1)
    text = re.sub(r"on this branch gets \d+\.", f"on this branch gets {commits + 1}.", text)
    report.write_text(text, encoding="utf-8")
    print(f"wrote {commits} commits and the list into the report")
    return 0


def numbers() -> dict:
    counts = test_counts()
    scenarios, delivers = enter_scenarios()
    return {"tests": sum(counts.values()), "per_module": counts,
            "native": native_checks(), "enter_scenarios": scenarios,
            "send_input_calls": delivers, "commits": commits()}


def check(report_text=None, document_text=None, readme_text=None) -> int:
    """Do the documents agree with the code and with git?

    The texts are arguments so a test can hand in a mutated copy and watch the check
    catch it; `--check` passes none and reads the files.
    """
    data = numbers()
    problems = []
    document_position = None      # the commit count the report says precedes itself
    report = report_text if report_text is not None else (
        ROOT / "sovereign-twin-phase1-report.md").read_text(encoding="utf-8")
    document = document_text if document_text is not None else (
        ROOT / "docs" / "phase1-host-agent.md").read_text(encoding="utf-8")
    readme = readme_text if readme_text is not None else (
        ROOT / "README.md").read_text(encoding="utf-8")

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
    header = report[:report.index("## A.")]
    if data["commits"] is not None:
        for stated in re.findall(r"(\d+) commits", header):
            # The header counts the branch before the commit that carries this document,
            # the same number the generated list's own sentence states; when that
            # sentence is absent, the branch count or one less is acceptable.
            allowed = ({document_position} if document_position is not None
                       else {data["commits"], data["commits"] - 1})
            if int(stated) not in allowed:
                problems.append(f"report header: '{stated} commits' but git says "
                                f"{data['commits']} commits on the branch, one of which "
                                "is this document")

    listing = commit_list()
    if listing:
        block_start = report.find("```\nthis commit")
        if block_start == -1:
            problems.append("report: no generated commit list")
        else:
            block = report[block_start:report.index("```", block_start + 3)]
            stated_shas = re.findall(r"^([0-9a-f]{7}) ", block, flags=re.M)
            if stated_shas != [line.split(" ")[0] for line in listing]:
                missing = [line.split(" ")[0] for line in listing
                           if line.split(" ")[0] not in stated_shas]
                problems.append(f"report: the commit list is not the branch's log; "
                                f"missing {missing[:5]}")

    section_e = report[report.index("## E. CI"):report.index("## F.")]
    run_ids = set(re.findall(r"runs/(\d+)", section_e))
    gate_rows = re.findall(r"^\| (?:12|14) \|.*$", report, flags=re.M)
    for row in gate_rows:
        cited = set(re.findall(r"run (\d+)", row))
        if cited and cited != run_ids:
            problems.append(f"report: a gate row cites run {sorted(cited)} while section E "
                            f"cites {sorted(run_ids)}")

    for stated, following in re.findall(r"(\d+) commits, then this document, which is the "
                                       r"(\d+)(?:st|nd|rd|th)", report):
        document_position = int(stated)
        if int(following) != int(stated) + 1:
            problems.append(f"report: '{stated} commits, then this document, which is the "
                            f"{following}...' does not add up")
        # The sentence counts the commits before the one that carries the document:
        # equal to the branch count until that commit lands, one less after it.
        if data["commits"] is not None and int(stated) not in (data["commits"],
                                                               data["commits"] - 1):
            problems.append(f"report: '{stated} commits, then this document' but git says "
                            f"{data['commits']}")

    number_word = (
        r"(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)"
        r"(?:[- ](?:one|two|three|four|five|six|seven|eight|nine))?"
        r"|(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen"
        r"|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen)")
    # A count in words is invisible to every numeric comparison, so the check refuses
    # one wherever it sits: a number word, or a vague quantity, within a sentence of
    # "checks", "commits" or "tests".
    vague = r"dozen|dozens|couple|half|several|handful|majority|scores"
    quantity = rf"{number_word}|{vague}"
    for match in re.finditer(rf"(?<![\w-])({quantity})\b[^.\n]{{0,40}}?"
                             r"\b(checks|commits|tests)\b", report, flags=re.I):
        problems.append(f"report: '{match.group(1)} ... {match.group(2)}' is a count in "
                        "words, which no check can compare; write it as digits")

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
    parser.add_argument("--write", action="store_true",
                        help="rewrite the report's commit list and count from git")
    args = parser.parse_args(argv)
    if args.write:
        return write_report(numbers())
    if args.check:
        return check()
    data = numbers()
    for key in ("tests", "native", "enter_scenarios", "send_input_calls", "commits"):
        print(f"{key}: {data[key]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
