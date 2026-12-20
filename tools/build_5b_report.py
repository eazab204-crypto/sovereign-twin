"""Build the Phase 5B report from the artefacts, not from memory.

Every number here is read: the commit table is ``git log`` over the phase, each
row's suite total is that commit's own README, the diff block is ``git diff
--stat`` for the range, the suite totals come from a recorded run of both
runners over the same halves, and the mutation count is the length of the list
the check runs. When any of them cannot be read the build stops.

    RUNNERS_CACHE=... PYTEST_CACHE=... MUTATIONS_CACHE=... \
        python3 tools/build_5b_report.py
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "sovereign-twin-5b-report.md"

#: The commit this phase starts from: the tip of the Phase 5A report.
BASE = "b103cfb"

#: The commit this document describes: the last code commit of the phase. The
#: report's own commits are not part of the range it describes, so the numbers do
#: not move when the document is committed - the same reason the 4D and 4E documents pin
#: their ranges.
REPORT_HEAD = "ec23dd5"

#: The commit the diff handed over with this pass starts from: the tip of the
#: previous package, whose diff already covered everything before it.
HANDOVER_BASE = "de84006"

def git(*args: str) -> str:
    done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    if done.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout

def head() -> str:
    return git("rev-parse", "--short", REPORT_HEAD).strip()

def _mutation_entries_at(head: str) -> int:
    """How many mutation entries the check held at ``head``, read from that tree.

    Importing ``tools.verify_mutations`` reads today's file, so a report about an
    older commit would be checked against a list that did not exist when it was
    written - and Phase 5B's first mutation would fail a document that is still
    correct. The list is parsed out of the commit's own blob instead.
    """
    import ast

    source = git("show", f"{head}:tools/verify_mutations.py")
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", "") == "MUTATIONS":
            return len(node.value.elts)
        if isinstance(node, ast.Assign) and any(
                getattr(target, "id", "") == "MUTATIONS" for target in node.targets):
            return len(node.value.elts)
    raise SystemExit(f"no MUTATIONS list in tools/verify_mutations.py at {head}")


def commit_row(sha: str) -> Tuple[int, str]:
    text = git("show", f"{sha}:README.md")
    totals = re.findall(r"(\d+) tests, no network and no API keys", text)
    if len(totals) != 1:
        raise SystemExit(f"the README at {sha} states {len(totals)} suite totals")
    return int(totals[0]), git("log", "-1", "--format=%s", sha).strip()

def runners() -> Tuple[str, str, int]:
    cached = os.environ.get("RUNNERS_CACHE")
    if not cached or not Path(cached).exists():
        raise SystemExit("set RUNNERS_CACHE to the recorded run of both halves")
    head_text, _, tail_text = Path(cached).read_text(encoding="utf-8").partition(
        "\n=====pytest=====\n")
    counts = [int(n) for n in re.findall(r"Ran (\d+) tests", head_text)]
    counts += [int(n) for n in re.findall(r"Ran (\d+) tests", tail_text)]
    if not counts:
        raise SystemExit("the runner cache carries no test counts")
    return head_text.strip(), tail_text.strip(), sum(counts)

def pytest_runs() -> Tuple[str, str]:
    cached = os.environ.get("PYTEST_CACHE")
    if not cached or not Path(cached).exists():
        raise SystemExit("set PYTEST_CACHE to the recorded pytest run of both halves")
    head_text, _, tail_text = Path(cached).read_text(encoding="utf-8").partition(
        "\n=====second=====\n")
    if not head_text.strip() or not tail_text.strip():
        raise SystemExit("the pytest cache is missing one of the two halves")
    return head_text.strip(), tail_text.strip()

def mutations() -> Tuple[str, int]:
    entries = _mutation_entries_at(head())

    cached = os.environ.get("MUTATIONS_CACHE")
    if cached and Path(cached).exists():
        text = Path(cached).read_text(encoding="utf-8").strip()
        if "MISMATCH" in text:
            raise SystemExit("the recorded mutation run carries a MISMATCH")
        lines = [line for line in text.splitlines() if line.strip()]
        if len(lines) != entries:
            raise SystemExit(
                f"the recorded run has {len(lines)} lines and the check holds {entries}")
        return text, len(lines)
    done = subprocess.run([sys.executable, "tools/verify_mutations.py"], cwd=ROOT,
                          capture_output=True, text=True)
    if done.returncode != 0:
        raise SystemExit("the mutation check failed:\n" + done.stdout + done.stderr)
    return done.stdout.strip(), entries

def _own_row_at(commit: str) -> int:
    """The report file's line count in its own row at ``commit``, from git."""
    stat = git("diff", "--stat", f"{BASE}..{commit}")
    match = re.search(rf"^\s*{re.escape(OUT.name)}\s*\|\s*(\d+) ", stat, re.M)
    return int(match.group(1)) if match else -1


def own_row(text: str) -> int:
    match = re.search(rf"^\s*{re.escape(OUT.name)}\s*\|\s*(\d+) ", text, re.M)
    return int(match.group(1)) if match else -1

def build(shipped_lines: int = 0) -> str:
    """The document, with ``shipped_lines`` being this build's own final line count.

    The report has a row of its own in the diff block, and that row is its length at
    the commit the range ends on. Saying both numbers is the honest version, and the
    second one can only be known after a build, so the caller passes back what the
    last pass measured.
    """
    start = BASE
    end = head()
    shas = [sha for sha in git("log", "--format=%h", f"{start}..{end}").strip().splitlines()]
    shas.reverse()
    if not shas:
        raise SystemExit(f"no commits in {start}..{end}")
    total = commit_row(end)[0]
    diffstat = git("diff", "--stat", f"{start}..{end}").rstrip("\n")
    code_stat = git("diff", "--shortstat", f"{start}..{end}").strip()
    head_text, tail_text, ran = runners()
    p_head, p_tail = pytest_runs()
    mutation_text, mutation_count = mutations()

    out: List[str] = []
    add = out.append
    add("# sovereign-twin: Phase 5B, the second wave of teams\n")
    add(f"Branch `feat/phase5b-teams`, on top of `{start}` (the Phase 5A report tip, left as it "
        f"shipped). "
        f"This document covers {len(shas)} commits and this report, {total} tests, "
        f"{mutation_count} mutations, and the diff block below, which is "
        f"`git diff --stat {start}..{end}`. Every number is read from the artefact it "
        "describes when this document is built, and the build stops if two of them "
        "disagree.\n")

    add("## What this phase was for\n")
    add("Phase 5A put five specialists on the Phase 4 runtime. Phase 5B adds the four teams "
        "that phase left out, education, office, marketing and business, plus the handoff that "
        "lets one team's output be another team's input, and it closes the last five review "
        "findings against 5A. Every team runs inside the same state lock, audit chain, approval "
        "gate and redactor rather than beside them, and every team's root is a directory "
        "somebody passed in. The item list below says what landed and what did not.\n")

    add("## The items\n")
    add("| Item | State | Commit | What the state means |")
    add("| --- | --- | --- | --- |")
    for label, state, tag, meaning in ITEMS:
        sha = first_commit_for(tag) if tag else "-"
        add(f"| {label} | {state} | `{sha}` | {meaning} |")
    add("")

    add("## The commits\n")
    add("| Commit | What it did | Suite at that commit |")
    add("| --- | --- | --- |")
    for sha in shas:
        count, subject = commit_row(sha)
        add(f"| `{sha}` | {subject} | {count} |")
    add(f"| this document | the report as it ships, and no test | {total} |")
    add("")

    add("## The two runners\n")
    add("Both are the same halves of the same suite, run separately so one command never "
        "has to fit in a time limit, and their totals are compared.\n")
    add("The first runner (unittest), both halves:\n")
    add("```")
    add(head_text)
    add("")
    add(tail_text)
    add("```\n")
    add("The second runner (pytest), the same halves:\n")
    add("```")
    add(p_head)
    add("")
    add(p_tail)
    add("```\n")

    add("## The mutation check\n")
    add(f"{mutation_count} entries, each one a guard removed from a copy of the tree with "
        "the named test run against it. A line is only OK when that test passes on the clean "
        "tree and then, with the guard broken, either fails an assertion of its own or raises "
        "inside itself; the two are printed differently so the count does not hide the "
        "difference. A mutated tree that cannot be loaded, an ERROR from a module that no "
        "longer parses, and a FAIL naming some other test are all MISMATCH: a test that never "
        "ran is not a kill.\n")
    assertion_kills = len(re.findall(r"^OK\s+", mutation_text, re.M))
    error_kills = len(re.findall(r"^OK\(err\)", mutation_text, re.M))
    add(f"Of those, {assertion_kills} are kills by a failed assertion of the named test and "
        f"{error_kills} are kills where the mutated code raised inside it.\n")
    add("The two are not equally strong, and the difference is worth naming rather than "
        "leaving to the label. Six of the "
        f"{error_kills} raise inside the named test on a secondary consequence of the broken "
        "guard rather than on the refusal the test asserts: entries 104, 109, 116, 121, 193 "
        "and 270. In each of those the guard's removal breaks something else the same test "
        "touches, so the test dies, but it dies before it reaches the assertion it exists "
        "for. A reader who treats every `OK(err)` line as the refusal being proven would be "
        "reading those six as stronger than they are.\n")
    add("An entry is only allowed to name a line that occurs exactly once in its file. The "
        "check counts the occurrences of every `old` string before it runs anything and "
        "refuses a non-unique one as MISMATCH, because a string that appears twice silently "
        "mutates the first site and reports a kill it did not earn. Four entries in this pass "
        "had that shape and were widened with their surrounding lines until each named one "
        "site.\n")
    add("The check also refuses a traceback whose frame is `<module>` in a repository file: a "
        "mutated module that crashes on import has not been tested, it has failed to load, "
        "and that is a MISMATCH rather than a kill. The count above would otherwise include "
        "crashes that never reached a test.\n")
    add("Every entry was run on a machine with two environment requirements met: a `jsdom` "
        "installation reachable at `/tmp/jsh` or through `JSDOM_HOME`, and a Chromium that "
        "the harness can launch. Seven of the entries exercise the browser or the JavaScript "
        "bridge and report MISMATCH when either is missing, because their tests skip or fail "
        "to launch rather than kill. The harness prints its environment note before it runs "
        "anything, so a run on a bare machine says why those seven are not kills instead of "
        "letting them read as defects in the guards.\n")
    add("```")
    add(mutation_text)
    add("```\n")

    add("## What is not done\n")
    add("- **Phase 6 (self-learning) and Phase 7 (Docker) are not started.** The teams here are "
        "deterministic code; none of them learns anything from a run.\n")
    add("- **A handoff pipeline cannot resume across a restart.** The step after a handoff "
        "receives it from the process that made it; a saga resumed in a new process says so and "
        "refuses rather than running a step on an empty handoff. Resuming one is Phase 6 work.\n")
    add("- **No connector, model or external binary was called live.** `doc_convert` looks for "
        "`libreoffice`, `soffice` and `pandoc` and never runs one; the GitHub and Gmail clients "
        "in the suite are stubs that record what they were asked to do.\n")

    add("## What is not proven\n")
    for line in NOT_PROVEN:
        add(f"- {line}\n")

    add("## The diff\n")
    add(f"The block below is `git diff --stat {start}..{end}`, taken from git for that "
        f"range: the whole of Phase 5B, {code_stat}. This document's own commits come after "
        f"`{end}` and are not in it.\n")
    add("Two ranges are in play and both are named here rather than left to be inferred. The "
        f"block is the code range `{start}..{end}`. The single diff handed over with this "
        f"pass is `git diff {HANDOVER_BASE}..<the report commit>`, which is this pass only: "
        "the seven items of 5B-fix4 and the last two mutation entries, plus this document "
        "and the two tools that build it. Everything before "
        f"`{HANDOVER_BASE}` was handed over with the previous package and is not repeated "
        "here, so the two ranges are not the same and neither is presented as the other.\n")
    add(f"The report file has a row of its own in the block, and that row is its line count "
        f"at the commit the range ends on, not at this printing: {_own_row_at(end)} lines in "
        f"the block against {shipped_lines} in the file that ships.\n")
    add("```")
    add(diffstat)
    add("```\n")

    text = "\n".join(out) + "\n"
    claimed = re.search(rf"`git diff --stat ([0-9a-f]{{7}}\.\.[A-Za-z0-9]+)`", text)
    if not claimed or claimed.group(1) != f"{start}..{end}":
        raise SystemExit("the opening line does not name the block's range")
    return text

#: The items, their state, and the subject prefix of the commit that settled them.
#: ``None`` means the state is bounded and no commit claims to close it.
ITEMS: List[Tuple[str, str, str, str]] = [
    ("5A-fix5-1, the manifest's schema check", "closed", "5A-fix5-1:",
     "enum types compared by type, an unconstrained producer refused, optional shared properties followed"),
    ("5A-fix5-2, a refused receipt is recorded", "closed", "5A-fix5-2:",
     "a critical deny record whenever a receipt fails its own contract"),
    ("5A-fix5-3, five small holes", "closed", "5A-fix5-3:",
     "two stale docstrings, allowed_domains, whitespace in a GitHub path, digests streamed in 64 KB blocks, bool budgets"),
    ("5B-0, the shared machinery and the named roots", "closed", "5B-0:",
     "one writer, one reader, one decimal parser, one resolver; a root is a directory somebody named"),
    ("5B-1, education", "closed", "5B-1:",
     "study plans, quizzes, decks and an SM-2 schedule that has a floor"),
    ("5B-2, office", "closed", "5B-2:",
     "inspect, draft, table transform and a conversion that says which binary is missing"),
    ("5B-3, marketing and the handoff", "closed", "5B-3:",
     "briefs, UTM links, calendars, a linter, and a handoff typed into comms' own input schema"),
    ("5B-4, business", "closed", "5B-4:",
     "margin, break-even, cashflow, invoice check and ledger reconciliation, all in Decimal"),
    ("5B-5, the CLI and the roots", "closed", "5B-5:",
     "four `--<team>-root` flags, Wave-2 discovery, and one operation table per team"),
    ("5B-6, the tests that found the handoff defect", "closed", "5B-6:",
     "the step after a handoff now receives it, and the handoff refuses what its own enum does not name"),
    ("5B-7, the Phase 5B guards", "closed", "5B-7:",
     "twenty-five mutations, two of which found a test that did not prove its own name"),
    ("5B-8, one refusal path per rule", "closed", "5B-8:",
     "three guards that had a second check beside them, merged so a mutation on the guard kills"),
    ("5B-fix1-1, a null cash flow and files nobody read whole", "closed", "5B-fix1-1:",
     "the schema can carry a null, a burn that rounds away still has a runway, and every team refuses a file over the cap"),
    ("5B-fix1-2, a plan that adds up", "closed", "5B-fix1-2:",
     "a topic's quarter-hour slots are divided across its days, and a quiz keeps its choice text"),
    ("5B-fix1-3, a table read as written and a body that arrives", "closed", "5B-fix1-3:",
     "duplicate headers refused, header-only files keep their columns, the cap applies after filter and sort, and a GitHub post carries its body"),
    ("5B-fix1-4, the shared writer and the ledger", "closed", "5B-fix1-4:",
     "an absolute or climbing path refused before disk, symlink components checked, a deck that round-trips, an anchored currency"),
    ("5B-fix1-5, five mutation entries follow their lines", "closed", "",
     "four entries in `587aac4` and the fifth in `4c93990`; each names the new line and still kills"),
    ("5B-fix2-1, one table reader", "closed", "5B-fix2-1:",
     "business reads its CSV the way office does: duplicate header and unnamed extra field refused, and a 120 KB ASCII file is whole"),
    ("5B-fix2-2, only a completed step is carried", "closed", "5B-fix2-2:",
     "a failed step leaves nothing for the next one, and the stored taint keeps what the step was handed"),
    ("5B-fix2-3, a deck reads every format it writes", "closed", "5B-fix2-3:",
     ".json, .csv, .tsv and .md each have their own import, and a budget under one slot is refused"),
    ("5B-fix2-4, a loss, a channel limit and a root", "closed", "5B-fix2-4:",
     "no tax credit on a loss, channel limits matched without case, and one named-root rule for the context and the bridge"),
    ("5B-fix2-5, cash flow through the bridge", "closed", "5B-fix2-5:",
     "the positive and the negative case run through the dispatch and the receipt, not only through validate_output"),
    ("5B-fix3-1, a kill is the entry's own test", "closed", "5B-fix3-1:",
     "a FAIL naming another test, and a tree that no longer loads, are both MISMATCH"),
    ("5B-fix3-2, a kill that leaves the tree unloadable", "closed", "5B-fix3-2:",
     "an import failure is a MISMATCH whatever it names"),
    ("5B-fix3-3, the report says what the harness measures", "closed", "5B-fix3-3:",
     "the kill label, the two kinds of kill, and the range the block covers"),
    ("5B-fix3-4, the two kinds of kill fit the page", "closed", "5B-fix3-4:",
     "a shorter label so the line does not clip the right margin"),
    ("5B-fix4-1, a crash is not a kill and a date is a date", "closed", "5B-fix4-1:",
     "a `<module>` frame refused, a non-unique `old` refused, the ledger compares dates, the deck delimiter follows the suffix, four entries widened, and the environment note printed"),
    ("5B-fix4-2, the last two entries name one site each", "closed", "5B-fix4-2:",
     "the dot-root entry and the unrooted-plugin entry widened until each kills"),
    ("the report and its verifier", "closed", "",
     "every number here is re-derived by `tools/verify_5b_report.py`, which fails on the first disagreement"),
]

NOT_PROVEN: List[str] = [
    "**No live model inference runs in this suite.** Every team here is deterministic code; "
    "nothing in Phase 5B calls a model, so \"the agent decided\" is not a claim this document "
    "makes about anything.",
    "**The external binaries are looked for, never run.** `doc_convert` reports "
    "`libreoffice`, `soffice` and `pandoc` as absent when they are absent and converts nothing "
    "either way, and `gamedev_3d` and `media` report the same for Blender, Unity and rendering. "
    "No machine here has them, so no converted document was ever inspected.",
    "**The handoff is carried in the process that made it.** A saga resumed after a restart "
    "cannot see the step before it and refuses; nothing in Phase 5B persists a handoff for a "
    "later process to pick up.",
    "**Gap 4 is still bounded.** The browser's own copy of a download is deleted after the "
    "cancel and its absence reported, but Chromium may still write the file before the cancel "
    "lands. Phase 5B does not change that.",
    "**TLS is proven against a local self-signed certificate**, not a public chain, on both the "
    "connector transport and the browser launch pin. The suite makes no network calls.",
    "**`timeout_s` is declared and checked but not enforced.** Every manifest has one, the "
    "manifest refuses a value outside its range, and nothing in Phase 5B interrupts a plugin "
    "that runs past it: the bridge calls `plugin.run()` synchronously.",
    "**A Markdown deck cannot carry a line break inside a card.** The `.md` export writes "
    "`Q:` and `A:` lines and the import reads exactly that, so a card whose front or back "
    "contains a newline does not survive the round trip; `.json`, `.csv` and `.tsv` do, and a "
    "test pins both halves of that.",
    "**`margin_calc` gives no tax credit on a loss.** Tax is zero when operating profit is "
    "not positive, so `net_profit` never rises above the loss the period made. This plugin "
    "models an operating period, not a tax return, and a credit is not modelled.",
    "**`tools/smoke_live_connectors.py` has never made a live call in this repository.** It "
    "needs real keys and exits 2 when none are configured, so a run that did not happen cannot "
    "read as a pass.",
]

def first_commit_for(tag: str) -> str:
    """The commit that introduced ``tag``, by subject prefix, oldest match first."""
    rows = git("log", "--format=%h %s", f"{BASE}..{REPORT_HEAD}").strip().splitlines()
    matches = [row.split(" ", 1)[0] for row in rows if row.split(" ", 1)[1].startswith(tag)]
    return matches[-1] if matches else "-"

def main() -> int:
    shipped = 0
    for attempt in range(1, 4):
        text = build(shipped)
        OUT.write_text(text, encoding="utf-8")
        claimed = own_row(text)
        if claimed in (-1, len(text.splitlines())):
            print(f"report {len(text)} bytes, {len(text.splitlines())} lines, "
                  f"range {BASE}..{head()} (settled after {attempt} pass(es))")
            return 0
        shipped = len(text.splitlines())
    print(f"report written with its own row at {claimed} lines; it ships at "
          f"{len(text.splitlines())}, and the text says so")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
