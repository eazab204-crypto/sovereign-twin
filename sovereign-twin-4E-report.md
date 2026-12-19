# sovereign-twin: Phase 4E, pinned resolution and the remaining gaps

Branch `feat/phase4-web-operator`, on top of `c72b7e4` (the last 4D commit). This document covers 19 commits and this report, 1130 tests, 137 mutations, and the diff block below, which is `git diff --stat c72b7e4..0334601`. Every number is read from the artefact it describes when this document is built, and the build stops if two of them disagree.

## What this phase was for

4D named a DNS rebinding window (Gap 3) and four smaller gaps, and left five limits it could only report. 4E closes the window on all three paths that had it, corrects the 4D document where its wording was narrower than the truth, and closes or bounds the rest. The item list below says which is which, in the same words the work was asked for.

## The items

| Item | State | Commit | What the state means |
| --- | --- | --- | --- |
| Gap 3, connectors pinned | closed | `407eabf` | the transport connects to the address the guard validated |
| Gap 3, raw fetch pinned | closed | `34034f6` | every download hop is sent to the address it was checked against |
| Gap 3, browser launch pinned | closed | `f0c9fc1` | the browser's DNS is pinned at launch and fails closed |
| 4D report errata | closed | `ff010b2` | the document says what it said, what was true, and what closed it |
| Gap 1, pagination completeness | closed | `3357114` | a missing control is reported as unproven, not complete |
| Gap 2, chunk framing | closed | `a347004` | a real Transfer-Encoding: chunked body is counted and cut off |
| Gap 4, download cancel race | bounded | `9061d29` | the browser's copy is deleted and reported; Chromium may still write before the cancel lands |
| Adapter discovery | closed | `8f670b0` | all five adapters are discovered the same way when a stage root is given |
| Live connector smoke | closed | `74bd21b` | an opt-in script makes one live call each and exits 2 when nothing is configured |
| State lock | closed | `4b11dde` | one writer per state directory, behind a seam that says whether it is cross-process |
| Audit-pin lag reconciliation | closed | `b8c39f7` | a pin left behind by a crash is verified and closed on open, and the reconciliation is reported |
| Telegram approval rehydration | closed | `0334601` | the question is written down without the token, and an owner's tap after a restart still grants |

## The commits

| Commit | What it did | Suite at that commit |
| --- | --- | --- |
| `407eabf` | 4E-1: pin the connector transport to the address the guard checked | 1071 |
| `ae8a01d` | 4E-1: README counts follow the suite (1078 tests, test_phase4d_02 51) | 1078 |
| `db474df` | 4E-1: repoint the stale guard-ordering mutation at the pinned send | 1078 |
| `34034f6` | 4E-2: pin the raw-content fetch to the address each hop was checked against | 1092 |
| `f0c9fc1` | 4E-3: pin the browser's DNS at launch, fail closed for unlisted hosts | 1105 |
| `ff010b2` | 4E-4: the 4D report carries an errata, and both reports are pinned to their ranges | 1105 |
| `d490396` | 4E-4: the 4D report's opening line counts its own commits honestly | 1105 |
| `3357114` | 4E-5: Gap 1, a missing next control is not a finished list | 1107 |
| `a347004` | 4E-6: Gap 2, the chunked test covers chunk framing at last | 1108 |
| `9061d29` | 4E-7: Gap 4, the browser's own copy is deleted and its absence reported | 1112 |
| `8f670b0` | 4E-8: adapter discovery is symmetric when a stage root is given | 1114 |
| `74bd21b` | 4E-9: an opt-in live smoke script for the three connectors | 1117 |
| `4b11dde` | 4E-10: one writer per state directory, behind a seam | 1122 |
| `d367b93` | 4E report: the nine items, both runners, the mutation block and the diff | 1122 |
| `817bc6e` | 4E report: regenerated after its own commit, so the table lists it | 1122 |
| `b63fc4b` | 4E report: the range is pinned to the last code commit | 1122 |
| `8ebbc81` | 4E report: items 5 and 6 are named as not done, and the ranges agree | 1122 |
| `b8c39f7` | 4E-11: item 5, a pin left behind by a crash is closed on open | 1125 |
| `0334601` | 4E-12: item 6, the approval question survives a restart | 1130 |
| this document | the report as it ships, and no test | 1130 |

## The two runners

Both are the same halves of the same suite, run separately so one command never has to fit in a time limit, and their totals are compared.

The first runner (unittest), both halves:

```
/usr/lib/python3.10/tempfile.py:1008: ResourceWarning: Implicitly cleaning up <TemporaryDirectory '/tmp/tmpb_9gdjfz'>
  _warnings.warn(warn_message, ResourceWarning)
/usr/lib/python3.10/tempfile.py:1008: ResourceWarning: Implicitly cleaning up <TemporaryDirectory '/tmp/tmpw6c9fasy'>
  _warnings.warn(warn_message, ResourceWarning)
/usr/lib/python3.10/tempfile.py:1008: ResourceWarning: Implicitly cleaning up <TemporaryDirectory '/tmp/tmpt4z5ia4l'>
  _warnings.warn(warn_message, ResourceWarning)
----------------------------------------------------------------------
Ran 658 tests in 61.651s

OK

----------------------------------------------------------------------
Ran 472 tests in 55.786s

OK
approval needed: workflow wf, step send, action send [REDACTED], reference ref-1, expires 1.0
approval needed: workflow wf, step send, action send owner, reference ref-1, expires 99.0
```

The second runner (pytest), the same halves:

```
......................................................... [  8%]
........................................................................ [ 19%]
........................................................................ [ 30%]
........................................................................ [ 41%]
.................................................................... [ 51%]
............................................................................ [ 63%]
................................................................. [ 73%]
.................................................................................................................... [ 90%]
............................................................         [100%]
658 passed, 126 subtests passed in 61.86s (0:01:01)

........................................................................ [ 15%]
........................................................................ [ 30%]
................................................................... [ 44%]
........................................................................ [ 59%]
........................................................................ [ 75%]
........................................................................ [ 90%]
.............................................                            [100%]
=============================== warnings summary ===============================
<frozen importlib._bootstrap>:283
  <frozen importlib._bootstrap>:283: DeprecationWarning: the load_module() method is deprecated and slated for removal in Python 3.12; use exec_module() instead

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
472 passed, 1 warning, 5 subtests passed in 53.75s
```

## The mutation check

137 entries, each one a guard removed from a copy of the tree with the named test run against it. A line is only OK when that test passes on the clean tree and fails with the guard broken, and when it actually ran.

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
OK       a success lifts a quarantine: ran 1, passes clean, fails when the guard is broken
OK       the redirect chain is not kept on the result: ran 1, passes clean, fails when the guard is broken
OK       an approval is not bound to the action it was granted for: ran 1, passes clean, fails when the guard is broken
OK       a spent approval can be spent again: ran 1, passes clean, fails when the guard is broken
OK       an expired approval is accepted: ran 1, passes clean, fails when the guard is broken
OK       the audit hash does not cover the entry before it: ran 1, passes clean, fails when the guard is broken
OK       the approval row is stored before it is redacted: ran 1, passes clean, fails when the guard is broken
OK       the chain verifier accepts what it is shown: ran 1, passes clean, fails when the guard is broken
OK       a directly appended entry is stored unredacted: ran 1, passes clean, fails when the guard is broken
OK       the audit append takes no write lock: ran 1, passes clean, fails when the guard is broken
OK       the approval and its audit entry commit separately: ran 1, passes clean, fails when the guard is broken
OK       a redirect to a scheme other than http is followed: ran 1, passes clean, fails when the guard is broken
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
OK       the audit entry commits outside the transition: ran 1, passes clean, fails when the guard is broken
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
OK       an unnamed action is delivered as unknown: ran 1, passes clean, fails when the guard is broken
OK       a vault built with another redactor is accepted: ran 1, passes clean, fails when the guard is broken
OK       something that is not a vault is accepted: ran 1, passes clean, fails when the guard is broken
OK       a credential key nested in a list is accepted: ran 1, passes clean, fails when the guard is broken
OK       a credential key nested in a mapping is accepted: ran 1, passes clean, fails when the guard is broken
OK       status does not re-redact the approval it attaches: ran 1, passes clean, fails when the guard is broken
OK       a refused open leaks its runtime: ran 1, passes clean, fails when the guard is broken
OK       a pin on an empty log is not compared: ran 1, passes clean, fails when the guard is broken
OK       a first entry may chain from anywhere: ran 1, passes clean, fails when the guard is broken
OK       a log with no first entry is accepted: ran 1, passes clean, fails when the guard is broken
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
OK       the draft step may retry: ran 1, passes clean, fails when the guard is broken
OK       a read step counts as a pivot: ran 1, passes clean, fails when the guard is broken
OK       a workflow id may escape the stage root: ran 1, passes clean, fails when the guard is broken
OK       an artifact outside the root is unlinked: ran 1, passes clean, fails when the guard is broken
OK       the approval binding ignores the payload: ran 1, passes clean, fails when the guard is broken
OK       a token may arrive as an argument: ran 1, passes clean, fails when the guard is broken
OK       the token may be read without the stdin flag: ran 1, passes clean, fails when the guard is broken
OK       the stage root may default to the working directory: ran 1, passes clean, fails when the guard is broken
OK       a relative dot is a delivery root: ran 1, passes clean, fails when the guard is broken
OK       a failed audit check exits zero: ran 1, passes clean, fails when the guard is broken
OK       check is no longer dispatched: ran 1, passes clean, fails when the guard is broken
OK       the pinned connection dials the name instead of the checked address: ran 1, passes clean, fails when the guard is broken
OK       the transport resolves the name a second time at send: ran 1, passes clean, fails when the guard is broken
OK       SNI carries the address instead of the name: ran 1, passes clean, fails when the guard is broken
OK       a resolved address is used without being checked: ran 1, passes clean, fails when the guard is broken
OK       the pinned address is computed and then not used: ran 1, passes clean, fails when the guard is broken
OK       the SNI extension is not set, so the handshake names the address: ran 1, passes clean, fails when the guard is broken
OK       the Host header is not set, so the pinned request asks for the address: ran 1, passes clean, fails when the guard is broken
OK       a hop with no pin is fetched unpinned instead of being refused: ran 1, passes clean, fails when the guard is broken
OK       the operator judges each hop but does not pin the fetch to it: ran 1, passes clean, fails when the guard is broken
OK       the launch rules stop failing closed, so unlisted hosts resolve normally: ran 1, passes clean, fails when the guard is broken
OK       a wildcard domain is pinned as though it were concrete: ran 1, passes clean, fails when the guard is broken
OK       the launch pin is built and then not passed to the browser: ran 1, passes clean, fails when the guard is broken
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
OK       a runtime with no pin never gets one: ran 1, passes clean, fails when the guard is broken
OK       a restarted channel refuses the reference it asked about: ran 1, passes clean, fails when the guard is broken
OK       the pending approval is remembered with its token in the file: ran 1, passes clean, fails when the guard is broken
OK       the gate hands back a token for an approval nobody has answered: ran 1, passes clean, fails when the guard is broken
```

## What is not proven

- **The pins are proven at the socket and handshake level, not by a certificate chain against a public CA.** The connector transport is tested with the socket call it makes and the TLS context it uses; the browser pin is proven in real Chromium with the server's own SNI callback, against a self-signed test certificate. A live handshake to a public site is not part of the suite, because the suite makes no network calls.

- **The launch pin fails closed, so a site's subresources must be listed too.** A page that loads a script, stylesheet or image from a host outside `allowed_domains` loses it; that is measured in real Chromium by a test rather than assumed. Listing every host a site needs is a configuration cost of the pin, not a defect being hidden.

- **Gap 4 is bounded, not closed.** The browser's own copy is deleted after the cancel and its absence is reported, but Chromium may still write the file before the cancel lands. Closing it entirely needs the browser to download into a directory this code owns for the whole transfer, which is a change to how the context is launched and is not in this phase.

- **The connector smoke script has never made a live call in this repository.** It exists so a person can, and it exits 2 rather than 0 when no credential is set, so a run that did not happen cannot read as a pass.

## The diff

The block below is `git diff --stat c72b7e4..0334601`, taken from git for that range, and it is the same range the diff handed over with this document covers: 30 files changed, 3189 insertions(+), 109 deletions(-). This document's own commits come after `0334601` and are not in it, so the block and the handed-over diff describe the same code and nobody has to reconcile two ranges.

```
 README.md                          |  15 +-
 core/approval.py                   |  21 +
 core/browser/driver.py             |  68 ++-
 core/browser/extract.py            |  16 +-
 core/browser/launch_pin.py         | 126 +++++
 core/browser/operator.py           |  65 ++-
 core/browser/stream_download.py    |  62 ++-
 core/connectors.py                 | 170 ++++++-
 core/master_agent.py               |  55 ++-
 core/state_lock.py                 | 170 +++++++
 core/workflows.py                  |   4 +
 main.py                            |  16 +-
 sovereign-twin-4D-report.md        |  68 ++-
 sovereign-twin-4E-report.md        | 287 +++++++++++
 tests/fixtures/tls/pinned.test.crt |  19 +
 tests/fixtures/tls/pinned.test.key |  28 ++
 tests/test_phase4b.py              |   3 +
 tests/test_phase4c_01.py           |  68 ++-
 tests/test_phase4d.py              |  25 +-
 tests/test_phase4d_01.py           |   9 +-
 tests/test_phase4d_02.py           |  97 ++++
 tests/test_phase4d_cli.py          |  18 +
 tests/test_phase4e_01.py           | 941 +++++++++++++++++++++++++++++++++++++
 tools/build_4d_report.py           | 133 ++++--
 tools/build_4e_report.py           | 275 +++++++++++
 tools/smoke_live_connectors.py     | 105 +++++
 tools/verify_4c4_report.py         |  10 +-
 tools/verify_4d_report.py          |  64 ++-
 tools/verify_4e_report.py          | 160 +++++++
 tools/verify_mutations.py          | 200 +++++++-
 30 files changed, 3189 insertions(+), 109 deletions(-)
```

