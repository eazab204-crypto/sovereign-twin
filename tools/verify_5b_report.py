"""Verify the Phase 5B report against the artefacts it describes.

Nothing here trusts the document: every number is re-derived from git, from each
commit's own README, from the mutation list and from the report's own blocks, and
the script exits non-zero on the first disagreement.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from typing import List

ROOT = Path(__file__).resolve().parent.parent
REPORT = ROOT / "sovereign-twin-5b-report.md"
BASE = "b103cfb"
#: The commit the document describes, pinned in the builder too: the last code
#: commit of the phase, so committing the document cannot move its own numbers.
REPORT_HEAD = "893981d"

FAILED: List[str] = []


def git(*args: str) -> str:
    done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    if done.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout


def check(name: str, ok: bool, detail: object = "") -> None:
    print(f"{'OK    ' if ok else 'FAILED'}  {name}" + (f": {detail}" if detail != "" else ""))
    if not ok:
        FAILED.append(name)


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


def first_commit_for(tag: str, head: str = REPORT_HEAD) -> str:
    rows = git("log", "--format=%h %s", f"{BASE}..{head}").strip().splitlines()
    matches = [row.split(" ", 1)[0] for row in rows if row.split(" ", 1)[1].startswith(tag)]
    return matches[-1] if matches else ""


def mutation_sample(size: int = 6) -> List[str]:
    """Re-run a spread of the mutation list with the harness's own rule.

    The block in the document is checked by counting lines and reading their
    wording, which is not the same as the entries still killing. This runs a
    handful of them - the first, the last and a few in between - through
    ``tools.verify_mutations.run``, so the rule being exercised is the harness's
    own and not a copy of it. An entry that no longer kills is a failure of the
    document that claims it does.
    """
    import contextlib
    import io

    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from tools import verify_mutations as harness

    entries = harness.MUTATIONS
    if not entries:
        return ["the mutation list is empty"]
    step = max(1, len(entries) // max(1, size - 1))
    picks = sorted({index for index in range(0, len(entries), step)} | {len(entries) - 1})
    problems: List[str] = []
    for index in picks[:size]:
        name = entries[index][0]
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            failures = harness.run(index, index + 1)
        if failures:
            problems.append(f"{name}: {buffer.getvalue().strip()}")
    return problems


def main(argv: List[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # The document names the range with the commit it was built at, so the
    # comparison is against that commit's short sha, not the word HEAD.
    head = git("rev-parse", "--short", argv[0] if argv else REPORT_HEAD).strip()
    if not REPORT.exists():
        raise SystemExit(f"{REPORT.name} does not exist: run tools/build_5b_report.py")
    text = REPORT.read_text(encoding="utf-8")

    commits = git("log", "--format=%h", f"{BASE}..{head}").strip().splitlines()
    commits.reverse()
    check(f"{BASE}..{head} holds the phase's commits", len(commits) >= 1, f"{len(commits)}")

    table = text.split("## The commits")[1].split("\n## ")[0]
    listed = re.findall(r"^\| `([0-9a-f]{7})` \|", table, re.M)
    check("the commit table is git's log for the range", listed == commits,
          f"{len(listed)} rows against {len(commits)} commits")
    check("the document's row says it adds no test", "and no test" in table, "")

    for sha in listed:
        totals = re.findall(r"(\d+) tests, no network and no API keys",
                            git("show", f"{sha}:README.md"))
        row = re.search(rf"^\| `{sha}` \|[^|]*\| (\d+) \|$", table, re.M)
        check(f"the row for {sha} carries that commit's own suite total",
              bool(totals) and bool(row) and row.group(1) == totals[0],
              f"row {row.group(1) if row else 'missing'}, "
              f"README {totals[0] if totals else 'unreadable'}")

    readme_now = re.findall(r"(\d+) tests, no network and no API keys",
                            git("show", f"{head}:README.md"))
    stated = re.search(r"\*\*(\d+)\*\* tests|\b(\d+) tests, ", text)
    stated_total = None
    opening = re.search(r"this report, (\d+) tests", text)
    if opening:
        stated_total = opening.group(1)
    check("the document states the suite total the README does",
          bool(readme_now) and stated_total == readme_now[0],
          f"document {stated_total}, README {readme_now[0] if readme_now else 'missing'}")

    runners = text.split("## The two runners")[1].split("\n## ")[0]
    blocks = re.findall(r"```\n(.*?)\n```", runners, re.S)
    check("both runners are printed", len(blocks) == 2, f"{len(blocks)} blocks")
    if len(blocks) == 2:
        first = [int(n) for n in re.findall(r"Ran (\d+) tests", blocks[0])]
        second = [int(n) for n in re.findall(r"(\d+) passed", blocks[1])]
        check("the first runner printed both halves", len(first) == 2, first)
        check("the second runner printed both halves", len(second) == 2, second)
        check("the two runners agree with each other and the README",
              sum(first) == sum(second) == int(readme_now[0]) if readme_now else False,
              f"{sum(first)} and {sum(second)} against {readme_now[0] if readme_now else '?'}")

    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    entries_at_head = _mutation_entries_at(head)
    block = text.split("## The mutation check")[1].split("\n## ")[0]
    lines = re.findall(r"^OK(?:\(error\))?\s+.*$", block, re.M)
    check("the mutation block holds one line per entry",
          len(lines) == entries_at_head,
          f"{len(lines)} lines against {entries_at_head} entries at {head}")
    check("every mutation line is a kill",
          all("passes clean" in line and ("fails when the guard is broken" in line
                                          or "raises inside the named test" in line)
              for line in lines),
          "each line says the guard's removal failed or raised in its own test")
    assertion_kills = len(re.findall(r"^OK\s+", block, re.M))
    error_kills = len(re.findall(r"^OK\(error\)", block, re.M))
    check("the prose states the same split the block has",
          f"{assertion_kills} are kills by a failed assertion" in text
          and f"{error_kills} are kills where the mutated code raised" in text,
          f"{assertion_kills} assertion, {error_kills} raised")
    check("the mutation count in the prose is the list's length",
          f"{entries_at_head} mutations" in text, f"{entries_at_head}")
    sample = mutation_sample()
    check("a sample of mutation entries re-runs and every one still kills",
          not sample, "; ".join(sample) if sample else "6 entries, all kills")

    items = text.split("## The items")[1].split("\n## ")[0]
    for label, state, tag, _meaning in _items():
        if tag:
            sha = first_commit_for(tag, head) if tag else ""
            check(f"the item '{label}' names the {tag[:-1]} commit, and git has it",
                  bool(sha) and f"`{sha}`" in items, sha or "no such commit")
        check(f"the item '{label}' is listed as {state}", label in items and state in items, "")

    states = set(re.findall(r"\| (closed|bounded|deferred) \|", items))
    check("every item says which state it is in",
          states and states <= {"closed", "bounded", "deferred"}, sorted(states))
    not_done = text.split("## What is not done")[1].split("\n## ")[0]
    check("what is not done names Phase 6 and Phase 7",
          "Phase 6" in not_done and "Phase 7" in not_done, "")
    check("what is not done says a handoff cannot resume across a restart",
          "restart" in not_done, "")
    rows = len(re.findall(r"^\| ", items, re.M)) - 2  # minus the header and the rule
    check("the item table has every item the builder knows",
          rows == len(_items()), f"{rows} rows against {len(_items())} items")


    unproven = text.split("## What is not proven")[1].split("\n## ")[0]
    for needle, label in (
        ("Gap 4 is still bounded", "Gap 4 bounded"),
        ("local self-signed certificate", "the TLS limit"),
        ("never made a live call", "the smoke script"),
        ("No live model inference", "no live inference"),
        ("looked for, never run", "the external binaries"),
        ("timeout_s", "the un-enforced timeout"),
        ("carried in the process that made it", "the handoff's restart limit"),
    ):
        check(f"what is not proven names {label}", needle in unproven, "")
    check("what is not proven says the timeout is not enforced",
          "not enforced" in unproven, "")

    section = text.split("## The diff")[1]
    blockstat = re.search(r"```\n(.*?)\n```", section, re.S)
    measured = git("diff", "--stat", f"{BASE}..{head}").rstrip("\n")
    same = bool(blockstat) and blockstat.group(1) == measured
    check("the diff block is git's own output for the range it names", same,
          "identical" if same else "differs")
    named = re.search(r"`git diff --stat ([0-9a-f]{7}\.\.[A-Za-z0-9]+)`", text)
    check("the document names the range the block is taken over",
          bool(named) and named.group(1) == f"{BASE}..{head}",
          named.group(1) if named else "nothing")

    print()
    if FAILED:
        print(f"FAILED: {len(FAILED)} check(s): " + ", ".join(FAILED))
        return 1
    print("all checks passed")
    return 0


def _items():
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from tools.build_5b_report import ITEMS
    return ITEMS


if __name__ == "__main__":
    raise SystemExit(main())
