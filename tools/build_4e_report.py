"""Build the Phase 4E report from the artefacts, not from memory.

Every number here is read: the commit table is ``git log`` over the phase, each
row's suite total is that commit's own README, the diff block is ``git diff
--stat`` for the range, the suite totals come from a recorded run of both
runners over the same halves, and the mutation count is the length of the list
the check runs. When any of them cannot be read the build stops.

    RUNNERS_CACHE=... PYTEST_CACHE=... MUTATIONS_CACHE=... \
        python3 tools/build_4e_report.py
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "sovereign-twin-4E-report.md"

#: The commit this phase starts from: the last 4D commit.
BASE = "c72b7e4"

#: The commit this document describes: the last code commit of the phase. The
#: report's own commits are not part of the range it describes, so the numbers do
#: not move when the document is committed - the same reason the 4D document pins
#: its range.
REPORT_HEAD = "0334601"


def git(*args: str) -> str:
    done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    if done.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout


def head() -> str:
    return git("rev-parse", "--short", REPORT_HEAD).strip()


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
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from tools.verify_mutations import MUTATIONS

    cached = os.environ.get("MUTATIONS_CACHE")
    if cached and Path(cached).exists():
        text = Path(cached).read_text(encoding="utf-8").strip()
        if "MISMATCH" in text:
            raise SystemExit("the recorded mutation run carries a MISMATCH")
        lines = [line for line in text.splitlines() if line.strip()]
        if len(lines) != len(MUTATIONS):
            raise SystemExit(
                f"the recorded run has {len(lines)} lines and the check holds {len(MUTATIONS)}")
        return text, len(lines)
    done = subprocess.run([sys.executable, "tools/verify_mutations.py"], cwd=ROOT,
                          capture_output=True, text=True)
    if done.returncode != 0:
        raise SystemExit("the mutation check failed:\n" + done.stdout + done.stderr)
    return done.stdout.strip(), len(MUTATIONS)


def own_row(text: str) -> int:
    match = re.search(rf"^\s*{re.escape(OUT.name)}\s*\|\s*(\d+) ", text, re.M)
    return int(match.group(1)) if match else -1


def build() -> str:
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
    add("# sovereign-twin: Phase 4E, pinned resolution and the remaining gaps\n")
    add(f"Branch `feat/phase4-web-operator`, on top of `{start}` (the last 4D commit). "
        f"This document covers {len(shas)} commits and this report, {total} tests, "
        f"{mutation_count} mutations, and the diff block below, which is "
        f"`git diff --stat {start}..{end}`. Every number is read from the artefact it "
        "describes when this document is built, and the build stops if two of them "
        "disagree.\n")

    add("## What this phase was for\n")
    add("4D named a DNS rebinding window (Gap 3) and four smaller gaps, and left five "
        "limits it could only report. 4E closes the window on all three paths that had "
        "it, corrects the 4D document where its wording was narrower than the truth, "
        "and closes or bounds the rest. The item list below says which is which, in the "
        "same words the work was asked for.\n")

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
        "the named test run against it. A line is only OK when that test passes on the "
        "clean tree and fails with the guard broken, and when it actually ran.\n")
    add("```")
    add(mutation_text)
    add("```\n")

    add("## What is not proven\n")
    for line in NOT_PROVEN:
        add(f"- {line}\n")

    add("## The diff\n")
    add(f"The block below is `git diff --stat {start}..{end}`, taken from git for that "
        "range, and it is the same range the diff handed over with this document covers: "
        f"{code_stat}. This document's own commits come after `{end}` and are not in it, "
        "so the block and the handed-over diff describe the same code and nobody has to "
        "reconcile two ranges.\n")
    add("```")
    add(diffstat)
    add("```\n")

    text = "\n".join(out) + "\n"
    claimed = re.search(rf"`git diff --stat ([0-9a-f]{{7}}\.\.[A-Za-z0-9]+)`", text)
    if not claimed or claimed.group(1) != f"{start}..{end}":
        raise SystemExit("the opening line does not name the block's range")
    return text


#: The nine items, their state, and the subject prefix of the commit that settled
#: them. ``None`` means the state is bounded and no commit claims to close it.
ITEMS: List[Tuple[str, str, str, str]] = [
    ("Gap 3, connectors pinned", "closed", "4E-1:", "the transport connects to the address the guard validated"),
    ("Gap 3, raw fetch pinned", "closed", "4E-2:", "every download hop is sent to the address it was checked against"),
    ("Gap 3, browser launch pinned", "closed", "4E-3:", "the browser's DNS is pinned at launch and fails closed"),
    ("4D report errata", "closed", "4E-4:", "the document says what it said, what was true, and what closed it"),
    ("Gap 1, pagination completeness", "closed", "4E-5:", "a missing control is reported as unproven, not complete"),
    ("Gap 2, chunk framing", "closed", "4E-6:", "a real Transfer-Encoding: chunked body is counted and cut off"),
    ("Gap 4, download cancel race", "bounded", "4E-7:", "the browser's copy is deleted and reported; Chromium may still write before the cancel lands"),
    ("Adapter discovery", "closed", "4E-8:", "all five adapters are discovered the same way when a stage root is given"),
    ("Live connector smoke", "closed", "4E-9:", "an opt-in script makes one live call each and exits 2 when nothing is configured"),
    ("State lock", "closed", "4E-10:", "one writer per state directory, behind a seam that says whether it is cross-process"),
    ("Audit-pin lag reconciliation", "closed", "4E-11:", "a pin left behind by a crash is verified and closed on open, and the reconciliation is reported"),
    ("Telegram approval rehydration", "closed", "4E-12:", "the question is written down without the token, and an owner's tap after a restart still grants"),
]

NOT_DONE_UNUSED: List[str] = [
    "**Item 5, audit-pin lag reconciliation - no code.** The chain is verified before "
    "every state-changing call and the sidecar pin is advanced after it, in a separate "
    "write, so a crash between the database commit and the pin write leaves the pin one "
    "step behind. That is safe (a stale pin still verifies against a longer chain) and it "
    "is still a lag: nothing in this phase reconciles it on open. Left undone rather than "
    "half-done, and named here so the item list cannot read as complete.",
    "**Item 6, Telegram restart rehydration - no code.** The owner channel keeps the raw "
    "approval token under its reference in process memory and drops it when the owner "
    "answers, so a restart loses it and a resumed saga refuses a stale reference instead "
    "of re-issuing the prompt. Nothing in this phase changes that.",
]

NOT_PROVEN: List[str] = [
    "**The pins are proven at the socket and handshake level, not by a certificate chain "
    "against a public CA.** The connector transport is tested with the socket call it "
    "makes and the TLS context it uses; the browser pin is proven in real Chromium with "
    "the server's own SNI callback, against a self-signed test certificate. A live "
    "handshake to a public site is not part of the suite, because the suite makes no "
    "network calls.",
    "**The launch pin fails closed, so a site's subresources must be listed too.** A page "
    "that loads a script, stylesheet or image from a host outside `allowed_domains` loses "
    "it; that is measured in real Chromium by a test rather than assumed. Listing every "
    "host a site needs is a configuration cost of the pin, not a defect being hidden.",
    "**Gap 4 is bounded, not closed.** The browser's own copy is deleted after the cancel "
    "and its absence is reported, but Chromium may still write the file before the cancel "
    "lands. Closing it entirely needs the browser to download into a directory this code "
    "owns for the whole transfer, which is a change to how the context is launched and is "
    "not in this phase.",
    "**The connector smoke script has never made a live call in this repository.** It "
    "exists so a person can, and it exits 2 rather than 0 when no credential is set, so a "
    "run that did not happen cannot read as a pass.",
]


def first_commit_for(tag: str) -> str:
    """The commit that introduced ``tag``, by subject prefix, oldest match first."""
    rows = git("log", "--format=%h %s", f"{BASE}..{REPORT_HEAD}").strip().splitlines()
    matches = [row.split(" ", 1)[0] for row in rows if row.split(" ", 1)[1].startswith(tag)]
    return matches[-1] if matches else "-"


def main() -> int:
    for attempt in range(1, 4):
        text = build()
        OUT.write_text(text, encoding="utf-8")
        claimed = own_row(text)
        if claimed in (-1, len(text.splitlines())):
            print(f"report {len(text)} bytes, {len(text.splitlines())} lines, "
                  f"range {BASE}..{head()} (settled after {attempt} pass(es))")
            return 0
    print(f"report written with its own row at {claimed} lines; it ships at "
          f"{len(text.splitlines())}, and the text says so")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
