# sovereign-twin: Phase 4D, the master agent

Branch `feat/phase4-web-operator`, on top of `fa082d4` (the last 4C-4 commit). This document covers the whole phase: 17 commits, the last of which carries this report, 1071 tests, 110 mutations, and the diff block below, which is `git diff --stat fa082d4..c72b7e4`. Every number here is read from the artefact it describes when this document is built, and the build stops if two of them disagree. `0c7d3cc..c72b7e4` is the phase in context, and its totals are not a claim about this one.

## Errata

**Phase 4E corrected a claim this document made about pinning.** It is recorded here rather than edited away: a corrected claim that reads as though it was always right is worse than one that admits the correction.

**What this document said.** In "what is not proven" it said the service connectors "check a fixed host allowlist and refuse loopback, private, link-local and metadata addresses on the resolved URL, and they refuse redirects", and that the browser operator's hop check and the connection's own resolution "are two separate lookups".

**What was true on this range, and what the wording left out.** The connectors did a fixed-host check and then handed the URL to `urllib.request.urlopen`, which resolved the same name again at connect time. They were not pinned. The download stream had the same shape: a per-hop check, then httpx's own resolution. So the window named above applied to the connector and download paths as well as to the browser operator, which the sentence above does not say.

**What closed it.** Phase 4E, on this branch:

- `407eabf` - the connector transport connects to the address the guard validated, with `Host`, SNI and the certificate check still on the name
- `34034f6` - the download fetch sends each hop to the address it checked, with the name in `Host` and in httpcore's `sni_hostname` extension
- `f0c9fc1` - the browser's own DNS is pinned at launch with `--host-resolver-rules`, every allowed domain resolved and validated first, and `MAP * ~NOTFOUND` so an unlisted host fails closed

The "Gap 3 is open" sentence below is left exactly as it was written: this document describes `fa082d4..c72b7e4`, and on that range it was accurate. It is not a statement about the branch today.

## The commits

| Commit | What it did | Suite at that commit |
| --- | --- | --- |
| `e64d7c6` | 4D-1: one runtime for the store, the gate and the audit log, an anchor pin, and a spec registry | 956 |
| `2a3f0aa` | 4C-4 report: the baseline row is read from that commit, not remembered | 956 |
| `06f8f26` | 4C-4 report: the document's own row describes where it actually sits | 956 |
| `b66899e` | 4D-1 fixes: the reference the gate issued, the vault that actually registers, and a pin that refuses corrupt input | 975 |
| `516109b` | 4D-1: a pin at genesis describes the genesis, and a constructor cannot leak the runtime | 983 |
| `4023e04` | 4D-2: the connector guards, the error taxonomy, and two approval channels | 1023 |
| `d7e5888` | 4D-2 fix: the redactor that was stored and never called, and a refusal that named nobody | 1027 |
| `6d63ad8` | 4D-3a: the three canonical workflows | 1046 |
| `bd43526` | 4D-3b: the workflow CLI, and a stage root that cannot default to the cwd | 1069 |
| `0f98c1f` | 4D report: six commits, every number read from the artefact that owns it | 1069 |
| `815e1bf` | 4D report: the numbers from the final tree, and a table that ends with this document | 1071 |
| `1981802` | 4D report: the runner commands are wrapped, not clipped | 1071 |
| `1115450` | 4D report: the pytest invocations are wrapped too | 1071 |
| `aa4c3e7` | 4C-4 report: the row for the tree it ships with, at 1071 tests | 1071 |
| `70b5e4a` | 4D report: regenerated after the 4C-4 row, so the table lists that commit | 1071 |
| `a91195d` | 4D report: the block is git's bytes, and the verifier compares raw text | 1071 |
| `c72b7e4` | 4D report: the block settles on the document it ships with | 1071 |
| this document | the report as it ships, with the 4E errata above, and no test | 1071 |

The suite at this commit is **1071** tests, run as two invocations of one runner (a single command here is capped at 120 seconds) and cross-checked by a second runner over the same halves. Both are printed verbatim below.

## The two runners

```
python3 -m unittest tests.test_phase4a tests.test_phase4b tests.test_phase4c_01 \
    tests.test_stage1 tests.test_stage2 tests.test_stage3
/usr/lib/python3.10/tempfile.py:1008: ResourceWarning: Implicitly cleaning up <TemporaryDirectory '/tmp/tmpz8bikvcp'>
  _warnings.warn(warn_message, ResourceWarning)
/usr/lib/python3.10/tempfile.py:1008: ResourceWarning: Implicitly cleaning up <TemporaryDirectory '/tmp/tmpygxqvulk'>
  _warnings.warn(warn_message, ResourceWarning)
/usr/lib/python3.10/tempfile.py:1008: ResourceWarning: Implicitly cleaning up <TemporaryDirectory '/tmp/tmpwc37mj4p'>
  _warnings.warn(warn_message, ResourceWarning)
----------------------------------------------------------------------
Ran 655 tests in 60.266s

OK

python3 -m unittest tests.test_phase4c_02_js tests.test_phase4c_03b \
    tests.test_phase4c_04 tests.test_review_fixes tests.test_phase4d_01 \
    tests.test_phase4d_02 tests.test_phase4d tests.test_phase4d_cli
----------------------------------------------------------------------
Ran 416 tests in 44.217s

OK
approval needed: workflow wf, step send, action send [REDACTED], reference ref-1, expires 1.0
approval needed: workflow wf, step send, action send owner, reference ref-1, expires 99.0
```
The same halves under pytest:

```
python3 -m pytest -q tests/test_phase4a.py tests/test_phase4b.py \
    tests/test_phase4c_01.py tests/test_stage1.py tests/test_stage2.py \
    tests/test_stage3.py
......................................................... [  8%]
........................................................................ [ 19%]
........................................................................ [ 30%]
........................................................................ [ 41%]
.................................................................... [ 52%]
............................................................................ [ 63%]
................................................................. [ 73%]
.................................................................................................................... [ 91%]
.........................................................            [100%]
655 passed, 126 subtests passed in 62.45s (0:01:02)

python3 -m pytest -q tests/test_phase4c_02_js.py tests/test_phase4c_03b.py \
    tests/test_phase4c_04.py tests/test_review_fixes.py tests/test_phase4d_01.py \
    tests/test_phase4d_02.py tests/test_phase4d.py tests/test_phase4d_cli.py
........................................................................ [ 17%]
................................................................... [ 33%]
........................................................................ [ 50%]
........................................................................ [ 68%]
........................................................................ [ 85%]
.............................................................            [100%]
=============================== warnings summary ===============================
<frozen importlib._bootstrap>:283
  <frozen importlib._bootstrap>:283: DeprecationWarning: the load_module() method is deprecated and slated for removal in Python 3.12; use exec_module() instead

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
416 passed, 1 warning, 5 subtests passed in 47.97s
```

## What each commit added

| Commit | Phase | What it added |
| --- | --- | --- |
| `e64d7c6` | 4D-1 | 4D-1: one runtime for the store, the gate and the audit log, an anchor pin, and a spec registry |
| `2a3f0aa` | 4C-4 doc | 4C-4 report: the baseline row is read from that commit, not remembered |
| `06f8f26` | 4C-4 doc | 4C-4 report: the document's own row describes where it actually sits |
| `b66899e` | 4D-1 | 4D-1 fixes: the reference the gate issued, the vault that actually registers, and a pin that refuses corrupt input |
| `516109b` | 4D-1 | 4D-1: a pin at genesis describes the genesis, and a constructor cannot leak the runtime |
| `4023e04` | 4D-2 | 4D-2: the connector guards, the error taxonomy, and two approval channels |
| `d7e5888` | 4D-2 | 4D-2 fix: the redactor that was stored and never called, and a refusal that named nobody |
| `6d63ad8` | 4D-3a | 4D-3a: the three canonical workflows |
| `bd43526` | 4D-3b | 4D-3b: the workflow CLI, and a stage root that cannot default to the cwd |
| `0f98c1f` | 4D | 4D report: six commits, every number read from the artefact that owns it |
| `815e1bf` | 4D | 4D report: the numbers from the final tree, and a table that ends with this document |
| `1981802` | 4D | 4D report: the runner commands are wrapped, not clipped |
| `1115450` | 4D | 4D report: the pytest invocations are wrapped too |
| `aa4c3e7` | 4C-4 doc | 4C-4 report: the row for the tree it ships with, at 1071 tests |
| `70b5e4a` | 4D | 4D report: regenerated after the 4C-4 row, so the table lists that commit |
| `a91195d` | 4D | 4D report: the block is git's bytes, and the verifier compares raw text |
| `c72b7e4` | 4D | 4D report: the block settles on the document it ships with |

## The 4D test files

| File | Tests | What it covers |
| --- | --- | --- |
| `tests/test_phase4d.py` | 19 | Phase 4D-3 tests: the three canonical workflows, end to end and offline. |
| `tests/test_phase4d_01.py` | 56 | Phase 4D-1 tests: the unified runtime, the audit anchor and the spec registry. |
| `tests/test_phase4d_02.py` | 51 | Phase 4D-2 tests: the connector guards, offline. |
| `tests/test_phase4d_cli.py` | 25 | Phase 4D-3b tests: the workflow CLI, offline. |

151 tests in these files, out of 1071 in the suite.

## The mutation check

110 mutations, one per guard the phase adds. Each line is a run of the one test that is supposed to notice the guard's absence: the test passes on the code as written, and fails when the guard is removed. A mutation that cannot be killed is not counted; it is removed and said so in the commit that removed it.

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
```

## What is not proven

These are limits of the code in this phase, stated here so that the document does not claim more than the code does.

- **One host.** The saga, the approval gate and the audit log share one SQLite file. Two threads and two processes on that file are coordinated by the compare-and-swap and the busy timeout; two hosts are not coordinated at all, and nothing here claims a distributed lock. The volume in `docker-compose.yml` is the honest scope: one machine, one file.

- **The audit pin is a lag, not an atomic pair.** The chain is verified before every state-changing call and the sidecar pin is advanced after it, in a separate write. A crash between the database commit and the pin write leaves the pin one step behind. That is safe - a stale pin still verifies against a longer chain, and a pin at genesis now verifies growth through the first entry's `prev_hash` - but the two do not commit together, and this document does not say they do.

- **The pin is local.** It detects an accidental rollback, a truncation or a rewritten tail on this host. It cannot detect a replacement of the host and the sidecar together, and it is not notarisation. `flock` serialises two local writers; on a platform without `fcntl` only the in-process lock remains.

- **The Telegram approval reference lives in process memory.** The owner channel keeps the raw token under its reference in memory and drops it when the owner answers. An approval that spans a restart must be re-issued through the saga's own `describe()`/`live_token()` path; a stale reference is refused rather than guessed at.

- **Gap 3 is open: the DNS rebinding window.** The service connectors check a fixed host allowlist and refuse loopback, private, link-local and metadata addresses on the resolved URL, and they refuse redirects. Arbitrary URLs through the browser operator still pass the 4C `UrlGuardrail`, whose hop check and the connection's own resolution are two separate lookups. That gap is unchanged and must be closed before unattended exposure to untrusted external URLs.

- **Gap 1 is open: `no_next` is not proof of completeness.** The browser workflow carries `pagination_status` in its step result precisely so a caller cannot mistake a selector that stopped for a page that ended, but the value is reported, not proven.

- **Gap 2 is open: the chunked-download test checks a close-delimited body, not chunk framing.** No 4D test changes that.

- **Gap 4 is open: the download cancel race.** The workflows isolate downloads inside a per-workflow staging directory and the compensator removes only that directory, after resolving it inside the delivery root. The underlying Playwright temp-file race in the delivery engine is untouched.

- **The connectors are tested against stubs.** No 4D test makes a live call to GitHub, Gmail or Telegram. "Real" here means a complete client surface plus offline tests against injected transports, not a verified handshake.

- **Adapter discovery is asymmetric, on purpose.** `workflow_adapters()` builds the GitHub, Gmail and Telegram adapters from the tools a system already has, while the browser and delivery adapters are passed explicitly by the caller that owns the delivery root. The asymmetry is the point: the three service adapters need only a client, and the other two need a directory somebody chose.

## The diff

The block below is `git diff --stat fa082d4..c72b7e4`, taken from git for that range. The report's own row in it is the copy of this file that the range contains; this document ships with the errata above it, so the shipped file is longer than its own row says, and that is the range doing its job rather than a number that drifted. The whole phase in context is `0c7d3cc..c72b7e4`: 37 files changed, 12502 insertions(+), 561 deletions(-).

```
 README.md                     |  10 +-
 core/connectors.py            | 517 ++++++++++++++++++++++++++++++++
 core/master_agent.py          | 670 ++++++++++++++++++++++++++++++++++++++++++
 core/workflows.py             | 286 ++++++++++++++++++
 main.py                       | 177 ++++++++++-
 sovereign-twin-4C-4-report.md |  14 +-
 sovereign-twin-4D-report.md   | 253 ++++++++++++++++
 tests/test_phase4d.py         | 326 ++++++++++++++++++++
 tests/test_phase4d_01.py      | 657 +++++++++++++++++++++++++++++++++++++++++
 tests/test_phase4d_02.py      | 490 ++++++++++++++++++++++++++++++
 tests/test_phase4d_cli.py     | 298 +++++++++++++++++++
 tools/build_4c4_report.py     | 110 +++++--
 tools/build_4d_report.py      | 390 ++++++++++++++++++++++++
 tools/verify_4c4_report.py    |  44 ++-
 tools/verify_4d_report.py     | 121 ++++++++
 tools/verify_mutations.py     | 342 +++++++++++++++++++++
 16 files changed, 4669 insertions(+), 36 deletions(-)
```

