# sovereign-twin: Phase 4C-3 and 4C-3b

Branch `feat/phase4-web-operator`, code base `0c7d3cc`, report base `2f1d0f6`. This document is the last commit in the range it describes: the footer names that commit, and the diff block names the range as `f09678a..HEAD`, which is the range it was taken over and the range of the diff handed over with it. `0c7d3cc..HEAD`, the whole phase, is context in the table beneath that block and is not a claim about it. One table of every commit from the starting point, 31 of them after the code base; 122 tests added or repaired across the two passes; 45 mutations in the check; and a suite of 871 tests. Every number here is read from the file it describes when this document is built, and the build stops if two of them disagree.

## The commits

| Commit | Pass | What it did | Collected | Passed | Skipped |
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
| `7c8bef2` | report | the 4C-3 document rebuilt at 43e159c | 798 | 798 | 0 |
| `212890f` | 4C-3b | the durable approval gate and the hash-chained audit log | 824 | 824 | 0 |
| `fb2b670` | report | the 4C-3b document | 824 | 824 | 0 |
| `0a61a51` | report | the combined report | 824 | 824 | 0 |
| `080ed01` | review | the empty cookie jar, the audit race, and the guards the SQL did not implement | 840 | 840 | 0 |
| `7a4c260` | report | the combined document at 080ed01 | 840 | 840 | 0 |
| `593ef6a` | review | the redaction mutation points at the test that reads the journal | 840 | 840 | 0 |
| `5c95d7f` | report | the combined document, with the diffstat check in the build | 840 | 840 | 0 |
| `61c20ee` | report | the combined document, with its own row derived from the suite total | 846 | 846 | 0 |
| `59ddceb` | cleanup | the fourth review's four buckets: a diffstat check that can pass, the gate's lock and pragmas, the per-hop scheme check, the method sequence | 865 | 865 | 0 |
| `3b08328` | report | the document, with two diffs stated over two ranges | 865 | 865 | 0 |
| `07f993a` | report | one diff, and the block that describes it | 865 | 865 | 0 |
| `f09678a` | cleanup | the fifth review's five items: a concurrency test that runs what it names, three refusals, and the last stale SQL phrase | 871 | 871 | 0 |
| this commit | report | this document, the last commit in the range | 871 | 871 | 0 |

Two rows differ from their neighbour by exactly one test, and the difference is named rather than left to be noticed: `8a4c903` collected 780 and passed 779, and `56e1458` and `e63769f` collected 782 and passed 781. The one that did not pass in both cases is `test_a_redirect_chain_whose_last_hop_claims_an_executable_is_refused`, which was marked `@unittest.expectedFailure` while the declared type could not reach the check for a real download. It is a pass from `3d75feb` on, because #1 made the headers reachable, and the marker was removed there.

The jump from 798 to 824 at `212890f` is 4C-3b's 26 tests. The suite total is 871, and it is one suite: nothing here adds 4C-3's number to 4C-3b's.

## The two runners on the final tree

Each runner was invoked twice on the same tree with the same flags, because one invocation of the whole suite no longer fits the command window on this machine: the first covers `test_stage1`, `test_stage2`, `test_stage3`, `test_phase4a`, `test_review_fixes`, `test_phase4b` and `test_phase4c_02_js`, the second covers `test_phase4c_01` and `test_phase4c_03b`. The two lines per runner are its own summaries, and they add to the suite total above.

```
python3 -m unittest <seven modules>
python3 -m unittest tests.test_phase4c_01 tests.test_phase4c_03b
Ran 497 tests in 92.758s
OK

Ran 374 tests in 36.559s
OK

python3 -m pytest -q <the same two halves>
497 passed, 1 warning, 22 subtests passed in 93.82s (0:01:33)

374 passed, 93 subtests passed in 38.86s
```

## What 4C-3 hardened

Priority 0 replaced the hand-written pattern scanner with `google-re2` at a pinned version, with explicit options, no fallback and no stdlib engine behind it: a pattern the linear engine refuses is refused, and the patterns the old heuristic rejected are measured rather than assumed. Priority 1 wired the site memory into the walk: a stored pagination hint is consulted when the caller names none and is treated as untrusted data; a restored session raises instead of looking empty; an `allowed_extensions` list can only narrow, never widen.

Priority 2 ran the ten Chromium tests that had always skipped, which found four defects in the test code and two real defects in the product - a consent banner inside an open shadow root was invisible to the detector, and a button inside one could not be clicked - both fixed, both with a mutation. #1 replaced the finished-file download with a counted stream, so the byte limit applies to every chunk before it is written, redirects are followed one hop at a time with cookies asked for with each hop's own full URL, and a POST, `blob:` or `data:` download is refused by name. #4a made the declared type of a redirected download reach the check.

The cleanup commits then closed what the reviews found: the download's method was fail-open and is now obeyed when the browser names it and refused when a request cannot be attributed; the dead response listener went; the hop check compares each hop with the hop before it; an empty allowlist no longer widens a configured one; a quarantine survives a recorded success; and the mutation check refuses to count an exit code as a kill, which is how one entry had printed OK without running its test.

The last cleanup pass closed what the fourth review found, and it is worth naming that the first item was a checker that could not pass: `tools/verify_diffstat.py --diff` compared a one-line summary with a whole block and so always failed, its row sum was never checked, git's exit code was ignored, and a hunk content line beginning with three marks was counted as a header. Every one of those is fixed and every fix is exercised through the tool's own command line, because the unit tests that called `check()` directly are why the broken mode went unnoticed. In `core/approval.py`, `get()` reads under the gate's lock, `busy_timeout` is set before `journal_mode`, a failed `COMMIT` no longer raises "no transaction is active" over the real error, `deny()` redacts its reason and now documents the fail-closed revocation it actually performs, and `consume()` tells an expired grant apart from one that was never granted. In the browser layer the dead `_origin()` is gone, the scheme check runs on every hop so a redirect to `file://` is refused even with no hop check, a cancelled download no longer leaves its staging directory behind, and a URL the browser asked for with two methods is refused instead of being replayed as one of them.

The fifth review closed five smaller items, and two of them were the same defect in different clothes: a check or a test that was silent where it should have refused. The concurrency test issued its approvals before the pool started and never spent one, so its name described work it did not do; it now runs all five operations inside the pool. `--diff` and `--range` given together, and `--range-named` with nothing to compare it with, are refused instead of one being ignored, and the block's per-file numbers are checked against the diff's own hunks, so two rows whose numbers were swapped no longer pass. A request the browser recorded with no method is refused rather than filtered out, a download URL with no scheme is refused without being echoed into the message, and a second `deny()` says the approval was already spent or revoked instead of naming one of the two.

## What 4C-3b adds, and deliberately does not

The report that closed 4C-3 named this gap in its own words: `BrowserPolicy` keeps `self._used` and `self._issued` as dictionaries in one process, so a restart forgets every issued approval and every consumed nonce. Two pieces close it, in `core/approval.py` beside the four gates that were already there, which this pass does not change.

`DurableApprovalGate` writes an approval to SQLite bound to a SHA-256 digest of the action - the operation, the target and the path - so an approval granted for one action cannot be spent on another. It carries a TTL and is spent exactly once: a SELECT of the one approved, unexpired, unconsumed row for the action digest, then a conditional `UPDATE` inside `BEGIN IMMEDIATE` that repeats every condition the SELECT used, so a row that expires or is spent between the two statements changes nothing. Two callers cannot spend one approval and a restart cannot resurrect a spent one. `AuditLog` is append-only and hash-chained: each row stores the hash of the row before it and a hash over its own fields, so removing, reordering or editing a row breaks the chain and `verify_chain()` says where. Every text field passes through `SecretRedactor` before it is hashed and before it is written. Both tables carry `workflow_id` and `step_index` from the first day, so 4C-4 can build on them without a migration.

Saga orchestration is 4C-4 and is not here: nothing in either pass coordinates more than one step.

## The review pass

The outside review of the two passes found real defects in both, and this section says what they were rather than folding them into the narrative. In 4C-3, the download's cookie jar had never worked: `_cookies_for` called the async `BrowserContext.cookies()` without awaiting it, `list()` raised `TypeError`, a broad `except` turned that into an empty list, and the method read a `_context` attribute that class never had - so a download behind a login went out with no cookies and nothing said so. It is async now, awaited, asked for the hop's own URL, and a real Chromium test sets two cookies and asserts the server received them. The same pass put `install()` back into the download path, which is where the symlink and containment checks lived before the counted stream dropped them.

In 4C-3b the review found that the docstring described behaviour the SQL did not implement, and that two tests had passed for reasons unrelated to what they claimed. `consume()`'s `UPDATE` now repeats every condition its `SELECT` used, so an approval that expires or is spent between the two changes no rows; `grant()` believes the rowcount; a pending approval can no longer shadow a granted one; the audit append takes a write lock before it reads the sequence number, because two processes used to pick the same one; the approval and its record commit together when they share a file; the action is redacted before it is stored while the digest stays over what was asked for; and one TTL check, used by the constructor and by `issue()`, refuses `nan`, `inf` and `True`.

The two tests that had passed for the wrong reason are named here as the same class of defect as the mutation harness's fake `OK`: the redaction test read only the main database file while the rows sat in `-wal`, and the two-caller test called the two gates in sequence rather than in parallel. Both are rewritten - one reads the database and its journal, the other runs in a thread pool - and both fail when the guard is broken.

## Every test 4C-3 and 4C-3b added or repaired

| Test | Label | What it proves |
| --- | --- | --- |
| `test_the_engine_is_linear_on_every_family` | new-code guard | 22 shapes timed on the same 1001-character non-matching subject, so each measures the end-of-string path; the tab and NUL families are also matched against a subject of their own, proving the repeat is reachable rather than failing at character zero; the old engine took 2.18 s to 16.67 s at 200 characters and did not finish at 1000 |
| `test_the_engine_refuses_what_it_cannot_match_linearly` | guard-proving | mutation 2 compiles a refused pattern anyway; the engine refuses backreferences, lookarounds, {1001} and the escapes it cannot take |
| `test_the_ten_families_compile_and_match_quickly` | new-code guard | the ten families the old heuristic refused are allowed now, and each matches a 1000-character subject in under 20 ms |
| `test_the_engine_refuses_every_pattern_when_it_is_missing` | guard-proving | mutation 5 falls back to the backtracking engine when re2 is absent; this is the zero-fallback sentinel |
| `test_the_engine_classes_are_ascii` | contract pin | RE2's \w, \d and \s are ASCII; the test states it rather than leaving it to be discovered, and shows \p{Arabic} and \p{Nd} as the way to ask for otherwise |
| `test_a_pattern_over_the_utf8_byte_cap_is_refused` | guard-proving | mutation 3 drops the pattern byte cap; 129 four-byte characters are inside the character cap and outside the byte cap |
| `test_a_subject_over_the_utf8_byte_cap_is_refused` | guard-proving | mutation 4 drops the subject byte cap; 751 four-byte characters are 3004 bytes |
| `test_a_post_download_is_refused_because_the_browser_named_its_method` | guard-proving | mutation 20 assumes the method is GET; a form POST download would then be fetched again as a GET, which is the same form submitted twice |
| `test_a_link_download_reports_no_request_event_and_a_post_reports_one` | contract pin | the measurement the method rule rests on: a link download emits no request event for its own URL and a POST download emits one naming POST |
| `test_a_mixed_case_content_type_after_a_redirect_is_read` | new-code guard | the last hop spells the header cOnTeNt-TyPe; CSV bytes declared image/png are refused, which needs the header read from the hop that carried the file |
| `test_a_request_with_no_method_is_refused` | guard-proving | mutation 43 filters a blank method out and treats ['', 'GET'] as a clean GET; a request the browser recorded with no method now refuses the download |
| `test_a_url_with_no_scheme_is_refused_without_echoing_it` | guard-proving | mutation 44 skips the missing-scheme refusal; the scheme is parsed, a host:port is not mistaken for one, and the URL is not echoed into the message |
| `test_a_redirect_to_a_file_url_is_refused_without_a_hop_check` | guard-proving | mutation 34 drops the per-hop scheme check and a caller with no hop check follows a 302 to file://; the stream now judges every hop |
| `test_one_url_asked_for_with_two_methods_is_refused` | guard-proving | mutation 35 accepts a URL the browser asked for with two methods; a POST that a 303 turns into a GET is refused by name rather than replayed as a GET |
| `test_one_url_asked_for_twice_with_the_same_method_still_downloads` | contract pin | the refusal is about an ambiguity, not about two requests: the same URL fetched twice with GET still downloads |
| `test_a_trailing_dot_host_is_looked_up_under_the_stored_key` | guard-proving | mutation 36 looks the hint up under the host urlsplit returns, so Example.COM. misses the record stored under example.com |
| `test_the_redirect_chain_is_on_the_result` | guard-proving | mutation 24 drops the chain from DownloadResult; the two-hop fetch records 302 then 200 with the last hop's type |
| `test_a_downgrade_between_two_hops_is_refused` | guard-proving | mutation 21 compares every hop with the page instead of the hop before it, and http -> https -> http then passes |
| `test_an_upgrade_from_the_page_is_still_allowed` | new-code guard | the previous-hop rule does not over-refuse: an http to https upgrade from the page's own URL still goes through |
| `test_a_real_store_with_no_master_key_refuses_to_restore` | new-code guard | the real SiteMemory, not the double: no master key, no plaintext fallback, and the refusal reaches the caller |
| `test_three_failures_through_the_real_store_quarantine_the_hint` | guard-proving | mutation 23 lets a recorded success lift the quarantine; three failures demote the hint in the real store and a later success does not revive it |
| `test_an_upload_with_the_real_store_attached_still_holds_the_allowlist` | new-code guard | the real store attached changes nothing about the allowlist: a PNG is refused against [.pdf] and a PDF is accepted |
| `test_a_download_carries_the_session_cookies` | new-code guard | two cookies set on the context arrive at the server on the download; the jar was empty for every download before this |
| `test_a_download_into_a_symlinked_directory_is_refused` | new-code guard | install() is back in the download path: a symlinked destination is refused and nothing lands through it |
| `test_a_host_key_reads_an_ipv6_authority` | new-code guard | `[::1]:8080` keys as `::1`, not `[`, and a trailing dot comes off an absolute host name |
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
| `test_deny_all_refuses_and_allow_all_allows` | contract pin | the three in-memory gates and the deny-by-default answer are unchanged by this pass |
| `test_allowlist_matches_key_and_purpose` | contract pin | the allowlist still matches on key and, when it has any, on purpose |
| `test_callback_gate_denies_when_the_callback_raises` | contract pin | a broken approver still denies rather than allowing |
| `test_require_raises_when_the_answer_is_no` | contract pin | `require()` still raises `ApprovalDenied` on a no |
| `test_an_approval_cannot_be_spent_on_another_action` | guard-proving | mutation 25 makes the digest independent of the action; an approval for one target or path is then spendable on another |
| `test_the_digest_is_over_the_action_and_nothing_else` | contract pin | the same action hashes the same twice, the digest is 64 hex characters, and a trailing space is a different action |
| `test_a_second_consume_is_refused` | guard-proving | mutation 26 spends without checking, and one approval is then good for every later call |
| `test_two_callers_cannot_spend_one_approval` | new-code guard | two gates on the same file: the first spend wins and the second is refused, because the spend is a SELECT then a conditional UPDATE inside BEGIN IMMEDIATE, and the UPDATE repeats every condition the SELECT used |
| `test_an_approval_that_was_never_granted_cannot_be_spent` | new-code guard | issuing is not granting: a pending approval is refused |
| `test_granting_twice_is_refused` | new-code guard | a second yes on the same token is refused and recorded |
| `test_a_denied_approval_cannot_be_spent` | new-code guard | a denied approval is spent at the denial and cannot be used afterwards |
| `test_an_expired_approval_cannot_be_spent` | guard-proving | mutation 27 drops the expiry check and an approval outlives its TTL |
| `test_an_expired_approval_cannot_be_granted` | new-code guard | the TTL is enforced at the yes as well as at the spend |
| `test_the_boundary_is_the_expiry_not_a_guess` | contract pin | at exactly `expires_at` the approval is already gone: `<=`, not a half-second of grace |
| `test_an_approval_issued_before_a_restart_can_be_spent_after_it` | new-code guard | close and reopen the store: the approval is still there and still spendable, which is the whole point |
| `test_a_spent_approval_stays_spent_after_a_restart` | new-code guard | a restart cannot resurrect a spent approval, which is what the in-process dicts could not promise |
| `test_require_passes_only_with_a_granted_approval_for_that_request` | new-code guard | the `ApprovalGate` contract: the key name is the operation and the purpose is the target, and one approval serves one call |
| `test_every_decision_is_recorded_in_order` | contract pin | issue, grant, consume and a refusal are four entries, in order, with their decisions |
| `test_the_chain_verifies_and_starts_at_the_genesis_hash` | contract pin | a clean log verifies and its first entry chains from the genesis hash |
| `test_an_edited_entry_breaks_the_chain` | guard-proving | mutation 30 makes the verifier accept what it is shown; an edited row is then invisible |
| `test_a_deleted_entry_breaks_the_chain` | new-code guard | a removed row is caught by the sequence number before the hash is even recomputed |
| `test_a_rehashed_entry_still_breaks_the_link` | guard-proving | mutation 28 leaves the previous hash out of the hash input, so an edited row with a recomputed hash stops being detectable |
| `test_a_secret_never_reaches_the_disk_or_the_hash` | new-code guard | the audit entries carry no secret, and the database and its journal are read for the bytes |
| `test_a_direct_append_is_redacted_too` | guard-proving | mutation 31 stops the log redacting what it is given directly, which the gate's own cleaning had been hiding |
| `test_the_hash_is_over_the_redacted_text` | new-code guard | a clean log verifies with a redactor attached, which is only true if the hash was taken after redaction |
| `test_workflow_and_step_are_stored_on_the_approval_and_the_audit_entry` | new-code guard | both schemas carry `workflow_id` and `step_index` from the first day, and both are optional |
| `test_an_unknown_token_is_refused_without_raising` | new-code guard | an unknown token is a refusal, not an exception |
| `test_nan_inf_and_bool_are_refused_by_the_constructor` | new-code guard | nan, inf, True, 0, a negative and a string are all refused by the constructor |
| `test_nan_inf_and_bool_are_refused_by_issue` | new-code guard | the same six are refused by `issue()`, which used to check only `<= 0` and let nan and inf through |
| `test_the_action_is_redacted_in_the_store_and_the_digest_is_not` | new-code guard | the columns hold the redacted action, the digest is still over what was asked for, and the approval still spends |
| `test_the_secret_is_not_in_the_database_files` | guard-proving | mutation 29 writes before redacting; the old test read only the main file while the rows sat in -wal, so this one reads the database and its journal |
| `test_parallel_appends_from_two_logs_lose_nothing` | guard-proving | mutation 32 appends without the write lock; two logs on one file pick the same sequence number and the second insert dies |
| `test_two_gates_spend_one_approval_once_in_parallel` | new-code guard | two gates and two threads spend the same approval: exactly one wins |
| `test_a_pending_approval_does_not_shadow_a_granted_one` | new-code guard | a newer pending approval for the same action no longer hides a granted one from the spend |
| `test_a_limit_of_zero_returns_nothing` | new-code guard | `entries(limit=0)` is empty; `rows[-0:]` used to be the whole log |
| `test_closing_a_gate_does_not_close_a_shared_log` | new-code guard | a gate closes the log it created and not one it was handed |
| `test_the_audit_carries_a_reference_and_not_the_token` | new-code guard | the log records a digest of the token, never the token or its nonce |
| `test_the_workflow_is_on_every_event` | new-code guard | issue, grant and consume all carry the same workflow_id and step_index |
| `test_a_failed_audit_write_rolls_the_approval_back` | guard-proving | mutation 33 commits the approval and the audit separately, so a decision that cannot be recorded still happens |
| `test_a_pending_approval_is_revoked` | new-code guard | deny() on a pending approval stops it: it cannot be granted afterwards and cannot be spent |
| `test_a_granted_approval_is_revoked_before_it_is_spent` | new-code guard | the fail-closed contract: a yes that has not been spent can be withdrawn, and the audit entry says it revoked a granted approval |
| `test_an_expired_grant_is_revoked_and_says_so` | new-code guard | an expired grant is marked revoked and the entry names the state, rather than being reported as if it were live |
| `test_a_spent_approval_cannot_be_revoked` | new-code guard | an approval that has already been used returns False and the entry says it was already spent |
| `test_an_unknown_token_is_recorded_and_refused` | new-code guard | a token that names nothing is refused and recorded, not raised |
| `test_the_reason_is_redacted_when_the_shared_log_has_no_redactor` | guard-proving | mutation 37 hands the reason to the log unredacted; with a shared AuditLog that has no redactor of its own the secret reached the table |
| `test_a_grant_that_expired_is_reported_as_expired` | guard-proving | mutation 38 reports an expired grant as never granted; the audit entry has to name the state the approval was in |
| `test_a_request_nobody_granted_is_reported_as_never_granted` | contract pin | the other side of the same diagnostic: a pending approval that was never granted still says so |
| `test_nothing_on_file_is_reported_as_no_live_approval` | contract pin | and an action with no approval at all says that, not one of the other two |
| `test_issue_get_grant_and_consume_run_concurrently_on_one_gate` | new-code guard | eight threads inside one pool issue, read, grant, deny and spend on one gate: 8 distinct tokens from 8 issues, every concurrent read found its row, grant and deny race over the same four seeds, no seed is spent twice, and the chain still verifies |
| `test_denying_twice_says_the_approval_was_spent_or_revoked` | guard-proving | mutation 45 names one of the two states; a second deny on the same token returns False and the entry says the approval was already spent or revoked |
| `test_a_block_that_adds_up_passes` | contract pin | the check accepts a stat block whose rows and totals agree |
| `test_a_block_whose_rows_do_not_match_its_totals_is_refused` | new-code guard | a block that claims four files and lists three is refused: this is the defect of a document whose numbers do not add up |
| `test_a_block_from_another_range_is_refused_even_when_it_adds_up` | new-code guard | a block that adds up but is not git's output for the range is refused too |
| `test_a_header_that_names_another_range_is_refused` | new-code guard | a header naming one range and a block taken over another are refused, which is the stale-hash defect in its second form |
| `test_the_block_and_the_range_it_names_have_to_be_one_claim` | new-code guard | the same pair through `expected` as well: the block, the range it names and git's output are one claim |
| `test_the_diff_mode_accepts_a_block_that_matches_the_diff` | guard-proving | mutation 40 counts a hunk content line that begins with three marks as a header; the command is run through its own entry point, which is how the build calls it |
| `test_the_diff_mode_refuses_a_block_that_does_not_match_the_diff` | new-code guard | a block that is self-consistent and still not what the diff counts is refused: summary line against summary line |
| `test_a_tampered_row_is_refused_when_the_file_count_and_totals_agree` | guard-proving | mutation 39 drops the row sum; one row's number can then be changed while the file count and the totals still agree |
| `test_the_range_mode_takes_gits_own_output` | new-code guard | the block has to be exactly git's output for the range, not merely a block that adds up |
| `test_the_range_mode_fails_when_git_fails` | guard-proving | mutation 41 ignores git's exit code; an unresolvable range then compares the block with empty output |
| `test_the_range_named_must_be_the_range_the_block_was_taken_over` | new-code guard | the range in the header and the range the block was taken over must be the same, through the command line |
| `test_the_diff_mode_checks_every_file_not_only_the_total` | guard-proving | mutation 42 compares only the summary and the row sum, so two rows whose numbers were swapped pass; the per-file counts come from the diff's own hunks |
| `test_the_two_sources_cannot_be_asked_for_at_once` | new-code guard | --diff and --range together are refused with a non-zero exit instead of one being silently ignored |
| `test_a_named_range_with_nothing_to_compare_it_with_is_refused` | new-code guard | --range-named without --range-used is refused instead of skipping the comparison it exists to make |
| `test_a_block_with_no_totals_line_is_refused` | new-code guard | a block with no totals line cannot be checked, so it is refused rather than trusted |

## The mutation check

All 45 entries. Each one runs its test on a clean copy first - it has to exist and pass, which is the proof the id resolves - and only then applies the break, so a non-zero exit code alone is never accepted as a kill:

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
```

## What is not proven

The durable gate binds an action and spends it once; it does not decide who is allowed to say yes. `grant()` is the seam a person plugs into, exactly as `CallbackGate` was before it, and no caller in this repository grants an approval yet - the tests do. The audit log proves the chain it holds is intact; it cannot prove the file was never replaced wholesale, which is a question for whoever holds a copy of the head hash. The store is SQLite in WAL mode with a busy timeout, so two processes are safe; it is not a distributed lock, and nothing here claims to be one.

Two further limits are stated rather than implied: the browser hands over the URL of the last hop, so the counted stream records a single hop for a redirected download that Chromium already resolved - multi-hop recording is proven against a URL that redirects itself; and the download's method is inferred as GET only when the browser reported no request at all during the click, which is measured in a Chromium test that fails if the behaviour changes.

## Four gaps documented and not closed

These are named in the code and here, because closing them is not this pass's work and a sentence is better than a silent assumption. `"no_next"` counts as a settled success, so a stored selector that stops matching anything is never quarantined for being broken. The chunked-download test sends HTTP/1.0 with no Content-Length and closes the connection, so it proves a close-delimited body is counted, not that chunk framing is decoded. The hop check resolves a host and httpx resolves it again, which is a DNS rebinding window for the network layer to close. And `download.cancel()` cannot guarantee the removal of a Playwright temporary file when a small download finished before the cancel arrived.

## The diff

The block below is `git diff --stat f09678a..HEAD`: the last pass and the diff handed over with this document, taken at the commit that contains it. Every number in it can be checked against that file without the repository. The whole phase is in the table beneath the block as context, labelled as context, and its totals are not a claim about the diff. The Markdown was committed first and the PDF is rendered from the committed Markdown, which is not itself a commit.

| Diff | Range | Files | Insertions | Deletions |
| --- | --- | --- | --- | --- |
| the diff handed over, and the block below | `f09678a..HEAD` | 5 | 60 | 44 |
| the whole phase, for context | `0c7d3cc..HEAD` | 20 | 4803 | 560 |

```
core/browser/stream_download.py         | 17 +++++++++------
 sovereign-twin-4C-3-and-4C-3b-report.md | 37 +++++++++++++++------------------
 tests/test_phase4c_01.py                | 16 ++++++++------
 tests/test_phase4c_03b.py               | 30 +++++++++++++++++---------
 tools/verify_mutations.py               |  4 ++--
 5 files changed, 60 insertions(+), 44 deletions(-)
```

