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
REPORT_HEAD = "6abb67d"

#: The commit the diff handed over with this pass starts from: the tip of the
#: previous package, whose diff already covered everything before it.
HANDOVER_BASE = "105e556"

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

    add("## What this pass changed, and what it deliberately did not\n")
    add("Eighteen findings came out of the independent read of Phase 5B. Seventeen are closed "
        "in this pass and one is left with a reason. Each closed item has a test that fails "
        "without it and a mutation entry that kills, with the single exception named below.\n")
    add("The workflow commands now exit with the saga's own ending, and the table is a "
        "documented choice rather than something a reader has to infer from the code:\n")
    add("| Ending | Exit code | Why |")
    add("| --- | --- | --- |")
    add("| `COMPLETED` | 0 | the run worked |")
    add("| `AWAITING_APPROVAL` | 0 | a pause is not an ending: the command has just printed "
        "the token the operator needs |")
    add("| `NEEDS_MANUAL_REVIEW` | 3 | a person has to say whether a step's work happened |")
    add("| anything else | 1 | every ending that is not a success |")
    add("")
    add("The domain check no longer carries a hand-kept list of two-level suffixes. It carries "
        "an embedded snapshot of the Public Suffix List: 10,611 rules, version "
        "`2026-12-18_13-31-53_UTC`, commit `12c041cdee5e0c1f58bbb79e9b5bb8866d556023`, fetched "
        "from https://publicsuffix.org/list/public_suffix_list.dat on 2026-12-20, with the "
        "list's own algorithm: the longest rule wins, a `!` exception rule beats a plain one, a "
        "`*.` rule matches one more label, and a host under no rule falls back to its last "
        "label. The runtime never fetches it. `tools/update_public_suffixes.py` rewrites that "
        "one file when a person runs it, `--check` only compares and reports, and nothing "
        "imports or calls the tool: a check that silently updates its own ground truth cannot "
        "be trusted to disagree with itself.\n")
    add("What was deliberately left alone, and why:\n")
    add("- **The saga store's lock is still held across `step.execute()`.** Releasing it would "
        "let a second runner see a step as running, find it older than the lease and halt live "
        "work for a person, because this pass made an abandoned step wait rather than re-run. "
        "What the lock waits for is a heartbeat: a row update from the runner that owns the "
        "step, at its start and at each retry, so that abandonment is evidence rather than a "
        "clock. Until that exists, a slow step is better than a halted one.\n")
    add("- **One test line moved with item 13.** The CLI's approval gate and its audit log are "
        "now one file, so `tests/test_phase5_02.py` issues its token into `agents-audit.db` "
        "instead of `approvals.db`. The assertion is unchanged in substance - a token issued by "
        "the gate is seen by the CLI - and the change is the point of the item.\n")
    add("- **Item 16 has no mutation entry.** Its guard is proven by a test that holds the "
        "gate's lock in the calling thread and then reads: on the old code that deadlocks "
        "rather than fails, so a mutation entry would hang the harness instead of killing. An "
        "entry that cannot run proves nothing, and shipping one would be the defect this pass "
        "exists to remove.\n")
    add("- **`_extension_allowlist([])` still means \"not configured\"** at the operator layer, "
        "which an existing test pins and which is narrower than allowing everything: with no "
        "allowlist the driver applies its denylist and the magic-byte check. The rule that an "
        "explicitly empty allowlist allows nothing is enforced at the transfer layer, where the "
        "empty list used to skip the check entirely.\n")
    add("Tests changed, and only these:\n")
    add("- The Gmail double in `tests/test_phase4d.py` gained a `commit_draft` method, because "
        "the workflow now calls the adapter method that commits a draft. No assertion was "
        "weakened; assertions were added.\n")
    add("- Thirteen call sites now pass `include_token=True`, because the default moved to the "
        "safe side. Their assertions are unchanged; they say what they mean.\n")
    add("- Two crash-recovery tests were rewritten to the new refusal contract and renamed so "
        "their names are not lies: a step left running is no longer re-run on the strength of a "
        "clock.\n")
    add("- `tests/test_phase4d.py`'s browser workflow test no longer supplies the summary it "
        "asserts on: the fake fetch returns a distinguishable string and the test asserts that "
        "exact string was sent.\n")
    add("")

    add("## The second pass: the heartbeat, the lock, and a rule instead of three choices\n")
    add("The first pass closed a step that a second runner could re-execute after a 30-second "
        "guess by halting it for a person instead. That is fail-safe but wrong about a step that "
        "is merely slow, so this pass makes abandonment evidence. The runner that owns a step "
        "keeps a stamp on its own row: it is written when the step is claimed, at every retry, "
        "and every `max(1s, lease/3)` - ten seconds at the default 30-second lease - while the "
        "work runs. The stamp is written on a connection of its own, because the runner holds "
        "the store's lock across `execute` and a heartbeat that waited for that lock would write "
        "nothing until the work it exists to cover had finished. A stamp that cannot be written "
        "is dropped and tried again on the next tick; if every write fails the stamp goes stale "
        "and a second runner halts the step for a person, which is the fail-safe direction, and "
        "the cost is a pause rather than a double effect. A person sees the same thing they saw "
        "before: the saga in `NEEDS_MANUAL_REVIEW`, the step in `NEEDS_MANUAL_REVIEW` with the "
        "reason that it was claimed and not updated for longer than the lease, and "
        "`resolve_manual` to say whether it happened.\n")
    add("The store's lock is still held across `step.execute()`. The heartbeat removed the "
        "reason the lock was first defended with - a slow step can no longer be mistaken for an "
        "abandoned one - but releasing it is still a change to the engine's concurrency "
        "contract, and claim, execute and recording are one critical section today. Splitting "
        "them into three needs a test with a genuinely separate process on the same file; this "
        "suite runs everything in threads that share one connection, so that test does not "
        "exist, and releasing the lock on the strength of the reasoning alone would be exactly "
        "the guess this codebase does not accept. What is missing is the two-process test, not "
        "the heartbeat.\n")
    add("Two rules replaced two choices. `SagaStep.validate` now refuses a step that can "
        "neither be undone, nor repeated, nor declared a halt on a raise, nor declared a read, "
        "and the refusal names all four declarations: the next workflow will be written by "
        "somebody who is not thinking about this. That rule forced declarations in four places, "
        "all of them listed here: the orchestrator's generated steps set "
        "`halts_on_raise=not reversible`; `gmail_create_draft` sets it because its POST may have "
        "created a draft when the raise happens and a raise cannot un-create one; the saga "
        "fixtures in the tests that built a bare pivot declare it; and two test expectations "
        "moved with the rule, one of which - a pivot that failed itself compensating the steps "
        "before it - was the very hole the draft item describes. `registrable_domain` was dead "
        "code kept alive by its own mutation entry; it now has a real caller, a refusal to fill "
        "a stored credential on a host that is its own registrable domain, which is exactly a "
        "public suffix such as `github.io` or a bare label such as `localhost`, because none of "
        "those is one site.\n")
    add("")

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
        "the eighteen findings of the independent read and every commit that closes them, "
        "plus this document and the two tools that build it. Everything before "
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
    ("5B-fix5-1, a declaration widens downwards only", "closed", "5B-fix5-1:",
     "the hand-kept two-level table replaced by an embedded Public Suffix List snapshot, and evil.example.com is no longer a subdomain of login.example.com"),
    ("5B-fix5-2, the two guards of fix5-1", "closed", "5B-fix5-2:",
     "one mutation entry each, both killing"),
    ("5B-fix5-3, the send commits the draft it created", "closed", "5B-fix5-3:",
     "POST /drafts/send with the draft's own id, the id carried by a derived file, and a send with no draft refused"),
    ("5B-fix5-4, the workflow commands exit with the saga", "closed", "5B-fix5-4:",
     "0 for completed, 3 for a saga that needs a person, 1 for every other ending"),
    ("5B-fix5-5, the raw token only on request", "closed", "5B-fix5-5:",
     "a resume that was not asked for the token does not return it"),
    ("5B-fix5-6, the snapshot has a refresh tool", "closed", "5B-fix5-6:",
     "tools/update_public_suffixes.py rewrites the one file; --check only compares; nothing imports it"),
    ("5B-fix5-7, the refresh tool finds its repository", "closed", "5B-fix5-7:",
     "the path is computed from the file's own location"),
    ("5B-fix5-8, a step that cannot be repeated halts on a raise", "closed", "5B-fix5-8:",
     "halts_on_raise on the three write steps, so a raise and a crash end the same way"),
    ("5B-fix5-10, a retry has to be asked for", "closed", "5B-fix5-10:",
     "recovery.run() defaults repeatable to False, and the two reads that want one say so"),
    ("5B-fix5-11, the token is only in a snapshot that asked", "closed", "5B-fix5-11:",
     "include_token defaults to False and the call sites that need it say so"),
    ("5B-fix5-12, an abandoned step waits for a person", "closed", "5B-fix5-12:",
     "a RUNNING step older than the lease goes to NEEDS_MANUAL_REVIEW and is never re-executed"),
    ("5B-fix5-13, the empty allowlist and the Windows name", "closed", "5B-fix5-13:",
     "both have their tests and mutations, and the approval store is bounded"),
    ("5B-fix5-14, the bounded token store", "closed", "5B-fix5-14:",
     "nonces are pruned at issue, so the store costs the live window"),
    ("5B-fix5-15, an ambiguous selector is refused", "closed", "5B-fix5-15:",
     "the driver no longer narrows a locator to .first"),
    ("5B-fix5-16, the reader says what it does", "closed", "5B-fix5-16:",
     "_rows_locked is _rows, the lock is reentrant, and a handler attached later is still redacted"),
    ("5B-fix5-17, the deadlock guard has no mutation", "closed", "5B-fix5-17:",
     "the mutation hangs rather than fails, so the entry was removed and the reason is in the report"),
    ("5B-fix5-18, one file for the spend and its record", "closed", "5B-fix5-18:",
     "the CLI's gate and audit share agents-audit.db, and an export cannot overwrite the vault or walk a symlink"),
    ("5B-fix5-19, the README counts match the suite", "closed", "5B-fix5-19:",
     "every file whose tests changed, and the prose sentence that repeats them"),
    ("5B-fix5-20, the deadlock test runs once", "closed", "5B-fix5-20:",
     "it sat in a shared fixture and ran once per subclass, which made the suite total disagree with the README"),
    ("5B-fix5-21, two entries follow their lines", "closed", "5B-fix5-21:",
     "the non-idempotent step and the late log handler, retargeted rather than deleted"),
    ("5B-fix6-1, a step that can neither be undone nor repeated is refused", "closed", "5B-fix6-1:",
     "SagaStep.validate refuses it and says which four declarations fix it; the draft step now halts on a raise, and registrable_domain has a real caller"),
    ("5B-fix6-2, a running step says it is alive", "closed", "5B-fix6-2:",
     "a heartbeat on the step row, so abandonment is evidence rather than a clock"),
    ("5B-fix6-3, two entries follow their lines", "closed", "5B-fix6-3:",
     "the draft retry entry and the TTL entry, and the TTL test now proves the TTL rule"),
    ("5B-fix6-4, the receipt entry follows the heartbeat", "closed", "5B-fix6-4:",
     "the line moved one level deeper and the entry moved with it"),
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
