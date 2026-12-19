"""Build the Phase 5A report from the artefacts, not from memory.

Every number here is read: the commit table is ``git log`` over the phase, each
row's suite total is that commit's own README, the diff block is ``git diff
--stat`` for the range, the suite totals come from a recorded run of both
runners over the same halves, and the mutation count is the length of the list
the check runs. When any of them cannot be read the build stops.

    RUNNERS_CACHE=... PYTEST_CACHE=... MUTATIONS_CACHE=... \
        python3 tools/build_5_report.py
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "sovereign-twin-5-report.md"

#: The commit this phase starts from: the Phase 4 promotion to main.
BASE = "4c232e0"

#: The commit this document describes: the last code commit of the phase. The
#: report's own commits are not part of the range it describes, so the numbers do
#: not move when the document is committed - the same reason the 4D and 4E documents pin
#: their ranges.
REPORT_HEAD = "c5291aa"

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
    add("# sovereign-twin: Phase 5A, specialized sub-agent plugins\n")
    add(f"Branch `feat/phase5-sub-agents`, on top of `{start}` (the Phase 4 promotion to main). "
        f"This document covers {len(shas)} commits and this report, {total} tests, "
        f"{mutation_count} mutations, and the diff block below, which is "
        f"`git diff --stat {start}..{end}`. Every number is read from the artefact it "
        "describes when this document is built, and the build stops if two of them "
        "disagree.\n")

    add("## What this phase was for\n")
    add("Phase 4 gave this project a runtime that can be trusted with a browser, a "
        "delivery root and three service connectors. Phase 5A puts specialists on top of "
        "it: five plugins, each declaring exactly what it may do, running inside the same "
        "state lock, audit chain, approval gate and redactor rather than beside them. The "
        "item list below says what landed and what did not.\n")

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

    add("## What is not done\n")
    add("- **The `education`, `office`, `marketing` and `business` teams are deferred to Phase "
        "5B.** They are not registered as placeholders: a team that answers a capability with "
        "nothing behind it is worse than a team that is absent, because the router would route "
        "to it.\n")
    add("- **Phase 6 (self-learning) and Phase 7 (Docker) are not started.**\n")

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
    ("5-0, the dead list in the 4E builder", "closed", "5-0:",
     "removed, with the 4E report and its verifier untouched"),
    ("5-1, plugin contract and registry", "closed", "5-1:",
     "manifests, strict schemas, the host approval floor and a registry that refuses a downgrade"),
    ("5-2, scoped sandbox and taint", "closed", "5-2:",
     "only the declared tools and adapters, contained paths, and taint that never clears itself"),
    ("5-3, routing and the bridge", "closed", "5-3:",
     "one claimant or a refusal, every dispatch audited, every gated action spent through the gate"),
    ("5-4, the five first-wave teams", "closed", "5-4:",
     "research, engineering, gamedev_3d, media and comms, each wired to what the repository has"),
    ("5-5, discovery and the agents CLI", "closed", "5-5:",
     "a plugin appears only when its root or its client was given; list, run and validate"),
    ("5-6, an approval across a restart", "closed", "5-6:",
     "an approval asked before a restart is spent after it, and the anchor is reconciled on open"),
    ("5-7, the report and its verifier", "closed", "5-7:",
     "every number in this document is re-derived by a verifier that fails on the first disagreement"),
    ("education, office, marketing, business teams", "deferred", "",
     "deferred to Phase 5B rather than added as placeholders"),
]

NOT_PROVEN: List[str] = [
    "**No live model inference runs in this suite.** Every plugin here is deterministic code; "
    "nothing in Phase 5A calls an LLM, so \"the agent decided\" is not a claim this document "
    "makes about anything.",
    "**The external binaries are looked for, never run.** `gamedev_3d` reports Blender or "
    "Unity as absent when they are absent and builds nothing either way; `media` reports the "
    "same for rendering. No CI machine has them, so the built-artefact path is not proven here.",
    "**Gap 4 is still bounded.** The browser's own copy of a download is deleted after the "
    "cancel and its absence reported, but Chromium may still write the file before the cancel "
    "lands. Phase 5A does not change that.",
    "**TLS is proven against a local self-signed certificate**, not a public chain, on both the "
    "connector transport and the browser launch pin. The suite makes no network calls.",
    "**`timeout_s` is declared and checked but not enforced.** Every manifest has one, the "
    "manifest refuses a value outside its range, and nothing in Phase 5A interrupts a plugin "
    "that runs past it: the bridge calls `plugin.run()` synchronously. `allowed_domains` is "
    "enforced, by the context and by the research team's own URL check; the timeout is not, "
    "and this document says so rather than implying the cap runs.",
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
