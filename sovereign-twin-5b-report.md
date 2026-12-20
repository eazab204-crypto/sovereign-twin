# sovereign-twin: Phase 5B, the second wave of teams

Branch `feat/phase5b-teams`, on top of `b103cfb` (the Phase 5A report tip, left as it shipped). This document covers 28 commits and this report, 1403 tests, 294 mutations, and the diff block below, which is `git diff --stat b103cfb..893981d`. Every number is read from the artefact it describes when this document is built, and the build stops if two of them disagree.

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
| this document | the report as it ships, and no test | 1403 |

## The two runners

Both are the same halves of the same suite, run separately so one command never has to fit in a time limit, and their totals are compared.

The first runner (unittest), both halves:

```
Ran 792 tests in 63.630s
OK

Ran 611 tests in 54.032s
OK
```

The second runner (pytest), the same halves:

```
792 passed, 1 warning, 126 subtests passed in 66.84s (0:01:06)

611 passed, 1 warning, 5 subtests passed in 55.47s
```

## The mutation check

294 entries, each one a guard removed from a copy of the tree with the named test run against it. A line is only OK when that test passes on the clean tree and then, with the guard broken, either fails an assertion of its own or raises inside itself; the two are printed differently so the count does not hide the difference. A mutated tree that cannot be loaded, an ERROR from a module that no longer parses, and a FAIL naming some other test are all MISMATCH: a test that never ran is not a kill.

Of those, 256 are kills by a failed assertion of the named test and 38 are kills where the mutated code raised inside it.

```
OK(error) the origin guard reads the live page instead of the initial URL: ran 1, passes clean, raises inside the named test when the guard is broken
OK       a pattern the linear engine refuses is compiled anyway: ran 1, passes clean, fails when the guard is broken
OK       the pattern byte cap is dropped: ran 1, passes clean, fails when the guard is broken
OK       the subject byte cap is dropped: ran 1, passes clean, fails when the guard is broken
OK       a missing engine falls back to the backtracking one: ran 1, passes clean, fails when the guard is broken
OK       the stream stops counting bytes: ran 1, passes clean, fails when the guard is broken
OK       the consent climb stops at the shadow boundary: ran 1, passes clean, fails when the guard is broken
OK(error) the click resolves the label in the top document: ran 1, passes clean, raises inside the named test when the guard is broken
OK       the download stops forwarding the allowlist: ran 1, passes clean, fails when the guard is broken
OK(error) the stored-hint path skips the destructive label check: ran 1, passes clean, raises inside the named test when the guard is broken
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
OK(error) the hop check compares every hop with the page, not with the hop before it: ran 1, passes clean, raises inside the named test when the guard is broken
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
OK(error) the audit append takes no write lock: ran 1, passes clean, raises inside the named test when the guard is broken
OK(error) the approval and its audit entry commit separately: ran 1, passes clean, raises inside the named test when the guard is broken
OK(error) a redirect to a scheme other than http is followed: ran 1, passes clean, raises inside the named test when the guard is broken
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
OK(error) the audit entry commits outside the transition: ran 1, passes clean, raises inside the named test when the guard is broken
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
OK(error) an unnamed action is delivered as unknown: ran 1, passes clean, raises inside the named test when the guard is broken
OK       a vault built with another redactor is accepted: ran 1, passes clean, fails when the guard is broken
OK(error) something that is not a vault is accepted: ran 1, passes clean, raises inside the named test when the guard is broken
OK       a credential key nested in a list is accepted: ran 1, passes clean, fails when the guard is broken
OK       a credential key nested in a mapping is accepted: ran 1, passes clean, fails when the guard is broken
OK       status does not re-redact the approval it attaches: ran 1, passes clean, fails when the guard is broken
OK       a refused open leaks its runtime: ran 1, passes clean, fails when the guard is broken
OK       a pin on an empty log is not compared: ran 1, passes clean, fails when the guard is broken
OK       a first entry may chain from anywhere: ran 1, passes clean, fails when the guard is broken
OK(error) a log with no first entry is accepted: ran 1, passes clean, raises inside the named test when the guard is broken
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
OK(error) the draft step may retry: ran 1, passes clean, raises inside the named test when the guard is broken
OK       a read step counts as a pivot: ran 1, passes clean, fails when the guard is broken
OK       a workflow id may escape the stage root: ran 1, passes clean, fails when the guard is broken
OK       an artifact outside the root is unlinked: ran 1, passes clean, fails when the guard is broken
OK       the approval binding ignores the payload: ran 1, passes clean, fails when the guard is broken
OK(error) a token may arrive as an argument: ran 1, passes clean, raises inside the named test when the guard is broken
OK       the token may be read without the stdin flag: ran 1, passes clean, fails when the guard is broken
OK       the stage root may default to the working directory: ran 1, passes clean, fails when the guard is broken
OK       a relative dot is a delivery root: ran 1, passes clean, fails when the guard is broken
OK       a failed audit check exits zero: ran 1, passes clean, fails when the guard is broken
OK(error) check is no longer dispatched: ran 1, passes clean, raises inside the named test when the guard is broken
OK       the pinned connection dials the name instead of the checked address: ran 1, passes clean, fails when the guard is broken
OK       the transport resolves the name a second time at send: ran 1, passes clean, fails when the guard is broken
OK       SNI carries the address instead of the name: ran 1, passes clean, fails when the guard is broken
OK(error) a resolved address is used without being checked: ran 1, passes clean, raises inside the named test when the guard is broken
OK(error) the pinned address is computed and then not used: ran 1, passes clean, raises inside the named test when the guard is broken
OK       the SNI extension is not set, so the handshake names the address: ran 1, passes clean, fails when the guard is broken
OK(error) the Host header is not set, so the pinned request asks for the address: ran 1, passes clean, raises inside the named test when the guard is broken
OK(error) a hop with no pin is fetched unpinned instead of being refused: ran 1, passes clean, raises inside the named test when the guard is broken
OK       the operator judges each hop but does not pin the fetch to it: ran 1, passes clean, fails when the guard is broken
OK       the launch rules stop failing closed, so unlisted hosts resolve normally: ran 1, passes clean, fails when the guard is broken
OK       a wildcard domain is pinned as though it were concrete: ran 1, passes clean, fails when the guard is broken
OK(error) the launch pin is built and then not passed to the browser: ran 1, passes clean, raises inside the named test when the guard is broken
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
OK(error) a runtime with no pin never gets one: ran 1, passes clean, raises inside the named test when the guard is broken
OK(error) a restarted channel refuses the reference it asked about: ran 1, passes clean, raises inside the named test when the guard is broken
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
OK(error) a missing root silently becomes the working directory: ran 1, passes clean, raises inside the named test when the guard is broken
OK       taint is dropped when a result says it is clean: ran 1, passes clean, fails when the guard is broken
OK       an ambiguous capability silently picks the first claimant: ran 1, passes clean, fails when the guard is broken
OK(error) an unknown capability falls through to something: ran 1, passes clean, raises inside the named test when the guard is broken
OK       a gated plugin runs without an approval: ran 1, passes clean, fails when the guard is broken
OK       the handoff drops the upstream taint: ran 1, passes clean, fails when the guard is broken
OK       the research team reports an unproven walk as complete: ran 1, passes clean, fails when the guard is broken
OK(error) the engineering team inspects a workspace it was never given: ran 1, passes clean, raises inside the named test when the guard is broken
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
OK(error) a handoff is passed on whole and breaks the next strict schema: ran 1, passes clean, raises inside the named test when the guard is broken
OK       the workflow id never reaches the browser: ran 1, passes clean, fails when the guard is broken
OK       a run is dispatched under the first capability the plugin declares: ran 1, passes clean, fails when the guard is broken
OK       a list answer from a connector becomes an empty result: ran 1, passes clean, fails when the guard is broken
OK       an explicit zero entry budget becomes the default: ran 1, passes clean, fails when the guard is broken
OK       an explicit zero byte cap becomes the default: ran 1, passes clean, fails when the guard is broken
OK       a file is staged into the delivery root without being asked: ran 1, passes clean, fails when the guard is broken
OK       a wildcard is allowed in approval_tools: ran 1, passes clean, fails when the guard is broken
OK(error) an output that is not an object is passed to dict(): ran 1, passes clean, raises inside the named test when the guard is broken
OK       a capability that disagrees with the operation is accepted: ran 1, passes clean, fails when the guard is broken
OK       a gated step does not say who cleared its gate: ran 1, passes clean, fails when the guard is broken
OK       a url outside the declared domains is fetched anyway: ran 1, passes clean, fails when the guard is broken
OK(error) the output schema is applied to an answer that never happened: ran 1, passes clean, raises inside the named test when the guard is broken
OK       a result from another team is accepted: ran 1, passes clean, fails when the guard is broken
OK(error) a value JSON cannot carry reaches the serialiser: ran 1, passes clean, raises inside the named test when the guard is broken
OK(error) a manifest does not list the domains and tools it declares: ran 1, passes clean, raises inside the named test when the guard is broken
OK       a secret in a key is written out in the clear: ran 1, passes clean, fails when the guard is broken
OK       a boolean is written as a triangle count: ran 1, passes clean, fails when the guard is broken
OK       a negative entry budget returns an empty listing: ran 1, passes clean, fails when the guard is broken
OK       staging that cannot happen reports success: ran 1, passes clean, fails when the guard is broken
OK       an absolute path is refused without a record: ran 1, passes clean, fails when the guard is broken
OK       a required input that is only an optional output passes the build: ran 1, passes clean, fails when the guard is broken
OK       a github operation without the path the adapter needs is sent anyway: ran 1, passes clean, fails when the guard is broken
OK(error) the cli builds its audit log from the raw state_dir string: ran 1, passes clean, raises inside the named test when the guard is broken
OK       a receipt is not checked for reuse: ran 1, passes clean, fails when the guard is broken
OK       a receipt is claimed for a binding it was not issued for: ran 1, passes clean, fails when the guard is broken
OK(error) a string is accepted where a receipt is required: ran 1, passes clean, raises inside the named test when the guard is broken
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
OK(error) an unconstrained producer is accepted into an enum consumer: ran 1, passes clean, raises inside the named test when the guard is broken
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
OK(error) a float is accepted where a decimal string was required: ran 1, passes clean, raises inside the named test when the guard is broken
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
OK(error) the handoff is not carried to the step after it: ran 1, passes clean, raises inside the named test when the guard is broken
OK       a Wave-2 team is registered without the root it works in: ran 1, passes clean, fails when the guard is broken
OK(error) a Phase 5A team's resolver entry defaults to an empty string: ran 1, passes clean, raises inside the named test when the guard is broken
OK(error) a positive cash flow is held to a schema that cannot carry a null: ran 1, passes clean, raises inside the named test when the guard is broken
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
OK(error) the carried handoff ignores the workflow it belongs to: ran 1, passes clean, raises inside the named test when the guard is broken
OK       a Wave-2 artifact is checked against no root: ran 1, passes clean, fails when the guard is broken
OK       a write is allowed an extension the action does not declare: ran 1, passes clean, fails when the guard is broken
OK       a sponsored post with custom terms gets no disclosure check: ran 1, passes clean, fails when the guard is broken
OK       a currency may carry a trailing newline: ran 1, passes clean, fails when the guard is broken
OK(error) a post_github body is parked where the adapter never looks: ran 1, passes clean, raises inside the named test when the guard is broken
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
```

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

The block below is `git diff --stat b103cfb..893981d`, taken from git for that range, and it is the same range the diff handed over with this document covers: 23 files changed, 5220 insertions(+), 66 deletions(-). This document's own commits come after `893981d` and are not in it, so the block and the handed-over diff describe the same code and nobody has to reconcile two ranges. The report file has a row of its own in the block, and that row is its line count at the commit the range ends on, not at this printing: 448 lines in the block against 454 in the file that ships. Two ranges are in play and both are named here: this block is the code range `b103cfb..893981d`, and the single diff handed over with the pass is `git diff b103cfb..<the report commit>`, which is this range plus this document and the two tools that build it.

```
 README.md                        |  10 +-
 core/agents/contract.py          |  18 +-
 core/agents/orchestrator.py      | 104 ++++-
 core/agents/sandbox.py           |  37 +-
 core/agents/teams/_common.py     | 231 +++++++++++
 core/agents/teams/business.py    | 394 ++++++++++++++++++
 core/agents/teams/comms.py       |  12 +-
 core/agents/teams/education.py   | 446 ++++++++++++++++++++
 core/agents/teams/engineering.py |  11 +-
 core/agents/teams/gamedev_3d.py  |   8 +
 core/agents/teams/marketing.py   | 459 +++++++++++++++++++++
 core/agents/teams/media.py       |   6 +-
 core/agents/teams/office.py      | 310 ++++++++++++++
 main.py                          | 106 ++++-
 sovereign-twin-5b-report.md      | 448 ++++++++++++++++++++
 tests/test_phase5_01.py          |   4 +-
 tests/test_phase5_02.py          |  73 +++-
 tests/test_phase5b_01.py         | 633 ++++++++++++++++++++++++++++
 tests/test_phase5b_02.py         | 867 +++++++++++++++++++++++++++++++++++++++
 tools/build_5b_report.py         | 326 +++++++++++++++
 tools/verify_5_report.py         |  36 ++
 tools/verify_5b_report.py        | 228 ++++++++++
 tools/verify_mutations.py        | 519 ++++++++++++++++++++++-
 23 files changed, 5220 insertions(+), 66 deletions(-)
```

