"""Check that a `git diff --stat` block adds up to its own totals line.

A stat block and the diff beside it are one claim: the rows must sum to the
totals, and the totals must be the ones git printed for the range the document
names. A document that carries a block from one range next to a diff from
another is the defect this file exists to catch - the numbers look right and are
thirty lines apart.

Three modes, and every one of them is exercised through this file's own command
line, because a check that is only ever called as a function is a check whose
argument handling nobody has run:

    python3 tools/verify_diffstat.py STAT_FILE --diff DIFF_FILE
    python3 tools/verify_diffstat.py STAT_FILE --range A..B [--range-named A..HEAD]
    python3 tools/verify_diffstat.py STAT_FILE --range-named A..HEAD --range-used A..B

``--diff`` counts the diff itself and compares its summary line with the block's
totals line, so a block and a diff that disagree are refused. ``--range`` takes
git's own output for the range and requires the block to be exactly that text;
a git that exits non-zero is a failure here, not an empty expectation.
``--range-named`` is the range a header tells a reviewer to run, and
``--range-used`` is the one the block was actually taken over - when they differ,
the command in the document returns other numbers and the pair is refused.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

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


def summary_line(stated: Tuple[int, int, int]) -> str:
    """The totals as git writes them, so two summaries can be compared as text."""
    files, insertions, deletions = stated
    return (f"{files} files changed, {insertions} insertions(+), "
            f"{deletions} deletions(-)")


def diff_summary(diff_text: str) -> str:
    """What the diff itself says: files, added lines and removed lines.

    Only lines inside a hunk are counted. A hunk's content line can begin with
    ``+++`` or ``---`` - a Markdown rule, a YAML document marker, a diff quoted
    inside a diff - and dropping every line that starts with three marks threw
    those away, so the count was short whenever the change added one. Hunk state
    is tracked instead: the file header lines come before the first ``@@`` of
    their file and are the only ones skipped.
    """
    files = 0
    added = 0
    removed = 0
    in_hunk = False
    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            files += 1
            in_hunk = False
            continue
        if line.startswith("@@"):
            in_hunk = True
            continue
        if not in_hunk:
            continue
        if line.startswith("+"):
            added += 1
        elif line.startswith("-"):
            removed += 1
    return summary_line((files, added, removed))


def per_file(diff_text: str) -> Dict[str, Tuple[int, int]]:
    """(added, removed) for every file in the diff, counted inside its hunks.

    A block can add up as a whole and still have two files' numbers swapped, so
    the per-file counts are compared with the block's own rows, not only the
    summary line.
    """
    counts: Dict[str, Tuple[int, int]] = {}
    path = ""
    in_hunk = False
    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            # "diff --git a/x b/x": the second half is the path, which is what
            # git --stat prints for a change that is not a rename.
            parts = line.split(" b/", 1)
            path = parts[1] if len(parts) == 2 else ""
            counts.setdefault(path, (0, 0))
            in_hunk = False
            continue
        if line.startswith("@@"):
            in_hunk = True
            continue
        if not in_hunk or not path:
            continue
        added, removed = counts[path]
        if line.startswith("+"):
            counts[path] = (added + 1, removed)
        elif line.startswith("-"):
            counts[path] = (added, removed + 1)
    return counts


def check(stat_text: str, expected: Optional[str] = None, *,
          expected_summary: Optional[str] = None,
          expected_files: Optional[Dict[str, Tuple[int, int]]] = None,
          range_named: Optional[str] = None,
          range_used: Optional[str] = None) -> Tuple[bool, str]:
    """Refuse a block whose rows and totals disagree, or that is not git's own.

    ``expected`` is what git printed for the range; when it is given the block
    has to be that text, because a block that merely adds up can still describe
    a different range. ``expected_summary`` is the same claim in one line, which
    is what a diff can be counted into.
    """
    stated = totals(stat_text)
    if stated is None:
        return False, "the block has no totals line, so it cannot be checked"
    found = rows(stat_text)
    if len(found) != stated[0]:
        return False, (f"the totals line says {stated[0]} files and the block lists "
                       f"{len(found)} rows")
    changed = sum(row[1] for row in found)
    if changed != stated[1] + stated[2]:
        return False, (f"the rows add to {changed} changed lines and the totals line says "
                       f"{stated[1]} insertions and {stated[2]} deletions, which is "
                       f"{stated[1] + stated[2]}: one row does not say what it changed")
    if expected_files is not None:
        by_path = {path: changed for path, changed, _added, _removed in found}
        for path, (added, removed) in expected_files.items():
            mine = by_path.get(path)
            if mine is None:
                return False, (f"the diff changes {path} and the block has no row for it")
            if mine != added + removed:
                return False, (f"{path} changed {mine} lines in the block and "
                               f"{added + removed} in the diff: the per-file numbers "
                               "are not the diff's")
    if range_named is not None and range_used is not None and range_named != range_used:
        return False, (f"the header names {range_named} and the block was taken over "
                       f"{range_used}: a reviewer running the named command gets other numbers")
    if expected_summary is not None and summary_line(stated) != expected_summary.strip():
        return False, (f"the block's totals line is not what the diff counts: it says "
                       f"{summary_line(stated)}, the diff says {expected_summary.strip()}")
    if expected is not None and stat_text.strip() != expected.strip():
        mine, theirs = totals(stat_text), totals(expected)
        return False, (f"the block is not git's output for the range: it says {mine}, "
                       f"git says {theirs}")
    return True, f"{stated[0]} files, {stated[1]} insertions, {stated[2]} deletions"


def _option(argv: List[str], name: str) -> Optional[str]:
    if name not in argv:
        return None
    position = argv.index(name)
    if position + 1 >= len(argv):
        raise SystemExit(f"{name} needs a value")
    return argv[position + 1]


def main(argv: List[str]) -> int:
    if not argv or argv[0].startswith("--"):
        print("usage: verify_diffstat.py STAT_FILE [--diff DIFF_FILE] "
              "[--range A..B] [--range-named A..B] [--range-used A..B]")
        return 2
    stat_text = Path(argv[0]).read_text(encoding="utf-8")
    expected: Optional[str] = None
    expected_summary: Optional[str] = None
    expected_files: Optional[Dict[str, Tuple[int, int]]] = None
    range_named = _option(argv, "--range-named")
    range_used = _option(argv, "--range-used")
    diff_path = _option(argv, "--diff")
    range_spec = _option(argv, "--range")
    if diff_path is not None and range_spec is not None:
        # Silently ignoring one of two contradictory sources is how a check ends
        # up reporting on a file the caller did not mean.
        print("FAILED  --diff and --range ask about two different sources; give one")
        return 2
    if range_named is not None and range_used is None and range_spec is None:
        # Without --range there is nothing to compare the named range with, and
        # skipping the comparison silently was the same hole in another shape.
        print("FAILED  --range-named needs --range-used (or --range) to compare against")
        return 2
    if diff_path is not None:
        diff_text = Path(diff_path).read_text(encoding="utf-8")
        expected_summary = diff_summary(diff_text)
        expected_files = per_file(diff_text)
    elif range_spec is not None:
        done = subprocess.run(["git", "diff", "--stat", range_spec],
                              capture_output=True, text=True)
        if done.returncode != 0:
            # A git that could not run is not an empty expectation: the old code
            # took its empty stdout and compared the block with nothing.
            print(f"FAILED  git diff --stat {range_spec} exited {done.returncode}: "
                  + (done.stderr.strip() or "no message"))
            return 1
        expected = done.stdout.strip()
        if range_used is None:
            range_used = range_spec
    ok, why = check(stat_text, expected, expected_summary=expected_summary,
                    expected_files=expected_files,
                    range_named=range_named, range_used=range_used)
    print(("OK      " if ok else "FAILED  ") + why)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
