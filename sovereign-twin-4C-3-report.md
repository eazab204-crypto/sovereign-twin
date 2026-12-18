# sovereign-twin: Phase 4C-3, the hardening pass

Branch `feat/phase4-web-operator`, code base `0c7d3cc`, report base `2f1d0f6`, described at `43e159c`. The table has one row per commit, 17 commits after the starting point, and each row's numbers are the ones its own runner printed at that commit.

## The commits

| Commit | Priority | What it did | Collected | Passed | Skipped |
| --- | --- | --- | --- | --- | --- |
| `2f1d0f6` | 4C-2 | the 4C-2 report, which this pass starts from | 759 | 749 | 10 |
| `f9445c9` | Priority 0 | schema patterns on RE2, the scanner deleted | 761 | 751 | 10 |
| `45e7e76` | #2a | the walk consults a stored pagination hint | 765 | 755 | 10 |
| `12b2ac3` | #2b | session restore and save through site memory | 769 | 759 | 10 |
| `b6834f9` | #2c | a destructive control reached through a hint | 770 | 760 | 10 |
| `6915f3e` | #3 | allowed_extensions reaches the transfer checks | 773 | 763 | 10 |
| `62e2ea4` | 2.1 | the ten real-Chromium tests run for the first time | 773 | 773 | 0 |
| `8a4c903` | 2.2 | the smoke tests and the two defects they found | 780 | 779 | 0 |
| `56e1458` | #4a | a redirected download keeps the last hop's type | 782 | 781 | 0 |
| `e63769f` | tooling | the mutation check moves into the repository | 782 | 781 | 0 |
| `3d75feb` | #1 | the counted download stream, and the header that reaches the check | 788 | 788 | 0 |
| `917fb43` | report | the report | 788 | 788 | 0 |
| `c83a64f` | report | the #4a paragraph and the checks that stop it drifting | 788 | 788 | 0 |
| `c28acb7` | cleanup | the test-written downloads removed and ignored | 788 | 788 | 0 |
| `7e73b15` | report | the rebuilt report, so the Markdown and the PDF are one document | 788 | 788 | 0 |
| `53c199e` | cleanup | the fail-open method, the dead listener, and the guards the review found | 798 | 798 | 0 |
| `eb6bb72` | report | the rebuilt report, so the Markdown and the PDF are one document | 798 | 798 | 0 |
| `43e159c` | cleanup | a mutation that never ran, and the temporary directory in the wrong class | 798 | 798 | 0 |

## The two runners on the final tree

```
python3 -m unittest discover -s tests -t . -q
Ran 798 tests in 102.543s
OK

python3 -m pytest -q
798 passed, 1 warning, 99 subtests passed in 104.82s (0:01:44)
```

Two rows differ from their neighbour by exactly one test, and the difference is named rather than left to be noticed: `8a4c903` collected 780 and passed 779, and `56e1458` and `e63769f` collected 782 and passed 781. The one that did not pass in both cases is `test_a_redirect_chain_whose_last_hop_claims_an_executable_is_refused`, which was marked `@unittest.expectedFailure` while the declared type could not reach the check for a real download. It is a pass from `3d75feb` on, because #1 made the headers reachable, and the marker was removed there.

Both runners ran on this tree: `python3 -m unittest discover -s tests -t .` collected 798 tests in 102.5 s, and `python3 -m pytest -q` reported 798 passed and 99 subtests in 104.8 s. They were started together and their output collected in turn, so the two wall times overlap rather than add; each number above is that runner's own summary, not a total.

## Every test 4C-3 added or repaired

| Test | Label | What it proves |
| --- | --- | --- |
| `test_the_engine_is_linear_on_every_family` | new-code guard | 22 shapes, each under 20 ms on a 1000-character subject; the old engine took 2.18 s to 16.67 s at 200 characters and did not finish at 1000 |
| `test_the_engine_refuses_what_it_cannot_match_linearly` | guard-proving | mutation 2 compiles a refused pattern anyway; the engine refuses backreferences, lookarounds, {1001} and the escapes it cannot take |
| `test_the_ten_families_compile_and_match_quickly` | new-code guard | the ten families the old heuristic refused are allowed now, and each matches a 1000-character subject in under 20 ms |
| `test_the_engine_refuses_every_pattern_when_it_is_missing` | guard-proving | mutation 5 falls back to the backtracking engine when re2 is absent; this is the zero-fallback sentinel |
| `test_the_engine_classes_are_ascii` | contract pin | RE2's \w, \d and \s are ASCII; the test states it rather than leaving it to be discovered, and shows \p{Arabic} and \p{Nd} as the way to ask for otherwise |
| `test_a_pattern_over_the_utf8_byte_cap_is_refused` | guard-proving | mutation 3 drops the pattern byte cap; 129 four-byte characters are inside the character cap and outside the byte cap |
| `test_a_subject_over_the_utf8_byte_cap_is_refused` | guard-proving | mutation 4 drops the subject byte cap; 751 four-byte characters are 3004 bytes |
| `test_a_post_download_is_refused_because_the_browser_named_its_method` | guard-proving | mutation 20 assumes the method is GET; a form POST download would then be fetched again as a GET, which is the same form submitted twice |
| `test_a_link_download_reports_no_request_event_and_a_post_reports_one` | contract pin | the measurement the method rule rests on: a link download emits no request event for its own URL and a POST download emits one naming POST |
| `test_a_mixed_case_content_type_after_a_redirect_is_read` | new-code guard | the last hop spells the header cOnTeNt-TyPe; CSV bytes declared image/png are refused, which needs the header read from the hop that carried the file |
| `test_the_redirect_chain_is_on_the_result` | guard-proving | mutation 25 drops the chain from DownloadResult; the two-hop fetch records 302 then 200 with the last hop's type |
| `test_a_downgrade_between_two_hops_is_refused` | guard-proving | mutation 21 compares every hop with the page instead of the hop before it, and http -> https -> http then passes |
| `test_an_upgrade_from_the_page_is_still_allowed` | new-code guard | the previous-hop rule does not over-refuse: an http to https upgrade from the page's own URL still goes through |
| `test_an_ipv6_origin_keeps_its_brackets` | guard-proving | mutation 23 drops the brackets and the origin becomes http://::1:8080, which no cookie jar matches |
| `test_a_real_store_with_no_master_key_refuses_to_restore` | new-code guard | the real SiteMemory, not the double: no master key, no plaintext fallback, and the refusal reaches the caller |
| `test_three_failures_through_the_real_store_quarantine_the_hint` | guard-proving | mutation 24 lets a recorded success lift the quarantine; three failures demote the hint in the real store and a later success does not revive it |
| `test_an_upload_with_the_real_store_attached_still_holds_the_allowlist` | new-code guard | the real store attached changes nothing about the allowlist: a PNG is refused against [.pdf] and a PDF is accepted |
| `test_a_stored_pagination_hint_is_used_when_the_caller_names_none` | guard-proving | mutation 12 never consults the hint; the walk looks it up for the exact host and records the outcome |
| `test_an_explicit_next_selector_wins_over_a_stored_hint` | new-code guard | the caller's selector wins and the hint is not even looked up |
| `test_a_quarantined_hint_is_ignored` | new-code guard | get_template returns None once quarantined, and the walk proceeds as before |
| `test_a_hint_that_is_a_javascript_url_is_not_used` | new-code guard | a stored javascript: selector is refused as untrusted data and nothing is recorded |
| `test_a_destructive_control_reached_through_a_stored_hint_is_refused` | guard-proving | mutation 10 skips looks_destructive when a hint was used; the walk refuses the Buy now button and records the hint as a failure |
| `test_a_restored_session_puts_the_saved_cookies_in_the_session` | guard-proving | mutation 11 drops guardrail=self.guardrail from the restore |
| `test_restoring_without_site_memory_is_refused` | new-code guard | no site memory is a refusal, not an empty session |
| `test_a_restore_for_a_blocked_host_raises_instead_of_looking_empty` | new-code guard | the refusal from load_cookies reaches the caller instead of being read as clean |
| `test_saving_a_session_is_opt_in_and_exact_host_only` | new-code guard | no opt-in raises; with it, example.com and .example.com are kept - the leading dot marks a domain cookie, not another host - and other.example is dropped |
| `test_the_allowlist_is_normalised_and_a_bare_string_is_refused` | new-code guard | case and leading dot normalised, and seven refused shapes including a bare str and bytes |
| `test_the_download_hands_the_allowlist_to_the_driver` | guard-proving | mutation 9 stops forwarding the allowlist; the driver receives the normalised tuple, None by default, and the config value as the default |
| `test_an_allowlist_cannot_widen_an_upload_past_the_denylist` | new-code guard | an .exe is refused under an allowlist that names it, a real PDF passes, and a PNG outside the allowlist is refused |
| `test_frames_shadow_dialogs_keyboard_and_pointer` | repaired | had never run: setUpClass read cls.ports before the servers started, then the test clicked a Confirm button without a token, clicked a coordinate on Pay now, and navigated away from a beforeunload page. Each refusal is now asserted and then satisfied with a real token |
| `test_a_redirect_to_the_metadata_address_is_aborted` | repaired | had never run: it awaited page.url, a property. It asserts that navigate() raises on a 302 to 169.254.169.254 and the page never lands there |
| `test_a_redirect_to_a_disallowed_domain_is_aborted` | repaired | had never run, same await; it asserts the same for a 302 to blocked.example |
| `test_a_shadow_root_and_a_frame_are_scanned_by_the_real_dom` | new-code guard | an open shadow root and a same-origin frame read by the real DOM, with the frame's relative href resolved against its own baseURI through extract_records |
| `test_a_cross_origin_frame_does_not_stop_the_walk` | new-code guard | a child whose contentDocument throws does not take the extraction down |
| `test_a_bare_contenteditable_is_not_a_text_entry` | new-code guard | bare and empty contenteditable leak no text through a real isContentEditable |
| `test_a_tab_inside_a_javascript_scheme_is_refused_by_the_real_parser` | new-code guard | java<TAB>script: is refused after the real URL parse, not by a regex on the raw string |
| `test_a_reject_button_in_a_shadow_root_is_pressed` | guard-proving | mutation 8 resolves the label in the top document; the reject button inside a shadow root is pressed through its real shadow_path. Found two product defects: the consent climb stopped at the shadow boundary, and click() resolved without its shadow_path |
| `test_beforeunload_keeps_navigate_fail_closed_and_arms_once` | new-code guard | the navigation is held, one answer is armed with a real token, and the next navigation is held again |
| `test_a_download_behind_two_redirects_keeps_the_last_hops_type` | new-code guard | two redirects to a PDF install, and the receipt carries a 64-character digest |
| `test_a_redirect_chain_whose_last_hop_claims_an_executable_is_refused` | guard-proving | mutation 16 stops passing the declared Content-Type; the last hop's x-msdownload over CSV bytes is refused. This was an expected failure until #1 made the headers reachable |
| `test_a_small_file_is_fetched_and_counted` | new-code guard | the counted stream writes the file, reports its size and the chain's final status and type, and leaves no part file |
| `test_a_lying_content_length_cannot_overrun_the_cap` | new-code guard | declares 10 bytes and sends 64 KiB: a client that honours the framing stops at 10, and nothing over the cap lands |
| `test_a_chunked_response_is_cut_off_mid_stream` | guard-proving | mutation 6 stops counting; a response with no Content-Length is cut off at the cap and leaves nothing |
| `test_a_post_download_is_refused_by_name` | new-code guard | a POST download is refused rather than replayed |
| `test_blob_and_data_downloads_are_refused_by_name` | new-code guard | blob: and data: are refused by name |
| `test_a_hop_that_the_caller_refuses_is_not_fetched` | new-code guard | the hop check sees both URLs and the second refusal stops the fetch |
| `test_a_refused_download_removes_the_fetched_file` | new-code guard | a refused download leaves nothing behind; renamed from the browser-temp-file test, because the browser's temp file is no longer in this path |
| `test_a_blob_download_is_refused_by_name` | new-code guard | a real blob download through the driver is refused by name; it used to be delivered |
| `test_a_banner_whose_surface_is_the_shadow_host_is_found` | guard-proving | mutation 7 stops the climb at the shadow boundary; a custom-element banner whose surface is the host is found, which the existing jsdom test missed because it put the surface inside the root |

## The mutation check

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
```

## Priority 0 - the linear-time engine

The scanner is deleted. It only noticed a nested quantifier when a group closed, so adjacent runs went straight to Python's backtracking `re`: on a 200-character subject `.*.*.*.*x` took 2.18 s, `a+a+a+a+x` 1.99 s and `(\w+)(\w+)(\w+)(\w+)x` 16.67 s, and at the 1000-character subject cap none of the three finished inside ten seconds. The same three patterns on RE2 at 1000 characters measure 0.000006 s, 0.000003 s and 0.000003 s, and 200 records validate end to end in 0.002 s.

`_check_pattern` compiles with `google-re2==1.1.20251105` and `re2.Options(max_mem=8 MiB, log_errors=False, never_capture=True)`. There is no fallback: without the engine every pattern is refused, and a pattern the engine will not take raises `SchemaError` without repeating the engine's message, which quotes the pattern back. Pattern and subject are capped in characters and in UTF-8 bytes (200/512 and 1000/3000), the character cap first so a huge string is never encoded. RE2's classes are ASCII, and the tests state that as a contract: `^\w+$` does not match `مرحبا`, `^\p{Arabic}+$` does.

A note on the Arabic in this document: the monospace face carries the glyphs, but the bidirectional pass can still reorder them on the page. Where a pattern or a value matters, the prose states it, and the Markdown is the reference for copying.

Four mutations prove the engine's guards: a refused pattern compiled anyway, the pattern byte cap dropped, the subject byte cap dropped, and a missing engine falling back to the backtracking one.

## Priority 1 - the two deferred items

**#2, the pagination walk.** A stored `pagination_selector` is consulted for the exact host when the caller names no selector, treated as untrusted data (length cap, `javascript:` refused), and its outcome recorded so three failures quarantine it. A caller's selector wins, a quarantined hint is ignored, and the hint changes which control is pressed and nothing else: every hop still goes through the policy, the guardrail, the host check and `looks_destructive`.

**#2, the session.** `restore_session(host)` loads that exact host's cookies with `guardrail=self.guardrail`, so a blocked host raises instead of looking empty and a memory with no master key raises instead of storing plaintext. `save_session(host, enabled=True)` is opt-in per call and keeps a cookie when its domain, with one leading dot removed, is this host: `example.com` and `.example.com` are both kept for `example.com`, and `other.example` is dropped. The dot is stripped because it marks a domain cookie the browser sends to this host too, so dropping it would lose the session this call exists to save; the consequence is stated rather than implied, since that cookie also reaches this host's subdomains.

**#3, `allowed_extensions`.** On `BrowserConfig` and per call, forwarded through the driver into `check_download` and into `check_upload`. Empty means `None`, which is the existing denylist plus the magic check. It can only narrow: the denylist and the magic refusal run independently, so `[".exe", ".pdf"]` still refuses an `.exe`. A bare string is refused rather than iterated into `".", "p", "d", "f"`.

## Priority 2 - the real browser

The ten tests that had always skipped ran for the first time, and "10 skipped" was masking absent coverage rather than a known gap. They did not pass: four defects in the test code, all of them only visible once the code ran, all fixed without weakening a guard: a click on a "Confirm" button now asserts its refusal and then uses a real token, a coordinate moved off a "Pay now" label, a `beforeunload` navigation asserts the hold and arms one answer, and a drag observes first because the operator says it must.

The five smoke tests then found two real defects in the product. A banner built as a custom element with an open shadow root was invisible to consent detection, because the climb from a button to its surface used `parentElement` and a shadow root has none. And a button inside an open shadow root could not be clicked by selector at all, because `click` validated its `shadow_path` and then resolved the target without it, so the label probe ran in the top document. Both are fixed, both have a mutation, and the jsdom test for the first fails without the fix.

`#4a`: a redirected download's declared type was looked up by the download's own URL, which is the first hop - a 302 whose body says `text/html`. The response listener that walked `request.redirected_from` did that job for one commit and is deleted now, because #1 made it unnecessary and the cleanup removed it: the counted stream fetches the URL the browser hands over and reads the type from that response, and the browser resolves the redirects before the download starts, so the URL it hands over is already the last hop. The measured chain for the two-hop test is one hop, `200 application/pdf`, and it is on the receipt rather than inferred. What that pass also found is that neither `page.on("response")` nor `context.on("response")` fires for a download in this Chromium, so at that point `declared_mime` still reached the check as `None` for every real download. The test for it was marked as an expected failure rather than hidden, which is what that marker is for: it recorded a gap instead of claiming a pass. #1 then made the headers reachable, because the counted stream reads the response itself and passes its real Content-Type to the check, so the marker was removed and the test is an ordinary pass. The sequence matters: the gap was real when it was found, and it is closed because a later commit closed it, not because the marker was inconvenient.

## Priority 3 - scope reconciliation

Checked against the repository at `e63769f`, by symbol and by line, not by memory.
The question for each item is whether it exists today, and what the repository's
own spec says about where it belongs.

| Item | In the repo today | Where the repo spec puts it |
| --- | --- | --- |
| Durable SHA-256 approval gates | **In memory, for browser actions only** | Stage 4, which the README marks done |
| Saga transaction modelling | **Not present** | Nothing in the repo names it |
| Tamper-evident audit log | **Not present** | Nothing in the repo names it |

### 1. Durable SHA-256 approval gates - present in memory, not durable

The digest binding, the expiry and the single-use rule already exist, in
`core/browser/policy.py`:

- `ApprovalChallenge` (line 315) carries `digest`, `nonce`, `expires_at` and a
  `token` property that renders as `sha256:<digest>:<nonce>` (line 329).
- `BrowserPolicy.verify` (line 416) checks the token's shape, then replay
  against `self._used`, then expiry against `self._issued`, then recomputes the
  digest over the canonical binding and compares it with `secrets.compare_digest`.
  A changed action changes the digest, and a changed digest is refused.
- `core/browser/operator.py` exposes `issue_approval_challenge` and `approve`,
  and the refusal message carries the digest and the deadline.

What is missing is durability and coverage:

- `self._used` and `self._issued` are dictionaries in one process. A restart
  forgets every issued approval and every consumed nonce, so a token is single
  use only within a process lifetime. Nothing is written to disk, so there is no
  record to check after a crash or a redeploy.
- `core/approval.py` is the gate in front of credential retrieval, and it has no
  digest at all: `ApprovalGate`, `DenyAllGate`, `AllowAllGate`, `AllowlistGate`
  and `CallbackGate` decide on a key name and a purpose (`ApprovalRequest`,
  `ApprovalRecord`). Its own docstring says "Stage 4 wires a real approval flow
  to a person. Until then the gate exists as a small, testable contract."

### 2. Saga transaction modelling - not present

No file, symbol or mention outside this report. A grep for `saga` across the
repository returns nothing.

### 3. Tamper-evident audit log - not present

No append-only store, no hash chain, no `verify_chain`, and no `prev_hash` or
`entry_hash` anywhere. `ApprovalRecord` in `core/approval.py` (line 41) is a
dataclass a caller may keep; nothing persists it and nothing chains it.

### 4. What the repository's spec assigns

`README.md` line 35 puts the approval gate inside Stage 4: "Encrypted account
vault, secret redaction, approval gate, universal browser operator", marked
**4A and 4B done**. There is no 4C-3 or 4C-4 heading anywhere in the repository,
and no roadmap text that names durable approvals, Saga or an audit log. The
repository's spec therefore assigns none of the three to 4C-3 or to 4C-4; the
split below is the user's decision, recorded here so it is not rediscovered.

### 5. The agreed split

**4C-3b, next and before 4C-4.** Extend `core/approval.py` without breaking the
four gates it already ships:

- a durable gate that writes each decision to SQLite, bound to a SHA-256 digest
  of the action (the operation, the target, the path), with a TTL and single-use
  consumption, so an approval cannot be moved to another action after the fact
  or replayed after a restart;
- an append-only SQLite audit log, hash-chained (`prev_hash` -> `entry_hash`)
  with a `verify_chain()`, every decision and refusal recorded, and every text
  passed through `SecretRedactor` before it is written or hashed;
- both schemas carry optional `workflow_id` and `step_index` from the first day,
  so 4C-4 can build on them without a migration.

**4C-4, at the Master Agent boundary.** Saga orchestration, because a saga spans
the browser operator, GitHub, Gmail, Telegram and file delivery. Built now,
inside the browser operator, it would have no consumer to exercise compensation
or the steps that cannot be undone - and those are exactly the steps that will
bind to 4C-3b's gates.

### 6. Outside 4C-3, for the record

The runtime here is CPython 3.10.12, which reached end-of-life on 2026-10-01.
Moving to 3.12 or 3.13 is separate maintenance, before the Phase 7 packaging,
and it is what unblocks `google-re2==1.1.20261208` (which requires 3.11+). It is
not mixed into any 4C-3 commit.

## The cleanup pass

The review that closed 4C-3 found four things, and each is closed here rather than described. The in-repo report was stale and disagreed with the PDF: it is regenerated from this builder, so the two are one document. Seven of the twelve mutation references in the test table were wrong because the list had been reordered: the numbers are now derived from `tools/verify_mutations.py` at build time, and the builder fails if a row names a mutation that no entry covers. The mutation count is 25, six of them added here.

The one real security defect in the cleanup is the download method. `methods.get(download_url, "GET") or "GET"` was fail-open: a download a form POST produced would have been fetched again as a GET, which is the same form submitted twice. What the browser reports was measured rather than assumed - a plain link download emits no request event at all, and a POST download emits one naming its own method - so the code now obeys a recorded method, and refuses when a request it cannot attribute was in flight. Both halves are Chromium tests.

The rest, each with a test that fails when the guard is broken: the hop check compares every hop with the hop before it instead of with the page, so http -> https -> http no longer passes; an empty `allowed_extensions` no longer widens a configured one back to the denylist; `_origin` keeps an IPv6 host's brackets, without which the cookie jar came back empty; a quarantine survives a recorded success, which the store's own docstring already claimed and its code contradicted; and the redirect chain the stream took reaches `DownloadResult` and the receipt. The Chromium and bounded-download tests write into temporary directories that are removed afterwards instead of `./downloads/` and a fixed name under `/tmp`.

Four gaps are documented rather than closed, because closing them is not this pass's work and a sentence is better than a silent assumption: `"no_next"` counts as a settled success, so a stored selector that stops matching anything is never quarantined for being broken; the chunked-download test sends HTTP/1.0 with no Content-Length and closes the connection, so it proves a close-delimited body is counted, not that chunk framing is decoded; the hop check resolves a host and httpx resolves it again, which is a DNS rebinding window for the network layer to close; and `download.cancel()` cannot guarantee the removal of a Playwright temporary file when a small download finished before the cancel arrived.

## The diff

`git diff --stat 0c7d3cc..43e159c` - the code base to the point described. The report file's own row counts it as it stood in that tree, which is why it is here rather than in a separate table.

```
.gitignore                      |    3 +
 README.md                       |   12 +-
 core/browser/consent.py         |   11 +-
 core/browser/driver.py          |  138 +++--
 core/browser/extract.py         |  337 ++--------
 core/browser/operator.py        |  208 ++++++-
 core/browser/site_memory.py     |   10 +-
 core/browser/stream_download.py |  165 +++++
 requirements.txt                |   13 +
 sovereign-twin-4C-2-report.md   |   74 ++-
 sovereign-twin-4C-3-report.md   |  259 ++++++++
 tests/test_phase4b.py           |   29 +-
 tests/test_phase4c_01.py        | 1296 +++++++++++++++++++++++++++++++++------
 tests/test_phase4c_02_js.py     |   17 +
 tools/verify_mutations.py       |  282 +++++++++
 15 files changed, 2294 insertions(+), 560 deletions(-)
```

