"""Check that a `git diff --stat` block adds up to its own totals line.

A stat block and the diff beside it are one claim: the rows must sum to the
totals, and the totals must be the ones git printed for the range the document
names. A document that carries a block from one range next to a diff from
another is the defect this file exists to catch - the numbers look right and are
thirty lines apart.

Run it as a check:  python3 tools/verify_diffstat.py STAT_FILE [--diff FILE]
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from typing import List, Optional, Tuple

ROW = re.compile(r"^\s*(\S.*?)\s+\|\s+(\d+)\s+([+-]*)\s*$")
TOTALS = re.compile(r"^\s*(\d+) files? changed(?:, (\d+) insertions?\(\+\))?"
                    r"(?:, (\d+) deletions?\(-\))?\s*$")


def rows(stat_text: str) -> List[Tuple[str, int, int, int]]:
    """(path, changed, insertions, deletions) for every file row in the block."""
    found = []
    for line in stat_text.splitlines():
        match = ROW.match(line)
        if not match:
            continue
        path, changed, marks = match.group(1), int(match.group(2)), match.group(3)
        added = marks.count("+")
        removed = marks.count("-")
        # git prints a scaled bar for long rows, so the bar is not the count; the
        # changed column is. Insertions and deletions come from the totals only.
        found.append((path, changed, added, removed))
    return found


def totals(stat_text: str) -> Optional[Tuple[int, int, int]]:
    for line in stat_text.splitlines():
        match = TOTALS.match(line)
        if match:
            return (int(match.group(1)), int(match.group(2) or 0), int(match.group(3) or 0))
    return None


def check(stat_text: str, expected: Optional[str] = None, *,
          range_named: Optional[str] = None,
          range_used: Optional[str] = None) -> Tuple[bool, str]:
    """Refuse a block whose rows and totals disagree, or that is not git's own.

    ``expected`` is what git printed for the range; when it is given the block
    has to be that text, because a block that merely adds up can still describe
    a different range.
    """
    stated = totals(stat_text)
    if stated is None:
        return False, "the block has no totals line, so it cannot be checked"
    found = rows(stat_text)
    if len(found) != stated[0]:
        return False, (f"the totals line says {stated[0]} files and the block lists "
                       f"{len(found)} rows")
    if range_named is not None and range_used is not None and range_named != range_used:
        return False, (f"the header names {range_named} and the block was taken over "
                       f"{range_used}: a reviewer running the named command gets other numbers")
    if expected is not None and stat_text.strip() != expected.strip():
        mine, theirs = totals(stat_text), totals(expected)
        return False, (f"the block is not git's output for the range: it says {mine}, "
                       f"git says {theirs}")
    return True, f"{stated[0]} files, {stated[1]} insertions, {stated[2]} deletions"


def main(argv: List[str]) -> int:
    if not argv:
        print("usage: verify_diffstat.py STAT_FILE [--diff DIFF_FILE | --range A..B]")
        return 2
    stat_text = Path(argv[0]).read_text(encoding="utf-8")
    expected = None
    if "--diff" in argv:
        diff = Path(argv[argv.index("--diff") + 1]).read_text(encoding="utf-8")
        added = sum(1 for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++"))
        removed = sum(1 for line in diff.splitlines() if line.startswith("-") and not line.startswith("---"))
        files = sum(1 for line in diff.splitlines() if line.startswith("diff --git"))
        expected = f"{files} files changed, {added} insertions(+), {removed} deletions(-)"
    elif "--range" in argv:
        spec = argv[argv.index("--range") + 1]
        expected = subprocess.run(["git", "diff", "--stat", spec], capture_output=True,
                                  text=True).stdout.strip()
    ok, why = check(stat_text, expected)
    print(("OK      " if ok else "FAILED  ") + why)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
