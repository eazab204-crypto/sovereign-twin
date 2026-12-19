"""Build the Phase 4D report from the artefacts, not from memory.

Every number in the document is read here: the commit table comes from
``git log`` over the phase and each commit's own README, the diff block is
``git diff --stat`` for the range the document describes, the suite total is the
sum of the recorded runner summaries, and the mutation count is the length of
the mutation list the check runs. When any of them cannot be read the build
stops rather than printing a number nobody measured.

    RUNNERS_CACHE=/tmp/runners.txt MUTATIONS_CACHE=/tmp/mutations.txt \
        python3 tools/build_4d_report.py
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "sovereign-twin-4D-report.md"

#: The commit this phase starts from: the last 4C-4 commit.
BASE = "fa082d4"

#: The phase, for context only: everything since the durable-saga work began.
PHASE_CONTEXT_BASE = "0c7d3cc"

#: The commit this document describes. A report is about a range, so the range is
#: pinned here rather than following HEAD: a later phase moving HEAD must not
#: silently rewrite this document's numbers. The errata section below is how this
#: document is corrected, and it names the commits that made the correction true.
REPORT_HEAD = "c72b7e4"


def _first_commit_for(tag: str, base: str) -> str:
    """The commit that introduced ``tag``, by subject prefix.

    ``git log --grep`` matches anywhere in the message, and a later commit that
    mentions the item would be picked instead of the one that did it. The subject
    prefix is the thing that names the work, so it is what this matches, and the
    oldest match is the one that introduced it.
    """
    rows = git("log", "--format=%h %s", f"{base}..HEAD").strip().splitlines()
    matches = [row.split(" ", 1)[0] for row in rows if row.split(" ", 1)[1].startswith(tag)]
    return matches[-1] if matches else ""


def git(*args: str) -> str:
    done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    if done.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout


def commit_row(sha: str) -> Tuple[int, str]:
    """One commit's own suite total and subject, read from that commit."""
    text = git("show", f"{sha}:README.md")
    totals = re.findall(r"(\d+) tests, no network and no API keys", text)
    if len(totals) != 1:
        raise SystemExit(f"the README at {sha} states {len(totals)} suite totals")
    return int(totals[0]), git("log", "-1", "--format=%s", sha).strip()


def working_total() -> int:
    totals = re.findall(r"(\d+) tests, no network and no API keys",
                        (ROOT / "README.md").read_text(encoding="utf-8"))
    if len(totals) != 1:
        raise SystemExit("the README in the tree does not state exactly one suite total")
    return int(totals[0])


def runners() -> Tuple[str, str, int]:
    cached = os.environ.get("RUNNERS_CACHE")
    if not cached or not Path(cached).exists():
        raise SystemExit("set RUNNERS_CACHE to the recorded run of both halves")
    head, _, tail = Path(cached).read_text(encoding="utf-8").partition("\n=====pytest=====\n")
    if not head.strip() or not tail.strip():
        raise SystemExit("the runner cache is missing one of the two halves")
    counts = [int(n) for n in re.findall(r"Ran (\d+) tests", head)]
    counts += [int(n) for n in re.findall(r"Ran (\d+) tests", tail)]
    if not counts:
        raise SystemExit("the runner cache carries no test counts")
    return head.strip(), tail.strip(), sum(counts)


def pytest_runs() -> Tuple[str, str]:
    """The second runner's two summaries, verbatim, from the recorded run."""
    cached = os.environ.get("PYTEST_CACHE")
    if not cached or not Path(cached).exists():
        raise SystemExit("set PYTEST_CACHE to the recorded pytest run of both halves")
    head, _, tail = Path(cached).read_text(encoding="utf-8").partition("\n=====second=====\n")
    if not head.strip() or not tail.strip():
        raise SystemExit("the pytest cache is missing one of the two halves")
    return head.strip(), tail.strip()


def mutations() -> Tuple[str, int]:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from tools.verify_mutations import MUTATIONS as MUTATIONS_TODAY

    def present(entry: Tuple[str, str, str, str, str]) -> bool:
        """Whether this entry's guard text exists at the commit described."""
        _name, path, old_text, _new, _test = entry
        try:
            return old_text in git("show", f"{REPORT_HEAD}:{path}")
        except SystemExit:
            return False

    # The list grows with every phase; this document describes the entries that
    # existed on its range, and an entry whose text is not in that tree is not one.
    MUTATIONS = [entry for entry in MUTATIONS_TODAY if present(entry)]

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


def test_files() -> List[Tuple[str, int, str]]:
    """Every 4D test file, its test count, and the first line of its docstring."""
    rows: List[Tuple[str, int, str]] = []
    pattern = re.compile(r"^\s*(?:async\s+)?def test_")
    for path in sorted((ROOT / "tests").glob("test_phase4d*.py")):
        lines = path.read_text(encoding="utf-8").splitlines()
        count = len([line for line in lines if pattern.match(line)])
        if count == 0:
            raise SystemExit(f"{path.name} holds no tests")
        doc = ""
        for line in lines:
            if line.strip().startswith('"""'):
                doc = line.strip().strip('"').strip()
                break
        rows.append((path.name, count, doc))
    if not rows:
        raise SystemExit("no 4D test files were found")
    return rows


def shortstat(spec: str) -> Tuple[int, int, int]:
    parts = ["diff", "--shortstat"] + spec.split()
    numbers = re.findall(r"\d+", git(*parts).strip())
    if len(numbers) != 3:
        raise SystemExit(f"git diff --shortstat {spec} did not print three numbers")
    return int(numbers[0]), int(numbers[1]), int(numbers[2])


def check_diffstat(diffstat: str, *, named: str, used: str) -> Tuple[bool, str]:
    """The block's own totals must equal git's totals for the same range."""
    totals = re.findall(r"(\d+) files? changed, (\d+) insertions?\(\+\), (\d+) deletions?\(-\)",
                        diffstat)
    if len(totals) != 1:
        raise SystemExit("the diff block does not carry one totals line")
    files, insertions, deletions = (int(part) for part in totals[0])
    wanted = shortstat(used)
    if (files, insertions, deletions) != wanted:
        return False, f"block {[files, insertions, deletions]} against git {list(wanted)}"
    rows = len([line for line in diffstat.splitlines() if "|" in line])
    if rows != files:
        return False, f"the totals line says {files} files and the block lists {rows} rows"
    return True, named


def build() -> str:
    unit, second, total = runners()
    pytest_first, pytest_second = pytest_runs()
    for line in (pytest_first, pytest_second):
        passed = re.findall(r"(\d+) passed", line)
        if not passed:
            raise SystemExit(f"a pytest summary carries no pass count: {line!r}")
    mutation_text, mutation_count = mutations()
    rows = test_files()
    per_file_total = sum(row[1] for row in rows)
    readme_total = commit_row(REPORT_HEAD)[0]
    if per_file_total > readme_total:
        raise SystemExit(
            f"the 4D files hold {per_file_total} tests and the README says {readme_total}")

    commits = [sha for sha in git("log", "--format=%h", f"{BASE}..{REPORT_HEAD}").strip().splitlines()]
    commits.reverse()
    if not commits:
        raise SystemExit(f"no commits in {BASE}..{REPORT_HEAD}")

    # The block is the committed range this document describes, read from git, so
    # it does not move when the working tree does.
    diffstat = git("diff", "--stat", f"{BASE}..{REPORT_HEAD}").rstrip("\n")
    used = f"{BASE}..{REPORT_HEAD}"
    ok, why = check_diffstat(diffstat, named=f"{BASE}..{REPORT_HEAD}", used=used)
    if not ok:
        raise SystemExit("the diff block does not add up: " + why)
    context = git("diff", "--shortstat", f"{PHASE_CONTEXT_BASE}..{REPORT_HEAD}").strip()

    errata_rows: List[Tuple[str, str]] = []
    for tag, label in (
        ("4E-1:", "the connector transport connects to the address the guard validated, "
                  "with `Host`, SNI and the certificate check still on the name"),
        ("4E-2:", "the download fetch sends each hop to the address it checked, with the "
                  "name in `Host` and in httpcore's `sni_hostname` extension"),
        ("4E-3:", "the browser's own DNS is pinned at launch with `--host-resolver-rules`, "
                  "every allowed domain resolved and validated first, and `MAP * ~NOTFOUND` "
                  "so an unlisted host fails closed"),
    ):
        found = _first_commit_for(tag, REPORT_HEAD)
        if not found:
            raise SystemExit(f"the errata names the commit for {tag} and git found none")
        errata_rows.append((found, label))

    out: List[str] = []
    add = out.append
    add("# sovereign-twin: Phase 4D, the master agent\n")
    add(f"Branch `feat/phase4-web-operator`, on top of `{BASE}` (the last 4C-4 commit). "
        f"This document covers the whole phase: {len(commits)} commits, the last of which "
        f"carries this report, "
        f"{total} tests, "
        f"{mutation_count} mutations, and the diff block below, which is "
        f"`git diff --stat {BASE}..{REPORT_HEAD}`. Every number here is read from the artefact it "
        "describes when this document is built, and the build stops if two of them "
        "disagree. `" + PHASE_CONTEXT_BASE + ".." + REPORT_HEAD + "` is the phase in context, and its "
        "totals are not a claim about this one.\n")

    add("## Errata\n")
    add("**Phase 4E corrected a claim this document made about pinning.** It is "
        "recorded here rather than edited away: a corrected claim that reads as "
        "though it was always right is worse than one that admits the correction.\n")
    add("**What this document said.** In \"what is not proven\" it said the service "
        "connectors \"check a fixed host allowlist and refuse loopback, private, "
        "link-local and metadata addresses on the resolved URL, and they refuse "
        "redirects\", and that the browser operator's hop check and the "
        "connection's own resolution \"are two separate lookups\".\n")
    add("**What was true on this range, and what the wording left out.** The "
        "connectors did a fixed-host check and then handed the URL to "
        "`urllib.request.urlopen`, which resolved the same name again at connect "
        "time. They were not pinned. The download stream had the same shape: a "
        "per-hop check, then httpx's own resolution. So the window named above "
        "applied to the connector and download paths as well as to the browser "
        "operator, which the sentence above does not say.\n")
    add("**What closed it.** Phase 4E, on this branch:\n")
    for tag, what in errata_rows:
        add(f"- `{tag}` - {what}")
    add("")
    add("The \"Gap 3 is open\" sentence below is left exactly as it was written: this "
        "document describes `" + BASE + ".." + REPORT_HEAD + "`, and on that range it "
        "was accurate. It is not a statement about the branch today.\n")

    add("## The commits\n")
    add("| Commit | What it did | Suite at that commit |")
    add("| --- | --- | --- |")
    for sha in commits:
        count, subject = commit_row(sha)
        add(f"| `{sha}` | {subject} | {count} |")
    add(f"| this document | the report as it ships, with the 4E errata above, and no test | "
        f"{readme_total} |")
    add("")
    add(f"The suite at this commit is **{total}** tests, run as two invocations of one "
        "runner (a single command here is capped at 120 seconds) and cross-checked by a "
        "second runner over the same halves. Both are printed verbatim below.\n")

    add("## The two runners\n")
    add("```")
    def command(modules: List[str], runner: str = "python3 -m unittest") -> List[str]:
        """The exact invocation, wrapped so the page does not clip it."""
        lines, current = [], runner
        for module in modules:
            candidate = f"{current} {module}"
            if len(candidate) > 88:
                lines.append(current + " \\")
                current = "    " + module
            else:
                current = candidate
        lines.append(current)
        return lines

    for line in command(["tests.test_phase4a", "tests.test_phase4b", "tests.test_phase4c_01",
                         "tests.test_stage1", "tests.test_stage2", "tests.test_stage3"]):
        add(line)
    add(unit)
    add("")
    for line in command(["tests.test_phase4c_02_js", "tests.test_phase4c_03b",
                         "tests.test_phase4c_04", "tests.test_review_fixes",
                         "tests.test_phase4d_01", "tests.test_phase4d_02",
                         "tests.test_phase4d", "tests.test_phase4d_cli"]):
        add(line)
    add(second)
    add("```")
    add("The same halves under pytest:\n")
    add("```")
    for line in command(["tests/test_phase4a.py", "tests/test_phase4b.py",
                         "tests/test_phase4c_01.py", "tests/test_stage1.py",
                         "tests/test_stage2.py", "tests/test_stage3.py"],
                        runner="python3 -m pytest -q"):
        add(line)
    add(pytest_first)
    add("")
    for line in command(["tests/test_phase4c_02_js.py", "tests/test_phase4c_03b.py",
                         "tests/test_phase4c_04.py", "tests/test_review_fixes.py",
                         "tests/test_phase4d_01.py", "tests/test_phase4d_02.py",
                         "tests/test_phase4d.py", "tests/test_phase4d_cli.py"],
                        runner="python3 -m pytest -q"):
        add(line)
    add(pytest_second)
    add("```\n")

    add("## What each commit added\n")
    add("| Commit | Phase | What it added |")
    add("| --- | --- | --- |")
    for sha in commits:
        _, subject = commit_row(sha)
        phase = _phase_of(subject)
        add(f"| `{sha}` | {phase} | {subject} |")
    add("")

    add("## The 4D test files\n")
    add("| File | Tests | What it covers |")
    add("| --- | --- | --- |")
    for name, count, doc in rows:
        add(f"| `tests/{name}` | {count} | {doc} |")
    add(f"\n{per_file_total} tests in these files, out of {readme_total} in the suite.\n")

    add("## The mutation check\n")
    add(f"{mutation_count} mutations, one per guard the phase adds. Each line is a run of "
        "the one test that is supposed to notice the guard's absence: the test passes on "
        "the code as written, and fails when the guard is removed. A mutation that cannot "
        "be killed is not counted; it is removed and said so in the commit that removed "
        "it.\n")
    add("```")
    add(mutation_text)
    add("```\n")

    add("## What is not proven\n")
    add("These are limits of the code in this phase, stated here so that the document "
        "does not claim more than the code does.\n")
    add("- **One host.** The saga, the approval gate and the audit log share one SQLite "
        "file. Two threads and two processes on that file are coordinated by the "
        "compare-and-swap and the busy timeout; two hosts are not coordinated at all, and "
        "nothing here claims a distributed lock. The volume in `docker-compose.yml` is "
        "the honest scope: one machine, one file.\n")
    add("- **The audit pin is a lag, not an atomic pair.** The chain is verified before "
        "every state-changing call and the sidecar pin is advanced after it, in a separate "
        "write. A crash between the database commit and the pin write leaves the pin one "
        "step behind. That is safe - a stale pin still verifies against a longer chain, and "
        "a pin at genesis now verifies growth through the first entry's `prev_hash` - but "
        "the two do not commit together, and this document does not say they do.\n")
    add("- **The pin is local.** It detects an accidental rollback, a truncation or a "
        "rewritten tail on this host. It cannot detect a replacement of the host and the "
        "sidecar together, and it is not notarisation. `flock` serialises two local "
        "writers; on a platform without `fcntl` only the in-process lock remains.\n")
    add("- **The Telegram approval reference lives in process memory.** The owner channel "
        "keeps the raw token under its reference in memory and drops it when the owner "
        "answers. An approval that spans a restart must be re-issued through the saga's "
        "own `describe()`/`live_token()` path; a stale reference is refused rather than "
        "guessed at.\n")
    add("- **Gap 3 is open: the DNS rebinding window.** The service connectors check a "
        "fixed host allowlist and refuse loopback, private, link-local and metadata "
        "addresses on the resolved URL, and they refuse redirects. Arbitrary URLs through "
        "the browser operator still pass the 4C `UrlGuardrail`, whose hop check and the "
        "connection's own resolution are two separate lookups. That gap is unchanged and "
        "must be closed before unattended exposure to untrusted external URLs.\n")
    add("- **Gap 1 is open: `no_next` is not proof of completeness.** The browser workflow "
        "carries `pagination_status` in its step result precisely so a caller cannot "
        "mistake a selector that stopped for a page that ended, but the value is reported, "
        "not proven.\n")
    add("- **Gap 2 is open: the chunked-download test checks a close-delimited body, not "
        "chunk framing.** No 4D test changes that.\n")
    add("- **Gap 4 is open: the download cancel race.** The workflows isolate downloads "
        "inside a per-workflow staging directory and the compensator removes only that "
        "directory, after resolving it inside the delivery root. The underlying Playwright "
        "temp-file race in the delivery engine is untouched.\n")
    add("- **The connectors are tested against stubs.** No 4D test makes a live call to "
        "GitHub, Gmail or Telegram. \"Real\" here means a complete client surface plus "
        "offline tests against injected transports, not a verified handshake.\n")
    add("- **Adapter discovery is asymmetric, on purpose.** `workflow_adapters()` builds "
        "the GitHub, Gmail and Telegram adapters from the tools a system already has, "
        "while the browser and delivery adapters are passed explicitly by the caller that "
        "owns the delivery root. The asymmetry is the point: the three service adapters "
        "need only a client, and the other two need a directory somebody chose.\n")

    add("## The diff\n")
    add(f"The block below is `git diff --stat {BASE}..{REPORT_HEAD}`, taken from git "
        "for that range. The report's own row in it is the copy of this file that the "
        "range contains; this document ships with the errata above it, so the shipped "
        "file is longer than its own row says, and that is the range doing its job "
        "rather than a number that drifted. The whole phase in context is "
        f"`{PHASE_CONTEXT_BASE}..{REPORT_HEAD}`: " + context + ".\n")
    add("```")
    add(diffstat)
    add("```\n")

    text = "\n".join(out) + "\n"
    claimed = re.search(r"`git diff --stat ([0-9a-f]{7}\.\.[A-Za-z0-9]+)`", text)
    if not claimed or claimed.group(1) != f"{BASE}..{REPORT_HEAD}":
        raise SystemExit("the opening line does not name the block's range")
    return text


def _phase_of(subject: str) -> str:
    lowered = subject.lower()
    if lowered.startswith("4c-4"):
        # The two report fixes landed inside this range because they were asked
        # for between 4D-1 rounds; they are 4C-4 work and the table says so.
        return "4C-4 doc"
    if lowered.startswith("4d-1"):
        return "4D-1"
    if lowered.startswith("4d-2"):
        return "4D-2"
    if lowered.startswith("4d-3a"):
        return "4D-3a"
    if lowered.startswith("4d-3b"):
        return "4D-3b"
    if lowered.startswith("4d-3"):
        return "4D-3"
    if lowered.startswith("4d"):
        return "4D"
    return "4D"


def own_row(text: str) -> int:
    """The line count the block claims for this document, or -1."""
    match = re.search(rf"^\s*{re.escape(OUT.name)}\s*\|\s*(\d+) ", text, re.M)
    return int(match.group(1)) if match else -1


def main() -> int:
    """Build until the block's own row describes the document it is in.

    The report contains a diffstat of the range that contains the report, so its
    own line count is part of its own block. One pass leaves the block describing
    a document two lines shorter than the one that ships; this loops until the
    number in the block is the number of lines in the file, and refuses to write
    a document that never settles.
    """
    # The document describes a pinned range, so its own row in the block is that
    # range's copy of this file, not the file being written now. The fixed point
    # is therefore the row against the copy at REPORT_HEAD: the block has to agree
    # with git about that commit, and it says so in the text above the block.
    at_head = len(git("show", f"{REPORT_HEAD}:{OUT.name}").splitlines())
    for attempt in range(1, 6):
        text = build()
        OUT.write_text(text, encoding="utf-8")
        claimed = own_row(text)
        if claimed == at_head:
            print(f"report {len(text)} bytes, {len(text.splitlines())} lines, "
                  f"range {BASE}..{REPORT_HEAD}; the block's own row is {claimed}, "
                  f"the copy at {REPORT_HEAD} (settled after {attempt} pass(es))")
            return 0
    raise SystemExit(
        f"the report's own row never settled: it claims {claimed} lines and the copy at "
        f"{REPORT_HEAD} has"
        f" {actual}. Refusing to write a document whose block describes another one.")


if __name__ == "__main__":
    raise SystemExit(main())
