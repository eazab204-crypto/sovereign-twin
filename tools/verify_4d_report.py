"""Verify the Phase 4D report against the artefacts it describes.

Nothing here trusts the document. Every claim is re-derived from git, from the
README at the commit it names, from the mutation list, and from the report's own
block - and the script exits non-zero on the first disagreement.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent
REPORT = ROOT / "sovereign-twin-4D-report.md"
BASE = "fa082d4"
#: The commit this document describes, pinned in the builder too. A report is
#: about a range: comparing it against whatever HEAD happens to be would make a
#: later phase look like a regression in this one.
REPORT_HEAD = "c72b7e4"

FAILED: List[str] = []


def _first_commit_for(tag: str, base: str) -> str:
    """The commit that introduced ``tag``, by subject prefix (see the builder)."""
    rows = git("log", "--format=%h %s", f"{base}..HEAD").strip().splitlines()
    matches = [row.split(" ", 1)[0] for row in rows if row.split(" ", 1)[1].startswith(tag)]
    return matches[-1] if matches else ""


def git(*args: str) -> str:
    done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    if done.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout


def _present_at(entry: Tuple[str, str, str, str, str], head: str) -> bool:
    """Whether this mutation's guard text exists at ``head``.

    The list grows with every phase; a document about an earlier range describes
    the entries that existed then. An entry whose text is not in that tree is not
    part of that range.
    """
    name, path, old, _new, _test = entry
    try:
        text = git("show", f"{head}:{path}")
    except SystemExit:
        return False
    return old in text


def check(name: str, ok: bool, detail: object = "") -> None:
    print(f"{'OK    ' if ok else 'FAILED'}  {name}" + (f": {detail}" if detail != "" else ""))
    if not ok:
        FAILED.append(name)


def main(argv: List[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    head = argv[0] if argv else REPORT_HEAD
    if not REPORT.exists():
        raise SystemExit(f"{REPORT.name} does not exist: run tools/build_4d_report.py")
    text = REPORT.read_text(encoding="utf-8")

    commits = git("log", "--format=%h", f"{BASE}..{head}").strip().splitlines()
    commits.reverse()
    check(f"{BASE}..{head} holds the phase's commits", len(commits) >= 1, f"{len(commits)} commits")

    table = text.split("## The commits")[1].split("\n## ")[0]
    listed = re.findall(r"^\| `([0-9a-f]{7})` \|", table, re.M)
    # The document's own row is not a commit: the table is git's log up to the
    # commit that contains the document, and its last row is this document.
    # The document describes a pinned range that includes the commit carrying it,
    # so every commit in the range has a row; the last row is the shipped copy.
    expected = commits
    check("the commit table is git's log for the range", listed == expected,
          f"{len(listed)} rows against {len(expected)} commits before this one")
    check("the document's row says it adds no test",
          "and no test" in table and "4E errata" in table, "")

    for sha in listed:
        readme = git("show", f"{sha}:README.md")
        totals = re.findall(r"(\d+) tests, no network and no API keys", readme)
        row = re.search(rf"^\| `{sha}` \|[^|]*\| (\d+) \|$", table, re.M)
        check(f"the row for {sha} carries that commit's own suite total",
              bool(totals) and bool(row) and row.group(1) == totals[0],
              f"row {row.group(1) if row else 'missing'}, README {totals[0] if totals else 'unreadable'}")

    readme_now = re.findall(r"(\d+) tests, no network and no API keys",
                            git("show", f"{head}:README.md"))
    stated = re.search(r"\*\*(\d+)\*\* tests", text)
    check("the document states the suite total the README at its commit does",
          bool(stated) and bool(readme_now) and stated.group(1) == readme_now[0],
          f"document {stated.group(1) if stated else 'missing'}, "
          f"README at {head} {readme_now[0] if readme_now else 'missing'}")

    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from tools.verify_mutations import MUTATIONS as MUTATIONS_TODAY
    MUTATIONS = [entry for entry in MUTATIONS_TODAY
                 if _present_at(entry, head)]
    block = text.split("## The mutation check")[1].split("\n## ")[0]
    lines = re.findall(r"^OK\s+.*$", block, re.M)
    check("the mutation block holds one line per entry",
          len(lines) == len(MUTATIONS), f"{len(lines)} lines against {len(MUTATIONS)} entries")
    check("every mutation line is a kill",
          all("fails when the guard is broken" in line for line in lines),
          "each line says the guard's removal failed its test")
    check("the mutation count in the prose is the list's length",
          f"{len(MUTATIONS)} mutations" in text, f"{len(MUTATIONS)}")

    section = text.split("## The diff")[1]
    blockstat = re.search(r"```\n(.*?)\n```", section, re.S)
    # Raw bytes, not stripped text: a comparison that normalises away a leading
    # space cannot notice one, and the difference it is here to find is exactly
    # that kind of difference.
    measured = git("diff", "--stat", f"{BASE}..{head}").rstrip("\n")
    same = bool(blockstat) and blockstat.group(1) == measured
    check("the diff block is git's own output for the range it names", same,
          "identical" if same else "differs")
    named = re.search(r"`git diff --stat ([0-9a-f]{7}\.\.[A-Za-z0-9]+)`", text)
    check("the document names the range the block is taken over",
          bool(named) and named.group(1) == f"{BASE}..{head}",
          named.group(1) if named else "nothing")

    errata = text.split("## Errata")[1].split("\n## ")[0] if "## Errata" in text else ""
    check("the document carries an errata", bool(errata.strip()), "")
    check("the errata quotes what the document said",
          "two separate lookups" in errata and "fixed host allowlist" in errata, "")
    check("the errata states what was true and that it was left out",
          "were not pinned" in errata and "does not say" in errata, "")
    check("the errata says the gap was wider than the document said",
          "applied to the connector and download paths" in errata, "")
    for tag in ("4E-1:", "4E-2:", "4E-3:"):
        found = _first_commit_for(tag, head)
        check(f"the errata names the {tag[:-1]} commit, and git has it",
              bool(found) and f"`{found}`" in errata,
              found or "no such commit")
    check("the errata says the Gap 3 sentence is left as written",
          "left exactly as it was written" in errata, "")

    unproven = text.split("## What is not proven")[1].split("\n## ")[0]
    for needle, label in (
        ("one SQLite", "single-host SQLite"),
        ("lag, not an atomic pair", "the pin lag"),
        ("process memory", "the in-memory Telegram reference map"),
        ("Gap 3 is open", "Gap 3 open"),
        ("Gap 1 is open", "Gap 1 open"),
        ("Gap 2 is open", "Gap 2 open"),
        ("Gap 4 is open", "Gap 4 open"),
        ("tested against stubs", "the connectors are stub-tested"),
        ("asymmetric, on purpose", "the adapter asymmetry"),
    ):
        check(f"what is not proven names {label}", needle in unproven, "")

    print()
    if FAILED:
        print(f"FAILED: {len(FAILED)} check(s): " + ", ".join(FAILED))
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
