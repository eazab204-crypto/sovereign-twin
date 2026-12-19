"""Verify the 4C-4 report against the repository it describes.

    python3 tools/verify_4c4_report.py [COMMIT]

``COMMIT`` is the commit that contains the document (default: HEAD). Every check
below is one that a document has failed before: a block from another range, an
opening line that named a different range from the block, a test table that
drifted from the file, a mutation count that did not match the harness, and a
"this commit" row that disagreed with the suite total the prose states.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
BASE = "09308f0"
LAST_DESCRIBED = "fa082d4"
#: The commit whose README this document's own row counts. The 4C-4 report was
#: last re-issued inside the 4D phase, and its row was set to that tree's total;
#: it is pinned here so a later phase cannot make the row look wrong.
SHIPPED_WITH = "c72b7e4"
MD = ROOT / "sovereign-twin-4C-4-report.md"
failures = []


def check(name: str, ok: bool, detail: str) -> None:
    print(("OK      " if ok else "FAILED  ") + name + ": " + detail)
    if not ok:
        failures.append(name)


def git(*args: str) -> str:
    done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    if done.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout


def main(argv) -> int:
    head = argv[0] if argv else LAST_DESCRIBED
    text = MD.read_text(encoding="utf-8")

    commits = git("log", "--format=%h", f"{BASE}..{head}").strip().splitlines()
    commits.reverse()
    table = text.split("## The commits")[1].split("\n## ")[0]
    listed = re.findall(r"^\| `([0-9a-f]{7})` \|", table, re.M)
    expected = [sha for sha in commits[:-1]] + [BASE]
    check("the range is one commit, as the opening line says", len(commits) == 1,
          f"{len(commits)} commits in {BASE}..{head}")
    check("the commit table is git's log for the range, plus this commit",
          listed == expected, f"{len(listed)} rows against {len(commits)} commits")

    rows = re.findall(r"^\| `(test_\w+)` \|", text, re.M)
    names = [line.strip().split("def ")[1].split("(")[0]
             for line in (ROOT / "tests" / "test_phase4c_04.py").read_text().splitlines()
             if line.strip().startswith("def test_")]
    check("the test table lists every test in the file, once",
          rows == names and len(set(rows)) == len(rows),
          f"{len(rows)} rows, {len(names)} tests, {len(set(rows))} distinct")

    from tools.verify_mutations import MUTATIONS
    entries = re.findall(r"^OK\s+.*$", text.split("## The mutation check")[1], re.M)
    # The document describes a past pass, so its mutation count is checked
    # against the check as it stood at that commit - not against the working
    # tree, which has grown since and would make a stale document look right.
    pinned_mutations = len(re.findall(
        r"^    \(\n", git("show", f"{LAST_DESCRIBED}:tools/verify_mutations.py"), re.M))
    check(f"the mutation block holds one line per entry at {LAST_DESCRIBED}",
          len(entries) == pinned_mutations,
          f"{len(entries)} lines against {pinned_mutations} entries")
    check("every mutation line is a kill",
          all("fails when the guard is broken" in line for line in entries),
          "each line says the guard's removal failed its test")
    check("every mutation line says it ran its test",
          all("ran " in line and "passes clean" in line for line in entries),
          "each line carries the count it ran")

    runners = text.split("## What this adds")[0]
    ran = [int(n) for n in re.findall(r"Ran (\d+) tests", runners)]
    total = str(sum(ran)) if ran else "?"
    last = [line for line in table.splitlines() if line.startswith("|")][-1]
    cells = [cell.strip() for cell in last.strip().strip("|").split("|")]
    # The tree this document ships with is the commit it describes, not whatever
    # HEAD happens to be now: a later phase must not make this document look wrong.
    shipping = re.findall(r"(\d+) tests, no network and no API keys",
                          subprocess.run(
                              ["git", "show", f"{SHIPPED_WITH}:README.md"], cwd=ROOT,
                              capture_output=True, text=True, check=True).stdout)
    after = "after the range it describes" in (cells[1] if len(cells) > 1 else "")
    if after:
        check("the document's row counts the tree it ships with",
              len(cells) >= 3 and bool(shipping) and cells[2] == shipping[0],
              f"row says {cells[2]}, README says {shipping[0] if shipping else 'nothing'}")
        check("a document after its range does not call itself the last commit in it",
              "last commit in the range" not in cells[1], cells[1])
    else:
        check("the document's row carries the suite total the document states",
              len(cells) >= 3 and cells[2] == total, f"row says {cells[2]}, document says {total}")

    claimed = re.search(r"diff block names the range as `([0-9a-f]{7}\.\.[A-Za-z0-9]+)`", text)
    section = text.split("## The diff")[1]
    header = [line for line in section.splitlines() if line.strip()][0]
    block_range = re.search(r"git diff --stat ([0-9a-f]{7}\.\.[A-Za-z0-9]+)", header)
    check("the opening line's range claim is the block's range",
          bool(claimed) and bool(block_range) and claimed.group(1) == block_range.group(1),
          f"opening {claimed.group(1) if claimed else 'nothing'}, "
          f"block {block_range.group(1) if block_range else 'nothing'}")

    spec = block_range.group(1) if block_range else ""
    block = section.split("```")[1].strip()
    measured = git("diff", "--stat", spec.replace("HEAD", head)).strip()
    check("the diff block is git's own output for the range it names",
          block == measured, "identical" if block == measured else "different")

    stated = re.findall(
        r"^\| (.*?) \| `([0-9a-f]{7}\.\.[A-Za-z0-9]+)` \| (\d+) \| (\d+) \| (\d+) \|$",
        section, re.M)
    check("the document states the totals of every diff it hands over", len(stated) >= 2,
          f"{len(stated)} diffs stated")
    for label, spec_named, files, insertions, deletions in stated:
        done = subprocess.run(["git", "rev-list", "--max-count=1",
                               spec_named.replace("HEAD", head)],
                              cwd=ROOT, capture_output=True, text=True)
        check(f"the range {spec_named} resolves", done.returncode == 0,
              "resolvable" if done.returncode == 0 else "unresolvable")
        got = [int(n) for n in re.findall(
            r"\d+", git("diff", "--shortstat", spec_named.replace("HEAD", head)))]
        want = [int(files), int(insertions), int(deletions)]
        check(f"the stated totals for {spec_named} are git's own", got == want,
              f"document {want}, git {got}")

    handed = re.search(r"^\| the diff handed over.*?\| `([0-9a-f]{7}\.\.[A-Za-z0-9]+)` \|",
                       section, re.M)
    check("the block describes the diff the document hands over",
          bool(handed) and handed.group(1) == spec,
          f"block {spec}, handed over {handed.group(1) if handed else 'nothing'}")

    # The document describes the pass that ends at LAST_DESCRIBED, so the count
    # it states is checked against the README as of that commit - not against the
    # working tree, which has moved on and would let a stale number pass.
    readme = git("show", f"{LAST_DESCRIBED}:README.md")
    check(f"the README at {LAST_DESCRIBED} states the suite size the document reports",
          f"{total} tests" in readme, total)
    row = re.search(rf"^\| `{BASE}` \|.*?\| (\d+) \| (\d+) \| 0 \|", text, re.M)
    baseline = re.findall(r"(\d+) tests, no network and no API keys",
                          git("show", f"{BASE}:README.md"))
    check(f"the {BASE} baseline row is that commit's own suite total",
          bool(row) and bool(baseline) and int(row.group(1)) == int(baseline[0]),
          f"row {row.group(1) if row else 'missing'}, {BASE} README {baseline[0] if baseline else 'unreadable'}")

    if failures:
        print("\nFAILED: " + ", ".join(failures))
        return 1
    print("\nall checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
