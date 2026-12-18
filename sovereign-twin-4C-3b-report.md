# sovereign-twin: Phase 4C-3b, durable approvals and an audit log

Branch `feat/phase4-web-operator`, from `7c8bef2` (the commit 4C-3 closed at), described at `212890f`. 1 commit after the starting point, 26 tests, 31 mutations in the check. Every number in this document is read from the file it describes at build time.

## The commits

| Commit | What it did | Collected | Passed | Skipped |
| --- | --- | --- | --- | --- |
| `7c8bef2` | 4C-3 closed, which this pass starts from | 798 | 798 | 0 |
| `212890f` | the durable gate, the audit log, and 26 tests | 824 | 824 | 0 |

## The two runners on the final tree

```
python3 -m unittest discover -s tests -t . -q
Ran 824 tests in 115.682s
OK

python3 -m pytest -q
824 passed, 1 warning, 102 subtests passed in 107.89s (0:01:47)
```

## What 4C-3b adds, and what it deliberately does not

The report that closed 4C-3 named this gap in its own words: `BrowserPolicy` keeps `self._used` and `self._issued` as dictionaries in one process, so a restart forgets every issued approval and every consumed nonce. Two pieces close it, and both are in `core/approval.py` beside the four gates that were already there, which this pass does not change.

`DurableApprovalGate` writes an approval to SQLite bound to a SHA-256 digest of the action - the operation, the target and the path - so an approval granted for one action cannot be spent on another. It carries a TTL, and it is spent exactly once: the spend is a single conditional `UPDATE` that only matches an approved, unexpired, unconsumed row for that same digest, so two callers cannot spend one approval and a restart cannot resurrect a spent one. Every step is written to the audit log, refusals included.

`AuditLog` is append-only and hash-chained: each row stores the hash of the row before it and a hash over its own fields, so removing, reordering or editing a row breaks the chain, and `verify_chain()` says where. Every text field passes through `SecretRedactor` before it is hashed and before it is written, so a secret reaches neither the disk nor the hash.

Both tables carry `workflow_id` and `step_index` from the first day, so 4C-4 can build on them without a migration. Saga orchestration is 4C-4 and is not here: nothing in this commit coordinates more than one step.

## Every test 4C-3b added

| Test | Label | What it proves |
| --- | --- | --- |
| `test_deny_all_refuses_and_allow_all_allows` | contract pin | the three in-memory gates and the deny-by-default answer are unchanged by this pass |
| `test_allowlist_matches_key_and_purpose` | contract pin | the allowlist still matches on key and, when it has any, on purpose |
| `test_callback_gate_denies_when_the_callback_raises` | contract pin | a broken approver still denies rather than allowing |
| `test_require_raises_when_the_answer_is_no` | contract pin | `require()` still raises `ApprovalDenied` on a no |
| `test_an_approval_cannot_be_spent_on_another_action` | guard-proving | mutation 26 makes the digest independent of the action; an approval for one target or path is then spendable on another |
| `test_the_digest_is_over_the_action_and_nothing_else` | contract pin | the same action hashes the same twice, the digest is 64 hex characters, and a trailing space is a different action |
| `test_a_second_consume_is_refused` | guard-proving | mutation 27 spends without checking, and one approval is then good for every later call |
| `test_two_callers_cannot_spend_one_approval` | new-code guard | two gates on the same file: the first spend wins and the second is refused, because the check and the update are one statement |
| `test_an_approval_that_was_never_granted_cannot_be_spent` | new-code guard | issuing is not granting: a pending approval is refused |
| `test_granting_twice_is_refused` | new-code guard | a second yes on the same token is refused and recorded |
| `test_a_denied_approval_cannot_be_spent` | new-code guard | a denied approval is spent at the denial and cannot be used afterwards |
| `test_an_expired_approval_cannot_be_spent` | guard-proving | mutation 28 drops the expiry check and an approval outlives its TTL |
| `test_an_expired_approval_cannot_be_granted` | new-code guard | the TTL is enforced at the yes as well as at the spend |
| `test_the_boundary_is_the_expiry_not_a_guess` | contract pin | at exactly `expires_at` the approval is already gone: `<=`, not a half-second of grace |
| `test_an_approval_issued_before_a_restart_can_be_spent_after_it` | new-code guard | close and reopen the store: the approval is still there and still spendable, which is the whole point |
| `test_a_spent_approval_stays_spent_after_a_restart` | new-code guard | a restart cannot resurrect a spent approval, which is what the in-process dicts could not promise |
| `test_require_passes_only_with_a_granted_approval_for_that_request` | new-code guard | the `ApprovalGate` contract: the key name is the operation and the purpose is the target, and one approval serves one call |
| `test_every_decision_is_recorded_in_order` | contract pin | issue, grant, consume and a refusal are four entries, in order, with their decisions |
| `test_the_chain_verifies_and_starts_at_the_genesis_hash` | contract pin | a clean log verifies and its first entry chains from the genesis hash |
| `test_an_edited_entry_breaks_the_chain` | guard-proving | mutation 31 makes the verifier accept what it is shown; an edited row is then invisible |
| `test_a_deleted_entry_breaks_the_chain` | new-code guard | a removed row is caught by the sequence number before the hash is even recomputed |
| `test_a_rehashed_entry_still_breaks_the_link` | guard-proving | mutation 29 leaves the previous hash out of the hash input, so an edited row with a recomputed hash stops being detectable |
| `test_a_secret_never_reaches_the_disk_or_the_hash` | guard-proving | mutation 30 writes before redacting; the secret is then in the database file |
| `test_the_hash_is_over_the_redacted_text` | new-code guard | a clean log verifies with a redactor attached, which is only true if the hash was taken after redaction |
| `test_workflow_and_step_are_stored_on_the_approval_and_the_audit_entry` | new-code guard | both schemas carry `workflow_id` and `step_index` from the first day, and both are optional |
| `test_an_unknown_token_is_refused_without_raising` | new-code guard | an unknown token is a refusal, not an exception |

## The mutation check

All 31 entries, each one proving it ran its test on a clean copy before it applied the break:

```
OK       the origin guard reads the live page instead of the initial URL: ran 1, passes clean, fails when the guard is broken
OK       a pattern the linear engine refuses is compiled anyway: ran 1, passes clean, fails when the guard is broken
OK       the pattern byte cap is dropped: ran 1, passes clean, fails when the guard is broken
OK       the subject byte cap is dropped: ran 1, passes clean, fails when the guard is broken
OK       a missing engine falls back to the backtracking one: ran 1, passes clean, fails when the guard is broken
OK       the stream stops counting bytes: ran 1, passes clean, fails when the guard is broken
OK       the consent climb stops at the shadow boundary: ran 1, passes clean, fails when the guard is broken
OK       the click resolves the label in the top document: ran 1, passes clean, fails when the guard is broken
OK       the download stops forwarding the allowlist: ran 1, passes clean, fails when the guard is broken
OK       the stored-hint path skips the destructive label check: ran 1, passes clean, fails when the guard is broken
OK       the session restore forgets the guardrail: ran 1, passes clean, fails when the guard is broken
OK       a stored pagination hint is never consulted: ran 1, passes clean, fails when the guard is broken
OK       a Mach-O claim over unknown bytes is accepted: ran 1, passes clean, fails when the guard is broken
OK       the extension check forgets webp: ran 1, passes clean, fails when the guard is broken
OK       pagination accepts an https to http downgrade: ran 1, passes clean, fails when the guard is broken
OK       the driver stops passing the declared Content-Type: ran 1, passes clean, fails when the guard is broken
OK       the deep DOM truncation is not reported: ran 1, passes clean, fails when the guard is broken
OK       the consent negation loses the English forms: ran 1, passes clean, fails when the guard is broken
OK       a store from another schema is opened anyway: ran 1, passes clean, fails when the guard is broken
OK       the download's method is assumed to be GET: ran 1, passes clean, fails when the guard is broken
OK       the hop check compares every hop with the page, not with the hop before it: ran 1, passes clean, fails when the guard is broken
OK       an empty allowlist widens the configured one back to the denylist: ran 1, passes clean, fails when the guard is broken
OK       an IPv6 origin loses its brackets: ran 1, passes clean, fails when the guard is broken
OK       a success lifts a quarantine: ran 1, passes clean, fails when the guard is broken
OK       the redirect chain is not kept on the result: ran 1, passes clean, fails when the guard is broken
OK       an approval is not bound to the action it was granted for: ran 1, passes clean, fails when the guard is broken
OK       a spent approval can be spent again: ran 1, passes clean, fails when the guard is broken
OK       an expired approval is accepted: ran 1, passes clean, fails when the guard is broken
OK       the audit hash does not cover the entry before it: ran 1, passes clean, fails when the guard is broken
OK       the audit text is stored before it is redacted: ran 1, passes clean, fails when the guard is broken
OK       the chain verifier accepts what it is shown: ran 1, passes clean, fails when the guard is broken
```

## What is not proven here

The gate binds an action and spends it once; it does not decide who is allowed to say yes. `grant()` is the seam a person plugs into, exactly as `CallbackGate` was before it, and no caller in this repository grants an approval yet - the tests do. The audit log proves the chain it holds is intact; it cannot prove the file was never replaced wholesale, which is a question for whoever holds a copy of the head hash. And the store is SQLite in WAL mode with a busy timeout, so two processes are safe; it is not a distributed lock, and nothing here claims to be one.

## The diff

`git diff --stat 7c8bef2..212890f` - the commit 4C-3 closed at, to the point described. The report file's own row counts it as it stood in that tree.

```
README.md                 |   8 +-
 core/approval.py          | 372 +++++++++++++++++++++++++++++++++++++++++++++-
 tests/test_phase4c_03b.py | 298 +++++++++++++++++++++++++++++++++++++
 tools/verify_mutations.py |  61 ++++++++
 4 files changed, 734 insertions(+), 5 deletions(-)
```

