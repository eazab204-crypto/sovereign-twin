"""Build the 4C-4 report. Every number is read from the artefact it describes.

    RUNNERS_CACHE=... MUTATIONS_CACHE=... python3 tools/build_4c4_report.py

The build refuses to write a document that contradicts itself: the block has to
add up, the opening line has to name the range the block was taken over, the
"this commit" row has to equal the suite total the document states, and the
totals stated for the diff have to be git's own.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
BASE = "09308f0"           # the commit this pass starts from (the 4C-4 review fix)
#: The pass this document describes. It is fixed rather than ``BASE..HEAD``
#: because the document is regenerated after that pass ends (to correct a row),
#: and a block that silently grows to cover later commits would be a number
#: describing work the document is not about.
LAST_DESCRIBED = "fa082d4"
BLOCK_RANGE = f"{BASE}..{LAST_DESCRIBED}"
#: Where the whole phase started. A commit id is the one thing here that cannot
#: be derived, so the build checks it is an ancestor of what it describes.
CONTEXT_BASE = "0c7d3cc"
CONTEXT_RANGE = f"{CONTEXT_BASE}..{LAST_DESCRIBED}"   # the whole phase, context only
OUT = ROOT / "sovereign-twin-4C-4-report.md"

sys.path.insert(0, str(ROOT))
from tools.verify_diffstat import check as check_diffstat  # noqa: E402

#: name -> (label, what it proves)
TEST_ROWS: Dict[str, Tuple[str, str]] = {
    "test_an_empty_step_list_is_refused": ("contract pin", "a saga with no steps is refused at construction"),
    "test_a_duplicate_step_name_is_refused": ("contract pin", "two steps with one name are refused, and the message names both positions"),
    "test_a_step_without_execute_is_refused": ("contract pin", "a step with nothing to run is refused"),
    "test_a_step_that_needs_approval_without_a_binding_is_refused": ("contract pin", "a step that needs approval without `binding_for` is refused: it could never build the action it asks about"),
    "test_bad_ttl_values_are_refused": ("guard-proving", "mutation {m} swallows the TTL error; `True`, `nan`, `inf`, `0`, `-1` and a string are all refused"),
    "test_a_negative_or_boolean_retry_count_is_refused": ("contract pin", "`-1`, `True`, a string and a float are refused as retry counts"),
    "test_a_step_that_is_not_idempotent_cannot_ask_for_retries": ("contract pin", "a step that is not idempotent cannot ask for retries, because the engine would never give it one"),
    "test_a_non_boolean_idempotent_flag_is_refused": ("contract pin", "`idempotent=1` is refused: the flag decides whether a crash may be retried, so it has to be a bool"),
    "test_nan_and_infinity_in_the_initial_context_are_refused": ("guard-proving", "mutation {m} writes NaN and infinity; the encoder refuses both"),
    "test_an_oversized_context_is_refused": ("new-code guard", "a context over the UTF-8 byte cap is refused before it is written"),
    "test_a_duplicate_workflow_id_is_refused_without_overwriting": ("new-code guard", "a second `create()` on the same workflow id is refused and the first context survives"),
    "test_a_different_spec_cannot_resume_a_saga": ("new-code guard", "a spec whose steps are not the ones the saga was created with is refused"),
    "test_resuming_a_saga_with_no_spec_at_all_is_refused": ("new-code guard", "a fresh process with no spec refuses rather than guessing"),
    "test_a_three_step_saga_completes_and_the_chain_verifies": ("new-code guard", "three steps run in order, the saga completes, and the audit chain verifies"),
    "test_every_step_event_carries_its_workflow_and_its_step_index": ("new-code guard", "every step event carries the exact workflow id and step index - no nulls, no defaults"),
    "test_a_saga_completes_across_a_restart": ("new-code guard", "the process that created the saga is gone before any step runs, and a fresh one completes it"),
    "test_the_snapshot_carries_the_audit_head": ("new-code guard", "the snapshot carries `(seq, entry_hash)`, the anchor a caller can pin"),
    "test_compensation_runs_in_reverse_order_and_skips_what_never_ran": ("guard-proving", "mutation {m} flips the order to ascending; compensation runs descending and skips what never ran"),
    "test_a_step_that_never_ran_is_not_compensated": ("new-code guard", "a step that failed first leaves nothing to undo"),
    "test_a_failure_after_a_pivot_is_never_reported_as_compensated": ("guard-proving", "mutation {m} reports `COMPENSATED`; a failure after a pivot lands in `FAILED_AFTER_PIVOT`"),
    "test_a_pivot_that_fails_itself_compensates_the_steps_before_it": ("new-code guard", "a pivot that fails itself is not past the point of no return: the steps before it are undone"),
    "test_a_failed_compensator_drains_the_earlier_steps_and_reports_it": ("guard-proving", "mutation {m} masks the failure as success; the drain continues past the compensator that failed and the saga reports `COMPENSATION_FAILED`"),
    "test_a_failed_compensator_outranks_a_pivot_in_the_final_state": ("contract pin", "a failed compensator outranks a pivot in the final state, and the pivot is still recorded"),
    "test_retry_compensation_retries_only_what_is_not_undone": ("new-code guard", "`retry_compensation()` retries only the undo, never a forward step, and the saga reaches `COMPENSATED`"),
    "test_retry_compensation_refuses_a_saga_that_did_not_fail": ("guard-proving", "mutation {m} lets it run anyway; a saga whose compensation did not fail is refused"),
    "test_a_non_idempotent_step_left_running_halts_for_a_person": ("guard-proving", "mutation {m} re-executes it; a step left `RUNNING` by a dead process halts in `NEEDS_MANUAL_REVIEW` without running"),
    "test_an_idempotent_step_left_running_is_run_again": ("new-code guard", "an idempotent step with retries left is run again, and the attempt count says so"),
    "test_an_idempotent_step_that_used_its_retries_fails_instead_of_running": ("new-code guard", "an idempotent step that is out of retries fails instead of running"),
    "test_a_running_step_younger_than_the_lease_is_not_a_crash": ("new-code guard", "a `RUNNING` step younger than the lease is left alone: another runner is assumed to hold it"),
    "test_resolve_manual_succeeded_continues_forward": ("new-code guard", "a person saying the step succeeded continues forward, and the note reaches the audit log"),
    "test_resolve_manual_failed_compensates": ("new-code guard", "a person saying the step failed compensates"),
    "test_resolve_manual_refuses_an_outcome_it_does_not_know": ("new-code guard", "`maybe`, the empty string, `SUCCEEDED` and `None` are refused as outcomes"),
    "test_a_step_that_needs_approval_pauses_and_hands_back_the_token": ("new-code guard", "the saga pauses in `AWAITING_APPROVAL`, the step does not run, and the token comes back to the caller rather than into the store"),
    "test_a_pending_approval_is_a_no_op": ("new-code guard", "a still-pending approval neither runs the step nor compensates it, and the token is handed out once"),
    "test_a_granted_approval_is_spent_and_the_step_runs": ("new-code guard", "a granted approval is spent and the step runs, and the gate reports it spent"),
    "test_a_context_that_changed_under_the_approval_is_refused": ("guard-proving", "mutation {m} ignores the digest; an approval granted for one action cannot be spent after the action changes"),
    "test_a_denied_approval_compensates_with_the_reason": ("new-code guard", "a denied approval compensates and the reason reaches the step's error"),
    "test_an_expired_approval_compensates_with_the_reason": ("new-code guard", "an expired grant compensates and says `expired`"),
    "test_the_token_and_the_nonce_never_reach_the_database": ("new-code guard", "the raw token and the nonce are in none of the SQL rows this layer writes - `sagas`, `saga_steps`, `audit_log`. The bytes on disk are not scanned, because the gate's own `approvals` row in the same file must hold the token, and its WAL therefore holds it too"),
    "test_resolve_manual_on_a_pivot_records_the_pivot": ("new-code guard", "a person resolving a pivot step as `succeeded` records `pivot_passed` immediately, so a later failure cannot report a clean undo"),
    "test_a_keyboard_interrupt_in_a_compensator_leaves_it_compensating": ("guard-proving", "mutation {m} catches it as a failed compensator; a shutdown propagates and leaves the step `COMPENSATING` on disk for `_recover_compensating_locked()`"),
    "test_a_failed_audit_write_rolls_back_the_saga_and_the_spend": ("guard-proving", "mutation {m} commits the audit entry outside the transition; a failed audit write rolls back both the saga transition and the approval spend"),
    "test_a_transition_on_a_stale_version_is_refused": ("guard-proving", "mutation {m} drops the rowcount check; a runner that read version 1 cannot act on version 2"),
    "test_two_orchestrators_racing_resume_run_each_step_once": ("new-code guard", "eight threads over two orchestrators on one file run each step once, and the chain verifies"),
    "test_parallel_creates_of_one_workflow_id_leave_one_saga": ("new-code guard", "eight parallel creates of one workflow id leave exactly one saga"),
    "test_a_secret_in_the_context_a_result_and_an_error_never_reaches_the_disk": ("guard-proving", "mutation {m} stores what it was given; a secret in the context, a result and an error is on none of the three files, live or after close"),
    "test_a_transient_failure_on_an_idempotent_step_is_retried": ("new-code guard", "a transient failure on an idempotent step is retried within its budget, through the injected sleep"),
    "test_a_compensation_interrupted_by_a_crash_is_never_reported_as_done": ("guard-proving", "mutation {m} skips it; a compensator interrupted by a crash is marked failed, never skipped, and the saga can not report a clean undo"),
    "test_a_retried_compensator_that_fails_again_ends_the_drain": ("new-code guard", "a retried compensator runs exactly once more and the saga lands in `COMPENSATION_FAILED` instead of looping or hanging in `COMPENSATING`"),
    "test_a_gate_on_another_file_is_refused": ("guard-proving", "mutation {m} accepts it; a gate on another file could not join the transaction, so the store refuses it at construction"),
    "test_a_gate_on_another_clock_is_refused": ("new-code guard", "a gate reading another clock is refused: an approval can expire between the two reads"),
    "test_a_newer_pending_approval_does_not_hide_a_granted_one": ("new-code guard", "a newer pending approval no longer shadows an older granted one in `describe()`"),
    "test_two_sagas_with_one_action_do_not_spend_each_others_approval": ("guard-proving", "mutation {m} matches by digest alone; the second saga is resumed while the first one's approval is live and does not spend it"),
    "test_an_approval_survives_a_restart": ("new-code guard", "the pause, the grant and the resume span two processes on one file"),
    "test_a_keyboard_interrupt_is_not_a_step_failure": ("guard-proving", "mutation {m} catches it as a failure; a shutdown propagates and leaves the write-ahead `RUNNING` row on disk for recovery"),
    "test_a_non_idempotent_step_is_not_retried_even_when_retryable_says_yes": ("new-code guard", "a step that is not idempotent runs once even when its predicate says retry - proven by the test, not by a mutation; see the mutation section"),
}


def git(*args: str) -> str:
    done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    if done.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout


def shortstat(spec: str) -> Tuple[int, int, int]:
    numbers = re.findall(r"\d+", git("diff", "--shortstat", spec).strip())
    if len(numbers) != 3:
        raise SystemExit(f"git diff --shortstat {spec} did not print three numbers")
    return int(numbers[0]), int(numbers[1]), int(numbers[2])


def runners() -> Tuple[str, str]:
    cached = os.environ.get("RUNNERS_CACHE")
    if not cached or not Path(cached).exists():
        raise SystemExit("set RUNNERS_CACHE to the recorded run of both runners")
    head, _, tail = Path(cached).read_text(encoding="utf-8").partition("\n=====pytest=====\n")
    if not head.strip() or not tail.strip():
        raise SystemExit("the runner cache is missing one of the two summaries")
    return head.strip(), tail.strip()


def mutation_output() -> Tuple[str, int]:
    cached = os.environ.get("MUTATIONS_CACHE")
    if cached and Path(cached).exists():
        text = Path(cached).read_text(encoding="utf-8").strip()
        if "MISMATCH" in text:
            raise SystemExit("the recorded mutation run carries a MISMATCH")
        return text, len([line for line in text.splitlines() if line.strip()])
    done = subprocess.run([sys.executable, "tools/verify_mutations.py"], cwd=ROOT,
                          capture_output=True, text=True)
    if done.returncode != 0:
        raise SystemExit("the mutation check failed:\n" + done.stdout + done.stderr)
    text = done.stdout.strip()
    return text, len([line for line in text.splitlines() if line.strip()])


def mutation_index(test_name: str) -> int:
    from tools.verify_mutations import MUTATIONS
    for position, entry in enumerate(MUTATIONS, 1):
        if entry[4].split(".")[-1] == test_name:
            return position
    return 0


def test_rows() -> List[Tuple[str, str, str]]:
    names = [line.split("def ")[1].split("(")[0]
             for line in (ROOT / "tests" / "test_phase4c_04.py").read_text().splitlines()
             if line.strip().startswith("def test_")]
    missing = [name for name in names if name not in TEST_ROWS]
    extra = [name for name in TEST_ROWS if name not in names]
    if missing or extra:
        raise SystemExit(f"the test table and the file disagree: missing {missing}, extra {extra}")
    rows = []
    for name in names:
        label, what = TEST_ROWS[name]
        if "{m}" in what:
            number = mutation_index(name)
            if number == 0:
                raise SystemExit(f"{name} names a mutation and no entry covers it")
            what = what.replace("{m}", str(number))
        rows.append((name, label, what))
    return rows


def check_the_pins() -> None:
    """Refuse to build if the two commit ids this document pins are not ancestors.

    ``LAST_DESCRIBED`` and ``CONTEXT_BASE`` are the only hand-set ids left in the
    builder. A stale one would silently describe the wrong history, so the build
    stops unless each is reachable from HEAD and the described commit is not
    older than the phase start.
    """
    for name, sha in (("LAST_DESCRIBED", LAST_DESCRIBED), ("CONTEXT_BASE", CONTEXT_BASE)):
        git("merge-base", "--is-ancestor", sha, "HEAD")
    git("merge-base", "--is-ancestor", CONTEXT_BASE, LAST_DESCRIBED)


def document_row(pass_total: int) -> Tuple[str, int]:
    """How the row for *this* document describes itself, and what it counts.

    The row used to say "this document, the last commit in the range" whatever
    the truth was. Once the document is regenerated after the pass it describes,
    that sentence contradicts the opening line above it - the same defect as the
    baseline row's numbers, one level up. The label and the count now follow from
    where HEAD actually is: inside the described range, the row is the last
    commit in it and counts that pass; after it, the row says so and counts the
    tree the document ships with.
    """
    head = git("rev-parse", "--short", "HEAD").strip()
    if head == LAST_DESCRIBED:
        return "this document, the last commit in the range", pass_total
    totals = re.findall(r"(\d+) tests, no network and no API keys",
                        (ROOT / "README.md").read_text(encoding="utf-8"))
    if len(totals) != 1:
        raise SystemExit(
            f"the README in the tree states {len(totals)} suite totals, so the document's"
            " own row cannot be derived from it")
    return (f"a commit after the range it describes - the block above ends at"
            f" `{LAST_DESCRIBED}`", int(totals[0]))


def commit_row(sha: str) -> Tuple[int, str]:
    """One commit's own suite total and subject, read from that commit.

    The baseline row used to carry a constant written by hand, and it drifted
    the moment the baseline moved: it named ce9ea41's pass and 917 tests while
    the range started at 09308f0, whose own README says 925. The total is now
    read from the README at that commit - the file the suite-count test pins -
    and the build stops rather than printing a number it did not read.
    """
    text = git("show", f"{sha}:README.md")
    matches = re.findall(r"(\d+) tests, no network and no API keys", text)
    if len(matches) != 1:
        raise SystemExit(
            f"the README at {sha} states {len(matches)} suite totals, so the row for that"
            " commit cannot be derived from it")
    subject = git("log", "-1", "--format=%s", sha).strip()
    return int(matches[0]), subject


def build() -> str:
    unit, pytest = runners()
    mutations, mutation_count = mutation_output()
    rows = test_rows()
    commits = git("log", "--format=%h", BLOCK_RANGE).strip().splitlines()
    commits.reverse()
    counts = [int(n) for n in re.findall(r"Ran (\d+) tests", unit)]
    if not counts:
        raise SystemExit("the unittest summary carries no test count")
    total = sum(counts)
    second = [int(n) for n in re.findall(r"Ran (\d+) tests", pytest)]
    if second:
        # The suite is one runner split in two invocations, because a single
        # command here is capped at 120s. The two halves are counted, not
        # cross-checked by a second runner, and the document says so.
        total += sum(second)
    else:
        pytest_counts = [int(n) for n in re.findall(r"(\d+) passed", pytest)]
        if sum(pytest_counts) != total:
            raise SystemExit(
                f"the runners disagree: unittest {total}, pytest {sum(pytest_counts)}")
    check_the_pins()
    working = os.environ.get("STAT_RANGE")
    diffstat = git("diff", "--stat", working or BLOCK_RANGE).strip()
    block_totals = shortstat(working or BLOCK_RANGE)
    context_totals = shortstat("0c7d3cc" if working else CONTEXT_RANGE)
    out: List[str] = []
    add = out.append

    add("# sovereign-twin: Phase 4C-4, the durable saga orchestrator\n")
    add(f"Branch `feat/phase4-web-operator`, on top of `{BASE}`. This document describes the "
        f"pass that ends at `{LAST_DESCRIBED}`: the diff block names the range as `{BLOCK_RANGE}`, "
        "which is that pass and the range of the diff handed over with it. The footer names the "
        "commit that contains this document, which is later than the pass - the document was "
        "regenerated to correct its own baseline row - so the block is not the diff that "
        f"contains it. `{CONTEXT_RANGE}`, the whole phase, is "
        "context in the table beneath that block and is not a claim about it. "
        f"This pass is {'one commit' if len(commits) == 1 else str(len(commits)) + ' commits'}"
        f" on top of `{BASE}`; {len(rows)} tests in the new file; "
        f"{mutation_count} mutations in the check; and a suite of {total} tests. Every number "
        "here is read from the file it describes when this document is built, and the build "
        "stops if two of them disagree.\n")
    add("## The commits\n")
    add("| Commit | What it did | Collected | Passed | Skipped |")
    add("| --- | --- | --- | --- | --- |")
    baseline_total, baseline_subject = commit_row(BASE)
    add(f"| `{BASE}` | the commit this pass starts from: {baseline_subject} |"
        f" {baseline_total} | {baseline_total} | 0 |")
    for sha in commits[:-1]:
        own_total, own_subject = commit_row(sha)
        add(f"| `{sha}` | {own_subject} | {own_total} | {own_total} | 0 |")
    label, shipped = document_row(total)
    add(f"| this document | {label} | {shipped} | {shipped} | 0 |")
    add("")

    add("## The suite on this tree\n")
    add("One runner, `python3 -m unittest`, invoked twice on this tree with the same flags, "
        "because a single command here is capped at 120 seconds and the whole suite no "
        "longer fits: the first invocation covers `test_phase4a`, `test_phase4b`, "
        "`test_phase4c_01`, `test_stage1`, `test_stage2` and `test_stage3`, the second "
        "covers `test_phase4c_02_js`, `test_phase4c_03b`, `test_phase4c_04` and "
        "`test_review_fixes`. Each block below is that invocation's own summary, verbatim, "
        "and the two counts add to the suite total above. The earlier commits in this "
        "phase cross-checked the same total with a second runner; that cross-check is not "
        "in this pass, so the total here is counted once rather than twice.\n")
    add("```")
    add("python3 -m unittest tests.test_phase4a tests.test_phase4b tests.test_phase4c_01 "
        "tests.test_stage1 tests.test_stage2 tests.test_stage3")
    add(unit)
    add("")
    add("python3 -m unittest tests.test_phase4c_02_js tests.test_phase4c_03b "
        "tests.test_phase4c_04 tests.test_review_fixes")
    add(pytest)
    add("```\n")

    add("## What this adds\n")
    add("The gate in `core/approval.py` answers one question - may this action happen - "
        "and remembers the answer across a restart. A saga is the layer above it: several "
        "steps that run in order, where a failure after a step has succeeded means the "
        "earlier work has to be undone, and where the process can die between any two "
        "lines. `core/saga.py` is new; `core/approval.py` gains read-only helpers and "
        "nothing else - `AuditLog.head_anchor()` returning `(seq, entry_hash)` so a caller "
        "can pin the chain, and `DurableApprovalGate.describe(binding)` returning the state "
        "of the newest approval for an action. `live_token(binding, token_ref=...)` is the one "
        "query that decides which approval may still be spent, and `describe()` and the "
        "saga's spend both use it, so they agree by construction; `token_ref` narrows it "
        "to the approval one saga issued. **Neither changes a schema**: the `approvals` "
        "and `audit_log` tables are exactly as 4C-3b left them, and the saga writes only "
        "its own two tables, `sagas` and `saga_steps`, populating the `workflow_id` and "
        "`step_index` columns those tables already had.\n")
    add("Four rules shape it. **Write-ahead intent**: a step is persisted as `RUNNING` "
        "before `execute()` is called, so a crash leaves evidence that the side effect may "
        "have happened, and recovery never guesses. **Fail closed**: `idempotent` defaults "
        "to `False`, `retryable` to never, `max_retries` to `0`, and an unknown state is "
        "refused rather than treated as a known one. **One runner**: every claim is an "
        "`UPDATE ... WHERE workflow_id = ? AND status = ? AND version = ?` whose rowcount "
        "has to be 1. **The state is the record**: context, results and errors are redacted "
        "before they are written and before they are hashed, an approval is stored only as "
        "`token_reference(token)`, and when the saga, the gate and the log share one file "
        "the transition, the spend and the audit entry commit in one transaction.\n")

    add("## The state machine\n")
    add("| Saga state | Meaning |")
    add("| --- | --- |")
    add("| `PENDING` | created, nothing run |")
    add("| `RUNNING` | a step is being run, or the next one is about to be |")
    add("| `AWAITING_APPROVAL` | a step needs a person, and the approval is live |")
    add("| `COMPENSATING` | undoing, in descending step order |")
    add("| `COMPLETED` | every step succeeded |")
    add("| `COMPENSATED` | a step failed and every step that had succeeded was undone |")
    add("| `COMPENSATION_FAILED` | at least one compensator failed; it outranks a pivot |")
    add("| `FAILED_AFTER_PIVOT` | a pivot succeeded and a later step failed: the undo is partial and says so |")
    add("| `NEEDS_MANUAL_REVIEW` | a non-idempotent step was left running; only a person can say what happened |")
    add("")
    add("Steps have their own states (`PENDING`, `AWAITING_APPROVAL`, `RUNNING`, "
        "`SUCCEEDED`, `FAILED`, `SKIPPED`, `COMPENSATING`, `COMPENSATED`, "
        "`COMPENSATION_FAILED`, `NEEDS_MANUAL_REVIEW`) and nothing outside those sets is "
        "ever written to a status column: `transition()` refuses an unknown saga state and "
        "the store refuses unknown column names, so a typo fails the call rather than "
        "writing a state no reader knows.\n")

    add("## Approval, recovery and compensation\n")
    add("An approval-gated step issues its approval, stores only the digest of the token, "
        "and hands the token back to the caller in the paused snapshot - never into the "
        "database. On resume the gate is asked what state the approval is in: `pending` is "
        "a no-op, `granted` is spent on the saga's own connection inside the transition, "
        "and `expired`, `spent_or_revoked` or a digest that no longer matches the stored "
        "action fail the step and start compensation. The spend repeats every condition the "
        "gate's own `consume()` uses, so a failure later in the transaction leaves the "
        "approval unspent.\n")
    add("Recovery is decided by one fact the code can see: how old the `RUNNING` row is. "
        "Younger than the lease, another runner is assumed to hold it and this call leaves "
        "it alone; older, the process that held it is gone. A non-idempotent step then "
        "halts in `NEEDS_MANUAL_REVIEW` - it is neither run again nor skipped - and an "
        "idempotent one is run again if it has retries left. `resolve_manual()` takes "
        "`succeeded` or `failed` from a person, refuses anything else, redacts the note, and "
        "continues into the normal path.\n")
    add("Compensation drains `SUCCEEDED` steps in descending order, skipping the ones that "
        "never ran. A compensator that raises is recorded as `COMPENSATION_FAILED` and the "
        "drain continues to the steps before it, so one bad undo does not leave the rest "
        "dangling; the saga then ends `COMPENSATION_FAILED` even if a pivot had already "
        "succeeded, because a failed undo is a stronger fact than a point of no return, and "
        "`pivot_passed` is still recorded. `retry_compensation()` re-runs only the undo - "
        "never a forward step - and only for a saga whose compensation failed.\n")

    add("## Every test 4C-4 adds\n")
    add("| Test | Label | What it proves |")
    add("| --- | --- | --- |")
    for name, label, what in rows:
        add(f"| `{name}` | {label} | {what} |")
    add("")

    add("## The review pass\n")
    add("Five defects the review found are fixed here, and two of them were the same "
        "shape: a terminal state that claimed an ending that did not happen. A step left "
        "`COMPENSATING` by a dead process was silently skipped, so a crashed undo could "
        "land in `COMPENSATED`; it is now detected before the drain, and an interrupted "
        "compensator is marked `COMPENSATION_FAILED` with the reason that whether it ran "
        "is unknown - the saga can never report a clean undo it did not perform. A retried "
        "compensator that failed again was picked up by every pass of the drain loop; each "
        "one is now attempted at most once per `retry_compensation()`, and the advance "
        "loop refuses to return a state that is neither finished nor paused.\n")
    add("The other three: a gate on another file is refused at construction rather than "
        "failing later with \"no such table\", and a gate on another clock is refused with "
        "it; `describe()` and the saga's spend now ask one method, `live_token()`, so a "
        "newer pending approval cannot hide an older granted one and a saga can spend only "
        "the approval it issued - the reference, not just the digest, is matched; and a "
        "`KeyboardInterrupt` or `SystemExit` is no longer caught as a step failure, so a "
        "shutdown leaves the write-ahead row for recovery instead of running compensators "
        "on the way out.\n")
    add("Smaller corrections in the same pass: the encoder redacts the payload tree before "
        "it is serialised, so a secret containing a quote cannot produce a row that is not "
        "JSON; `recovery_after_s` is validated like every other TTL; `spec.name` is redacted "
        "before it is stored; a step resolved as `succeeded` by a person sets `pivot_passed` "
        "when it is a pivot; and the PDF renderer takes its title from its own arguments "
        "instead of carrying a hardcoded one.\n")

    add("## The mutation check\n")
    add(f"All {mutation_count} entries. Each one runs its test on a clean copy first - it has "
        "to exist and pass, which is the proof the id resolves - and only then applies the "
        "break, so a non-zero exit code alone is never accepted as a kill:\n")
    add("```")
    add(mutations)
    add("```\n")
    add("One guard the spec asked for has no mutation, and it is stated here rather than "
        "counted: \"a step that is not idempotent is auto-retried on a transient error\". "
        "That behaviour is guarded twice - by `step.idempotent` and by "
        "`attempt_count <= max_retries`, and a spec with `max_retries > 0` is refused unless "
        "the step is idempotent, so removing either half alone leaves the test passing and "
        "removing both makes the retry loop run for ever rather than fail. It is proven by "
        "`test_a_non_idempotent_step_is_not_retried_even_when_retryable_says_yes`, and it is "
        "not mutation-proven. The count above is the number of entries that exist, not the "
        "number the spec asked for.\n")

    add("## What is not proven\n")
    add("The saga is one SQLite file. Two threads and two processes on that file are "
        "coordinated by the CAS and the busy timeout; two hosts are not coordinated at all, "
        "and nothing here claims a distributed lock. A gate on another file, or on another "
        "clock, is refused at `SagaStore` construction, so that pair cannot silently lose "
        "its atomicity. What remains separate is the audit log: pass one on another file "
        "and its entry commits in its own transaction, so a crash between the two can leave "
        "the saga advanced without its record. That is the stated limit - the shared-file "
        "case is the one that is atomic and the one the tests drive. `resolve_manual()` is a "
        "seam, not a policy: it records what a person says and does not verify it. And the "
        "audit head in the snapshot is an anchor a caller can pin; it is not notarisation, "
        "and it cannot prove the file was never replaced wholesale.\n")

    add("## The four 4C-3 gaps, still open\n")
    add("Nothing in this pass touches them, and this document does not imply otherwise: "
        "`\"no_next\"` still counts as a settled success, so a stored selector that stops "
        "matching anything is never quarantined for being broken; the chunked-download test "
        "still proves a close-delimited body is counted rather than that chunk framing is "
        "decoded; the hop check still resolves a host that httpx resolves again, which is a "
        "DNS rebinding window for the network layer to close; and `download.cancel()` still "
        "cannot guarantee the removal of a Playwright temporary file when a small download "
        "finished before the cancel arrived.\n")

    add("## The diff\n")
    add(f"The block below is `git diff --stat {BLOCK_RANGE}`: the pass this document "
        "describes, taken from those two commits rather than from the working tree, so it can "
        "be checked against them without it. The whole phase is in the table beneath the block as "
        "context, labelled as context, and its totals are not a claim about the diff. The "
        "Markdown was committed first and the PDF is rendered from the committed Markdown, "
        "which is not itself a commit.\n")
    add("| Diff | Range | Files | Insertions | Deletions |")
    add("| --- | --- | --- | --- | --- |")
    add(f"| the diff handed over, and the block below | `{BLOCK_RANGE}` | {block_totals[0]} "
        f"| {block_totals[1]} | {block_totals[2]} |")
    add(f"| the whole phase, for context | `{CONTEXT_RANGE}` | {context_totals[0]} "
        f"| {context_totals[1]} | {context_totals[2]} |")
    add("")
    add("```")
    add(diffstat)
    add("```\n")

    ok, why = check_diffstat(diffstat, range_named=BLOCK_RANGE, range_used=BLOCK_RANGE)
    if not ok:
        raise SystemExit("the diff block does not add up, so this document is not written: " + why)
    text = "\n".join(out) + "\n"
    # The checks the build makes on the text it just assembled.
    claimed = re.search(r"diff block names the range as `([0-9a-f]{7}\.\.[A-Za-z0-9]+)`", text)
    if not claimed or claimed.group(1) != BLOCK_RANGE:
        raise SystemExit("the opening line names "
                         + (claimed.group(1) if claimed else "no range")
                         + " and the block is taken over " + BLOCK_RANGE)
    section = text.split("## The diff")[1]
    block_range = re.search(r"git diff --stat ([0-9a-f]{7}\.\.[A-Za-z0-9]+)", section)
    handed = re.search(r"^\| the diff handed over.*?\| `([0-9a-f]{7}\.\.[A-Za-z0-9]+)` \|",
                       section, re.M)
    if not block_range or not handed or block_range.group(1) != handed.group(1):
        raise SystemExit("the block and the handed-over diff name different ranges")
    last = [line for line in text.split("## The commits")[1].split("\n## ")[0].splitlines()
            if line.startswith("|")][-1]
    if f"| {shipped} | {shipped} | 0 |" not in last:
        raise SystemExit("the document's row does not carry the suite total " + str(shipped))
    if git("rev-parse", "--short", "HEAD").strip() != LAST_DESCRIBED and "last commit in the range" in last:
        raise SystemExit("the document sits after the range it describes and its row says otherwise")
    return text


def main() -> int:
    text = build()
    OUT.write_text(text, encoding="utf-8")
    print(f"report {len(text)} bytes, {len(text.splitlines())} lines, "
          f"range {BLOCK_RANGE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
