#!/usr/bin/env python3
"""Every number the Phase 1 documents state, produced rather than typed.

    python scripts/phase1_numbers.py            # print the block
    python scripts/phase1_numbers.py --check    # exit 1 if a document disagrees
    python scripts/phase1_numbers.py --write    # regenerate the commit list

The branch has shipped stale numbers more than once, always the same way: a figure
was typed into prose, the suite changed, and nobody noticed until a reviewer did.
The fix is not another correction but this file - the numbers come from the tests and
from git, and `--check` fails when a document says something else.

What is counted, and where each count comes from:

* tests per module and in total - the `def test_` lines in `tests/test_*.py`;
* the native suite's size - the test methods in the three desktop classes of
  `tests/test_phase1_uia_windows.py`, read with `ast`, split by class;
* the activation class's three separate figures: how many test methods it has, how many
  of them call `_deliver_enter()`, and how many `_deliver_enter()` calls they make. A
  method that never presses Enter is not a real-Enter scenario, and the documents must
  not say it is;
* commits on this branch - `git rev-list --count 3fc4ab6..HEAD`.
"""

from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE = "3fc4ab6"
NATIVE = "test_phase1_uia_windows.py"
ACTIVATION_CLASS = "TestRealEnterActivation"
NATIVE_CLASSES = ("TestRealUiAutomation", "TestRealComApartment", ACTIVATION_CLASS)
ENTER_HELPER = "_deliver_enter"
TAB_HELPER = "_deliver_tab"


def test_counts() -> dict:
    pattern = re.compile(r"^\s*(?:async\s+)?def test_")
    return {path.name: len([line for line in path.read_text(encoding="utf-8").splitlines()
                            if pattern.match(line)])
            for path in sorted((ROOT / "tests").glob("test_*.py"))}


def _class(tree, name: str):
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == name:
            return node
    return None


def _methods(klass) -> list:
    return [node for node in klass.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name.startswith("test_")]


def _calls(node, helper: str) -> int:
    """How many times this node calls `self.<helper>(...)`."""
    return sum(1 for sub in ast.walk(node)
               if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute)
               and sub.func.attr == helper)


def native_source() -> str:
    return (ROOT / "tests" / NATIVE).read_text(encoding="utf-8")


def native_breakdown() -> dict:
    """Test methods per desktop class, and the activation class's own three figures.

    Read with `ast` rather than a line pattern, so a method that moves, gains a
    decorator or is renamed is still counted, and so "calls `_deliver_enter()`" is a
    question about the syntax tree rather than about the text.
    """
    tree = ast.parse(native_source())
    breakdown = {}
    for name in NATIVE_CLASSES:
        klass = _class(tree, name)
        if klass is None:
            raise SystemExit(f"{NATIVE} has no class {name}")
        breakdown[name] = len(_methods(klass))

    activation = _class(tree, ACTIVATION_CLASS)
    defined = {node.name for node in activation.body
               if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    for helper in (ENTER_HELPER, TAB_HELPER):
        if helper not in defined:
            raise SystemExit(f"{ACTIVATION_CLASS} has no {helper}(); the count of "
                             "real-Enter scenarios cannot be derived")
    methods = _methods(activation)
    entering = [method for method in methods if _calls(method, ENTER_HELPER)]
    tabbing = [method for method in methods if _calls(method, TAB_HELPER)]
    return {
        "per_class": breakdown,
        "activation_methods": len(methods),
        "enter_scenarios": len(entering),
        "enter_deliveries": sum(_calls(method, ENTER_HELPER) for method in methods),
        "tab_scenarios": len(tabbing),
        "tab_deliveries": sum(_calls(method, TAB_HELPER) for method in methods),
    }


def native_checks() -> int:
    """The checks that need a Windows desktop - not every test in the file."""
    return sum(native_breakdown()["per_class"].values())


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
    """Every commit on the branch, up to and including ``HEAD``.

    The commit that carries the document does not exist while the document is being
    written, so it cannot be in the list - but ``HEAD`` is not that commit, it is the
    commit the carrier will sit on. Stopping at ``HEAD^`` assumed the carrier was
    already at ``HEAD``, which is only true when nothing else lands on top: two numbers
    commits in a row left the list one sha short of the branch and the check failed on
    a report that had just been regenerated. After the carrier is committed the list is
    exactly ``BASE..HEAD^``, which is what the check compares against.
    """
    try:
        result = subprocess.run(["git", "log", "--pretty=%h %s", f"{BASE}..HEAD"],
                                cwd=ROOT, capture_output=True, text=True)
    except OSError:
        return None
    if result.returncode != 0:
        return None
    return [line for line in result.stdout.splitlines() if line.strip()]


def commits_before_tip():
    """Every commit on the branch except the tip - what a committed list must equal."""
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
        ["this commit, the tip of the branch  "
         "The report's numbers are this run's numbers"] + listing) + "\n```"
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
    breakdown = native_breakdown()
    return {"tests": sum(counts.values()), "per_module": counts,
            "native": sum(breakdown["per_class"].values()),
            "per_class": breakdown["per_class"],
            "activation_methods": breakdown["activation_methods"],
            "enter_scenarios": breakdown["enter_scenarios"],
            "enter_deliveries": breakdown["enter_deliveries"],
            "tab_scenarios": breakdown["tab_scenarios"],
            "tab_deliveries": breakdown["tab_deliveries"],
            "commits": commits()}


def _quoted_run_lines(text: str) -> tuple:
    """The lines that quote a past run's own output, and the lines that are ambiguous.

    A run's numbers are that run's, not this suite's, and the two must not be compared:
    the check that did compare them is how this document came to claim a run printed the
    size of today's suite. A block is marked, not guessed:

        <!-- run-numbers: <run id> -->
        ...lines that quote that run...
        <!-- /run-numbers -->

    Anything inside a marked block is checked for the marker's shape only. A line that
    says "Ran N tests" outside such a block is a claim about this tree and is checked as
    one; a marked block without a run id, or one that is never closed, is a failure
    rather than a licence to say anything.
    """
    quoted = set()
    problems = []
    inside = False
    for number, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith("<!-- run-numbers:"):
            if inside:
                problems.append(f"line {number}: a run-numbers block starts inside another")
            run_id = stripped[len("<!-- run-numbers:"):].strip(" ->")
            if not re.fullmatch(r"\d{6,}", run_id):
                problems.append(f"line {number}: a run-numbers block names no run id "
                                f"({run_id!r})")
            inside = True
            quoted.add(number)
            continue
        if stripped == "<!-- /run-numbers -->":
            if not inside:
                problems.append(f"line {number}: a run-numbers block ends without starting")
            inside = False
            quoted.add(number)
            continue
        if inside:
            quoted.add(number)
    if inside:
        problems.append("a run-numbers block is never closed")
    return quoted, problems


def _report_is_dirty() -> bool:
    """True when the report has changes that are not committed yet."""
    try:
        result = subprocess.run(["git", "diff", "--quiet", "HEAD", "--",
                                 "sovereign-twin-phase1-report.md"],
                                cwd=ROOT, capture_output=True, text=True)
    except OSError:
        return False
    return result.returncode == 1


def _without_commit_list(text: str) -> str:
    """The document with git's generated commit list removed.

    The list is git's own text, not a claim this document makes: a commit subject may say
    "5 tests" without stating a count of the suite.
    """
    start = text.find("```\nthis commit")
    if start == -1:
        return text
    end = text.find("```", start + 3)
    return text[:start] + (text[end:] if end != -1 else "")


def _sentence_around(text: str, position: int) -> str:
    start = max(text.rfind(". ", 0, position), text.rfind("\n", 0, position)) + 1
    end = text.find(". ", position)
    return text[start:end if end != -1 else position + 200]


def _historical(sentence: str) -> bool:
    """Is this sentence about a past run or an earlier state, not about the tree now?

    A number attached to a commit, a run id, or a quoted past claim is a record, and the
    check cannot compare it with today's tree. It says so rather than guessing: these are
    skipped, and the report states which sentences the check covers.
    """
    return bool(re.search(r"run \d{4,}|`[0-9a-f]{7,40}`|\bcommit\b|came to claim|"
                          r"claim in the header|at the time", sentence))


def _expected_for(noun: str, data: dict, line: str, value: int, files_named: list):
    """What this number has to be, or None when the line is about a part.

    The check is deliberately blunt: a number followed by one of the four nouns is a
    claim about the tree, and it has to equal the tree's number. Two kinds of line are
    not claims about the whole and are skipped - a line naming a test file, whose count
    is checked against that file, and a line that breaks the total down ("66 for the
    core"), which this check cannot verify from prose. Both are stated in the report.
    """
    if noun == "tests":
        total = data["tests"]
    elif noun == "native checks":
        total = data["native"]
    elif noun == "activation methods":
        total = data["activation_methods"]
    else:
        total = data["commits"]
        if total is None:
            return None
        # The documentation commit cannot count itself, so N and N-1 are both honest.
        return None if value in (total, total - 1) else total
    if files_named:
        if len(files_named) == 1 and value == data["per_module"][files_named[0]]:
            return None
        return total
    if " for the " in line:
        return None
    return total


def check(report_text=None, document_text=None, readme_text=None,
          commit_count=None) -> int:
    """Do the documents agree with the code and with git?

    The texts are arguments so a test can hand in a mutated copy and watch the check
    catch it; `--check` passes none and reads the files.
    """
    data = numbers()
    if commit_count is not None:
        # A test can hand in the count it wants the check to believe, so the case that
        # broke - two numbers commits in a row - can be exercised without making two
        # commits in a row.
        data["commits"] = commit_count
    problems = []
    document_position = None      # the commit count the report says precedes itself
    report = report_text if report_text is not None else (
        ROOT / "sovereign-twin-phase1-report.md").read_text(encoding="utf-8")
    document = document_text if document_text is not None else (
        ROOT / "docs" / "phase1-host-agent.md").read_text(encoding="utf-8")
    readme = readme_text if readme_text is not None else (
        ROOT / "README.md").read_text(encoding="utf-8")

    for name, text in (("report", report), ("document", document), ("README", readme)):
        # Every count in the document, whatever the sentence around it. A phrase matcher
        # is a machine for passing: "2156 unit tests green" and "All 2156 tests in total
        # run offline" both read as claims, and neither matched the two phrases the old
        # check knew. This walks each integer followed by one of the four nouns and
        # compares it with the number the code and git actually produce.
        body = _without_commit_list(text)
        quoted, block_problems = _quoted_run_lines(body)
        problems.extend(f"{name}: {problem}" for problem in block_problems)
        for line_number, line in enumerate(body.splitlines(), 1):
            if line_number in quoted:
                continue
            if _historical(line):
                continue
            files_named = [path for path in data["per_module"] if path in line]
            for match in re.finditer(
                    r"(\d[\d,]*)[ \t]+(?:unit[ \t]+|native[ \t]+|total[ \t]+|"
                    r"apartment[ \t]+|whole[ \t]+)*"
                    r"(tests|native checks|activation methods|commits)\b", line):
                stated, noun = match.group(1), match.group(2)
                value = int(stated.replace(",", ""))
                expected = _expected_for(noun, data, line, value, files_named)
                if expected is None:
                    continue
                if value != expected:
                    problems.append(f"{name}:{line_number}: '{stated} {noun}' but the "
                                    f"tree has {expected}")

    for stated in re.findall(r"rev-list --count 3fc4ab6..HEAD\S* on this branch gets (\d+)",
                             report):
        if data["commits"] is None:
            break
        if int(stated) not in (data["commits"], data["commits"] + 1):
            problems.append(f"report: 'gets {stated}' commits, but git says "
                            f"{data['commits']} (or {data['commits'] + 1} once this "
                            "commit lands)")

    # The report states how many commits precede the one that carries it, twice: in the
    # header and in the sentence above the generated list. Those two must agree with no
    # git at all, because a shallow CI checkout cannot count the branch and a check that
    # goes quiet there is a defect this branch already had once.
    sentence = re.search(r"(\d+) commits, then this document, which is the (\d+)"
                         r"(?:st|nd|rd|th)", report)
    if sentence is None:
        problems.append("report: no 'N commits, then this document, which is the Mth' "
                        "sentence")
    else:
        document_position = int(sentence.group(1))
        if int(sentence.group(2)) != document_position + 1:
            problems.append(f"report: '{document_position} commits, then this document, "
                            f"which is the {sentence.group(2)}...' does not add up")
        for stated in re.findall(r"(\d+) commits", report[:report.index("## A.")]):
            if int(stated) != document_position:
                problems.append(f"report header: '{stated} commits' but the list's own "
                                f"sentence says {document_position} commits precede this "
                                "document")
        if data["commits"] is not None and document_position not in (
                data["commits"], data["commits"] - 1):
            problems.append(f"report: '{document_position} commits, then this document' "
                            f"but git says {data['commits']} commits on the branch, one of "
                            "which is this document")
        elif data["commits"] is not None and document_position == data["commits"] \
                and not _report_is_dirty():
            # A count equal to the branch's own is only right while the document is
            # waiting to be committed. On a clean tree it is one short of the tip, and
            # that is the state two numbers commits in a row used to leave behind.
            problems.append(f"report: the committed report counts {document_position} "
                            f"commits but the tip is the "
                            f"{ordinal(data['commits'] + 1)}, so one commit is missing "
                            "from the count and the list")

    # The committed list cannot contain the commit that carries it, so the branch's log
    # is compared without its tip. `commit_list()` includes the tip because that is what
    # a write has to produce: the carrier does not exist yet.
    # A report waiting to be committed lists the commit it was written on; a committed
    # report lists the branch without the commit that carries it.
    listing = commit_list() if _report_is_dirty() else commits_before_tip()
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

    # The native suite, described in row 10 with four figures that must each mean what
    # the source says: total, window checks, activation methods, and how many of those
    # methods really deliver Enter.
    row = re.search(r"(\d+) checks: (\d+) against native windows and dialogs, "
                    r"(\d+) activation methods of which (\d+) deliver Enter through "
                    r"SendInput, (\d+) for the COM apartment", report)
    if row is None:
        problems.append("report: row 10 no longer states the native suite's four figures "
                        "in the form this check reads")
    else:
        total, windows_checks, methods, delivering, com_checks = (
            int(part) for part in row.groups())
        if total != data["native"]:
            problems.append(f"report: '{total} checks' but the native classes have "
                            f"{data['native']}")
        if methods != data["activation_methods"]:
            problems.append(f"report: '{methods} activation methods' but the class has "
                            f"{data['activation_methods']}")
        if delivering != data["enter_scenarios"]:
            problems.append(f"report: '{delivering} deliver Enter' but {data['enter_scenarios']} "
                            f"of the {data['activation_methods']} methods call "
                            f"{ENTER_HELPER}()")
        if delivering > methods:
            problems.append(f"report: '{delivering} deliver Enter' out of '{methods} "
                            "activation methods' cannot be more than the methods")
        if com_checks != data["per_class"][NATIVE_CLASSES[1]]:
            problems.append(f"report: '{com_checks} for the COM apartment' but the class "
                            f"has {data['per_class'][NATIVE_CLASSES[1]]}")
        if windows_checks != data["per_class"][NATIVE_CLASSES[0]]:
            problems.append(f"report: '{windows_checks} against native windows and "
                            f"dialogs' but the class has "
                            f"{data['per_class'][NATIVE_CLASSES[0]]}")
        if windows_checks + methods + com_checks != total:
            problems.append(f"report: {windows_checks} + {methods} + {com_checks} does not "
                            f"add up to '{total} checks'")

    # A count in words is invisible to every numeric comparison, so the check refuses
    # one wherever it sits: a number word, or a vague quantity, within a sentence of
    # "checks", "commits" or "tests".
    number_word = (
        r"(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)"
        r"(?:[- ](?:one|two|three|four|five|six|seven|eight|nine))?"
        r"|(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen"
        r"|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen)")
    vague = r"dozen|dozens|couple|half|several|handful|majority|scores"
    quantity = rf"{number_word}|{vague}"
    # The generated commit list is git's text, not a claim in the report: a commit
    # subject may say "two tests" without being a number this document states.
    prose = report
    block_start = report.find("```\nthis commit")
    if block_start != -1:
        prose = report[:block_start] + report[report.index("```", block_start + 3):]
    for match in re.finditer(rf"(?<![\w-])({quantity})\b[^.\n]{{0,40}}?"
                             r"\b(checks|commits|tests)\b", prose, flags=re.I):
        problems.append(f"report: '{match.group(1)} ... {match.group(2)}' is a count in "
                        "words, which no check can compare; write it as digits")

    verdicts = {"TECHNICALLY VERIFIED - READY FOR OWNER LOCAL ACCEPTANCE",
                "PARTIALLY VERIFIED - REMAINING NATIVE VERIFICATION PENDING",
                "NOT ACCEPTED - TECHNICAL FINDINGS REMAIN"}
    stated = {word for word in verdicts for text in (report, document) if word in text}
    if len(stated) != 1:
        problems.append(f"the documents state {len(stated)} different verdicts: {stated}")

    for problem in problems:
        print(f"MISMATCH: {problem}")
    if problems:
        return 1
    commit_note = ("commits not verifiable in this checkout" if data["commits"] is None
                   else f"{data['commits']} commits on this branch")
    excluded = data["per_module"].get("test_phase1_uia_windows.py", 0)
    print(f"OK: {data['tests']} tests in the tree, {excluded} of them in the native "
          f"acceptance module that discovery does not collect (discovery collects "
          f"{data['tests'] - excluded}), {data['native']} native checks, "
          f"{data['activation_methods']} activation methods of which "
          f"{data['enter_scenarios']} deliver Enter through SendInput, {commit_note}")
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
    for key in ("tests", "native", "activation_methods", "enter_scenarios",
                "enter_deliveries", "tab_scenarios", "tab_deliveries", "commits"):
        print(f"{key}: {data[key]}")
    print("per class: " + ", ".join(f"{name} {count}"
                                    for name, count in data["per_class"].items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
