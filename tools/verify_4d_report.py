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
from typing import List

ROOT = Path(__file__).resolve().parent.parent
REPORT = ROOT / "sovereign-twin-4D-report.md"
BASE = "fa082d4"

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


def main(argv: List[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    head = argv[0] if argv else "HEAD"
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
    expected = commits[:-1]
    check("the commit table is git's log for the range", listed == expected,
          f"{len(listed)} rows against {len(expected)} commits before this one")
    check("the document's row says it adds no test", "the report, which adds no test" in table, "")

    for sha in listed:
        readme = git("show", f"{sha}:README.md")
        totals = re.findall(r"(\d+) tests, no network and no API keys", readme)
        row = re.search(rf"^\| `{sha}` \|[^|]*\| (\d+) \|$", table, re.M)
        check(f"the row for {sha} carries that commit's own suite total",
              bool(totals) and bool(row) and row.group(1) == totals[0],
              f"row {row.group(1) if row else 'missing'}, README {totals[0] if totals else 'unreadable'}")

    readme_now = re.findall(r"(\d+) tests, no network and no API keys",
                            (ROOT / "README.md").read_text(encoding="utf-8"))
    stated = re.search(r"\*\*(\d+)\*\* tests", text)
    check("the document states the suite total the README does",
          bool(stated) and bool(readme_now) and stated.group(1) == readme_now[0],
          f"document {stated.group(1) if stated else 'missing'}, README {readme_now[0] if readme_now else 'missing'}")

    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from tools.verify_mutations import MUTATIONS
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
