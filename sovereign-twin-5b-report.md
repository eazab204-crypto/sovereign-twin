# sovereign-twin: Phase 5B, the second wave of teams

Branch `feat/phase5b-teams`, on top of `b103cfb` (the Phase 5A report tip, left as it shipped). This document covers 62 commits and this report, 1429 tests, 320 mutations, and the diff block below, which is `git diff --stat b103cfb..6abb67d`. Every number is read from the artefact it describes when this document is built, and the build stops if two of them disagree.

## What this phase was for

Phase 5A put five specialists on the Phase 4 runtime. Phase 5B adds the four teams that phase left out, education, office, marketing and business, plus the handoff that lets one team's output be another team's input, and it closes the last five review findings against 5A. Every team runs inside the same state lock, audit chain, approval gate and redactor rather than beside them, and every team's root is a directory somebody passed in. The item list below says what landed and what did not.

## The items

| Item | State | Commit | What the state means |
| --- | --- | --- | --- |
| 5A-fix5-1, the manifest's schema check | closed | `b7e065c` | enum types compared by type, an unconstrained producer refused, optional shared properties followed |
| 5A-fix5-2, a refused receipt is recorded | closed | `414cfb7` | a critical deny record whenever a receipt fails its own contract |
| 5A-fix5-3, five small holes | closed | `ba41d93` | two stale docstrings, allowed_domains, whitespace in a GitHub path, digests streamed in 64 KB blocks, bool budgets |
| 5B-0, the shared machinery and the named roots | closed | `536f14e` | one writer, one reader, one decimal parser, one resolver; a root is a directory somebody named |
| 5B-1, education | closed | `16fe6c3` | study plans, quizzes, decks and an SM-2 schedule that has a floor |
| 5B-2, office | closed | `12cd788` | inspect, draft, table transform and a conversion that says which binary is missing |
| 5B-3, marketing and the handoff | closed | `3e88cba` | briefs, UTM links, calendars, a linter, and a handoff typed into comms' own input schema |
| 5B-4, business | closed | `03ff959` | margin, break-even, cashflow, invoice check and ledger reconciliation, all in Decimal |
| 5B-5, the CLI and the roots | closed | `4941a6c` | four `--<team>-root` flags, Wave-2 discovery, and one operation table per team |
| 5B-6, the tests that found the handoff defect | closed | `b202b98` | the step after a handoff now receives it, and the handoff refuses what its own enum does not name |
| 5B-7, the Phase 5B guards | closed | `2e49b3d` | twenty-five mutations, two of which found a test that did not prove its own name |
| 5B-8, one refusal path per rule | closed | `e1d5714` | three guards that had a second check beside them, merged so a mutation on the guard kills |
| 5B-fix1-1, a null cash flow and files nobody read whole | closed | `c0eec97` | the schema can carry a null, a burn that rounds away still has a runway, and every team refuses a file over the cap |
| 5B-fix1-2, a plan that adds up | closed | `2a3a27e` | a topic's quarter-hour slots are divided across its days, and a quiz keeps its choice text |
| 5B-fix1-3, a table read as written and a body that arrives | closed | `cceac50` | duplicate headers refused, header-only files keep their columns, the cap applies after filter and sort, and a GitHub post carries its body |
| 5B-fix1-4, the shared writer and the ledger | closed | `08273c6` | an absolute or climbing path refused before disk, symlink components checked, a deck that round-trips, an anchored currency |
| 5B-fix1-5, five mutation entries follow their lines | closed | `-` | four entries in `587aac4` and the fifth in `4c93990`; each names the new line and still kills |
| 5B-fix2-1, one table reader | closed | `c0e5fc6` | business reads its CSV the way office does: duplicate header and unnamed extra field refused, and a 120 KB ASCII file is whole |
| 5B-fix2-2, only a completed step is carried | closed | `4ec0e2a` | a failed step leaves nothing for the next one, and the stored taint keeps what the step was handed |
| 5B-fix2-3, a deck reads every format it writes | closed | `4cfda0f` | .json, .csv, .tsv and .md each have their own import, and a budget under one slot is refused |
| 5B-fix2-4, a loss, a channel limit and a root | closed | `54e199d` | no tax credit on a loss, channel limits matched without case, and one named-root rule for the context and the bridge |
| 5B-fix2-5, cash flow through the bridge | closed | `6419d4a` | the positive and the negative case run through the dispatch and the receipt, not only through validate_output |
| 5B-fix3-1, a kill is the entry's own test | closed | `a0894bd` | a FAIL naming another test, and a tree that no longer loads, are both MISMATCH |
| 5B-fix3-2, a kill that leaves the tree unloadable | closed | `893981d` | an import failure is a MISMATCH whatever it names |
| 5B-fix3-3, the report says what the harness measures | closed | `e35b0ba` | the kill label, the two kinds of kill, and the range the block covers |
| 5B-fix3-4, the two kinds of kill fit the page | closed | `9e8f317` | a shorter label so the line does not clip the right margin |
| 5B-fix4-1, a crash is not a kill and a date is a date | closed | `29f9f31` | a `<module>` frame refused, a non-unique `old` refused, the ledger compares dates, the deck delimiter follows the suffix, four entries widened, and the environment note printed |
| 5B-fix4-2, the last two entries name one site each | closed | `ec23dd5` | the dot-root entry and the unrooted-plugin entry widened until each kills |
| 5B-fix5-1, a declaration widens downwards only | closed | `906105e` | the hand-kept two-level table replaced by an embedded Public Suffix List snapshot, and evil.example.com is no longer a subdomain of login.example.com |
| 5B-fix5-2, the two guards of fix5-1 | closed | `43fdd28` | one mutation entry each, both killing |
| 5B-fix5-3, the send commits the draft it created | closed | `26bbaa6` | POST /drafts/send with the draft's own id, the id carried by a derived file, and a send with no draft refused |
| 5B-fix5-4, the workflow commands exit with the saga | closed | `5f5bf1f` | 0 for completed, 3 for a saga that needs a person, 1 for every other ending |
| 5B-fix5-5, the raw token only on request | closed | `efff19a` | a resume that was not asked for the token does not return it |
| 5B-fix5-6, the snapshot has a refresh tool | closed | `f8df3d4` | tools/update_public_suffixes.py rewrites the one file; --check only compares; nothing imports it |
| 5B-fix5-7, the refresh tool finds its repository | closed | `0bd1c5c` | the path is computed from the file's own location |
| 5B-fix5-8, a step that cannot be repeated halts on a raise | closed | `420ea07` | halts_on_raise on the three write steps, so a raise and a crash end the same way |
| 5B-fix5-10, a retry has to be asked for | closed | `eb6f0cf` | recovery.run() defaults repeatable to False, and the two reads that want one say so |
| 5B-fix5-11, the token is only in a snapshot that asked | closed | `72b5529` | include_token defaults to False and the call sites that need it say so |
| 5B-fix5-12, an abandoned step waits for a person | closed | `abb3885` | a RUNNING step older than the lease goes to NEEDS_MANUAL_REVIEW and is never re-executed |
| 5B-fix5-13, the empty allowlist and the Windows name | closed | `d5c6238` | both have their tests and mutations, and the approval store is bounded |
| 5B-fix5-14, the bounded token store | closed | `3183c99` | nonces are pruned at issue, so the store costs the live window |
| 5B-fix5-15, an ambiguous selector is refused | closed | `cbc1708` | the driver no longer narrows a locator to .first |
| 5B-fix5-16, the reader says what it does | closed | `ab8309b` | _rows_locked is _rows, the lock is reentrant, and a handler attached later is still redacted |
| 5B-fix5-17, the deadlock guard has no mutation | closed | `86999c1` | the mutation hangs rather than fails, so the entry was removed and the reason is in the report |
| 5B-fix5-18, one file for the spend and its record | closed | `1158e6c` | the CLI's gate and audit share agents-audit.db, and an export cannot overwrite the vault or walk a symlink |
| 5B-fix5-19, the README counts match the suite | closed | `23300dd` | every file whose tests changed, and the prose sentence that repeats them |
| 5B-fix5-20, the deadlock test runs once | closed | `ab2073f` | it sat in a shared fixture and ran once per subclass, which made the suite total disagree with the README |
| 5B-fix5-21, two entries follow their lines | closed | `449996e` | the non-idempotent step and the late log handler, retargeted rather than deleted |
| 5B-fix6-1, a step that can neither be undone nor repeated is refused | closed | `e1ca312` | SagaStep.validate refuses it and says which four declarations fix it; the draft step now halts on a raise, and registrable_domain has a real caller |
| 5B-fix6-2, a running step says it is alive | closed | `d2d4a32` | a heartbeat on the step row, so abandonment is evidence rather than a clock |
| 5B-fix6-3, two entries follow their lines | closed | `f4e3dbc` | the draft retry entry and the TTL entry, and the TTL test now proves the TTL rule |
| 5B-fix6-4, the receipt entry follows the heartbeat | closed | `6abb67d` | the line moved one level deeper and the entry moved with it |
| the report and its verifier | closed | `-` | every number here is re-derived by `tools/verify_5b_report.py`, which fails on the first disagreement |

## The commits

| Commit | What it did | Suite at that commit |
| --- | --- | --- |
| `b7e065c` | 5A-fix5-1: a handoff compares enum values by type, by constraint and when optional | 1297 |
| `414cfb7` | 5A-fix5-2: a refused receipt is recorded as a refusal | 1297 |
| `ba41d93` | 5A-fix5-3: the last hardening edges, each with its case | 1300 |
| `536f14e` | 5B-0: the machinery the Wave-2 teams share, and the roots they own | 1314 |
| `16fe6c3` | 5B-1: the education team | 1322 |
| `12cd788` | 5B-2: the office team | 1331 |
| `3e88cba` | 5B-3: the marketing team, and the handoff into comms | 1331 |
| `03ff959` | 5B-4: the business team | 1331 |
| `4941a6c` | 5B-5: the Wave-2 roots on the CLI, and one resolver per team | 1331 |
| `b202b98` | 5B-6: the marketing and business teams, the handoff, and the saga that runs it | 1363 |
| `2e49b3d` | 5B-7: the Phase 5B guards, each one held to a test that dies when it breaks | 1363 |
| `e1d5714` | 5B-8: one refusal path per rule, in the three places that had two | 1363 |
| `0ff2b83` | 5B-9: the Phase 5B report and its verifier | 1363 |
| `c0eec97` | 5B-fix1-1: a null cash flow, a burn that rounds away, and files nobody read whole | 1372 |
| `2a3a27e` | 5B-fix1-2: a plan that adds up, and a quiz with the words in it | 1372 |
| `cceac50` | 5B-fix1-3: a table that is read as written, a body that reaches the adapter | 1381 |
| `08273c6` | 5B-fix1-4: the last of the polish, in the shared machinery and the ledger | 1388 |
| `587aac4` | 5B-fix1-5: four mutation entries follow the lines they guard | 1388 |
| `4c93990` | 5B-fix1-5: the taint mutation follows the line it guards too | 1388 |
| `dc45cc1` | 5B-fix1-6: the Phase 5B report, rebuilt for this pass | 1388 |
| `c0e5fc6` | 5B-fix2-1: one table reader, shared by office and business | 1392 |
| `4ec0e2a` | 5B-fix2-2: only a completed step is carried, and the taint is stored | 1394 |
| `4cfda0f` | 5B-fix2-3: a deck reads every format it writes, and a budget under one slot is refused | 1399 |
| `54e199d` | 5B-fix2-4: a loss, a channel limit and a root, read the same way twice | 1402 |
| `6419d4a` | 5B-fix2-5: cash flow through the bridge, not only through validate_output | 1403 |
| `0910316` | 5B-fix2-6: the Phase 5B report for this pass | 1403 |
| `a0894bd` | 5B-fix3-1: a kill is the entry's own test failing, and two entries now do | 1403 |
| `893981d` | 5B-fix3-2: a mutation that leaves the tree unloadable is not a kill either | 1403 |
| `e35b0ba` | 5B-fix3-3: the report says what the harness now measures | 1403 |
| `9e8f317` | 5B-fix3-4: the two kinds of kill fit the page | 1403 |
| `de84006` | 5B-fix3-5: the report, rebuilt against 9e8f317 | 1403 |
| `29f9f31` | 5B-fix4-1: a module-level crash is not a kill, a date is a date, and an entry names one site | 1407 |
| `ec23dd5` | 5B-fix4-2: widen the last two mutation entries to a single site each | 1407 |
| `5b7d0e5` | 5B-fix4-3: the report, rebuilt against ec23dd5 | 1407 |
| `03ca269` | 5B-fix4-4: the report names the pass its diff covers | 1407 |
| `906105e` | 5B-fix5-1: a domain declaration widens downwards only, and the fetched summary is what is sent | 1407 |
| `43fdd28` | 5B-fix5-2: the two guards of fix5-1 each get a mutation entry | 1407 |
| `26bbaa6` | 5B-fix5-3: the gmail send commits the draft it created, and a send with no draft is refused | 1407 |
| `5f5bf1f` | 5B-fix5-4: the workflow commands exit with the saga's own ending | 1407 |
| `efff19a` | 5B-fix5-5: a saga resume only hands out the raw token when it was asked for | 1407 |
| `f8df3d4` | 5B-fix5-6: the public suffix snapshot has a refresh tool that nothing runs for you | 1407 |
| `0bd1c5c` | 5B-fix5-7: the refresh tool finds the repository it lives in | 1407 |
| `420ea07` | 5B-fix5-8: a step that cannot be repeated halts for a person when it raises | 1407 |
| `ff67219` | 5B-fix5-9: a Windows-illegal character is not a file name, and an empty allowlist allows nothing | 1407 |
| `eb6f0cf` | 5B-fix5-10: a retry has to be asked for, and the two reads that want one say so | 1407 |
| `72b5529` | 5B-fix5-11: the raw approval token is only in a snapshot that asked for it | 1407 |
| `abb3885` | 5B-fix5-12: a step a runner abandoned waits for a person instead of being run again | 1407 |
| `d5c6238` | 5B-fix5-13: the empty allowlist and the Windows name now have their tests and mutations; the token store is bounded | 1407 |
| `3183c99` | 5B-fix5-14: the bounded token store has its test and its mutation | 1407 |
| `cbc1708` | 5B-fix5-15: an ambiguous selector is refused by the browser instead of narrowed to the first match | 1407 |
| `ab8309b` | 5B-fix5-16: the approval reader says what it does, the lock is reentrant, and a late log handler is still redacted | 1407 |
| `86999c1` | 5B-fix5-17: the deadlock guard has a test but no mutation, because the mutation hangs instead of failing | 1407 |
| `1158e6c` | 5B-fix5-18: the CLI spends and records on one file, and an export cannot overwrite the vault or walk a symlink | 1407 |
| `23300dd` | 5B-fix5-19: the README counts match the suite, and the redactor covers every installed filter | 1425 |
| `ab2073f` | 5B-fix5-20: the deadlock test sits in a concrete class, so it runs once | 1425 |
| `449996e` | 5B-fix5-21: two mutation entries follow the lines they guard | 1425 |
| `7cee6de` | 5B-fix5-22: the report, rebuilt against 449996e | 1425 |
| `105e556` | 5B-fix5-23: the report names the pass its diff covers | 1425 |
| `e1ca312` | 5B-fix6-1: a step that can neither be undone nor repeated is refused, and two holes it found are closed | 1425 |
| `d2d4a32` | 5B-fix6-2: a running step keeps its own stamp fresh, so abandonment is evidence | 1429 |
| `f4e3dbc` | 5B-fix6-3: two mutation entries follow the lines they guard, and the TTL test proves the TTL rule | 1429 |
| `6abb67d` | 5B-fix6-4: the receipt entry follows the line the heartbeat moved | 1429 |
| this document | the report as it ships, and no test | 1429 |

## The two runners

Both are the same halves of the same suite, run separately so one command never has to fit in a time limit, and their totals are compared.

The first runner (unittest), both halves:

```
Ran 814 tests in 67.396s
OK

Ran 615 tests in 54.631s
OK
```

The second runner (pytest), the same halves:

```
814 passed, 1 warning, 126 subtests passed in 69.42s (0:01:09)

615 passed, 1 warning, 5 subtests passed in 55.63s
```

## The mutation check

320 entries, each one a guard removed from a copy of the tree with the named test run against it. A line is only OK when that test passes on the clean tree and then, with the guard broken, either fails an assertion of its own or raises inside itself; the two are printed differently so the count does not hide the difference. A mutated tree that cannot be loaded, an ERROR from a module that no longer parses, and a FAIL naming some other test are all MISMATCH: a test that never ran is not a kill.

Of those, 282 are kills by a failed assertion of the named test and 38 are kills where the mutated code raised inside it.

The two are not equally strong, and the difference is worth naming rather than leaving to the label. Six of the 38 raise inside the named test on a secondary consequence of the broken guard rather than on the refusal the test asserts: entries 104, 109, 116, 121, 193 and 270. In each of those the guard's removal breaks something else the same test touches, so the test dies, but it dies before it reaches the assertion it exists for. A reader who treats every `OK(err)` line as the refusal being proven would be reading those six as stronger than they are.

An entry is only allowed to name a line that occurs exactly once in its file. The check counts the occurrences of every `old` string before it runs anything and refuses a non-unique one as MISMATCH, because a string that appears twice silently mutates the first site and reports a kill it did not earn. Four entries in this pass had that shape and were widened with their surrounding lines until each named one site.

The check also refuses a traceback whose frame is `<module>` in a repository file: a mutated module that crashes on import has not been tested, it has failed to load, and that is a MISMATCH rather than a kill. The count above would otherwise include crashes that never reached a test.

Every entry was run on a machine with two environment requirements met: a `jsdom` installation reachable at `/tmp/jsh` or through `JSDOM_HOME`, and a Chromium that the harness can launch. Seven of the entries exercise the browser or the JavaScript bridge and report MISMATCH when either is missing, because their tests skip or fail to launch rather than kill. The harness prints its environment note before it runs anything, so a run on a bare machine says why those seven are not kills instead of letting them read as defects in the guards.

```
OK(err)  the origin guard reads the live page instead of the initial URL: ran 1, passes clean, raises inside the test
OK       a pattern the linear engine refuses is compiled anyway: ran 1, passes clean, fails when the guard is broken
OK       the pattern byte cap is dropped: ran 1, passes clean, fails when the guard is broken
OK       the subject byte cap is dropped: ran 1, passes clean, fails when the guard is broken
OK       a missing engine falls back to the backtracking one: ran 1, passes clean, fails when the guard is broken
OK       the stream stops counting bytes: ran 1, passes clean, fails when the guard is broken
OK       the consent climb stops at the shadow boundary: ran 1, passes clean, fails when the guard is broken
OK(err)  the click resolves the label in the top document: ran 1, passes clean, raises inside the test
OK       the download stops forwarding the allowlist: ran 1, passes clean, fails when the guard is broken
OK(err)  the stored-hint path skips the destructive label check: ran 1, passes clean, raises inside the test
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
OK(err)  the hop check compares every hop with the page, not with the hop before it: ran 1, passes clean, raises inside the test
OK       an empty allowlist widens the configured one back to the denylist: ran 1, passes clean, fails when the guard is broken
OK       a success lifts a quarantine: ran 1, passes clean, fails when the guard is broken
OK       the redirect chain is not kept on the result: ran 1, passes clean, fails when the guard is broken
OK       an approval is not bound to the action it was granted for: ran 1, passes clean, fails when the guard is broken
OK       a spent approval can be spent again: ran 1, passes clean, fails when the guard is broken
OK       an expired approval is accepted: ran 1, passes clean, fails when the guard is broken
OK       the audit hash does not cover the entry before it: ran 1, passes clean, fails when the guard is broken
OK       the approval row is stored before it is redacted: ran 1, passes clean, fails when the guard is broken
OK       the chain verifier accepts what it is shown: ran 1, passes clean, fails when the guard is broken
OK       a directly appended entry is stored unredacted: ran 1, passes clean, fails when the guard is broken
OK(err)  the audit append takes no write lock: ran 1, passes clean, raises inside the test
OK(err)  the approval and its audit entry commit separately: ran 1, passes clean, raises inside the test
OK(err)  a redirect to a scheme other than http is followed: ran 1, passes clean, raises inside the test
OK       one URL asked for with two methods is replayed as one of them: ran 1, passes clean, fails when the guard is broken
OK       the pagination hint is looked up under a dotted host: ran 1, passes clean, fails when the guard is broken
OK       the denial reason skips the gate's redactor: ran 1, passes clean, fails when the guard is broken
OK       an expired grant is reported as never granted: ran 1, passes clean, fails when the guard is broken
OK       a stat block's rows do not have to add up: ran 1, passes clean, fails when the guard is broken
OK       a diff counts a content line that begins with three marks as a header: ran 1, passes clean, fails when the guard is broken
OK       a git that fails is treated as an empty expectation: ran 1, passes clean, fails when the guard is broken
OK       the per-file numbers in a block are not compared with the diff: ran 1, passes clean, fails when the guard is broken
OK       a request with no method is treated as a known one: ran 1, passes clean, fails when the guard is broken
OK       a URL with no scheme is judged by its first fragment: ran 1, passes clean, fails when the guard is broken
OK       a second denial claims the approval was spent: ran 1, passes clean, fails when the guard is broken
OK       the claim is not checked against the version it read: ran 1, passes clean, fails when the guard is broken
OK       compensation runs in ascending order: ran 1, passes clean, fails when the guard is broken
OK       a saga past a pivot is reported as compensated: ran 1, passes clean, fails when the guard is broken
OK       a failed compensator is reported as compensated: ran 1, passes clean, fails when the guard is broken
OK       a non-idempotent step left running is run again: ran 1, passes clean, fails when the guard is broken
OK(err)  the audit entry commits outside the transition: ran 1, passes clean, raises inside the test
OK       a changed action can spend an approval granted for another: ran 1, passes clean, fails when the guard is broken
OK       the saga stores what it was given without redacting it: ran 1, passes clean, fails when the guard is broken
OK       retry_compensation runs on a saga that never failed: ran 1, passes clean, fails when the guard is broken
OK       NaN and infinity are written to the store: ran 1, passes clean, fails when the guard is broken
OK       a bad TTL is accepted: ran 1, passes clean, fails when the guard is broken
OK       a crashed compensation is skipped: ran 1, passes clean, fails when the guard is broken
OK       an approval is matched by digest alone: ran 1, passes clean, fails when the guard is broken
OK       a gate on another file is accepted: ran 1, passes clean, fails when the guard is broken
OK       a shutdown is recorded as a step failure: ran 1, passes clean, fails when the guard is broken
OK       a shutdown is recorded as a failed compensator: ran 1, passes clean, fails when the guard is broken
OK       an audit pin ahead of the head is accepted: ran 1, passes clean, fails when the guard is broken
OK       a rewritten audit entry is accepted: ran 1, passes clean, fails when the guard is broken
OK       the anchor pin may move backwards: ran 1, passes clean, fails when the guard is broken
OK       a separate-file audit log is accepted: ran 1, passes clean, fails when the guard is broken
OK       a credential-shaped context key is accepted: ran 1, passes clean, fails when the guard is broken
OK       the approval token stays in the public view: ran 1, passes clean, fails when the guard is broken
OK       a registry key may disagree with its spec name: ran 1, passes clean, fails when the guard is broken
OK       a token reference is invented from the step name: ran 1, passes clean, fails when the guard is broken
OK       the delivered expiry is dropped: ran 1, passes clean, fails when the guard is broken
OK(err)  an unnamed action is delivered as unknown: ran 1, passes clean, raises inside the test
OK       a vault built with another redactor is accepted: ran 1, passes clean, fails when the guard is broken
OK(err)  something that is not a vault is accepted: ran 1, passes clean, raises inside the test
OK       a credential key nested in a list is accepted: ran 1, passes clean, fails when the guard is broken
OK       a credential key nested in a mapping is accepted: ran 1, passes clean, fails when the guard is broken
OK       status does not re-redact the approval it attaches: ran 1, passes clean, fails when the guard is broken
OK       a refused open leaks its runtime: ran 1, passes clean, fails when the guard is broken
OK       a pin on an empty log is not compared: ran 1, passes clean, fails when the guard is broken
OK       a first entry may chain from anywhere: ran 1, passes clean, fails when the guard is broken
OK(err)  a log with no first entry is accepted: ran 1, passes clean, raises inside the test
OK       a float anchor sequence is accepted: ran 1, passes clean, fails when the guard is broken
OK       a mismatched token reference is accepted: ran 1, passes clean, fails when the guard is broken
OK       a redirect is followed instead of refused: ran 1, passes clean, fails when the guard is broken
OK       a plain-http URL is allowed: ran 1, passes clean, fails when the guard is broken
OK       any host is allowed: ran 1, passes clean, fails when the guard is broken
OK       a private address is allowed: ran 1, passes clean, fails when the guard is broken
OK       the byte cap is not enforced: ran 1, passes clean, fails when the guard is broken
OK       the guard runs after the request is sent: ran 1, passes clean, fails when the guard is broken
OK       a write timeout is called transient: ran 1, passes clean, fails when the guard is broken
OK       gmail retries its own write: ran 1, passes clean, fails when the guard is broken
OK       the gmail preflight never refreshes: ran 1, passes clean, fails when the guard is broken
OK       the telegram token is never registered: ran 1, passes clean, fails when the guard is broken
OK       a foreign actor may approve: ran 1, passes clean, fails when the guard is broken
OK       the token stays in memory after an answer: ran 1, passes clean, fails when the guard is broken
OK       the cli summary prints an unredacted target: ran 1, passes clean, fails when the guard is broken
OK       a transport error keeps the token in its message: ran 1, passes clean, fails when the guard is broken
OK       the owner channel sends the raw target: ran 1, passes clean, fails when the guard is broken
OK       a foreign callback actor is audited without an id: ran 1, passes clean, fails when the guard is broken
OK       a permanent error is retried: ran 1, passes clean, fails when the guard is broken
OK(err)  the draft step may retry: ran 1, passes clean, raises inside the test
OK       a read step counts as a pivot: ran 1, passes clean, fails when the guard is broken
OK       a workflow id may escape the stage root: ran 1, passes clean, fails when the guard is broken
OK       an artifact outside the root is unlinked: ran 1, passes clean, fails when the guard is broken
OK       the approval binding ignores the payload: ran 1, passes clean, fails when the guard is broken
OK(err)  a token may arrive as an argument: ran 1, passes clean, raises inside the test
OK       the token may be read without the stdin flag: ran 1, passes clean, fails when the guard is broken
OK       the stage root may default to the working directory: ran 1, passes clean, fails when the guard is broken
OK       a relative dot is a delivery root: ran 1, passes clean, fails when the guard is broken
OK       a failed audit check exits zero: ran 1, passes clean, fails when the guard is broken
OK(err)  check is no longer dispatched: ran 1, passes clean, raises inside the test
OK       the pinned connection dials the name instead of the checked address: ran 1, passes clean, fails when the guard is broken
OK       the transport resolves the name a second time at send: ran 1, passes clean, fails when the guard is broken
OK       SNI carries the address instead of the name: ran 1, passes clean, fails when the guard is broken
OK(err)  a resolved address is used without being checked: ran 1, passes clean, raises inside the test
OK(err)  the pinned address is computed and then not used: ran 1, passes clean, raises inside the test
OK       the SNI extension is not set, so the handshake names the address: ran 1, passes clean, fails when the guard is broken
OK(err)  the Host header is not set, so the pinned request asks for the address: ran 1, passes clean, raises inside the test
OK(err)  a hop with no pin is fetched unpinned instead of being refused: ran 1, passes clean, raises inside the test
OK       the operator judges each hop but does not pin the fetch to it: ran 1, passes clean, fails when the guard is broken
OK       the launch rules stop failing closed, so unlisted hosts resolve normally: ran 1, passes clean, fails when the guard is broken
OK       a wildcard domain is pinned as though it were concrete: ran 1, passes clean, fails when the guard is broken
OK(err)  the launch pin is built and then not passed to the browser: ran 1, passes clean, raises inside the test
OK       a proxy and a pin are combined, so the pin silently does nothing: ran 1, passes clean, fails when the guard is broken
OK       a host the guardrail refused is mapped anyway: ran 1, passes clean, fails when the guard is broken
OK       a missing next control is reported as a completed walk again: ran 1, passes clean, fails when the guard is broken
OK       a disabled next control is followed instead of read as the end: ran 1, passes clean, fails when the guard is broken
OK       the workflow reports every walk as complete: ran 1, passes clean, fails when the guard is broken
OK       the byte cap is not applied to a chunked body: ran 1, passes clean, fails when the guard is broken
OK       the browser copy is never deleted, so an uncounted file stays on disk: ran 1, passes clean, fails when the guard is broken
OK       the browser and delivery adapters are never discovered: ran 1, passes clean, fails when the guard is broken
OK       the live smoke script reports a pass when it never ran: ran 1, passes clean, fails when the guard is broken
OK       the state directory is opened without taking the lock: ran 1, passes clean, fails when the guard is broken
OK       a lagging pin is left behind on open: ran 1, passes clean, fails when the guard is broken
OK(err)  a runtime with no pin never gets one: ran 1, passes clean, raises inside the test
OK(err)  a restarted channel refuses the reference it asked about: ran 1, passes clean, raises inside the test
OK       the pending approval is remembered with its token in the file: ran 1, passes clean, fails when the guard is broken
OK       the gate hands back a token for an approval nobody has answered: ran 1, passes clean, fails when the guard is broken
OK       a wildcard permission is accepted in a manifest: ran 1, passes clean, fails when the guard is broken
OK       a boolean is accepted where an integer is declared: ran 1, passes clean, fails when the guard is broken
OK       a plugin registers under a key that is not its name: ran 1, passes clean, fails when the guard is broken
OK       the host approval floor ignores the side-effect tier: ran 1, passes clean, fails when the guard is broken
OK       the output byte cap is not applied: ran 1, passes clean, fails when the guard is broken
OK       a NaN passes the contract as a number: ran 1, passes clean, fails when the guard is broken
OK       an output carrying a credential-shaped key is accepted: ran 1, passes clean, fails when the guard is broken
OK       the output is stored without being redacted: ran 1, passes clean, fails when the guard is broken
OK       an undeclared tool is reachable from the sandbox: ran 1, passes clean, fails when the guard is broken
OK       a traversal out of the stage root is allowed: ran 1, passes clean, fails when the guard is broken
OK       a symlink out of the stage root is followed: ran 1, passes clean, fails when the guard is broken
OK(err)  a missing root silently becomes the working directory: ran 1, passes clean, raises inside the test
OK       taint is dropped when a result says it is clean: ran 1, passes clean, fails when the guard is broken
OK       an ambiguous capability silently picks the first claimant: ran 1, passes clean, fails when the guard is broken
OK(err)  an unknown capability falls through to something: ran 1, passes clean, raises inside the test
OK       a gated plugin runs without an approval: ran 1, passes clean, fails when the guard is broken
OK       the handoff drops the upstream taint: ran 1, passes clean, fails when the guard is broken
OK       the research team reports an unproven walk as complete: ran 1, passes clean, fails when the guard is broken
OK(err)  the engineering team inspects a workspace it was never given: ran 1, passes clean, raises inside the test
OK       a missing 3D engine is reported as a successful build: ran 1, passes clean, fails when the guard is broken
OK       media claims to render without an engine: ran 1, passes clean, fails when the guard is broken
OK       a comms write is reported as a read: ran 1, passes clean, fails when the guard is broken
OK       a plugin that needs a root is registered without one: ran 1, passes clean, fails when the guard is broken
OK       comms declares adapters this runtime does not hold: ran 1, passes clean, fails when the guard is broken
OK       the agents run command exits zero whatever the plugin returned: ran 1, passes clean, fails when the guard is broken
OK       an approval from before the restart is not found again: ran 1, passes clean, fails when the guard is broken
OK       an approval is bound to the plugin and not to the payload: ran 1, passes clean, fails when the guard is broken
OK       a plugin error reaches the caller unredacted: ran 1, passes clean, fails when the guard is broken
OK       an unknown comms operation falls back to another service: ran 1, passes clean, fails when the guard is broken
OK       a comms read is treated as trusted: ran 1, passes clean, fails when the guard is broken
OK       a handoff pipeline is built without checking its schemas: ran 1, passes clean, fails when the guard is broken
OK       an external-write step is marked idempotent: ran 1, passes clean, fails when the guard is broken
OK       an empty handoff falls back to the static inputs: ran 1, passes clean, fails when the guard is broken
OK       negative triangles pass the 3D budget check: ran 1, passes clean, fails when the guard is broken
OK       an unavailable 3D build reports itself as ok: ran 1, passes clean, fails when the guard is broken
OK       staging with no delivery adapter reports completed: ran 1, passes clean, fails when the guard is broken
OK       a boolean matches a numeric enum: ran 1, passes clean, fails when the guard is broken
OK       a handoff step is not marked as an approval-gated pivot: ran 1, passes clean, fails when the guard is broken
OK       a refused output is not audited: ran 1, passes clean, fails when the guard is broken
OK       a gated dispatch is recorded only after it has run: ran 1, passes clean, fails when the guard is broken
OK       a token is granted before it is checked against the binding: ran 1, passes clean, fails when the guard is broken
OK(err)  a handoff is passed on whole and breaks the next strict schema: ran 1, passes clean, raises inside the test
OK       the workflow id never reaches the browser: ran 1, passes clean, fails when the guard is broken
OK       a run is dispatched under the first capability the plugin declares: ran 1, passes clean, fails when the guard is broken
OK       a list answer from a connector becomes an empty result: ran 1, passes clean, fails when the guard is broken
OK       an explicit zero entry budget becomes the default: ran 1, passes clean, fails when the guard is broken
OK       an explicit zero byte cap becomes the default: ran 1, passes clean, fails when the guard is broken
OK       a file is staged into the delivery root without being asked: ran 1, passes clean, fails when the guard is broken
OK       a wildcard is allowed in approval_tools: ran 1, passes clean, fails when the guard is broken
OK(err)  an output that is not an object is passed to dict(): ran 1, passes clean, raises inside the test
OK       a capability that disagrees with the operation is accepted: ran 1, passes clean, fails when the guard is broken
OK       a gated step does not say who cleared its gate: ran 1, passes clean, fails when the guard is broken
OK       a url outside the declared domains is fetched anyway: ran 1, passes clean, fails when the guard is broken
OK(err)  the output schema is applied to an answer that never happened: ran 1, passes clean, raises inside the test
OK       a result from another team is accepted: ran 1, passes clean, fails when the guard is broken
OK(err)  a value JSON cannot carry reaches the serialiser: ran 1, passes clean, raises inside the test
OK(err)  a manifest does not list the domains and tools it declares: ran 1, passes clean, raises inside the test
OK       a secret in a key is written out in the clear: ran 1, passes clean, fails when the guard is broken
OK       a boolean is written as a triangle count: ran 1, passes clean, fails when the guard is broken
OK       a negative entry budget returns an empty listing: ran 1, passes clean, fails when the guard is broken
OK       staging that cannot happen reports success: ran 1, passes clean, fails when the guard is broken
OK       an absolute path is refused without a record: ran 1, passes clean, fails when the guard is broken
OK       a required input that is only an optional output passes the build: ran 1, passes clean, fails when the guard is broken
OK       a github operation without the path the adapter needs is sent anyway: ran 1, passes clean, fails when the guard is broken
OK(err)  the cli builds its audit log from the raw state_dir string: ran 1, passes clean, raises inside the test
OK       a receipt is not checked for reuse: ran 1, passes clean, fails when the guard is broken
OK       a receipt is claimed for a binding it was not issued for: ran 1, passes clean, fails when the guard is broken
OK(err)  a string is accepted where a receipt is required: ran 1, passes clean, raises inside the test
OK       a comms operation is allowed under another capability: ran 1, passes clean, fails when the guard is broken
OK       the plugin does not check the capability it is run under: ran 1, passes clean, fails when the guard is broken
OK       a github operation accepts any http method: ran 1, passes clean, fails when the guard is broken
OK       research is registered without a browser client: ran 1, passes clean, fails when the guard is broken
OK       a file url on an allowed host is fetched: ran 1, passes clean, fails when the guard is broken
OK       a domain entry that is not a host is accepted: ran 1, passes clean, fails when the guard is broken
OK       the json check runs after redaction stringified the keys: ran 1, passes clean, fails when the guard is broken
OK       a credential-shaped input reaches the plugin: ran 1, passes clean, fails when the guard is broken
OK       a handoff compares only the top level type: ran 1, passes clean, fails when the guard is broken
OK       a negative triangle budget is accepted: ran 1, passes clean, fails when the guard is broken
OK       a saga step runs without the receipt for the approval it spent: ran 1, passes clean, fails when the guard is broken
OK       an enum compares values with == instead of by type: ran 1, passes clean, fails when the guard is broken
OK(err)  an unconstrained producer is accepted into an enum consumer: ran 1, passes clean, raises inside the test
OK       an optional shared property is not compared: ran 1, passes clean, fails when the guard is broken
OK       a refused receipt is not recorded: ran 1, passes clean, fails when the guard is broken
OK       a github path keeps the whitespace around it: ran 1, passes clean, fails when the guard is broken
OK       a domain entry with a port or userinfo is accepted: ran 1, passes clean, fails when the guard is broken
OK       a boolean is accepted as a triangle or lod budget: ran 1, passes clean, fails when the guard is broken
OK       a boolean is accepted as an entry budget: ran 1, passes clean, fails when the guard is broken
OK       a symlink destination is written through: ran 1, passes clean, fails when the guard is broken
OK       an existing file is replaced without being asked: ran 1, passes clean, fails when the guard is broken
OK       an executable extension is written: ran 1, passes clean, fails when the guard is broken
OK       a CSV cell keeps the character a spreadsheet reads as a formula: ran 1, passes clean, fails when the guard is broken
OK(err)  a float is accepted where a decimal string was required: ran 1, passes clean, raises inside the test
OK       a capped read splits a character: ran 1, passes clean, fails when the guard is broken
OK       the resolver accepts a capability the operation does not belong to: ran 1, passes clean, fails when the guard is broken
OK       the SM-2 interval loses its one-day floor: ran 1, passes clean, fails when the guard is broken
OK       a quiz answer that is not one of its choices is accepted: ran 1, passes clean, fails when the guard is broken
OK       a draft ships with a placeholder still in it: ran 1, passes clean, fails when the guard is broken
OK       a conversion reports success without converting: ran 1, passes clean, fails when the guard is broken
OK       utm_build accepts a scheme that is not http or https: ran 1, passes clean, fails when the guard is broken
OK       a URL with a line break in it is accepted: ran 1, passes clean, fails when the guard is broken
OK       a calendar entry dated outside the window is accepted: ran 1, passes clean, fails when the guard is broken
OK       a calendar repeats an entry: ran 1, passes clean, fails when the guard is broken
OK       a channel goes over its limit: ran 1, passes clean, fails when the guard is broken
OK       a calendar asset outside the root is accepted: ran 1, passes clean, fails when the guard is broken
OK       a sponsored post gets no disclosure warning: ran 1, passes clean, fails when the guard is broken
OK       the handoff forwards an operation its schema does not declare: ran 1, passes clean, fails when the guard is broken
OK       break even divides by a contribution that is not positive: ran 1, passes clean, fails when the guard is broken
OK       an invoice with a discrepancy completes: ran 1, passes clean, fails when the guard is broken
OK       a ledger accepts an entry in another currency: ran 1, passes clean, fails when the guard is broken
OK       a ledger accepts the same ref twice: ran 1, passes clean, fails when the guard is broken
OK(err)  the handoff is not carried to the step after it: ran 1, passes clean, raises inside the test
OK       a Wave-2 team is registered without the root it works in: ran 1, passes clean, fails when the guard is broken
OK(err)  a Phase 5A team's resolver entry defaults to an empty string: ran 1, passes clean, raises inside the test
OK(err)  a positive cash flow is held to a schema that cannot carry a null: ran 1, passes clean, raises inside the test
OK       a burn that rounds to zero is reported with no runway: ran 1, passes clean, fails when the guard is broken
OK       a financial file over the read cap is half read: ran 1, passes clean, fails when the guard is broken
OK       a cash flow read from a file is not marked untrusted: ran 1, passes clean, fails when the guard is broken
OK       a ledger read from files is not marked untrusted: ran 1, passes clean, fails when the guard is broken
OK       a quiz file over the read cap is half read: ran 1, passes clean, fails when the guard is broken
OK       a table file over the read cap is half read: ran 1, passes clean, fails when the guard is broken
OK       a copy file over the read cap is linted anyway: ran 1, passes clean, fails when the guard is broken
OK       a handoff body over the read cap is forwarded: ran 1, passes clean, fails when the guard is broken
OK       a topic spanning several days gets its whole allocation on each: ran 1, passes clean, fails when the guard is broken
OK       a quiz choice keeps only its key: ran 1, passes clean, fails when the guard is broken
OK       a table with duplicate headers is accepted: ran 1, passes clean, fails when the guard is broken
OK       a row with more fields than headers drops the extra ones: ran 1, passes clean, fails when the guard is broken
OK       the row cap is not applied: ran 1, passes clean, fails when the guard is broken
OK       break even divides through a float: ran 1, passes clean, fails when the guard is broken
OK(err)  the carried handoff ignores the workflow it belongs to: ran 1, passes clean, raises inside the test
OK       a Wave-2 artifact is checked against no root: ran 1, passes clean, fails when the guard is broken
OK       a write is allowed an extension the action does not declare: ran 1, passes clean, fails when the guard is broken
OK       a sponsored post with custom terms gets no disclosure check: ran 1, passes clean, fails when the guard is broken
OK       a currency may carry a trailing newline: ran 1, passes clean, fails when the guard is broken
OK(err)  a post_github body is parked where the adapter never looks: ran 1, passes clean, raises inside the test
OK       a singular artifact is not checked against its root: ran 1, passes clean, fails when the guard is broken
OK       a symlink under the root is written through: ran 1, passes clean, fails when the guard is broken
OK       a file of exactly the cap reads as truncated: ran 1, passes clean, fails when the guard is broken
OK       a deck export joins its cells by hand: ran 1, passes clean, fails when the guard is broken
OK       a deck import reads its own header as a card: ran 1, passes clean, fails when the guard is broken
OK       a currency may carry a trailing newline: ran 1, passes clean, fails when the guard is broken
OK       an empty currency in a row defaults to the reconciliation's: ran 1, passes clean, fails when the guard is broken
OK       a ledger mismatch does not say why it is one: ran 1, passes clean, fails when the guard is broken
OK       a table with duplicate headers is accepted: ran 1, passes clean, fails when the guard is broken
OK       a table row with unnamed extra fields is accepted: ran 1, passes clean, fails when the guard is broken
OK       an entry that is not an object is accepted: ran 1, passes clean, fails when the guard is broken
OK       the character cap is half the byte cap: ran 1, passes clean, fails when the guard is broken
OK       a failed step is carried to the next one: ran 1, passes clean, fails when the guard is broken
OK       the carried taint is dropped when the step does not repeat it: ran 1, passes clean, fails when the guard is broken
OK       a .csv deck is read as Markdown: ran 1, passes clean, fails when the guard is broken
OK       a .json deck is read as Markdown: ran 1, passes clean, fails when the guard is broken
OK       any extension is read as Markdown: ran 1, passes clean, fails when the guard is broken
OK       a budget under one slot returns an empty plan: ran 1, passes clean, fails when the guard is broken
OK       a .csv deck may repeat a header: ran 1, passes clean, fails when the guard is broken
OK       a loss gets a tax credit: ran 1, passes clean, fails when the guard is broken
OK       channel limits are matched case-sensitively: ran 1, passes clean, fails when the guard is broken
OK       two channel limits normalising to one name are accepted: ran 1, passes clean, fails when the guard is broken
OK       a root is only found under the team key: ran 1, passes clean, fails when the guard is broken
OK       a date is compared as text: ran 1, passes clean, fails when the guard is broken
OK       two undated rows match on the date: ran 1, passes clean, fails when the guard is broken
OK       a date that is not a date is compared anyway: ran 1, passes clean, fails when the guard is broken
OK       a .csv deck is read as a tab file: ran 1, passes clean, fails when the guard is broken
OK       a declaration widens sideways to the whole registrable domain: ran 1, passes clean, fails when the guard is broken
OK       the sent summary is read from the context instead of the fetched file: ran 1, passes clean, fails when the guard is broken
OK       the send step sends the raw message instead of committing the draft: ran 1, passes clean, fails when the guard is broken
OK       a send with no draft to commit sends the raw message anyway: ran 1, passes clean, fails when the guard is broken
OK       a workflow command exits zero whatever the saga ended as: ran 1, passes clean, fails when the guard is broken
OK       a saga that needs a person exits like a failure: ran 1, passes clean, fails when the guard is broken
OK       a resume hands out the raw approval token whether or not it was asked for: ran 1, passes clean, fails when the guard is broken
OK       a step that declares it halts on a raise is compensated instead: ran 1, passes clean, fails when the guard is broken
OK       a retry is on by default for an operation that never said it was safe: ran 1, passes clean, fails when the guard is broken
OK       a step a runner abandoned is run again because a clock says so: ran 1, passes clean, fails when the guard is broken
OK       an explicitly empty allowlist is read as no restriction: ran 1, passes clean, fails when the guard is broken
OK       a name keeps the characters Windows refuses: ran 1, passes clean, fails when the guard is broken
OK       the approval store keeps every nonce it has ever issued: ran 1, passes clean, fails when the guard is broken
OK       an ambiguous selector is narrowed to the first match: ran 1, passes clean, fails when the guard is broken
OK       a handler attached after the filter is installed is not covered: ran 1, passes clean, fails when the guard is broken
OK       the CLI spends an approval the audit log never recorded: ran 1, passes clean, fails when the guard is broken
OK       an export may overwrite the vault it is a copy of: ran 1, passes clean, fails when the guard is broken
OK       an export is written through a symlinked directory: ran 1, passes clean, fails when the guard is broken
OK       a draft created without an id is recorded as a clean failure: ran 1, passes clean, fails when the guard is broken
OK       a credential is filled on a public suffix: ran 1, passes clean, fails when the guard is broken
OK       a step that can neither be undone nor repeated is accepted: ran 1, passes clean, fails when the guard is broken
OK       a running step never says it is alive: ran 1, passes clean, fails when the guard is broken
```

## What this pass changed, and what it deliberately did not

Eighteen findings came out of the independent read of Phase 5B. Seventeen are closed in this pass and one is left with a reason. Each closed item has a test that fails without it and a mutation entry that kills, with the single exception named below.

The workflow commands now exit with the saga's own ending, and the table is a documented choice rather than something a reader has to infer from the code:

| Ending | Exit code | Why |
| --- | --- | --- |
| `COMPLETED` | 0 | the run worked |
| `AWAITING_APPROVAL` | 0 | a pause is not an ending: the command has just printed the token the operator needs |
| `NEEDS_MANUAL_REVIEW` | 3 | a person has to say whether a step's work happened |
| anything else | 1 | every ending that is not a success |

The domain check no longer carries a hand-kept list of two-level suffixes. It carries an embedded snapshot of the Public Suffix List: 10,611 rules, version `2026-12-18_13-31-53_UTC`, commit `12c041cdee5e0c1f58bbb79e9b5bb8866d556023`, fetched from https://publicsuffix.org/list/public_suffix_list.dat on 2026-12-20, with the list's own algorithm: the longest rule wins, a `!` exception rule beats a plain one, a `*.` rule matches one more label, and a host under no rule falls back to its last label. The runtime never fetches it. `tools/update_public_suffixes.py` rewrites that one file when a person runs it, `--check` only compares and reports, and nothing imports or calls the tool: a check that silently updates its own ground truth cannot be trusted to disagree with itself.

What was deliberately left alone, and why:

- **The saga store's lock is still held across `step.execute()`.** Releasing it would let a second runner see a step as running, find it older than the lease and halt live work for a person, because this pass made an abandoned step wait rather than re-run. What the lock waits for is a heartbeat: a row update from the runner that owns the step, at its start and at each retry, so that abandonment is evidence rather than a clock. Until that exists, a slow step is better than a halted one.

- **One test line moved with item 13.** The CLI's approval gate and its audit log are now one file, so `tests/test_phase5_02.py` issues its token into `agents-audit.db` instead of `approvals.db`. The assertion is unchanged in substance - a token issued by the gate is seen by the CLI - and the change is the point of the item.

- **Item 16 has no mutation entry.** Its guard is proven by a test that holds the gate's lock in the calling thread and then reads: on the old code that deadlocks rather than fails, so a mutation entry would hang the harness instead of killing. An entry that cannot run proves nothing, and shipping one would be the defect this pass exists to remove.

- **`_extension_allowlist([])` still means "not configured"** at the operator layer, which an existing test pins and which is narrower than allowing everything: with no allowlist the driver applies its denylist and the magic-byte check. The rule that an explicitly empty allowlist allows nothing is enforced at the transfer layer, where the empty list used to skip the check entirely.

Tests changed, and only these:

- The Gmail double in `tests/test_phase4d.py` gained a `commit_draft` method, because the workflow now calls the adapter method that commits a draft. No assertion was weakened; assertions were added.

- Thirteen call sites now pass `include_token=True`, because the default moved to the safe side. Their assertions are unchanged; they say what they mean.

- Two crash-recovery tests were rewritten to the new refusal contract and renamed so their names are not lies: a step left running is no longer re-run on the strength of a clock.

- `tests/test_phase4d.py`'s browser workflow test no longer supplies the summary it asserts on: the fake fetch returns a distinguishable string and the test asserts that exact string was sent.


## The second pass: the heartbeat, the lock, and a rule instead of three choices

The first pass closed a step that a second runner could re-execute after a 30-second guess by halting it for a person instead. That is fail-safe but wrong about a step that is merely slow, so this pass makes abandonment evidence. The runner that owns a step keeps a stamp on its own row: it is written when the step is claimed, at every retry, and every `max(1s, lease/3)` - ten seconds at the default 30-second lease - while the work runs. The stamp is written on a connection of its own, because the runner holds the store's lock across `execute` and a heartbeat that waited for that lock would write nothing until the work it exists to cover had finished. A stamp that cannot be written is dropped and tried again on the next tick; if every write fails the stamp goes stale and a second runner halts the step for a person, which is the fail-safe direction, and the cost is a pause rather than a double effect. A person sees the same thing they saw before: the saga in `NEEDS_MANUAL_REVIEW`, the step in `NEEDS_MANUAL_REVIEW` with the reason that it was claimed and not updated for longer than the lease, and `resolve_manual` to say whether it happened.

The store's lock is still held across `step.execute()`. The heartbeat removed the reason the lock was first defended with - a slow step can no longer be mistaken for an abandoned one - but releasing it is still a change to the engine's concurrency contract, and claim, execute and recording are one critical section today. Splitting them into three needs a test with a genuinely separate process on the same file; this suite runs everything in threads that share one connection, so that test does not exist, and releasing the lock on the strength of the reasoning alone would be exactly the guess this codebase does not accept. What is missing is the two-process test, not the heartbeat.

Two rules replaced two choices. `SagaStep.validate` now refuses a step that can neither be undone, nor repeated, nor declared a halt on a raise, nor declared a read, and the refusal names all four declarations: the next workflow will be written by somebody who is not thinking about this. That rule forced declarations in four places, all of them listed here: the orchestrator's generated steps set `halts_on_raise=not reversible`; `gmail_create_draft` sets it because its POST may have created a draft when the raise happens and a raise cannot un-create one; the saga fixtures in the tests that built a bare pivot declare it; and two test expectations moved with the rule, one of which - a pivot that failed itself compensating the steps before it - was the very hole the draft item describes. `registrable_domain` was dead code kept alive by its own mutation entry; it now has a real caller, a refusal to fill a stored credential on a host that is its own registrable domain, which is exactly a public suffix such as `github.io` or a bare label such as `localhost`, because none of those is one site.


## What is not done

- **Phase 6 (self-learning) and Phase 7 (Docker) are not started.** The teams here are deterministic code; none of them learns anything from a run.

- **A handoff pipeline cannot resume across a restart.** The step after a handoff receives it from the process that made it; a saga resumed in a new process says so and refuses rather than running a step on an empty handoff. Resuming one is Phase 6 work.

- **No connector, model or external binary was called live.** `doc_convert` looks for `libreoffice`, `soffice` and `pandoc` and never runs one; the GitHub and Gmail clients in the suite are stubs that record what they were asked to do.

## What is not proven

- **No live model inference runs in this suite.** Every team here is deterministic code; nothing in Phase 5B calls a model, so "the agent decided" is not a claim this document makes about anything.

- **The external binaries are looked for, never run.** `doc_convert` reports `libreoffice`, `soffice` and `pandoc` as absent when they are absent and converts nothing either way, and `gamedev_3d` and `media` report the same for Blender, Unity and rendering. No machine here has them, so no converted document was ever inspected.

- **The handoff is carried in the process that made it.** A saga resumed after a restart cannot see the step before it and refuses; nothing in Phase 5B persists a handoff for a later process to pick up.

- **Gap 4 is still bounded.** The browser's own copy of a download is deleted after the cancel and its absence reported, but Chromium may still write the file before the cancel lands. Phase 5B does not change that.

- **TLS is proven against a local self-signed certificate**, not a public chain, on both the connector transport and the browser launch pin. The suite makes no network calls.

- **`timeout_s` is declared and checked but not enforced.** Every manifest has one, the manifest refuses a value outside its range, and nothing in Phase 5B interrupts a plugin that runs past it: the bridge calls `plugin.run()` synchronously.

- **A Markdown deck cannot carry a line break inside a card.** The `.md` export writes `Q:` and `A:` lines and the import reads exactly that, so a card whose front or back contains a newline does not survive the round trip; `.json`, `.csv` and `.tsv` do, and a test pins both halves of that.

- **`margin_calc` gives no tax credit on a loss.** Tax is zero when operating profit is not positive, so `net_profit` never rises above the loss the period made. This plugin models an operating period, not a tax return, and a credit is not modelled.

- **`tools/smoke_live_connectors.py` has never made a live call in this repository.** It needs real keys and exits 2 when none are configured, so a run that did not happen cannot read as a pass.

## The diff

The block below is `git diff --stat b103cfb..6abb67d`, taken from git for that range: the whole of Phase 5B, 46 files changed, 17628 insertions(+), 241 deletions(-). This document's own commits come after `6abb67d` and are not in it.

Two ranges are in play and both are named here rather than left to be inferred. The block is the code range `b103cfb..6abb67d`. The single diff handed over with this pass is `git diff 105e556..<the report commit>`, which is this pass only: the eighteen findings of the independent read and every commit that closes them, plus this document and the two tools that build it. Everything before `105e556` was handed over with the previous package and is not repeated here, so the two ranges are not the same and neither is presented as the other.

The report file has a row of its own in the block, and that row is its line count at the commit the range ends on, not at this printing: 600 lines in the block against 624 in the file that ships.

```
 README.md                        |    30 +-
 core/agents/contract.py          |    18 +-
 core/agents/orchestrator.py      |   109 +-
 core/agents/sandbox.py           |    37 +-
 core/agents/teams/_common.py     |   231 +
 core/agents/teams/business.py    |   419 ++
 core/agents/teams/comms.py       |    12 +-
 core/agents/teams/education.py   |   449 ++
 core/agents/teams/engineering.py |    11 +-
 core/agents/teams/gamedev_3d.py  |     8 +
 core/agents/teams/marketing.py   |   459 ++
 core/agents/teams/media.py       |     6 +-
 core/agents/teams/office.py      |   310 ++
 core/approval.py                 |    21 +-
 core/browser/credentials.py      |    79 +-
 core/browser/driver.py           |     8 +-
 core/browser/operator.py         |     6 +
 core/browser/policy.py           |    33 +-
 core/browser/public_suffixes.py  | 10642 +++++++++++++++++++++++++++++++++++++
 core/browser/recovery.py         |     2 +-
 core/browser/transfers.py        |    14 +-
 core/connectors.py               |    11 +
 core/master_agent.py             |     5 +-
 core/saga.py                     |   224 +-
 core/secrets.py                  |    30 +
 core/vault.py                    |    16 +
 core/workflows.py                |   104 +-
 main.py                          |   148 +-
 sovereign-twin-5b-report.md      |   600 +++
 tests/test_phase4a.py            |    32 +
 tests/test_phase4b.py            |    68 +
 tests/test_phase4c_01.py         |    89 +
 tests/test_phase4c_03b.py        |    11 +
 tests/test_phase4c_04.py         |   176 +-
 tests/test_phase4d.py            |   140 +-
 tests/test_phase4d_01.py         |    15 +-
 tests/test_phase4d_cli.py        |    18 +
 tests/test_phase5_01.py          |     4 +-
 tests/test_phase5_02.py          |    82 +-
 tests/test_phase5b_01.py         |   644 +++
 tests/test_phase5b_02.py         |   894 ++++
 tools/build_5b_report.py         |   493 ++
 tools/update_public_suffixes.py  |   103 +
 tools/verify_5_report.py         |    36 +
 tools/verify_5b_report.py        |   236 +
 tools/verify_mutations.py        |   786 ++-
 46 files changed, 17628 insertions(+), 241 deletions(-)
```

