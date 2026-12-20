# sovereign-twin: Phase 5A, specialized sub-agent plugins

Branch `feat/phase5-sub-agents`, on top of `4c232e0` (the Phase 4 promotion to main). This document covers 59 commits and this report, 1296 tests, 215 mutations, and the diff block below, which is `git diff --stat 4c232e0..515c138`. Every number is read from the artefact it describes when this document is built, and the build stops if two of them disagree.

## What this phase was for

Phase 4 gave this project a runtime that can be trusted with a browser, a delivery root and three service connectors. Phase 5A puts specialists on top of it: five plugins, each declaring exactly what it may do, running inside the same state lock, audit chain, approval gate and redactor rather than beside them. The item list below says what landed and what did not.

## The items

| Item | State | Commit | What the state means |
| --- | --- | --- | --- |
| 5-0, the dead list in the 4E builder | closed | `ce6de6c` | removed, with the 4E report and its verifier untouched |
| 5-1, plugin contract and registry | closed | `df8dd38` | manifests, strict schemas, the host approval floor and a registry that refuses a downgrade |
| 5-2, scoped sandbox and taint | closed | `58ab6ba` | only the declared tools and adapters, contained paths, and taint that never clears itself |
| 5-3, routing and the bridge | closed | `3c9c734` | one claimant or a refusal, every dispatch audited, every gated action spent through the gate |
| 5-4, the five first-wave teams | closed | `a0cf9a9` | research, engineering, gamedev_3d, media and comms, each wired to what the repository has |
| 5-5, discovery and the agents CLI | closed | `e7d7759` | a plugin appears only when its root or its client was given; list, run and validate |
| 5-6, an approval across a restart | closed | `09922ac` | an approval asked before a restart is spent after it, and the anchor is reconciled on open |
| 5-7, the report and its verifier | closed | `4630769` | every number in this document is re-derived by a verifier that fails on the first disagreement |
| education, office, marketing, business teams | deferred | `-` | deferred to Phase 5B rather than added as placeholders |

## The commits

| Commit | What it did | Suite at that commit |
| --- | --- | --- |
| `ce6de6c` | 5-0: drop the dead NOT_DONE_UNUSED list from the 4E builder | 1130 |
| `df8dd38` | 5-1: the plugin contract and the registry that keeps it | 1163 |
| `58ab6ba` | 5-2: a scoped context is the whole of a plugin's reach | 1176 |
| `3c9c734` | 5-3: deterministic routing, and the bridge that runs a plugin inside the runtime | 1188 |
| `a0cf9a9` | 5-4: the five first-wave teams, wired to what the repository already has | 1211 |
| `e7d7759` | 5-5: discovery by explicit root, and an agents CLI | 1220 |
| `09922ac` | 5-6: an approval asked before a restart is spent after it | 1222 |
| `4630769` | 5-7: the Phase 5A report builder and verifier | 1222 |
| `febd726` | 5-6: three tests that could not tell the guard from its neighbour | 1223 |
| `e32c183` | 5-7: the report's range ends at the last Phase 5 commit | 1223 |
| `30371bc` | 5-7: the report and its verifier read the same item list | 1223 |
| `122aac3` | 5-7: the report names its own branch, and the 4E verifier reads its own range | 1223 |
| `0bc0b73` | 5A-fix-1: findings 1 and 2 - payload-bound approvals, audited refusals, table dispatch | 1231 |
| `215b38b` | 5A-fix-2: a handoff pipeline is checked before it runs | 1234 |
| `8371064` | 5A-fix-3: the agents CLI has a runtime, a gate and honest exit codes | 1237 |
| `59f9a3e` | 5A-fix-4: the contract and team cleanups, each with the case that slips through | 1244 |
| `a4f8255` | 5A-fix-5: real adapters, and two verifiers that read their own commit | 1246 |
| `674274a` | 5A-fix-5: the report's range ends at the last 5A-fix code commit | 1246 |
| `d147977` | 5A-fix-6: one --token-stdin, not two | 1246 |
| `1937b86` | 5A-fix-7: the report's range ends at the CLI fix, not before it | 1246 |
| `2780e60` | 5A-fix-8: the flags a saga step carries, and the mutations that prove them | 1246 |
| `71da545` | 5A-fix-9: the suite total moves with the test that was added | 1247 |
| `e0b210e` | 5A-fix-10: the report's range ends at the suite total it quotes | 1247 |
| `1068211` | 5A-fix-11: the tree listing carries the same count as the prose | 1247 |
| `4fd9e7c` | 5A-fix-12: the report's range ends at the last README fix | 1247 |
| `2937725` | 5A-fix-13: the report as it ships, rebuilt from this tree | 1247 |
| `5362497` | 5A-fix2-1: the dispatch is recorded and typed before it acts | 1250 |
| `7d86467` | 5A-fix2-2: the CLI names its capability, and the comms answer is an answer | 1260 |
| `f2f219c` | 5A-fix2-3: an explicit zero is a budget, and a wildcard is not a tool name | 1260 |
| `0f47084` | 5A-fix2-4: eleven mutations for the guards this pass added | 1260 |
| `8dd5d58` | 5A-fix2-5: the report's range ends at the last 5A-fix-2 code commit | 1260 |
| `438d88d` | 5A-fix2-6: the idempotent mutation names the line it now guards | 1260 |
| `68f3dbc` | 5A-fix2-7: the report's range ends at the last mutation fix | 1260 |
| `96b1584` | 5A-fix2-8: the report as it ships, rebuilt from this tree | 1260 |
| `9cd5c24` | 5A-fix2-9: the runner block keeps the run, not the library's warning | 1260 |
| `f157404` | 5A-fix3-1: an absent adapter is unavailable, and only a completed answer is validated | 1262 |
| `4256c52` | 5A-fix3-2: a gated step runs on the approval the saga already holds | 1264 |
| `41230a7` | 5A-fix3-3: the capability has to be the one the operation belongs to | 1265 |
| `66f3b44` | 5A-fix3-4: the small holes, each with the case that slips through it | 1274 |
| `19095c5` | 5A-fix3-5: allowed_domains is enforced, and the timeout is named where it is not | 1275 |
| `0caeb1e` | 5A-fix3-6: the report's verifiers read the mutation list at the commit they describe | 1275 |
| `7840edb` | 5A-fix3-7: the comms operations are the adapters that exist | 1279 |
| `1e21ef6` | 5A-fix3-8: fourteen mutations for the guards this pass added | 1279 |
| `c5291aa` | 5A-fix3-9: the approval mutation names the branch it now guards | 1279 |
| `fb17ac2` | 5A-fix3-10: the report's range ends at the last 5A-fix-3 code commit | 1279 |
| `1b1f737` | 5A-fix3-11: the report as it ships, rebuilt from this tree | 1279 |
| `f6d1d19` | 5A-fix4-1: a spent approval is a receipt, not a string | 1284 |
| `83c3142` | 5A-fix4-2: one table decides which capability a comms operation is | 1290 |
| `fce8e64` | 5A-fix4-3: research is registered only when a browser client was given | 1290 |
| `e10af35` | 5A-fix4-4: a declared domain is a host, and only http(s) is fetched | 1292 |
| `a6485ef` | 5A-fix4-5: the minor cleanups, each measured | 1294 |
| `9495d02` | 5A-fix4-6: a handoff checks what is inside the property, not only its type | 1295 |
| `3f32134` | 5A-fix4-7: a mutation for every guard this pass added, and the timeout stays named | 1295 |
| `ae3a973` | 5A-fix4-8: the report's range ends at the last 5A-fix4 code commit | 1295 |
| `010ce5b` | 5A-fix4-9: the suite total counts the test that came with the retarget | 1296 |
| `c46c30d` | 5A-fix4-10: the report's range ends at the suite total it quotes | 1296 |
| `e54b26e` | 5A-fix4-11: one refusal path in the comms plugin | 1296 |
| `7ee5c8a` | 5A-fix4-12: the report's range ends at the last 5A-fix4 code commit | 1296 |
| `515c138` | 5A-fix4-13: the write-as-read mutation names the line the plugin uses now | 1296 |
| this document | the report as it ships, and no test | 1296 |

## The two runners

Both are the same halves of the same suite, run separately so one command never has to fit in a time limit, and their totals are compared.

The first runner (unittest), both halves:

```
Ran 714 tests in 72.752s
OK

Ran 582 tests in 62.445s
OK
```

The second runner (pytest), the same halves:

```
.................................................................... [ 93%]
................................................                         [100%]
714 passed, 126 subtests passed in 75.21s (0:01:15)

582 passed, 1 warning, 5 subtests passed in 64.71s (0:01:04)
```

## The mutation check

215 entries, each one a guard removed from a copy of the tree with the named test run against it. A line is only OK when that test passes on the clean tree and fails with the guard broken, and when it actually ran.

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
OK       a missing root silently becomes the working directory: ran 1, passes clean, fails when the guard is broken
OK       taint is dropped when a result says it is clean: ran 1, passes clean, fails when the guard is broken
OK       an ambiguous capability silently picks the first claimant: ran 1, passes clean, fails when the guard is broken
OK       an unknown capability falls through to something: ran 1, passes clean, fails when the guard is broken
OK       a gated plugin runs without an approval: ran 1, passes clean, fails when the guard is broken
OK       the handoff drops the upstream taint: ran 1, passes clean, fails when the guard is broken
OK       the research team reports an unproven walk as complete: ran 1, passes clean, fails when the guard is broken
OK       the engineering team inspects a workspace it was never given: ran 1, passes clean, fails when the guard is broken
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
OK       a handoff is passed on whole and breaks the next strict schema: ran 1, passes clean, fails when the guard is broken
OK       the workflow id never reaches the browser: ran 1, passes clean, fails when the guard is broken
OK       a run is dispatched under the first capability the plugin declares: ran 1, passes clean, fails when the guard is broken
OK       a list answer from a connector becomes an empty result: ran 1, passes clean, fails when the guard is broken
OK       an explicit zero entry budget becomes the default: ran 1, passes clean, fails when the guard is broken
OK       an explicit zero byte cap becomes the default: ran 1, passes clean, fails when the guard is broken
OK       a file is staged into the delivery root without being asked: ran 1, passes clean, fails when the guard is broken
OK       a wildcard is allowed in approval_tools: ran 1, passes clean, fails when the guard is broken
OK       an output that is not an object is passed to dict(): ran 1, passes clean, fails when the guard is broken
OK       a capability that disagrees with the operation is accepted: ran 1, passes clean, fails when the guard is broken
OK       a gated step does not say who cleared its gate: ran 1, passes clean, fails when the guard is broken
OK       a url outside the declared domains is fetched anyway: ran 1, passes clean, fails when the guard is broken
OK       the output schema is applied to an answer that never happened: ran 1, passes clean, fails when the guard is broken
OK       a result from another team is accepted: ran 1, passes clean, fails when the guard is broken
OK       a value JSON cannot carry reaches the serialiser: ran 1, passes clean, fails when the guard is broken
OK       a manifest does not list the domains and tools it declares: ran 1, passes clean, fails when the guard is broken
OK       a secret in a key is written out in the clear: ran 1, passes clean, fails when the guard is broken
OK       a boolean is written as a triangle count: ran 1, passes clean, fails when the guard is broken
OK       a negative entry budget returns an empty listing: ran 1, passes clean, fails when the guard is broken
OK       staging that cannot happen reports success: ran 1, passes clean, fails when the guard is broken
OK       an absolute path is refused without a record: ran 1, passes clean, fails when the guard is broken
OK       a required input that is only an optional output passes the build: ran 1, passes clean, fails when the guard is broken
OK       a github operation without the path the adapter needs is sent anyway: ran 1, passes clean, fails when the guard is broken
OK       the cli builds its audit log from the raw state_dir string: ran 1, passes clean, fails when the guard is broken
OK       a receipt is not checked for reuse: ran 1, passes clean, fails when the guard is broken
OK       a receipt is claimed for a binding it was not issued for: ran 1, passes clean, fails when the guard is broken
OK       a string is accepted where a receipt is required: ran 1, passes clean, fails when the guard is broken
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
```

## What is not done

- **The `education`, `office`, `marketing` and `business` teams are deferred to Phase 5B.** They are not registered as placeholders: a team that answers a capability with nothing behind it is worse than a team that is absent, because the router would route to it.

- **Phase 6 (self-learning) and Phase 7 (Docker) are not started.**

## What is not proven

- **No live model inference runs in this suite.** Every plugin here is deterministic code; nothing in Phase 5A calls an LLM, so "the agent decided" is not a claim this document makes about anything.

- **The external binaries are looked for, never run.** `gamedev_3d` reports Blender or Unity as absent when they are absent and builds nothing either way; `media` reports the same for rendering. No CI machine has them, so the built-artefact path is not proven here.

- **Gap 4 is still bounded.** The browser's own copy of a download is deleted after the cancel and its absence reported, but Chromium may still write the file before the cancel lands. Phase 5A does not change that.

- **TLS is proven against a local self-signed certificate**, not a public chain, on both the connector transport and the browser launch pin. The suite makes no network calls.

- **`timeout_s` is declared and checked but not enforced.** Every manifest has one, the manifest refuses a value outside its range, and nothing in Phase 5A interrupts a plugin that runs past it: the bridge calls `plugin.run()` synchronously. `allowed_domains` is enforced, by the context and by the research team's own URL check; the timeout is not, and this document says so rather than implying the cap runs.

- **`tools/smoke_live_connectors.py` has never made a live call in this repository.** It needs real keys and exits 2 when none are configured, so a run that did not happen cannot read as a pass.

## The diff

The block below is `git diff --stat 4c232e0..515c138`, taken from git for that range, and it is the same range the diff handed over with this document covers: 22 files changed, 6172 insertions(+), 34 deletions(-). This document's own commits come after `515c138` and are not in it, so the block and the handed-over diff describe the same code and nobody has to reconcile two ranges.

```
 README.md                        |   14 +-
 core/agents/__init__.py          |   20 +
 core/agents/contract.py          |  418 ++++++++++
 core/agents/orchestrator.py      |  586 +++++++++++++
 core/agents/registry.py          |   78 ++
 core/agents/sandbox.py           |  205 +++++
 core/agents/teams/__init__.py    |    8 +
 core/agents/teams/comms.py       |  228 +++++
 core/agents/teams/engineering.py |  114 +++
 core/agents/teams/gamedev_3d.py  |  138 +++
 core/agents/teams/media.py       |  133 +++
 core/agents/teams/research.py    |  119 +++
 core/saga.py                     |   12 +-
 main.py                          |  262 +++++-
 sovereign-twin-5-report.md       |  353 ++++++++
 tests/test_phase5_01.py          |  659 +++++++++++++++
 tests/test_phase5_02.py          | 1710 ++++++++++++++++++++++++++++++++++++++
 tools/build_4e_report.py         |   25 -
 tools/build_5_report.py          |  279 +++++++
 tools/verify_4e_report.py        |   33 +-
 tools/verify_5_report.py         |  189 +++++
 tools/verify_mutations.py        |  623 ++++++++++++++
 22 files changed, 6172 insertions(+), 34 deletions(-)
```

