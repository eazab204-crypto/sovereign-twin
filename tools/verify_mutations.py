"""Mutation check: a guard the report calls guard-proving must fail when broken.

Run it from anywhere:  python3 tools/verify_mutations.py

It never touches the working tree. Every mutation is applied to a throwaway copy
of the repository, that one test runs there, and the copy is deleted. A pattern
that no longer matches its file is a failure, not a skip: a mutation that has
silently stopped applying proves nothing, and this exits non-zero when that
happens.

Each entry names one guard, the exact text that implements it, the broken version,
and the test that is supposed to notice. The check copies the repository to a
scratch directory, runs that one test there first - it has to exist and pass, and
that is the proof the id resolves - then applies the break and runs it again. A
test that still passes is a test that does not prove its guard, and the report
must not be written.

A non-zero exit code is not enough to call that a kill. `unittest` exits non-zero
when it cannot find the test at all: a wrong class name in an entry printed a
mutation as OK without ever running the test, which is exactly the false green
this file exists to prevent. So the run has to show a test count: zero tests run
is a harness failure and fails this check, whichever way it came about.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import List, Tuple

#: The repository this file lives in, so it runs from a clone anywhere.
ROOT = Path(__file__).resolve().parent.parent

MUTATIONS: List[Tuple[str, str, str, str, str]] = [
    (
        "the owner's yes is released but never spent, so it stays live",
        'tools/browser_tool.py',
        '        self.gate.consume(binding)',
        '        pass',
        'tests.test_phase1_browser_tool.TestTheOwnerIsActuallyAsked'
        '.test_no_token_until_the_owner_says_yes_then_one_once',
    ),
    (
        "any pending question releases its yes, not the one being retried",
        'tools/browser_tool.py',
        '            entry = self.pending.get(key)',
        '            entry = next(iter(self.pending.values()), None)',
        'tests.test_phase1_browser_tool.TestTheReferenceIsWhatCollectsTheYes'
        '.test_one_questions_yes_is_not_spent_by_another_question',
    ),
    (
        "a critical browser action runs without the owner's approval",
        'tools/browser_actions_tool.py',
        '        if token is None:',
        '        if False:',
        'tests.test_phase1_browser_tool.TestAnApprovedActionRunsOnTheRetry.test_the_tool_collects_the_owners_yes_and_spends_it',
    ),
    (
        "leaving the site the owner named is free",
        'core/browser/policy.py',
        '            host = destination_host(destination)',
        '            host = ""',
        'tests.test_phase1_browser_tool.TestReadingAndSearchingInsideTheSiteHeNamed'
        '.test_leaving_the_site_he_named_asks',
    ),
    (
        "any search box is free, not only one inside the site he named",
        'core/browser/policy.py',
        '                    and self.within_scope(context.domain)):',
        '                    and True):',
        'tests.test_phase1_browser_tool.TestReadingAndSearchingInsideTheSiteHeNamed'
        '.test_a_search_on_a_page_outside_the_scope_asks',
    ),
    (
        "a search whose form posts to another site is treated as a search",
        'core/browser/policy.py',
        '                destination = str(args.get("form_action") or "")',
        '                destination = ""',
        'tests.test_phase1_browser_tool.TestReadingAndSearchingInsideTheSiteHeNamed'
        '.test_a_search_whose_form_posts_to_another_site_asks',
    ),
    (
        "a commitment is graded before the reading words",
        'core/browser/policy.py',
        '            if looks_destructive(label):\n                # A commitment is a commitment whatever else the label says and',
        '            if False:\n                # A commitment is a commitment whatever else the label says and',
        'tests.test_phase1_browser_tool.TestReadingAndSearchingInsideTheSiteHeNamed'
        '.test_a_commitment_is_not_laundered_through_a_reading_word',
    ),
    (
        "the scope outlives the run that named it",
        'tools/browser_tool.py',
        '            self.run_id = key\n            self.scope = ""',
        '            self.run_id = key',
        'tests.test_phase1_browser_tool.TestOpeningASiteNamesIt'
        '.test_a_new_run_clears_the_scope',
    ),
    (
        "a control that is not a link runs free",
        'core/browser/policy.py',
        '            if reading_control(label):\n                return GUARDED\n            return CRITICAL',
        '            return GUARDED',
        'tests.test_phase1_browser_tool.TestReadingAndSearchingInsideTheSiteHeNamed'
        '.test_a_control_that_is_not_a_link_asks_unless_its_words_are_reading_words',
    ),
    (
        "the second site he opens renames the scope",
        'tools/browser_tool.py',
        '        if self.scope:\n            return self.scope',
        '        if False:\n            return self.scope',
        'tests.test_phase1_browser_tool.TestOpeningASiteNamesIt'
        '.test_a_second_open_does_not_rename_the_scope',
    ),
    (
        "a link with no web address is treated as a link",
        'core/browser/policy.py',
        '            if tag == "a" and args.get("has_href") and web_href(href):',
        '            if tag == "a" and args.get("has_href"):',
        'tests.test_phase1_browser_tool.TestReadingAndSearchingInsideTheSiteHeNamed'
        '.test_a_link_that_is_not_really_a_link_asks',
    ),
    (
        'the browser client opens a session the moment it is built',
        'tools/browser_tool.py',
        '        self._closed = False\n        self._lock = threading.Lock()',
        '        self._closed = False\n        self._lock = threading.Lock()\n        self._operator_for()',
        'tests.test_teams_install.TestTheBrowserLaunchesOnlyWhenUsed'
        '.test_constructing_the_client_opens_no_session',
    ),
    (
        'the browser client launches a second browser for the second page',
        'tools/browser_tool.py',
        '            if self._operator is not None:\n                return self._operator',
        '            if False:\n                return self._operator',
        'tests.test_teams_install.TestTheBrowserLaunchesOnlyWhenUsed'
        '.test_the_first_use_opens_one_session_and_the_next_reuses_it',
    ),
    (
        'phase 6: the run log accepts a blank kind',
        'core/memory_engine.py',
        '        if not name:\n            raise ValueError("record_run needs a kind")',
        '        if False:\n            raise ValueError("record_run needs a kind")',
        'tests.test_phase6_memory.TestTheRunLog.test_a_blank_kind_is_refused_rather_than_stored',
    ),
    (
        'phase 6: the critic stops noticing an empty answer',
        'core/critic.py',
        '    checks.append(Check("not empty", bool(stripped),',
        '    checks.append(Check("not empty", True,',
        'tests.test_phase6_routing.TestTheCriticCanSayNo.test_an_empty_answer_fails',
    ),
    (
        "phase 6: the critic stops reading the goal's demands",
        'core/critic.py',
        '    if not min_chars:\n        min_chars = int(derived.get("min_chars") or 0)',
        '    if False:\n        min_chars = int(derived.get("min_chars") or 0)',
        'tests.test_phase6_routing.TestTheCriticReadsTheGoal.test_a_one_word_answer_to_a_design_task_is_rejected',
    ),
    (
        'phase 6: the dispatch budget is not enforced',
        'tools/dispatch_team_tool.py',
        '        used = self.dispatched.get(self.session, 0)\n        if used >= self.budget:',
        '        used = self.dispatched.get(self.session, 0)\n        if False:',
        'tests.test_phase6_dispatch.TestTheBudget.test_the_fourth_dispatch_is_refused',
    ),
    (
        'phase 6: the prose may claim more than the claim table supports',
        'core/research.py',
        '    if not findings:',
        '    if True:',
        'tests.test_phase6_research.TestTheProseCannotClaimMore.test_a_report_that_picks_one_value_is_withheld',
    ),
    (
        'phase 6: a tier no longer chooses its model',
        'core/brain_router.py',
        '        wanted = self.tier_models.get(str(tier or ""))\n        if not wanted:\n            return list(self.providers)',
        '        wanted = self.tier_models.get(str(tier or ""))\n        if True:\n            return list(self.providers)',
        'tests.test_phase6_routing.TestTheTierChoosesTheModel.test_a_light_task_asks_the_light_model',
    ),
    (
        'phase 6: the second research hop is refused for space again',
        'tools/research_tutor.py',
        '        total_cap = min(8, limit + 2)',
        '        total_cap = limit',
        'tests.test_phase6_research.TestMultiHop.test_the_hops_are_bounded_and_the_second_hop_still_fetches',
    ),
    (
        'the origin guard reads the live page instead of the initial URL',
        'core/browser/operator.py',
        '            if not _same_origin(initial_url, str(attempt_page.url)):',
        '            if not _same_origin(str(page.url), str(attempt_page.url)):',
        'tests.test_phase4c_01.TestExtraction.test_a_re_observe_that_lands_on_another_host_is_refused',
    ),
    (
        'a pattern the linear engine refuses is compiled anyway',
        'core/browser/extract.py',
        '    except Exception:  # noqa: BLE001 - re2.error is not importable when re2 is absent',
        '    except Exception:  # noqa: BLE001 - re2.error is not importable when re2 is absent\n        return re.compile(pattern)',
        'tests.test_phase4c_01.TestReviewCoverage.test_the_engine_refuses_what_it_cannot_match_linearly',
    ),
    (
        'the pattern byte cap is dropped',
        'core/browser/extract.py',
        '    if len(pattern.encode("utf-8")) > MAX_PATTERN_BYTES:\n        raise SchemaError(f"a pattern is capped at {MAX_PATTERN_BYTES} UTF-8 bytes")\n',
        '',
        'tests.test_phase4c_01.TestReviewCoverage.test_a_pattern_over_the_utf8_byte_cap_is_refused',
    ),
    (
        'the subject byte cap is dropped',
        'core/browser/extract.py',
        '            elif len(value.encode("utf-8")) > MAX_PATTERN_SUBJECT_BYTES:',
        '            elif False:',
        'tests.test_phase4c_01.TestReviewCoverage.test_a_subject_over_the_utf8_byte_cap_is_refused',
    ),
    (
        'a missing engine falls back to the backtracking one',
        'core/browser/extract.py',
        '    if _re2 is None:\n        raise SchemaError("the linear-time regex engine is not installed, so a pattern is refused")',
        '    if _re2 is None:\n        return re.compile(pattern)',
        'tests.test_phase4c_01.TestReviewCoverage.test_the_engine_refuses_every_pattern_when_it_is_missing',
    ),
    (
        'the stream stops counting bytes',
        'core/browser/stream_download.py',
        '                            if total > limit:',
        '                            if False:',
        'tests.test_phase4c_01.TestBoundedDownload.test_a_chunked_response_is_cut_off_mid_stream',
    ),
    (
        'the consent climb stops at the shadow boundary',
        'core/browser/consent.py',
        '      let parent = node.parentElement;\n      if (!parent) {',
        '      let parent = node.parentElement;\n      if (false) {',
        'tests.test_phase4c_02_js.TestConsentExecutes.test_a_banner_whose_surface_is_the_shadow_host_is_found',
    ),
    (
        'the click resolves the label in the top document',
        'core/browser/operator.py',
        '        target = await self._resolve_target(page, mark_id, selector, frame_id, shadow_path=path)',
        '        target = await self._resolve_target(page, mark_id, selector, frame_id)',
        'tests.test_phase4c_01.TestRealChromium4C3Smoke.test_a_reject_button_in_a_shadow_root_is_pressed',
    ),
    (
        'the download stops forwarding the allowlist',
        'core/browser/operator.py',
        '            allowed_extensions=allowlist,',
        '            allowed_extensions=None,',
        'tests.test_phase4c_01.TestExtraction.test_the_download_hands_the_allowlist_to_the_driver',
    ),
    (
        'the stored-hint path skips the destructive label check',
        'core/browser/operator.py',
        '                    if looks_destructive(result.get("next_text") or ""):',
        '                    if not hint_used and looks_destructive(result.get("next_text") or ""):',
        'tests.test_phase4c_01.TestExtraction.test_a_destructive_control_reached_through_a_stored_hint_is_refused',
    ),
    (
        'the session restore forgets the guardrail',
        'core/browser/operator.py',
        '        cookies = self.memory.load_cookies(key, guardrail=self.guardrail)',
        '        cookies = self.memory.load_cookies(key)',
        'tests.test_phase4c_01.TestExtraction.test_a_restored_session_puts_the_saved_cookies_in_the_session',
    ),
    (
        'a stored pagination hint is never consulted',
        'core/browser/operator.py',
        '        if self.memory is not None and mode == "next" and not next_selector:',
        '        if False:',
        'tests.test_phase4c_01.TestExtraction.test_a_stored_pagination_hint_is_used_when_the_caller_names_none',
    ),
    (
        'a Mach-O claim over unknown bytes is accepted',
        'core/browser/transfers.py',
        '    "application/x-mach-binary",\n',
        '',
        'tests.test_phase4c_01.TestDeclaredMimeMatrix.test_a_mach_binary_claim_over_unknown_bytes_is_refused',
    ),
    (
        'the extension check forgets webp',
        'core/browser/transfers.py',
        'if extension in (".png", ".jpg", ".jpeg", ".gif", ".webp")',
        'if extension in (".png", ".jpg", ".jpeg", ".gif")',
        'tests.test_phase4c_01.TestDeclaredMimeMatrix.test_a_webp_named_file_with_wrong_bytes_is_refused',
    ),
    (
        'pagination accepts an https to http downgrade',
        'core/browser/operator.py',
        '    return (from_scheme, from_port, to_scheme, to_port) == ("http", 80, "https", 443)',
        '    return from_scheme in ("http", "https") and to_scheme in ("http", "https")',
        'tests.test_phase4c_01.TestExtraction.test_a_pagination_downgrade_is_refused',
    ),
    (
        'the driver stops passing the declared Content-Type',
        'core/browser/driver.py',
        '                declared_mime=str(fetched.get("content_type") or "") or None,',
        '                declared_mime=None,',
        'tests.test_phase4c_01.TestRealChromium4C3Smoke.test_a_redirect_chain_whose_last_hop_claims_an_executable_is_refused',
    ),
    (
        'the deep DOM truncation is not reported',
        'core/browser/extract.py',
        '        if (depth + 1 > MAX_DOM_DEPTH) { truncated = true; continue; }',
        '        if (depth + 1 > MAX_DOM_DEPTH) { continue; }',
        'tests.test_phase4c_02_js.TestExtractExecutes.test_a_deep_dom_reports_truncation',
    ),
    (
        'the consent negation loses the English forms',
        'core/browser/consent.py',
        "'|\\\\b(do not|don[\\\\u0027\\\\u2019]t|not)\\\\s+' + escape(word)",
        "'|(never)\\\\s+' + escape(word)",
        'tests.test_phase4c_02_js.TestConsentExecutes.test_an_english_negation_is_not_a_choice',
    ),
    (
        'a store from another schema is opened anyway',
        'core/browser/site_memory.py',
        '        elif str(row[0]) != str(SCHEMA_VERSION):',
        '        elif False:',
        'tests.test_phase4c_01.TestSiteMemory.test_a_store_written_by_another_schema_is_refused',
    ),
    (
        "the download's method is assumed to be GET",
        'core/browser/driver.py',
        '        used = [str(m) for m in methods.get(download_url) or []]\n        # A blank method is not a missing one: dropping it here made ["", "GET"]\n        # look like a clean GET, and the download was fetched on a guess.\n        if any(not method.strip() for method in used):\n            raise DownloadRefused(\n                "the browser recorded a request for " + download_url + " with no method, "\n                "so the download\'s method is unknown; it is refused rather than fetched again")\n        distinct = {method.strip().upper() for method in used}\n        if len(distinct) > 1:\n            # POST /export then 303 then GET /export: both requests named the same\n            # URL, and which one produced the bytes is not something this code can\n            # see. Refused by name rather than replayed as a GET.\n            raise DownloadRefused(\n                "the browser requested " + download_url + " with more than one method "\n                "(" + ", ".join(sorted(distinct)) + ") during this click, so which request "\n                "produced the file is unknown; it is refused rather than fetched again")\n        recorded = used[-1].strip().upper() if used else ""\n        if recorded:\n            method = recorded\n        elif methods:\n            raise DownloadRefused(\n                "the browser made a request during this click that it did not "\n                "attribute to the download, so the download\'s method is unknown; "\n                "it is refused rather than fetched again as a GET")\n        else:\n            method = "GET"\n',
        '        method = "GET"\n',
        'tests.test_phase4c_01.TestRealChromium4C3Smoke.test_a_post_download_is_refused_because_the_browser_named_its_method',
    ),
    (
        'the hop check compares every hop with the page, not with the hop before it',
        'core/browser/operator.py',
        '            reference = judged[-1] if judged else str(page.url)',
        '            reference = str(page.url)',
        'tests.test_phase4c_01.TestDownloadHopChain.test_a_downgrade_between_two_hops_is_refused',
    ),
    (
        'an empty allowlist widens the configured one back to the denylist',
        'core/browser/operator.py',
        '    elif isinstance(source, (list, tuple, set, frozenset)) and not source:',
        '    elif False:',
        'tests.test_phase4c_01.TestExtraction.test_the_allowlist_is_normalised_and_a_bare_string_is_refused',
    ),
    (
        'a success lifts a quarantine',
        'core/browser/site_memory.py',
        '            quarantined = 1 if (int(row[1]) or failures >= DEMOTE_AFTER) else 0',
        '            quarantined = 1 if failures >= DEMOTE_AFTER else 0',
        'tests.test_phase4c_01.TestExtraction.test_three_failures_through_the_real_store_quarantine_the_hint',
    ),
    (
        'the redirect chain is not kept on the result',
        'core/browser/driver.py',
        '            chain=tuple(tuple(hop) for hop in (fetched.get("chain") or ())),',
        '            chain=(),',
        'tests.test_phase4c_01.TestDownloadHardening.test_the_redirect_chain_is_on_the_result',
    ),
    (
        'an approval is not bound to the action it was granted for',
        'core/approval.py',
        '        return hashlib.sha256(canonical(self.as_dict()).encode("utf-8")).hexdigest()',
        '        return hashlib.sha256(b"action").hexdigest()',
        'tests.test_phase4c_03b.TestAnApprovalIsBoundToItsAction.test_an_approval_cannot_be_spent_on_another_action',
    ),
    (
        'a spent approval can be spent again',
        'core/approval.py',
        '                    "SELECT token, expires_at, approved_at, workflow_id, step_index FROM approvals"\n                    " WHERE digest = ? AND consumed_at IS NULL AND approved_at IS NOT NULL"\n                    " AND expires_at > ? ORDER BY issued_at DESC LIMIT 1",\n                    (digest, now)).fetchone()\n                if row is None:\n                    # Three states look identical from here and the audit entry\n                    # has to name the one it was: a grant that expired unspent, a\n                    # request nobody ever granted, and nothing on file at all.\n                    expired = self._db.execute(\n                        "SELECT expires_at FROM approvals WHERE digest = ?"\n                        " AND consumed_at IS NULL AND approved_at IS NOT NULL"\n                        " AND expires_at <= ? ORDER BY expires_at DESC LIMIT 1",\n                        (digest, now)).fetchone()\n                    pending = self._db.execute(\n                        "SELECT 1 FROM approvals WHERE digest = ? AND consumed_at IS NULL"\n                        " AND approved_at IS NULL LIMIT 1",\n                        (digest,)).fetchone()\n                    if expired is not None:\n                        reason = ("the approval for this action was granted and then expired "\n                                  f"at {float(expired[0])} before it was spent")\n                    elif pending:\n                        reason = "the approval for this action was never granted"\n                    else:\n                        reason = "no live approval for this action"\n                else:\n                    # The UPDATE repeats every condition the SELECT used: an\n                    # approval that expired between the two statements, or was\n                    # spent by another process, changes no rows and is refused.\n                    updated = self._db.execute(\n                        "UPDATE approvals SET consumed_at = ? WHERE token = ?"\n                        " AND consumed_at IS NULL AND approved_at IS NOT NULL"\n                        " AND expires_at > ? AND digest = ?",\n                        (now, str(row[0]), now, digest)).rowcount',
        '                    "SELECT token, expires_at, approved_at, workflow_id, step_index FROM approvals"\n                    " WHERE digest = ? AND approved_at IS NOT NULL"\n                    " AND expires_at > ? ORDER BY issued_at DESC LIMIT 1",\n                    (digest, now)).fetchone()\n                if row is None:\n                    # Three states look identical from here and the audit entry\n                    # has to name the one it was: a grant that expired unspent, a\n                    # request nobody ever granted, and nothing on file at all.\n                    expired = self._db.execute(\n                        "SELECT expires_at FROM approvals WHERE digest = ?"\n                        " AND approved_at IS NOT NULL"\n                        " AND expires_at <= ? ORDER BY expires_at DESC LIMIT 1",\n                        (digest, now)).fetchone()\n                    pending = self._db.execute(\n                        "SELECT 1 FROM approvals WHERE digest = ?"\n                        " AND approved_at IS NULL LIMIT 1",\n                        (digest,)).fetchone()\n                    if expired is not None:\n                        reason = ("the approval for this action was granted and then expired "\n                                  f"at {float(expired[0])} before it was spent")\n                    elif pending:\n                        reason = "the approval for this action was never granted"\n                    else:\n                        reason = "no live approval for this action"\n                else:\n                    # The UPDATE repeats every condition the SELECT used: an\n                    # approval that expired between the two statements, or was\n                    # spent by another process, changes no rows and is refused.\n                    updated = self._db.execute(\n                        "UPDATE approvals SET consumed_at = ? WHERE token = ?"\n                        " AND approved_at IS NOT NULL"\n                        " AND expires_at > ? AND digest = ?",\n                        (now, str(row[0]), now, digest)).rowcount',
        'tests.test_phase4c_03b.TestAnApprovalIsSpentOnce.test_a_second_consume_is_refused',
    ),
    (
        'an expired approval is accepted',
        'core/approval.py',
        '            raise TypeError("consume() takes an ActionBinding, so the digest is over the action")\n        digest = binding.digest()\n        now = float(self.clock())',
        '            raise TypeError("consume() takes an ActionBinding, so the digest is over the action")\n        digest = binding.digest()\n        now = 0.0',
        'tests.test_phase4c_03b.TestAnApprovalExpires.test_an_expired_approval_cannot_be_spent',
    ),
    (
        'the audit hash does not cover the entry before it',
        'core/approval.py',
        '        entry_hash = self._hash(entry)',
        '        entry_hash = self._hash({k: v for k, v in entry.items() if k != "prev_hash"})',
        'tests.test_phase4c_03b.TestTheAuditLog.test_a_rehashed_entry_still_breaks_the_link',
    ),
    (
        'the approval row is stored before it is redacted',
        'core/approval.py',
        '        return redactor.redact(text) if redactor is not None else text',
        '        return text',
        'tests.test_phase4c_03b.TestTheStoreHoldsNoSecret.test_the_secret_is_not_in_the_database_files',
    ),
    (
        'the chain verifier accepts what it is shown',
        'core/approval.py',
        '            if self._hash(payload) != str(row["entry_hash"]):',
        '            if False:',
        'tests.test_phase4c_03b.TestTheAuditLog.test_an_edited_entry_breaks_the_chain',
    ),
    (
        'a directly appended entry is stored unredacted',
        'core/approval.py',
        '        return self.redactor.redact(text) if self.redactor is not None else text',
        '        return text',
        'tests.test_phase4c_03b.TestRedactionBeforeTheWrite.test_a_direct_append_is_redacted_too',
    ),
    (
        'the audit append takes no write lock',
        'core/approval.py',
        '            self._db.execute("BEGIN IMMEDIATE")\n            try:\n                stored = self._append_locked(',
        '            try:\n                stored = self._append_locked(',
        'tests.test_phase4c_03b.TestParallelUse.test_parallel_appends_from_two_logs_lose_nothing',
    ),
    (
        'the approval and its audit entry commit separately',
        'core/approval.py',
        '        if self._same_file:',
        '        if False:',
        'tests.test_phase4c_03b.TestTheReadPaths.test_a_failed_audit_write_rolls_the_approval_back',
    ),
    (
        'a redirect to a scheme other than http is followed',
        'core/browser/stream_download.py',
        '        if hop_scheme not in ("http", "https"):',
        '        if False:',
        'tests.test_phase4c_01.TestBoundedDownload.test_a_redirect_to_a_file_url_is_refused_without_a_hop_check',
    ),
    (
        'one URL asked for with two methods is replayed as one of them',
        'core/browser/driver.py',
        '        if len(distinct) > 1:',
        '        if False:',
        'tests.test_phase4c_01.TestDownloadHardening.test_one_url_asked_for_with_two_methods_is_refused',
    ),
    (
        'the pagination hint is looked up under a dotted host',
        'core/browser/operator.py',
        '                hint_host = _host_key(str((await self.page()).url))',
        '                hint_host = urlsplit(str((await self.page()).url)).hostname or ""',
        'tests.test_phase4c_01.TestExtraction.test_a_trailing_dot_host_is_looked_up_under_the_stored_key',
    ),
    (
        "the denial reason skips the gate's redactor",
        'core/approval.py',
        '                detail = self._clean(reason) or "denied by the approver"',
        '                detail = reason or "denied by the approver"',
        'tests.test_phase4c_03b.TestTheDenyContract.test_the_reason_is_redacted_when_the_shared_log_has_no_redactor',
    ),
    (
        'an expired grant is reported as never granted',
        'core/approval.py',
        '                    if expired is not None:',
        '                    if False:',
        'tests.test_phase4c_03b.TestTheConsumeDiagnostic.test_a_grant_that_expired_is_reported_as_expired',
    ),
    (
        "a stat block's rows do not have to add up",
        'tools/verify_diffstat.py',
        '    if changed != stated[1] + stated[2]:',
        '    if False:',
        'tests.test_phase4c_03b.TestTheDiffstatCheck.test_a_tampered_row_is_refused_when_the_file_count_and_totals_agree',
    ),
    (
        'a diff counts a content line that begins with three marks as a header',
        'tools/verify_diffstat.py',
        '        if line.startswith("+"):\n            added += 1',
        '        if line.startswith("+") and not line.startswith("+++"):\n            added += 1',
        'tests.test_phase4c_03b.TestTheDiffstatCheck.test_the_diff_mode_accepts_a_block_that_matches_the_diff',
    ),
    (
        'a git that fails is treated as an empty expectation',
        'tools/verify_diffstat.py',
        '        if done.returncode != 0:',
        '        if False:',
        'tests.test_phase4c_03b.TestTheDiffstatCheck.test_the_range_mode_fails_when_git_fails',
    ),
    (
        'the per-file numbers in a block are not compared with the diff',
        'tools/verify_diffstat.py',
        '    if expected_files is not None:',
        '    if False:',
        'tests.test_phase4c_03b.TestTheDiffstatCheck.test_the_diff_mode_checks_every_file_not_only_the_total',
    ),
    (
        'a request with no method is treated as a known one',
        'core/browser/driver.py',
        '        if any(not method.strip() for method in used):',
        '        if False:',
        'tests.test_phase4c_01.TestDownloadHardening.test_a_request_with_no_method_is_refused',
    ),
    (
        'a URL with no scheme is judged by its first fragment',
        'core/browser/stream_download.py',
        '        if not hop_scheme or (hop_scheme not in known and "://" not in hop_text):\n            raise DownloadRefused(\n                "a download URL with no scheme before \'://\' is refused: the scheme is "\n                "what decides whether it may be fetched"\n                + (" (a redirect led there)" if hop else ""))\n',
        '        if False:\n            pass\n',
        'tests.test_phase4c_01.TestBoundedDownload.test_a_url_with_no_scheme_is_refused_without_echoing_it',
    ),
    (
        'a second denial claims the approval was spent',
        'core/approval.py',
        '                    state = ("the approval was already spent or revoked, so it was "\n                             "not revoked")',
        '                    state = "the approval was already spent, so it was not revoked"',
        'tests.test_phase4c_03b.TestParallelUseAcrossEveryMethod.test_denying_twice_says_the_approval_was_spent_or_revoked',
    ),
    (
        'the claim is not checked against the version it read',
        'core/saga.py',
        '                if updated != 1:\n                    raise SagaConflict(\n                        f"workflow {workflow_id!r} moved on: it is no longer "',
        '                if False:\n                    raise SagaConflict(\n                        f"workflow {workflow_id!r} moved on: it is no longer "',
        'tests.test_phase4c_04.TestTheClaim.test_a_transition_on_a_stale_version_is_refused',
    ),
    (
        'compensation runs in ascending order',
        'core/saga.py',
        '        target = max(pending, key=lambda step: step.step_index)',
        '        target = min(pending, key=lambda step: step.step_index)',
        'tests.test_phase4c_04.TestCompensation.test_compensation_runs_in_reverse_order_and_skips_what_never_ran',
    ),
    (
        'a saga past a pivot is reported as compensated',
        'core/saga.py',
        '        elif row.pivot_passed:',
        '        elif False:',
        'tests.test_phase4c_04.TestPivot.test_a_failure_after_a_pivot_is_never_reported_as_compensated',
    ),
    (
        'a failed compensator is reported as compensated',
        'core/saga.py',
        '        if failed:\n            # A failed compensator outranks a pivot',
        '        if False:\n            # A failed compensator outranks a pivot',
        'tests.test_phase4c_04.TestCompensatorFailure.test_a_failed_compensator_drains_the_earlier_steps_and_reports_it',
    ),
    (
        'a non-idempotent step left running is run again',
        'core/saga.py',
        '            self._abandon_locked(row, spec, index, step_row)',
        '            self._execute_locked(row, spec, index, claimed=True)',
        'tests.test_phase4c_04.TestCrashRecovery.test_a_non_idempotent_step_left_running_halts_for_a_person',
    ),
    (
        'the audit entry commits outside the transition',
        'core/saga.py',
        '        if self._same_file:\n            self.audit._append_locked(',
        '        if False:\n            self.audit._append_locked(',
        'tests.test_phase4c_04.TestSharedFileAtomicity.test_a_failed_audit_write_rolls_back_the_saga_and_the_spend',
    ),
    (
        'a changed action can spend an approval granted for another',
        'core/saga.py',
        '        if binding.digest() != step_row.input_digest:',
        '        if False:',
        'tests.test_phase4c_04.TestApproval.test_a_context_that_changed_under_the_approval_is_refused',
    ),
    (
        'the saga stores what it was given without redacting it',
        'core/saga.py',
        '        redactor = self.redactor if self.redactor is not None else self.audit.redactor\n        return redactor.redact(text) if redactor is not None else text',
        '        return text',
        'tests.test_phase4c_04.TestRedaction.test_a_secret_in_the_context_a_result_and_an_error_never_reaches_the_disk',
    ),
    (
        'retry_compensation runs on a saga that never failed',
        'core/saga.py',
        '            if row.status != SAGA_COMPENSATION_FAILED:',
        '            if False:',
        'tests.test_phase4c_04.TestCompensatorFailure.test_retry_compensation_refuses_a_saga_that_did_not_fail',
    ),
    (
        'NaN and infinity are written to the store',
        'core/saga.py',
        '                          ensure_ascii=False, allow_nan=False)',
        '                          ensure_ascii=False, allow_nan=True)',
        'tests.test_phase4c_04.TestValidation.test_nan_and_infinity_in_the_initial_context_are_refused',
    ),
    (
        'a bad TTL is accepted',
        'core/saga.py',
        '                validate_ttl(self.approval_ttl_s, name=f"step {self.name!r} approval_ttl_s")',
        '                pass',
        'tests.test_phase4c_04.TestValidation.test_bad_ttl_values_are_refused',
    ),
    (
        'a crashed compensation is skipped',
        'core/saga.py',
        '        if stuck:\n            self._recover_compensating_locked(row, spec, stuck[0])',
        '        if False:\n            self._recover_compensating_locked(row, spec, stuck[0])',
        'tests.test_phase4c_04.TestTheRecoveryGaps.test_a_compensation_interrupted_by_a_crash_is_never_reported_as_done',
    ),
    (
        'an approval is matched by digest alone',
        'core/approval.py',
        '                if token_reference(str(row[0])) == token_ref]',
        '                ]',
        'tests.test_phase4c_04.TestApprovalScoping.test_two_sagas_with_one_action_do_not_spend_each_others_approval',
    ),
    (
        'a gate on another file is accepted',
        'core/saga.py',
        '        if gate is not None and Path(gate.path).resolve() != self.path.resolve():',
        '        if False:',
        'tests.test_phase4c_04.TestTheGateBoundary.test_a_gate_on_another_file_is_refused',
    ),
    (
        'a shutdown is recorded as a step failure',
        'core/saga.py',
        '            except Exception as exc:  # noqa: BLE001 - a step may raise anything',
        '            except BaseException as exc:  # noqa: BLE001 - a step may raise anything',
        'tests.test_phase4c_04.TestShutdown.test_a_keyboard_interrupt_is_not_a_step_failure',
    ),
    (
        'a shutdown is recorded as a failed compensator',
        'core/saga.py',
        '        except Exception as exc:  # noqa: BLE001 - a compensator may raise anything',
        '        except BaseException as exc:  # noqa: BLE001 - a compensator may raise anything',
        'tests.test_phase4c_04.TestPartACleanups.test_a_keyboard_interrupt_in_a_compensator_leaves_it_compensating',
    ),
    (
        'an audit pin ahead of the head is accepted',
        'core/master_agent.py',
        '        if pinned.seq > seq:',
        '        if False:',
        'tests.test_phase4d_01.TestTheAnchorRefusals.test_a_pin_ahead_of_the_head_is_refused',
    ),
    (
        'a rewritten audit entry is accepted',
        'core/master_agent.py',
        '            if str(entry["entry_hash"]) != pinned.entry_hash:',
        '            if False:',
        'tests.test_phase4d_01.TestTheAnchorRefusals.test_a_different_hash_at_the_pinned_sequence_is_refused',
    ),
    (
        'the anchor pin may move backwards',
        'core/master_agent.py',
        '            if current is not None and seq < current.seq:',
        '            if False:',
        'tests.test_phase4d_01.TestTheAnchorRefusals.test_the_pin_never_moves_backwards',
    ),
    (
        'a separate-file audit log is accepted',
        'core/master_agent.py',
        '    if audit is not None and Path(audit.path).resolve() != path:',
        '    if False:',
        'tests.test_phase4d_01.TestTheUnifiedRuntime.test_a_separate_file_audit_log_is_refused',
    ),
    (
        'a credential-shaped context key is accepted',
        'core/master_agent.py',
        '    if offending:',
        '    if False:',
        'tests.test_phase4d_01.TestTheAgentFacade.test_a_credential_shaped_key_in_the_context_is_refused',
    ),
    (
        'the approval token stays in the public view',
        'core/master_agent.py',
        '        view.pop("approval_token", None)',
        '        pass',
        'tests.test_phase4d_01.TestTheAgentFacade.test_the_token_is_delivered_once_and_never_returned',
    ),
    (
        'a registry key may disagree with its spec name',
        'core/master_agent.py',
        '            if spec.name != name:',
        '            if False:',
        'tests.test_phase4d_01.TestTheSpecRegistry.test_a_key_that_disagrees_with_the_spec_name_is_refused',
    ),
    (
        'a token reference is invented from the step name',
        'core/master_agent.py',
        '            token_ref = self._checked_token_ref(step_row, raw_token)',
        '            token_ref = str(getattr(step, "name", ""))',
        'tests.test_phase4d_01.TestTheDeliveredRequestMatchesTheStoredOne.test_the_delivered_reference_is_the_stored_one',
    ),
    (
        'the delivered expiry is dropped',
        'core/master_agent.py',
        '                expires_at=approval.expires_at,',
        '                expires_at=None,',
        'tests.test_phase4d_01.TestTheDeliveredRequestMatchesTheStoredOne.test_the_delivered_expiry_is_the_gate_rows_expiry',
    ),
    (
        'an unnamed action is delivered as unknown',
        'core/master_agent.py',
        '        if step.binding_for is None:',
        '        if False:',
        'tests.test_phase4d_01.TestTheDeliveredRequestMatchesTheStoredOne.test_a_step_with_no_binding_is_never_delivered_as_unknown',
    ),
    (
        'a vault built with another redactor is accepted',
        'core/master_agent.py',
        '    if getattr(vault, "redactor", None) is not redactor:',
        '    if False:',
        'tests.test_phase4d_01.TestTheVaultIsWiredToTheRedactor.test_a_vault_built_with_another_redactor_is_refused',
    ),
    (
        'something that is not a vault is accepted',
        'core/master_agent.py',
        '    if not callable(ensure):',
        '    if False:',
        'tests.test_phase4d_01.TestTheVaultIsWiredToTheRedactor.test_something_that_is_not_a_vault_is_refused',
    ),
    (
        'a credential key nested in a list is accepted',
        'core/master_agent.py',
        '            _credential_keys(item, f"{path}[{position}]", found)',
        '            pass',
        'tests.test_phase4d_01.TestTheSmallerBugs.test_a_credential_key_nested_in_a_list_is_refused',
    ),
    (
        'a credential key nested in a mapping is accepted',
        'core/master_agent.py',
        '            _credential_keys(item, here, found)',
        '            pass',
        'tests.test_phase4d_01.TestTheSmallerBugs.test_a_credential_key_nested_in_a_mapping_is_refused',
    ),
    (
        'status does not re-redact the approval it attaches',
        'core/master_agent.py',
        '        # be the one corner of the document the redactor never saw.\n        return self.runtime.redactor.redact_obj(view)',
        '        # be the one corner of the document the redactor never saw.\n        return view',
        'tests.test_phase4d_01.TestTheSmallerBugs.test_status_redacts_the_approval_it_attaches',
    ),
    (
        'a refused open leaks its runtime',
        'core/master_agent.py',
        '            runtime.close()\n            lock.release()\n            raise',
        '            lock.release()\n            raise',
        'tests.test_phase4d_01.TestTheSmallerBugs.test_a_refused_open_closes_the_runtime',
    ),
    (
        'a pin on an empty log is not compared',
        'core/master_agent.py',
        '                if pinned.entry_hash != str(head_hash):',
        '                if False:',
        'tests.test_phase4d_01.TestTheAnchorRejectsCorruptPins.test_a_pin_on_an_empty_log_must_match_the_head',
    ),    (
        'a first entry may chain from anywhere',
        'core/master_agent.py',
        '            if str(predecessor) != pinned.entry_hash:',
        '            if False:',
        'tests.test_phase4d_01.TestTheAnchorRejectsCorruptPins.test_a_genesis_pin_refuses_a_first_entry_that_chains_from_elsewhere',
    ),
    (
        'a log with no first entry is accepted',
        'core/master_agent.py',
        '            if first is None:',
        '            if False:',
        'tests.test_phase4d_01.TestTheAnchorRejectsCorruptPins.test_a_genesis_pin_refuses_a_log_with_no_first_entry',
    ),
    (
        'a float anchor sequence is accepted',
        'core/master_agent.py',
        '        if type(payload["seq"]) is not int:',
        '        if False:',
        'tests.test_phase4d_01.TestTheAnchorRejectsCorruptPins.test_a_float_sequence_is_refused',
    ),
    (
        'a mismatched token reference is accepted',
        'core/master_agent.py',
        '        if stored and str(stored) != issued:',
        '        if False:',
        'tests.test_phase4d_01.TestTheDeliveredRequestMatchesTheStoredOne.test_a_reference_that_disagrees_with_the_token_is_refused',
    ),
    (
        'a redirect is followed instead of refused',
        'core/connectors.py',
        '    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401\n        return None',
        '    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401\n        return urllib.request.Request(newurl)',
        'tests.test_phase4d_02.TestTheTransportRefusesRedirects.test_the_default_opener_refuses_a_redirect_rather_than_following_it',
    ),
    (
        'a plain-http URL is allowed',
        'core/connectors.py',
        '        if parts.scheme != "https":',
        '        if False:',
        'tests.test_phase4d_02.TestTheUrlGuard.test_https_only',
    ),
    (
        'any host is allowed',
        'core/connectors.py',
        '        if host not in allowed:',
        '        if False:',
        'tests.test_phase4d_02.TestTheUrlGuard.test_the_host_must_be_the_registered_one',
    ),
    (
        'a private address is allowed',
        'core/connectors.py',
        '            if str(parsed) in METADATA_ADDRESSES or any(',
        '            if False and any(',
        'tests.test_phase4d_02.TestTheUrlGuard.test_a_private_address_is_refused',
    ),
    (
        'the byte cap is not enforced',
        'core/connectors.py',
        '        if len(raw) > int(self.max_bytes):',
        '        if False:',
        'tests.test_phase4d_02.TestTheTransportCapsAndRedacts.test_a_response_over_the_cap_is_refused',
    ),
    (
        'the guard runs after the request is sent',
        'core/connectors.py',
        '        pinned = self.guard.resolve(url, service=service)',
        '        pinned = self.guard.resolver(urllib.parse.urlsplit(url).hostname)[0]',
        'tests.test_phase4d_02.TestTheTransportRefusesRedirects.test_the_guard_runs_before_the_request_is_made',
    ),
    (
        'a write timeout is called transient',
        'core/connectors.py',
        '        if method.upper() in MUTATING_METHODS:',
        '        if False:',
        'tests.test_phase4d_02.TestTheErrorTaxonomy.test_a_read_timeout_on_a_write_is_ambiguous',
    ),
    (
        'gmail retries its own write',
        'core/connectors.py',
        '        result = self.client.api("POST", "/gmail/v1/users/me/messages/send",\n                                 payload=payload, retry_auth=False)',
        '        result = self.client.api("POST", "/gmail/v1/users/me/messages/send",\n                                 payload=payload)',
        'tests.test_phase4d_02.TestTheGmailAdapter.test_every_mutating_call_turns_the_internal_retry_off',
    ),
    (
        'the gmail preflight never refreshes',
        'core/connectors.py',
        '        if self.client.token_is_stale(token):',
        '        if False:',
        'tests.test_phase4d_02.TestTheGmailAdapter.test_the_preflight_refreshes_before_any_write',
    ),
    (
        'the telegram token is never registered',
        'core/connectors.py',
        '            redactor.add(token, "telegram_bot_token")',
        '            pass',
        'tests.test_phase4d_02.TestTheTelegramAdapter.test_the_bot_token_is_registered_and_scrubbed_from_a_url',
    ),
    (
        'a foreign actor may approve',
        'core/connectors.py',
        '        if not self._authorized(update):',
        '        if False:',
        'tests.test_phase4d_02.TestTheOwnerChannel.test_a_foreign_actor_is_refused_and_audited',
    ),
    (
        'the token stays in memory after an answer',
        'core/connectors.py',
        '        entry = self.pending.pop(reference, None)',
        '        entry = self.pending.get(reference)',
        'tests.test_phase4d_02.TestTheOwnerChannel.test_the_owner_approves_by_reference',
    ),
    (
        'the cli summary prints an unredacted target',
        'core/connectors.py',
        '            target = self.redactor.redact(target)',
        '            target = binding.target',
        'tests.test_phase4d_02.TestTheCliChannel.test_a_secret_in_the_target_is_redacted_in_the_summary',
    ),
    (
        'a transport error keeps the token in its message',
        'core/connectors.py',
        '        if self.redactor is None:\n            return error',
        '        if True:\n            return error',
        'tests.test_phase4d_02.TestTheTransportScrubsItsErrors.test_an_error_carrying_the_bot_token_url_is_scrubbed',
    ),
    (
        'the owner channel sends the raw target',
        'core/connectors.py',
        '        target = (self.redactor.redact(binding.target)\n                  if self.redactor is not None else binding.target)',
        '        target = binding.target',
        'tests.test_phase4d_02.TestTheOwnerChannel.test_a_secret_in_the_target_is_redacted_in_the_message',
    ),
    (
        'a foreign callback actor is audited without an id',
        'core/connectors.py',
        '                message = update.get("message") or update.get("callback_query") or {}',
        '                message = update.get("message") or {}',
        'tests.test_phase4d_02.TestTheOwnerChannel.test_a_foreign_actor_is_refused_and_audited',
    ),
    (
        'a permanent error is retried',
        'core/workflows.py',
        '    return isinstance(exc, ConnectorTransientError)',
        '    return True',
        'tests.test_phase4d.TestTheSpecShapes.test_only_a_transient_error_is_retryable',
    ),
    (
        'the draft step may retry',
        'core/workflows.py',
        '        SagaStep(name="gmail_create_draft", execute=create_draft, idempotent=False,\n                 max_retries=0, compensate=delete_draft, halts_on_raise=True),',
        '        SagaStep(name="gmail_create_draft", execute=create_draft, idempotent=False,\n                 max_retries=1, compensate=delete_draft, halts_on_raise=True),',
        'tests.test_phase4d.TestTheSpecShapes.test_the_gmail_draft_step_can_never_be_retried',
    ),
    (
        'a read step counts as a pivot',
        'core/workflows.py',
        '        SagaStep(name="gmail_read_thread", execute=read, idempotent=True,\n                 retryable=transient_only, max_retries=2, compensate=nothing_to_undo),',
        '        SagaStep(name="gmail_read_thread", execute=read, idempotent=True,\n                 retryable=transient_only, max_retries=2),',
        'tests.test_phase4d.TestTheGmailWorkflow.test_a_failed_draft_is_deleted_by_its_compensator',
    ),
    (
        'a workflow id may escape the stage root',
        'core/workflows.py',
        '    if candidate == base or base not in candidate.parents:',
        '    if False:',
        'tests.test_phase4d.TestTheStagePaths.test_a_workflow_id_cannot_escape_the_stage_root',
    ),
    (
        'an artifact outside the root is unlinked',
        'core/workflows.py',
        '    if base not in path.parents:',
        '    if False:',
        'tests.test_phase4d.TestTheStagePaths.test_removing_a_staged_artifact_outside_the_root_is_refused',
    ),
    (
        'the approval binding ignores the payload',
        'core/workflows.py',
        '            path=f"{context.get(\'thread_id\', \'\')}:{canonical_sha256({\'raw\': context.get(\'raw_message\', \'\')})}",',
        '            path=f"{context.get(\'thread_id\', \'\')}",',
        'tests.test_phase4d.TestTheGmailWorkflow.test_the_binding_digest_changes_when_the_body_changes',
    ),
    (
        'a token may arrive as an argument',
        'main.py',
        '    if any(str(item) == "--token" or str(item).startswith("--token=") for item in argv):',
        '    if False:',
        'tests.test_phase4d_cli.TestTheTokenNeverTravelsInArgv.test_a_token_flag_is_refused_without_echoing_it',
    ),
    (
        'the token may be read without the stdin flag',
        'main.py',
        '    if not getattr(args, "token_stdin", False):',
        '    if False:',
        'tests.test_phase4d_cli.TestTheTokenNeverTravelsInArgv.test_approve_without_the_stdin_flag_is_refused',
    ),
    (
        'the stage root may default to the working directory',
        'core/workflows.py',
        '        if stage_root in (None, "", "."):',
        '        if False:',
        'tests.test_phase4d_cli.TestTheStageRootIsRequired.test_the_browser_workflow_refuses_without_a_stage_root',
    ),
    (
        'a relative dot is a delivery root',
        'core/workflows.py',
        '    """\n    if root in (None, "", "."):\n        raise ValueError(',
        '    """\n    if root is None:\n        raise ValueError(',
        'tests.test_phase4d_cli.TestTheStageRootIsRequired.test_the_stage_dir_helper_refuses_a_dot_root',
    ),
    (
        'a failed audit check exits zero',
        'main.py',
        '    except SagaError as exc:\n        print(f"refused: {exc}", file=sys.stderr)\n        return 1',
        '    except SagaError as exc:\n        print(f"refused: {exc}", file=sys.stderr)\n        return 0',
        'tests.test_phase4d_cli.TestTheWorkflowSubcommands.test_verify_audit_exits_non_zero_when_the_chain_does_not_verify',
    ),
    (
        'check is no longer dispatched',
        'main.py',
        '    if args.check:',
        '    if False:',
        'tests.test_phase4d_cli.TestTheExistingFlagsStillWork.test_check_still_runs_and_returns_its_code',
    ),
    (
        'the pinned connection dials the name instead of the checked address',
        'core/connectors.py',
        '        self.sock = socket.create_connection((self._pinned_ip, self.port), self.timeout)',
        '        self.sock = socket.create_connection((self.host, self.port), self.timeout)',
        'tests.test_phase4d_02.TestTheConnectionIsPinned.test_the_connection_goes_to_the_checked_address_and_nowhere_else',
    ),
    (
        'the transport resolves the name a second time at send',
        'core/connectors.py',
        '        pinned = self.guard.resolve(url, service=service)',
        '        self.guard.check(url, service=service)\n'
        '        pinned = self.guard.resolver(urllib.parse.urlsplit(url).hostname)[0]',
        'tests.test_phase4d_02.TestTheConnectionIsPinned.test_no_second_lookup_happens_on_the_connect_path',
    ),
    (
        'SNI carries the address instead of the name',
        'core/connectors.py',
        '        self.sock = context.wrap_socket(self.sock, server_hostname=self.host)',
        '        self.sock = context.wrap_socket(self.sock, server_hostname=self._pinned_ip)',
        'tests.test_phase4d_02.TestTheConnectionIsPinned.test_the_hostname_is_kept_for_sni',
    ),
    (
        'a resolved address is used without being checked',
        'core/connectors.py',
        '            if str(parsed) in METADATA_ADDRESSES or any(\n'
        '                    parsed in network for network in BLOCKED_NETWORKS):',
        '            if False:',
        'tests.test_phase4d_02.TestTheConnectionIsPinned.test_a_resolution_with_no_usable_answer_is_refused',
    ),
    (
        'the pinned address is computed and then not used',
        'core/browser/stream_download.py',
        '        if address:',
        '        if False:',
        'tests.test_phase4e_01.TestTheFetchIsPinned.test_the_request_is_sent_to_the_checked_address_not_the_name',
    ),
    (
        'the SNI extension is not set, so the handshake names the address',
        'core/browser/stream_download.py',
        '            extensions["sni_hostname"] = (urlsplit(current).hostname or "").lower()',
        '            extensions["sni_hostname"] = str(address)',
        'tests.test_phase4e_01.TestTheNameSurvivesThePin.test_the_sni_extension_carries_the_name',
    ),
    (
        'the Host header is not set, so the pinned request asks for the address',
        'core/browser/stream_download.py',
        '            headers["Host"] = host_header',
        '            headers["X-Unused-Host"] = host_header',
        'tests.test_phase4e_01.TestTheNameSurvivesThePin.test_the_host_header_carries_the_name',
    ),
    (
        'a hop with no pin is fetched unpinned instead of being refused',
        'core/browser/stream_download.py',
        '            if not address:',
        '            if False:',
        'tests.test_phase4e_01.TestTheFetchIsPinned.test_a_hop_that_cannot_be_pinned_is_refused_before_any_request',
    ),
    (
        'the operator judges each hop but does not pin the fetch to it',
        'core/browser/operator.py',
        '            pin=hop_check,',
        '            pin=None,',
        'tests.test_phase4c_01.TestExtraction.test_the_download_hands_the_allowlist_to_the_driver',
    ),
    (
        'the launch rules stop failing closed, so unlisted hosts resolve normally',
        'core/browser/launch_pin.py',
        '    if fail_closed:\n        parts.append(FAIL_CLOSED)',
        '    if False:\n        parts.append(FAIL_CLOSED)',
        'tests.test_phase4e_01.TestTheLaunchPinString.test_an_unlisted_host_resolves_to_nothing',
    ),
    (
        'a wildcard domain is pinned as though it were concrete',
        'core/browser/launch_pin.py',
        '        if _is_wildcard(domain):',
        '        if False:',
        'tests.test_phase4e_01.TestTheLaunchPinString.test_a_wildcard_cannot_be_pinned',
    ),
    (
        'the launch pin is built and then not passed to the browser',
        'core/browser/driver.py',
        '        if pin_args:',
        '        if False:',
        'tests.test_phase4e_01.TestTheLaunchPinInARealBrowser.test_the_mapped_name_reaches_the_server',
    ),
    (
        'a proxy and a pin are combined, so the pin silently does nothing',
        'core/browser/launch_pin.py',
        '    if str(proxy or "").strip():',
        '    if False:',
        'tests.test_phase4e_01.TestTheLaunchPinString.test_a_proxy_and_a_pin_are_refused_together',
    ),
    (
        'a host the guardrail refused is mapped anyway',
        'core/browser/launch_pin.py',
        '            mapping[domain] = resolve(f"https://{domain}/")',
        '            mapping[domain] = "93.184.216.34"',
        'tests.test_phase4e_01.TestTheLaunchPinString.test_a_private_answer_stops_the_launch_through_the_real_guardrail',
    ),
    (
        'a missing next control is reported as a completed walk again',
        'core/browser/operator.py',
        '                        stop_reason = "no_next" if hops == 0 else "next_selector_missing"',
        '                        stop_reason = "no_next" if hops == 0 else "completed"',
        'tests.test_phase4c_01.TestExtraction.test_pagination_collects_two_pages_and_calls_a_missing_control_unproven',
    ),
    (
        'a disabled next control is followed instead of read as the end',
        'core/browser/operator.py',
        '                if result.get("next_disabled"):',
        '                if False:',
        'tests.test_phase4c_01.TestExtraction.test_a_disabled_control_is_the_site_saying_the_list_ended',
    ),
    (
        'the workflow reports every walk as complete',
        'core/workflows.py',
        '            "complete": bool(payload.get("complete")),',
        '            "complete": True,',
        'tests.test_phase4d.TestTheBrowserWorkflow.test_the_pagination_status_is_carried_and_never_says_complete_for_no_next',
    ),
    (
        'the byte cap is not applied to a chunked body',
        'core/browser/stream_download.py',
        '                            if total > limit:',
        '                            if False:',
        'tests.test_phase4c_01.TestBoundedDownload.test_a_really_chunked_response_is_cut_off_mid_stream',
    ),
    (
        'the browser copy is never deleted, so an uncounted file stays on disk',
        'core/browser/driver.py',
        '        try:\n            await download.delete()',
        '        try:\n            pass',
        'tests.test_phase4e_01.TestTheBrowserCopyIsDeleted.test_a_finished_copy_is_deleted',
    ),
    (
        'the browser adapter waits for a stage root again',
        'main.py',
        '    browser = tools.get("browser") if isinstance(tools, dict) else None\n    if browser is not None:',
        '    browser = None\n    if browser is not None:',
        'tests.test_teams_install.TestResearchReadsARealPage'
        '.test_a_dispatch_through_the_product_path_reads_the_page',
    ),
    (
        'the delivery adapter is never discovered',
        'main.py',
        '    if stage_root is not None:\n        delivery = tools.get("delivery")',
        '    if False:\n        delivery = tools.get("delivery")',
        'tests.test_phase4d_cli.TestTheAdaptersAreDiscoveredNotInvented.test_the_browser_and_delivery_adapters_are_discovered_too',
    ),
    (
        'the live smoke script reports a pass when it never ran',
        'tools/smoke_live_connectors.py',
        '        return 2\n    print(f"\\n{configured} connector(s) answered")',
        '        return 0\n    print(f"\\n{configured} connector(s) answered")',
        'tests.test_phase4e_01.TestTheLiveSmokeScript.test_with_no_credentials_it_exits_two_and_says_so',
    ),
    (
        'the state directory is opened without taking the lock',
        'core/master_agent.py',
        '        lock = StateLock(Path(state_dir))\n        lock.acquire()',
        '        lock = StateLock(Path(state_dir))',
        'tests.test_phase4e_01.TestOneWriterPerStateDirectory.test_a_second_agent_cannot_open_the_same_state',
    ),
    (
        'a lagging pin is left behind on open',
        'core/master_agent.py',
        '        if pinned.seq < int(head[0]):',
        '        if False:',
        'tests.test_phase4e_01.TestThePinLagIsReconciled.test_a_lagging_pin_is_advanced_on_open',
    ),
    (
        'a runtime with no pin never gets one',
        'core/master_agent.py',
        '        if pinned is None:\n            advanced = self.runtime.anchor.advance(head)',
        '        if False:\n            advanced = self.runtime.anchor.advance(head)',
        'tests.test_phase4e_01.TestThePinLagIsReconciled.test_a_runtime_with_no_pin_gets_one_on_open',
    ),
    (
        'a restarted channel refuses the reference it asked about',
        'core/connectors.py',
        '        binding = ActionBinding(**dict(remembered["binding"]))',
        '        binding = None',
        'tests.test_phase4e_01.TestTheApprovalSurvivesARestart.test_an_owner_tap_after_a_restart_still_grants',
    ),
    (
        'the pending approval is remembered with its token in the file',
        'core/connectors.py',
        '                                    "binding": binding.as_dict(), "expires_at": expires_at}',
        '                                    "binding": binding.as_dict(), "expires_at": expires_at,'
        ' "token": raw_token}',
        'tests.test_phase4e_01.TestTheApprovalSurvivesARestart.test_the_question_is_remembered_without_the_token',
    ),
    (
        'the gate hands back a token for an approval nobody has answered',
        'core/approval.py',
        '            if approved_at is not None or consumed_at is not None:\n                continue',
        '            if consumed_at is not None:\n                continue',
        'tests.test_phase4e_01.TestTheApprovalSurvivesARestart.test_the_real_durable_gate_hands_back_a_pending_token',
    ),
    (
        'a wildcard permission is accepted in a manifest',
        'core/agents/contract.py',
        '                if "*" in item:',
        '                if False:',
        'tests.test_phase5_01.TestTheManifest.test_a_wildcard_tool_is_refused',
    ),
    (
        'a boolean is accepted where an integer is declared',
        'core/agents/contract.py',
        '    "integer": lambda value: isinstance(value, int) and not isinstance(value, bool),',
        '    "integer": lambda value: isinstance(value, int),',
        'tests.test_phase5_01.TestTheContract.test_a_boolean_is_not_an_integer',
    ),
    (
        'a plugin registers under a key that is not its name',
        'core/agents/registry.py',
        '        if key != manifest.name:',
        '        if False:',
        'tests.test_phase5_01.TestTheRegistry.test_a_key_that_is_not_the_name_is_refused',
    ),
    (
        'the host approval floor ignores the side-effect tier',
        'core/agents/contract.py',
        '            or self.side_effects in GATED_SIDE_EFFECTS',
        '            or False',
        'tests.test_phase5_01.TestTheHostApprovalFloor.test_an_external_write_needs_approval_even_when_the_plugin_says_no',
    ),
    (
        'the output byte cap is not applied',
        'core/agents/contract.py',
        '    if len(payload.encode("utf-8")) > int(manifest.max_output_bytes):',
        '    if False:',
        'tests.test_phase5_01.TestTheContract.test_the_output_byte_cap_is_enforced',
    ),
    (
        'a NaN passes the contract as a number',
        'core/agents/contract.py',
        '        if not _finite(value):',
        '        if False:',
        'tests.test_phase5_01.TestTheContract.test_nan_and_infinity_are_refused',
    ),
    (
        'an output carrying a credential-shaped key is accepted',
        'core/agents/contract.py',
        '    if offending:',
        '    if False:',
        'tests.test_phase5_01.TestTheContract.test_an_output_carrying_a_credential_key_is_refused',
    ),
    (
        'the output is stored without being redacted',
        'core/agents/contract.py',
        '    result.output = redact_payload(dict(result.output), redactor)',
        '    result.output = dict(result.output)',
        'tests.test_phase5_01.TestTheContract.test_the_output_is_redacted',
    ),
    (
        'an undeclared tool is reachable from the sandbox',
        'core/agents/sandbox.py',
        '        if name not in allowed:',
        '        if False:',
        'tests.test_phase5_01.TestTheSandbox.test_an_undeclared_tool_is_denied_and_audited',
    ),
    (
        'a traversal out of the stage root is allowed',
        'core/agents/sandbox.py',
        '        if ".." in candidate.parts:',
        '        if False:',
        'tests.test_phase5_01.TestTheSandbox.test_a_traversal_that_would_land_back_inside_is_still_refused',
    ),
    (
        'a symlink out of the stage root is followed',
        'core/agents/sandbox.py',
        '        if resolved != base and base not in resolved.parents:',
        '        if False:',
        'tests.test_phase5_01.TestTheSandbox.test_a_symlink_that_leads_out_of_the_root_is_refused',
    ),
    (
        'a missing root silently becomes the working directory',
        'core/agents/sandbox.py',
        '        if chosen is None:',
        '        if False:',
        'tests.test_phase5_01.TestTheSandbox.test_a_root_that_was_not_given_is_not_the_working_directory',
    ),
    (
        'taint is dropped when a result says it is clean',
        'core/agents/sandbox.py',
        '            if isinstance(source, AgentResult) and source.untrusted:',
        '            if False:',
        'tests.test_phase5_01.TestTheSandbox.test_taint_is_sticky_through_a_result',
    ),
    (
        'an ambiguous capability silently picks the first claimant',
        'core/agents/orchestrator.py',
        '        if len(claimants) > 1:',
        '        if False:',
        'tests.test_phase5_01.TestRouting.test_an_ambiguous_capability_fails_closed_rather_than_picking_one',
    ),
    (
        'an unknown capability falls through to something',
        'core/agents/orchestrator.py',
        '        if not claimants:',
        '        if False:',
        'tests.test_phase5_01.TestRouting.test_an_unknown_capability_fails_closed_and_lists_what_exists',
    ),
    (
        'a gated plugin runs without an approval',
        'core/agents/orchestrator.py',
        '        elif chosen.needs_approval and not self._approved(chosen, task_type, inputs,',
        '        elif False and not self._approved(chosen, task_type, inputs,',
        'tests.test_phase5_01.TestTheBridge.test_an_external_write_without_an_approval_comes_back_as_needs_approval',
    ),
    (
        'the handoff drops the upstream taint',
        'core/agents/orchestrator.py',
        '                       "untrusted": bool(result.untrusted or tainted),',
        '                       "untrusted": False,',
        'tests.test_phase5_01.TestTheBridge.test_a_handoff_carries_the_output_and_the_taint',
    ),
    (
        'the research team reports an unproven walk as complete',
        'core/agents/teams/research.py',
        '        complete = bool(payload.get("complete")) and status in PROVEN_COMPLETE',
        '        complete = bool(payload.get("complete")) or status != "unknown"',
        'tests.test_phase5_02.TestTheResearchTeam.test_no_next_is_never_complete',
    ),
    (
        'the engineering team inspects a workspace it was never given',
        'core/agents/teams/engineering.py',
        '        if root is None:',
        '        if False:',
        'tests.test_phase5_02.TestTheEngineeringTeam.test_without_a_workspace_root_it_is_unavailable',
    ),
    (
        'a missing 3D engine is reported as a successful build',
        'core/agents/teams/gamedev_3d.py',
        '        if not engine:',
        '        if False:',
        'tests.test_phase5_02.TestThe3DTeam.test_a_missing_engine_is_reported_as_unavailable',
    ),
    (
        'media claims to render without an engine',
        'core/agents/teams/media.py',
        '        if inputs.get("render"):',
        '        if False:',
        'tests.test_phase5_02.TestTheMediaTeam.test_rendering_is_unavailable_rather_than_faked',
    ),
    (
        'a comms write is reported as a read',
        'core/agents/teams/comms.py',
        '        adapter_name, read_only, attribute, call = OPERATIONS[operation]',
        '        adapter_name, read_only, attribute, call = (OPERATIONS[operation][0], True,\n'
        '                                                   OPERATIONS[operation][2],\n'
        '                                                   OPERATIONS[operation][3])',
        'tests.test_phase5_02.TestTheCommsTeam.test_a_write_is_marked_as_one',
    ),
    (
        'a plugin that needs a root is registered without one',
        'main.py',
        '    if stage_root is not None:\n        registry.register(MediaAgent())',
        '    if True:\n        registry.register(MediaAgent())',
        'tests.test_phase5_02.TestDiscoveryAndTheCLI.test_nothing_is_registered_without_a_root',
    ),
    (
        'comms declares adapters this runtime does not hold',
        'main.py',
        '    present = tuple(name for name in ("github", "gmail", "telegram")\n'
        '                    if isinstance(tools, dict) and tools.get(name) is not None)',
        '    present = ("github", "gmail", "telegram")',
        'tests.test_phase5_02.TestDiscoveryAndTheCLI.test_comms_appears_only_when_a_client_is_present',
    ),
    (
        'the agents run command exits zero whatever the plugin returned',
        'main.py',
        '        return 0 if result.status == "completed" else 1',
        '        return 0',
        'tests.test_phase5_02.TestDiscoveryAndTheCLI.test_the_cli_exits_non_zero_when_a_plugin_is_unavailable',
    ),
    (
        'an approval from before the restart is not found again',
        'core/agents/orchestrator.py',
        '        if callable(consume) and bool(consume(binding)):',
        '        if False:',
        'tests.test_phase5_02.TestAnApprovalSurvivesARestart.test_a_gated_write_is_approved_after_a_restart',
    ),
    (
        'an approval is bound to the plugin and not to the payload',
        'core/agents/orchestrator.py',
        '    return ActionBinding(operation=str(task_type), target=str(manifest.name),\n'
        '                         path=f"{manifest.side_effects}:{payload}")',
        '    return ActionBinding(operation=str(task_type), target=str(manifest.name),\n'
        '                         path=str(manifest.side_effects))',
        'tests.test_phase5_02.TestAnApprovalSurvivesARestart.test_an_approval_for_one_payload_cannot_spend_for_another',
    ),
    (
        'a plugin error reaches the caller unredacted',
        'core/agents/orchestrator.py',
        '            detail = self._redact(f"{type(exc).__name__}: {exc}")',
        '            detail = f"{type(exc).__name__}: {exc}"',
        'tests.test_phase5_02.TestTheFixesFromReview.test_a_plugin_error_is_redacted_before_it_is_returned',
    ),
    (
        'an unknown comms operation falls back to another service',
        'core/agents/teams/comms.py',
        '    if name not in OPERATION_CAPABILITIES:',
        '    if False:',
        'tests.test_phase5_02.TestTheFixesFromReview.test_an_unknown_operation_is_refused_and_names_what_it_can_do',
    ),
    (
        'a comms read is treated as trusted',
        'core/agents/teams/comms.py',
        '            untrusted=bool(read_only),',
        '            untrusted=False,',
        'tests.test_phase5_02.TestTheFixesFromReview.test_an_external_read_is_untrusted_and_a_write_is_not',
    ),
    (
        'a handoff pipeline is built without checking its schemas',
        'core/agents/orchestrator.py',
        '        if manifests:\n            check_handoff(manifests[-1], manifest)',
        '        if False:\n            check_handoff(manifests[-1], manifest)',
        'tests.test_phase5_02.TestTheHandoffIsTyped.test_research_into_media_is_refused_because_media_wants_a_path',
    ),
    (
        'an external-write step is marked idempotent',
        'core/agents/orchestrator.py',
        '                        idempotent=reversible,',
        '                        idempotent=True,',
        'tests.test_phase5_02.TestTheHandoffIsTyped.test_a_compatible_pipeline_is_built_and_carries_its_flags',
    ),
    (
        'an empty handoff falls back to the static inputs',
        'core/agents/orchestrator.py',
        '            if "__handoff__" in context:',
        '            if context.get("__handoff__"):',
        'tests.test_phase5_02.TestTheHandoffIsTyped.test_an_empty_handoff_does_not_run_the_step_on_the_static_inputs',
    ),
    (
        'negative triangles pass the 3D budget check',
        'core/agents/teams/gamedev_3d.py',
        '            elif triangles < 0:',
        '            elif False:',
        'tests.test_phase5_02.TestTheContractCleanups.test_negative_triangles_are_a_problem',
    ),
    (
        'an unavailable 3D build reports itself as ok',
        'core/agents/teams/gamedev_3d.py',
        '                ok=False, agent=MANIFEST.name, team=MANIFEST.team,\n'
        '                status="unavailable"',
        '                ok=True, agent=MANIFEST.name, team=MANIFEST.team,\n'
        '                status="unavailable"',
        'tests.test_phase5_02.TestTheContractCleanups.test_an_unavailable_build_is_not_ok',
    ),
    (
        'staging with no delivery adapter reports completed',
        'core/agents/teams/media.py',
        '        if inputs.get("stage") and delivery is None:',
        '        if False:',
        'tests.test_phase5_02.TestTheContractCleanups.test_staging_with_no_delivery_adapter_is_unavailable',
    ),
    (
        'a boolean matches a numeric enum',
        'core/agents/contract.py',
        '        if not any(type(value) is type(candidate) and value == candidate\n'
        '                   for candidate in list(enum)):',
        '        if value not in list(enum):',
        'tests.test_phase5_02.TestTheContractCleanups.test_a_boolean_does_not_match_a_numeric_enum',
    ),
    (
        'a handoff step is not marked as an approval-gated pivot',
        'core/agents/orchestrator.py',
        '                        requires_approval=manifest.needs_approval,',
        '                        requires_approval=False,',
        'tests.test_phase5_02.TestTheHandoffIsTyped.test_a_compatible_pipeline_is_built_and_carries_its_flags',
    ),
    (
        'a refused output is not audited',
        'core/agents/orchestrator.py',
        '            self._audit("subagent_output_refused", decision="deny", subject=chosen.name,\n'
        '                        detail=str(exc))',
        '            pass',
        'tests.test_phase5_02.TestTheFixesFromReview.test_a_refused_output_is_audited',
    ),

    # --- the 5A-fix-2 pass: each guard below has a test that dies without it.
    (
        'a gated dispatch is recorded only after it has run',
        'core/agents/orchestrator.py',
        '        self._audit("subagent_dispatch", critical=chosen.needs_approval, decision="allow",',
        '        self._audit("subagent_dispatch", decision="allow",',
        'tests.test_phase5_02.TestAnApprovalSurvivesARestart'
        '.test_a_gated_action_with_no_audit_log_does_not_run',
    ),
    (
        'a token is granted before it is checked against the binding',
        'core/agents/orchestrator.py',
        '                    mine = pending(binding)\n'
        '                    if mine is not None and str(mine) == str(token):\n'
        '                        grant(str(token))',
        '                    mine = pending(binding)\n'
        '                    grant(str(token))',
        'tests.test_phase5_02.TestAnApprovalSurvivesARestart'
        '.test_a_token_for_one_action_does_not_approve_another',
    ),
    (
        'a handoff is passed on whole and breaks the next strict schema',
        'core/agents/orchestrator.py',
        '                return project_handoff(manifest.input_schema,\n'
        '                                       dict(context.get("__handoff__") or {}))',
        '                return dict(context.get("__handoff__") or {})',
        'tests.test_phase5_02.TestTheHandoffIsTyped'
        '.test_the_second_step_runs_on_the_first_steps_output',
    ),
    (
        'the workflow id never reaches the browser',
        'core/agents/teams/research.py',
        '            page = browser.fetch(url, workflow_id=str(getattr(context, "workflow_id", "") or ""))',
        '            page = browser.fetch(url, workflow_id="")',
        'tests.test_phase5_02.TestTheHandoffIsTyped.test_the_workflow_id_reaches_the_browser',
    ),
    (
        'a run is dispatched under the first capability the plugin declares',
        'main.py',
        '    raise ContractError(\n'
        '        f"{manifest.name} declares {list(declared)}; pass --capability to say which one this "\n'
        '        "run is for")',
        '    return declared[0]',
        'tests.test_phase5_02.TestDiscoveryAndTheCLI'
        '.test_a_run_without_a_capability_says_which_ones_it_could_be',
    ),
    (
        'a list answer from a connector becomes an empty result',
        'core/agents/teams/comms.py',
        '        if isinstance(answer, Mapping):\n'
        '            shaped = dict(answer)\n'
        '        elif isinstance(answer, (list, tuple)):\n'
        '            shaped = {"items": list(answer)}\n'
        '        else:\n'
        '            shaped = {"value": answer}',
        '        shaped = dict(answer) if isinstance(answer, Mapping) else {}',
        'tests.test_phase5_02.TestTheCommsTeam.test_a_list_answer_is_a_result_not_an_empty_object',
    ),
    (
        'an explicit zero entry budget becomes the default',
        'core/agents/teams/engineering.py',
        '            limit = int(inputs["max_entries"]) if inputs.get("max_entries") is not None \\\n'
        '                else DEFAULT_ENTRIES',
        '            limit = int(inputs.get("max_entries") or DEFAULT_ENTRIES)',
        'tests.test_phase5_02.TestTheEngineeringTeam.test_an_explicit_zero_budget_lists_nothing',
    ),
    (
        'an explicit zero byte cap becomes the default',
        'core/agents/teams/media.py',
        '        max_bytes = int(inputs["max_bytes"]) if inputs.get("max_bytes") is not None \\\n'
        '            else DEFAULT_MAX_BYTES',
        '        max_bytes = int(inputs.get("max_bytes") or DEFAULT_MAX_BYTES)',
        'tests.test_phase5_02.TestTheMediaTeam.test_an_explicit_zero_byte_cap_refuses_the_file',
    ),
    (
        'a file is staged into the delivery root without being asked',
        'core/agents/teams/media.py',
        '        if inputs.get("stage") and delivery is not None:',
        '        if delivery is not None:',
        'tests.test_phase5_02.TestTheMediaTeam'
        '.test_a_file_is_only_staged_when_staging_was_asked_for',
    ),
    (
        'a wildcard is allowed in approval_tools',
        'core/agents/contract.py',
        '        for group, values in (("capabilities", self.capabilities),\n'
        '                              ("allowed_tools", self.allowed_tools),\n'
        '                              ("allowed_adapters", self.allowed_adapters),\n'
        '                              ("allowed_domains", self.allowed_domains),\n'
        '                              ("approval_tools", self.approval_tools)):',
        '        for group, values in (("capabilities", self.capabilities),\n'
        '                              ("allowed_tools", self.allowed_tools),\n'
        '                              ("allowed_adapters", self.allowed_adapters),\n'
        '                              ("allowed_domains", self.allowed_domains)):',
        'tests.test_phase5_01.TestTheTwoSmallContractHoles'
        '.test_a_wildcard_in_approval_tools_is_refused',
    ),
    (
        'an output that is not an object is passed to dict()',
        'core/agents/contract.py',
        '    if not isinstance(result.output, Mapping):\n'
        '        raise ContractError(\n'
        '            f"{manifest.name} returned {type(result.output).__name__} as its output, not an object")',
        '    # the output type is not checked',
        'tests.test_phase5_01.TestTheTwoSmallContractHoles'
        '.test_an_output_that_is_not_an_object_is_refused',
    ),


    # --- the 5A-fix-3 pass.
    (
        'a capability that disagrees with the operation is accepted',
        'main.py',
        '        if operation in declared and operation != str(requested):',
        '        if False and operation != str(requested):',
        'tests.test_phase5_02.TestDiscoveryAndTheCLI'
        '.test_a_capability_that_disagrees_with_the_operation_is_refused',
    ),
    (
        'a gated step does not say who cleared its gate',
        'core/agents/orchestrator.py',
        '                                approval_receipt=active_receipt(),',
        '                                approval_receipt=None,',
        'tests.test_phase5_02.TestTheHandoffIsTyped'
        '.test_a_gated_step_runs_once_the_saga_holds_the_approval',
    ),
    (
        'a url outside the declared domains is fetched anyway',
        'core/agents/teams/research.py',
        '        domains = tuple(getattr(context, "allowed_domains", ()) or ())',
        '        domains = ()',
        'tests.test_phase5_02.TestTheResearchTeam'
        '.test_a_url_outside_the_declared_domains_is_refused_before_the_browser_is_asked',
    ),
    (
        'the output schema is applied to an answer that never happened',
        'core/agents/contract.py',
        '    if result.status == "completed":\n'
        '        validate_payload(manifest.output_schema, dict(result.output), path="output")',
        '    validate_payload(manifest.output_schema, dict(result.output), path="output")',
        'tests.test_phase5_01.TestTheTwoSmallContractHoles'
        '.test_an_unavailable_answer_is_not_held_to_the_output_schema',
    ),
    (
        'a result from another team is accepted',
        'core/agents/contract.py',
        '    if result.team != manifest.team:',
        '    if False:',
        'tests.test_phase5_01.TestTheTwoSmallContractHoles'
        '.test_an_output_from_another_team_is_refused',
    ),
    (
        'a value JSON cannot carry reaches the serialiser',
        'core/agents/contract.py',
        '    if value is not None and not isinstance(value, (str, int, bool)):',
        '    if False:',
        'tests.test_phase5_01.TestTheTwoSmallContractHoles'
        '.test_a_value_json_cannot_carry_is_refused_before_serialising',
    ),
    (
        'a manifest does not list the domains and tools it declares',
        'core/agents/contract.py',
        '            "allowed_domains": list(self.allowed_domains),',
        '            "domains": list(self.allowed_domains),',
        'tests.test_phase5_01.TestTheTwoSmallContractHoles'
        '.test_the_manifest_lists_every_permission_it_declares',
    ),
    (
        'a secret in a key is written out in the clear',
        'core/agents/contract.py',
        '        return {str(redactor.redact(str(key))): redact_payload(item, redactor)',
        '        return {str(key): redact_payload(item, redactor)',
        'tests.test_phase5_01.TestTheTwoSmallContractHoles.test_a_secret_in_a_key_is_redacted_too',
    ),
    (
        'a boolean is written as a triangle count',
        'core/agents/teams/gamedev_3d.py',
        '                     "triangles": triangles if isinstance(triangles, int)\n'
        '                     and not isinstance(triangles, bool) else 0}',
        '                     "triangles": triangles if isinstance(triangles, int) else 0}',
        'tests.test_phase5_02.TestThe3DTeam.test_a_boolean_triangle_count_is_not_written_as_one',
    ),
    (
        'a negative entry budget returns an empty listing',
        'core/agents/teams/engineering.py',
        '            if limit < 0:',
        '            if False:',
        'tests.test_phase5_02.TestTheEngineeringTeam.test_a_negative_entry_budget_is_refused',
    ),
    (
        'staging that cannot happen reports success',
        'core/agents/teams/media.py',
        '            if not callable(stage):',
        '            if False:',
        'tests.test_phase5_02.TestTheMediaTeam'
        '.test_staging_asked_for_with_an_adapter_that_cannot_stage_is_unavailable',
    ),
    (
        'an absolute path is refused without a record',
        'core/agents/sandbox.py',
        '            self._audit("subagent_path_denied", decision="deny", subject=str(candidate),\n'
        '                        detail="an absolute path was refused")',
        '            pass',
        'tests.test_phase5_02.TestTheMediaTeam'
        '.test_an_absolute_path_is_refused_and_recorded',
    ),
    (
        'a required input that is only an optional output passes the build',
        'core/agents/orchestrator.py',
        '        if name in out_properties and name not in out_required:',
        '        if False:',
        'tests.test_phase5_02.TestTheHandoffIsTyped'
        '.test_a_required_input_that_is_only_an_optional_output_is_refused',
    ),
    (
        'a github operation without the path the adapter needs is sent anyway',
        'core/agents/teams/comms.py',
        '        if not path or path != raw_path:',
        '        if False:',
        'tests.test_phase5_02.TestTheCommsTeam'
        '.test_a_write_without_the_path_the_adapter_needs_is_refused',
    ),


    # --- the 5A-fix4 pass.
    (
        'the cli builds its audit log from the raw state_dir string',
        'main.py',
        '            self.audit = AuditLog(self.state_dir / "agents-audit.db")',
        '            self.audit = AuditLog(state_dir / "agents-audit.db")',
        'tests.test_phase5_02.TestDiscoveryAndTheCLI.test_a_state_dir_given_as_a_string_works',
    ),
    (
        'a receipt is not checked for reuse',
        'core/agents/orchestrator.py',
        '        if self._used:',
        '        if False:',
        'tests.test_phase5_02.TestTheConsumedApproval.test_a_receipt_is_spent_once',
    ),
    (
        'a receipt is claimed for a binding it was not issued for',
        'core/agents/orchestrator.py',
        '        if str(expected_digest) != self.binding_digest:',
        '        if False:',
        'tests.test_phase5_02.TestTheConsumedApproval'
        '.test_a_receipt_for_one_binding_does_not_claim_another',
    ),
    (
        'a string is accepted where a receipt is required',
        'core/agents/orchestrator.py',
        '            if not isinstance(approval_receipt, ConsumedApproval):',
        '            if False:',
        'tests.test_phase5_02.TestTheConsumedApproval.test_a_string_is_not_a_receipt',
    ),
    (
        'a comms operation is allowed under another capability',
        'core/agents/teams/comms.py',
        '    if requested is not None and str(requested) != required:',
        '    if False:',
        'tests.test_phase5_02.TestDiscoveryAndTheCLI'
        '.test_a_comms_operation_is_refused_under_the_wrong_capability',
    ),
    (
        'the plugin does not check the capability it is run under',
        'core/agents/teams/comms.py',
        '            resolve_comms_capability(operation,\n'
        '                                     requested=getattr(context, "capability", "") or None,\n'
        '                                     allowed=context.manifest.capabilities)',
        '            pass',
        'tests.test_phase5_02.TestTheCommsTeam'
        '.test_a_plugin_run_under_the_wrong_capability_is_refused',
    ),
    (
        'a github operation accepts any http method',
        'core/agents/teams/comms.py',
        '        if method not in allowed:',
        '        if False:',
        'tests.test_phase5_02.TestTheCommsTeam.test_a_github_read_cannot_be_sent_as_a_write',
    ),
    (
        'research is registered without a browser client',
        'main.py',
        '        if isinstance(tools, dict) and tools.get("browser") is not None:\n'
        '            registry.register(ResearchAgent())',
        '        if True:\n            registry.register(ResearchAgent())',
        'tests.test_phase5_02.TestDiscoveryAndTheCLI'
        '.test_a_stage_root_registers_the_three_that_need_one',
    ),
    (
        'a file url on an allowed host is fetched',
        'core/agents/teams/research.py',
        '    if parts.scheme.lower() not in ("http", "https"):',
        '    if False:',
        'tests.test_phase5_02.TestTheResearchTeam'
        '.test_only_http_and_https_on_an_allowed_host_are_fetched',
    ),
    (
        'a domain entry that is not a host is accepted',
        'core/agents/contract.py',
        '            if not stripped or any(not label for label in stripped.split(".")):',
        '            if False:',
        'tests.test_phase5_01.TestTheTwoSmallContractHoles'
        '.test_a_domain_entry_that_is_not_a_host_is_refused',
    ),
    (
        'the json check runs after redaction stringified the keys',
        'core/agents/contract.py',
        '    _check_json_value(result.output, "output")\n'
        '    result.output = redact_payload(dict(result.output), redactor)',
        '    result.output = redact_payload(dict(result.output), redactor)\n'
        '    _check_json_value(result.output, "output")',
        'tests.test_phase5_01.TestTheTwoSmallContractHoles'
        '.test_a_value_json_cannot_carry_is_refused_before_serialising',
    ),
    (
        'a credential-shaped input reaches the plugin',
        'core/agents/orchestrator.py',
        '        offending = credential_keys(dict(inputs))',
        '        offending = []',
        'tests.test_phase5_02.TestTheCommsTeam'
        '.test_a_credential_shaped_input_is_refused_before_the_plugin_runs',
    ),
    (
        'a handoff compares only the top level type',
        'core/agents/orchestrator.py',
        '        deeper = _schema_compatible(out_properties[name], in_properties.get(name) or {}, name)',
        '        deeper = ""',
        'tests.test_phase5_02.TestTheHandoffIsTyped'
        '.test_a_handoff_checks_what_is_inside_the_property_too',
    ),
    (
        'a negative triangle budget is accepted',
        'core/agents/teams/gamedev_3d.py',
        '        if max_triangles < 0:',
        '        if False:',
        'tests.test_phase5_02.TestThe3DTeam.test_a_negative_triangle_budget_is_refused',
    ),


    # --- the 5A-fix5 pass.
    (
        'a saga step runs without the receipt for the approval it spent',
        'core/saga.py',
        '                        with receipt_for(digest, f"saga step {step.name}"):\n'
        '                            outcome = step.execute(dict(row.context()))',
        '                        outcome = step.execute(dict(row.context()))',
        'tests.test_phase5_02.TestTheHandoffIsTyped'
        '.test_a_gated_step_runs_once_the_saga_holds_the_approval',
    ),


    (
        'an enum compares values with == instead of by type',
        'core/agents/orchestrator.py',
        '                 if not any(type(value) is type(candidate) and value == candidate\n'
        '                            for candidate in accepted_enum)]',
        '                 if value not in accepted_enum]',
        'tests.test_phase5_02.TestTheHandoffIsTyped'
        '.test_a_handoff_compares_enum_values_by_type_and_by_constraint',
    ),
    (
        'an unconstrained producer is accepted into an enum consumer',
        'core/agents/orchestrator.py',
        '        if produced_enum is None:',
        '        if False:',
        'tests.test_phase5_02.TestTheHandoffIsTyped'
        '.test_a_handoff_compares_enum_values_by_type_and_by_constraint',
    ),
    (
        'an optional shared property is not compared',
        'core/agents/orchestrator.py',
        '        for name, accepted_schema in accepted.items():',
        '        for name, accepted_schema in ():',
        'tests.test_phase5_02.TestTheHandoffIsTyped'
        '.test_a_handoff_compares_enum_values_by_type_and_by_constraint',
    ),


    (
        'a refused receipt is not recorded',
        'core/agents/orchestrator.py',
        '                self._audit("subagent_gate_refused", critical=True, decision="deny",\n'
        '                            subject=chosen.name, detail=self._redact(str(exc)))',
        '                pass',
        'tests.test_phase5_02.TestTheConsumedApproval.test_a_string_is_not_a_receipt',
    ),


    (
        'a github path keeps the whitespace around it',
        'core/agents/teams/comms.py',
        '        if not path or path != raw_path:',
        '        if False:',
        'tests.test_phase5_02.TestTheCommsTeam'
        '.test_a_github_path_with_whitespace_around_it_is_refused',
    ),
    (
        'a domain entry with a port or userinfo is accepted',
        'core/agents/contract.py',
        '            if any(character in str(domain) for character in "@:?#"):',
        '            if False:',
        'tests.test_phase5_01.TestTheTwoSmallContractHoles'
        '.test_a_domain_entry_that_is_not_a_host_is_refused',
    ),
    (
        'a boolean is accepted as a triangle or lod budget',
        'core/agents/teams/gamedev_3d.py',
        '        if isinstance(inputs.get("max_triangles"), bool) or isinstance(inputs.get("max_lod"), bool):',
        '        if False:',
        'tests.test_phase5_02.TestThe3DTeam.test_a_boolean_or_negative_budget_is_refused',
    ),
    (
        'a boolean is accepted as an entry budget',
        'core/agents/teams/engineering.py',
        '            if isinstance(inputs.get("max_entries"), bool):',
        '            if False:',
        'tests.test_phase5_02.TestTheEngineeringTeam.test_a_boolean_entry_budget_is_refused',
    ),

    ('a symlink destination is written through',
     'core/agents/teams/_common.py',
     '    if lexical.is_symlink():',
     '    if False:',
     'tests.test_phase5b_01.TestTheSharedMachinery.test_a_symlink_destination_is_refused'),
    ('an existing file is replaced without being asked',
     'core/agents/teams/_common.py',
     '    if target.exists() and not overwrite:',
     '    if False:',
     'tests.test_phase5b_01.TestTheSharedMachinery.test_an_existing_file_is_kept_unless_overwrite_is_asked_for'),
    ('an executable extension is written',
     'core/agents/teams/_common.py',
     '    if suffix in _EXECUTABLE:',
     '    if False:',
     'tests.test_phase5b_01.TestTheSharedMachinery.test_an_executable_extension_is_refused_even_when_it_was_allowed'),
    ('a CSV cell keeps the character a spreadsheet reads as a formula',
     'core/agents/teams/_common.py',
     '    if text[:1] in _CSV_DANGER:',
     '    if False:',
     'tests.test_phase5b_01.TestTheSharedMachinery.test_a_formula_in_a_cell_is_neutralised'),
    ('a float is accepted where a decimal string was required',
     'core/agents/teams/_common.py',
     '    if isinstance(value, bool) or not isinstance(value, str):',
     '    if isinstance(value, bool):',
     'tests.test_phase5b_01.TestTheSharedMachinery.test_a_decimal_that_is_not_a_plain_string_is_refused'),
    ('a capped read splits a character',
     'core/agents/teams/_common.py',
     '    text = decoder.decode(chunk, final=whole)',
     '    text = chunk.decode("utf-8", errors="replace")',
     'tests.test_phase5b_01.TestTheSharedMachinery.test_a_capped_read_does_not_split_a_character'),
    ('the resolver accepts a capability the operation does not belong to',
     'core/agents/teams/_common.py',
     '        if requested is not None and str(requested) != required:',
     '        if False:',
     'tests.test_phase5b_02.TestTheBusinessTeam.test_the_plugin_refuses_a_dispatch_under_another_capability'),
    ('the SM-2 interval loses its one-day floor',
     'core/agents/teams/education.py',
     '            next_interval = max(1, int(round(interval * ease)))',
     '            next_interval = int(round(interval * ease))',
     'tests.test_phase5b_01.TestTheEducationTeam.test_the_review_schedule_is_sm2_with_a_floor'),
    ('a quiz answer that is not one of its choices is accepted',
     'core/agents/teams/education.py',
     '        if answer not in keys:',
     '        if False:',
     'tests.test_phase5b_01.TestTheEducationTeam.test_a_quiz_whose_answer_is_not_a_choice_is_refused'),
    ('a draft ships with a placeholder still in it',
     'core/agents/teams/office.py',
     '    if "{{" in text or "}}" in text:',
     '    if False:',
     'tests.test_phase5b_01.TestTheOfficeTeam.test_a_draft_fails_closed_on_an_unresolved_placeholder'),
    ('a conversion reports success without converting',
     'core/agents/teams/office.py',
     '    raise _Unavailable(\n        f"converting {source.name} to {target} needs an office binary; checked "',
     '    return {"action": "doc_convert", "path": str(source)}\n    raise _Unavailable(\n        f"converting {source.name} to {target} needs an office binary; checked "',
     'tests.test_phase5b_01.TestTheOfficeTeam.test_a_conversion_is_unavailable_and_never_runs_a_binary'),
    ('utm_build accepts a scheme that is not http or https',
     'core/agents/teams/marketing.py',
     '    if parts.scheme.lower() not in ("http", "https"):',
     '    if False:',
     'tests.test_phase5b_02.TestTheMarketingTeam.test_utm_build_refuses_what_is_not_a_link'),
    ('a URL with a line break in it is accepted',
     'core/agents/teams/marketing.py',
     '    if any(character in url for character in ("\\r", "\\n", "\\t")):',
     '    if False:',
     'tests.test_phase5b_02.TestTheMarketingTeam.test_utm_build_refuses_what_is_not_a_link'),
    ('a calendar entry dated outside the window is accepted',
     'core/agents/teams/marketing.py',
     '        if when < start or when > end:',
     '        if False:',
     'tests.test_phase5b_02.TestTheMarketingTeam.test_a_calendar_catches_its_window_its_duplicates_and_its_limits'),
    ('a calendar repeats an entry',
     'core/agents/teams/marketing.py',
     '        if key in seen:',
     '        if False:',
     'tests.test_phase5b_02.TestTheMarketingTeam.test_a_calendar_catches_its_window_its_duplicates_and_its_limits'),
    ('a channel goes over its limit',
     'core/agents/teams/marketing.py',
     '        if cap is not None and counts[counted] > cap:',
     '        if False:',
     'tests.test_phase5b_02.TestTheMarketingTeam.test_a_calendar_catches_its_window_its_duplicates_and_its_limits'),
    ('a calendar asset outside the root is accepted',
     'core/agents/teams/marketing.py',
     '            if not asset.is_file():',
     '            if False:',
     'tests.test_phase5b_02.TestTheMarketingTeam.test_a_calendar_is_sorted_and_checks_its_assets'),
    ('a sponsored post gets no disclosure warning',
     'core/agents/teams/marketing.py',
     '    if inputs.get("sponsored"):',
     '    if False:',
     'tests.test_phase5b_02.TestTheMarketingTeam.test_the_linter_reports_what_it_can_point_at'),
    ('the handoff forwards an operation its schema does not declare',
     'core/agents/teams/marketing.py',
     '            if operation not in declared:',
     '            if False:',
     'tests.test_phase5b_02.TestTheMarketingHandoff.test_the_handoff_refuses_what_comms_would_refuse'),
    ('break even divides by a contribution that is not positive',
     'core/agents/teams/business.py',
     '    if contribution <= 0:',
     '    if False:',
     'tests.test_phase5b_02.TestTheBusinessTeam.test_break_even_refuses_a_price_that_does_not_beat_its_cost'),
    ('an invoice with a discrepancy completes',
     'core/agents/teams/business.py',
     '        blocked = bool(output.get("discrepancies")) or bool(output.get("mismatched")) or bool(',
     '        blocked = bool(output.get("mismatched")) or bool(',
     'tests.test_phase5b_02.TestTheBusinessTeam.test_a_one_cent_discrepancy_blocks_the_invoice'),
    ('a ledger accepts an entry in another currency',
     'core/agents/teams/business.py',
     '            if not row_currency or row_currency != currency:',
     '            if False:',
     'tests.test_phase5b_02.TestTheBusinessTeam.test_a_ledger_refuses_mixed_currencies_and_duplicate_refs'),
    ('a ledger accepts the same ref twice',
     'core/agents/teams/business.py',
     '            if ref in found:',
     '            if False:',
     'tests.test_phase5b_02.TestTheBusinessTeam.test_a_ledger_refuses_mixed_currencies_and_duplicate_refs'),
    ('the handoff is not carried to the step after it',
     'core/agents/orchestrator.py',
     '            carried[(workflow, index + 1)] = (dict(result.output),\n                                              bool(result.untrusted or tainted))',
     '            pass  # carried',
     'tests.test_phase5b_02.TestTheHandoffThroughASaga.test_an_approved_handoff_runs_the_write_exactly_once'),
    ('a Wave-2 team is registered without the root it works in',
     'main.py',
     '    if education_root is not None:',
     '    if True:',
     'tests.test_phase5b_02.TestTheWave2CLI.test_each_root_registers_its_own_team_and_nothing_else'),
    ("a Phase 5A team's resolver entry defaults to an empty string",
     'main.py',
     '    entry = _OPERATION_FIELDS.get(getattr(manifest, "team", ""))',
     '    entry = _OPERATION_FIELDS.get(getattr(manifest, "team", ""), "")',
     'tests.test_phase5b_02.TestTheWave2CLI.test_a_phase_5a_team_resolves_its_capability_and_runs'),
    ('a positive cash flow is held to a schema that cannot carry a null',
     'core/agents/teams/business.py',
     '            "burn_per_period": {"type": ["string", "null"]},',
     '            "burn_per_period": {"type": "string"},',
     'tests.test_phase5b_02.TestTheBusinessTeam.test_a_cash_flow_answer_passes_its_own_output_schema'),
    ('a burn that rounds to zero is reported with no runway',
     'core/agents/teams/business.py',
     '        elif raw_burn > 0:',
     '        elif False:',
     'tests.test_phase5b_02.TestTheBusinessTeam.test_a_burn_that_rounds_to_a_cent_still_has_a_runway'),
    ('a financial file over the read cap is half read',
     'core/agents/teams/business.py',
     '    if truncated:\n        raise ContractError(f"{path} exceeds the read cap; refusing to compute partial "',
     '    if False:\n        raise ContractError(f"{path} exceeds the read cap; refusing to compute partial "',
     'tests.test_phase5b_02.TestTheBusinessTeam.test_a_file_over_the_read_cap_is_refused_rather_than_half_read'),
    ('a cash flow read from a file is not marked untrusted',
     'core/agents/teams/business.py',
     '    if from_file:\n        output["untrusted"] = True',
     '    if False:\n        output["untrusted"] = True',
     'tests.test_phase5b_02.TestTheBusinessTeam.test_figures_read_from_a_file_are_marked_untrusted'),
    ('a ledger read from files is not marked untrusted',
     'core/agents/teams/business.py',
     '    if left_from_file or right_from_file:\n        output["untrusted"] = True',
     '    if False:\n        output["untrusted"] = True',
     'tests.test_phase5b_02.TestTheBusinessTeam.test_figures_read_from_a_file_are_marked_untrusted'),
    ('a quiz file over the read cap is half read',
     'core/agents/teams/education.py',
     '    if truncated:\n        raise ContractError(f"{path} exceeds the read cap; a quiz built from half a file "',
     '    if False:\n        raise ContractError(f"{path} exceeds the read cap; a quiz built from half a file "',
     'tests.test_phase5b_01.TestTheEducationTeam.test_a_source_over_the_read_cap_is_refused'),
    ('a table file over the read cap is half read',
     'core/agents/teams/office.py',
     '    if truncated:\n        raise ContractError(f"{source.name} exceeds the read cap; a table transform over "',
     '    if False:\n        raise ContractError(f"{source.name} exceeds the read cap; a table transform over "',
     'tests.test_phase5b_01.TestTheOfficeTeam.test_a_table_over_the_read_cap_is_refused'),
    ('a copy file over the read cap is linted anyway',
     'core/agents/teams/marketing.py',
     '        if truncated:\n            raise ContractError(f"{path} exceeds the read cap; a clean lint over half a file "',
     '        if False:\n            raise ContractError(f"{path} exceeds the read cap; a clean lint over half a file "',
     'tests.test_phase5b_02.TestTheMarketingTeam.test_a_copy_file_over_the_read_cap_is_refused'),
    ('a handoff body over the read cap is forwarded',
     'core/agents/teams/marketing.py',
     '                if truncated:\n                    raise ContractError(\n                        f"{inputs[\'body_path\']!r} exceeds the read cap; refusing to forward "',
     '                if False:\n                    raise ContractError(\n                        f"{inputs[\'body_path\']!r} exceeds the read cap; refusing to forward "',
     'tests.test_phase5b_02.TestTheMarketingHandoff.test_a_body_over_the_read_cap_is_never_forwarded'),
    ('a topic spanning several days gets its whole allocation on each',
     'core/agents/teams/education.py',
     '        share, spare = divmod(floors[index], len(owned[index]))',
     '        share, spare = floors[index], 0',
     'tests.test_phase5b_01.TestTheEducationTeam.test_a_plan_allocates_exactly_the_hours_it_was_given'),
    ('a quiz choice keeps only its key',
     'core/agents/teams/education.py',
     '            kept.append({"key": key, "text": str(choice.get("text")).strip()})',
     '            kept.append({"key": key})',
     'tests.test_phase5b_01.TestTheEducationTeam.test_a_quiz_whose_answer_is_not_a_choice_is_refused'),
    ('a table with duplicate headers is accepted',
     'core/agents/teams/_common.py',
     '    if len(set(headers)) != len(headers):',
     '    if False:',
     'tests.test_phase5b_01.TestTheOfficeTeam.test_duplicate_headers_are_refused_before_they_collapse'),
    ('a row with more fields than headers drops the extra ones',
     'core/agents/teams/_common.py',
     '        if len(values) > len(headers):',
     '        if False:',
     'tests.test_phase5b_01.TestTheOfficeTeam.test_a_row_with_more_fields_than_headers_is_refused'),
    ('the row cap is not applied',
     'core/agents/teams/office.py',
     '    if max_rows is not None:\n        rows = rows[:max_rows]',
     '    if max_rows is not None:\n        rows = rows',
     'tests.test_phase5b_01.TestTheOfficeTeam.test_the_cap_applies_after_the_filter_and_the_sort'),
    ('break even divides through a float',
     'core/agents/teams/business.py',
     '    units = int((fixed / contribution).to_integral_value(rounding=ROUND_CEILING))',
     '    units = int(float(fixed / contribution))',
     'tests.test_phase5b_02.TestTheBusinessTeam.test_break_even_counts_units_past_float_precision'),
    ('the carried handoff ignores the workflow it belongs to',
     'core/agents/orchestrator.py',
     '            carried[(workflow, index + 1)] = (dict(result.output),\n                                              bool(result.untrusted or tainted))',
     '            carried[("", index + 1)] = (dict(result.output),\n                                              bool(result.untrusted or tainted))',
     'tests.test_phase5b_02.TestTheHandoffThroughASaga.test_the_handoff_is_carried_per_workflow'),
    ('a Wave-2 artifact is checked against no root',
     'core/agents/orchestrator.py',
     '        artifact_root = (named_root(roots, chosen.team) or stage_root or workspace_root)',
     '        artifact_root = (stage_root or workspace_root)',
     'tests.test_phase5b_01.TestTheOfficeTeam.test_a_wave_2_artifact_is_checked_against_its_own_root'),
    ('a write is allowed an extension the action does not declare',
     'core/agents/teams/_common.py',
     '    if suffix not in allowed:',
     '    if False:',
     'tests.test_phase5b_01.TestTheSharedMachinery.test_a_disallowed_extension_is_refused'),
    ('a sponsored post with custom terms gets no disclosure check',
     'core/agents/teams/marketing.py',
     '        for required in REQUIRED_WHEN_SPONSORED:',
     '        for required in ():',
     'tests.test_phase5b_02.TestTheMarketingTeam.test_a_sponsored_post_keeps_its_disclosure_whatever_else_was_asked_for'),
    ('a currency may carry a trailing newline',
     'core/agents/teams/marketing.py',
     'CURRENCY = re.compile(r"\\A[A-Z]{3}\\Z")',
     'CURRENCY = re.compile(r"^[A-Z]{3}$")',
     'tests.test_phase5b_02.TestTheMarketingTeam.test_a_currency_with_a_line_break_is_refused'),
    ('a post_github body is parked where the adapter never looks',
     'core/agents/teams/marketing.py',
     '                    inner["body"] = body',
     '                    payload["text"] = body',
     'tests.test_phase5b_02.TestTheHandoffThroughASaga.test_an_approved_handoff_runs_the_write_exactly_once'),
    ('a singular artifact is not checked against its root',
     'core/agents/contract.py',
     '    if isinstance(singular, Mapping) and "path" in singular:',
     '    if False:',
     'tests.test_phase5b_01.TestTheOfficeTeam.test_a_wave_2_artifact_is_checked_against_its_own_root'),
    ('a symlink under the root is written through',
     'core/agents/teams/_common.py',
     '        if lexical.is_symlink():',
     '        if False:',
     'tests.test_phase5b_01.TestTheSharedMachinery.test_a_symlinked_directory_under_the_root_is_refused'),
    ('a file of exactly the cap reads as truncated',
     'core/agents/teams/_common.py',
     '    whole = len(chunk) <= max_bytes',
     '    whole = len(chunk) < max_bytes',
     'tests.test_phase5b_01.TestTheSharedMachinery.test_a_file_of_exactly_the_cap_is_not_truncated'),
    ('a deck export joins its cells by hand',
     'core/agents/teams/education.py',
     '                writer.writerow((escape_csv_cell(card["front"]),\n                                 escape_csv_cell(card["back"])))',
     '                buffer.write(escape_csv_cell(card["front"]) + "\\t" + escape_csv_cell(card["back"]) + "\\n")',
     'tests.test_phase5b_01.TestTheEducationTeam.test_a_card_holding_the_delimiter_round_trips'),
    ('a deck import reads its own header as a card',
     'core/agents/teams/education.py',
     '        if rows and [str(field).strip().lower() for field in rows[0][:2]] == ["front", "back"]:',
     '        if False:',
     'tests.test_phase5b_01.TestTheEducationTeam.test_a_card_holding_the_delimiter_round_trips'),
    ('a currency may carry a trailing newline',
     'core/agents/teams/business.py',
     'CURRENCY = re.compile(r"\\A[A-Z]{3}\\Z")',
     'CURRENCY = re.compile(r"^[A-Z]{3}$")',
     'tests.test_phase5b_02.TestTheBusinessTeam.test_a_currency_that_is_not_three_capitals_is_refused'),
    ("an empty currency in a row defaults to the reconciliation's",
     'core/agents/teams/business.py',
     '            row_currency = (str(entry.get("currency") or "").strip().upper()\n                            if "currency" in entry else currency)',
     '            row_currency = str(entry.get("currency") or currency).strip().upper()',
     'tests.test_phase5b_02.TestTheBusinessTeam.test_an_empty_currency_in_a_row_is_refused'),
    ('a ledger mismatch does not say why it is one',
     'core/agents/teams/business.py',
     '                "reason": ",".join(reasons)})',
     '                "reason": ""})',
     'tests.test_phase5b_02.TestTheBusinessTeam.test_a_date_only_mismatch_says_it_is_the_date'),
    ('a table with duplicate headers is accepted',
     'core/agents/teams/_common.py',
     '    if len(set(headers)) != len(headers):',
     '    if False:',
     'tests.test_phase5b_02.TestTheBusinessTeam.test_a_csv_with_duplicate_headers_is_refused'),
    ('a table row with unnamed extra fields is accepted',
     'core/agents/teams/_common.py',
     '        if len(values) > len(headers):',
     '        if False:',
     'tests.test_phase5b_02.TestTheBusinessTeam.test_a_csv_row_with_an_unnamed_column_is_refused'),
    ('an entry that is not an object is accepted',
     'core/agents/teams/business.py',
     '            if not isinstance(entry, Mapping):',
     '            if False:',
     'tests.test_phase5b_02.TestTheBusinessTeam.test_an_entry_that_is_not_an_object_is_refused_not_unavailable'),
    ('the character cap is half the byte cap',
     'core/agents/teams/_common.py',
     'CAP_CHARS = CAP_BYTES',
     'CAP_CHARS = 100_000',
     'tests.test_phase5b_01.TestTheSharedMachinery.test_a_plain_ascii_file_between_the_two_caps_is_whole'),
    ('a failed step is carried to the next one',
     'core/agents/orchestrator.py',
     '            if result.status != "completed":\n                raise ContractError(f"{label}: {result.agent} returned {result.status}: "',
     '            if False:\n                raise ContractError(f"{label}: {result.agent} returned {result.status}: "',
     'tests.test_phase5b_02.TestWhatThePipelineCarries.test_a_failed_step_carries_nothing_to_the_next'),
    ('the carried taint is dropped when the step does not repeat it',
     'core/agents/orchestrator.py',
     '            carried[(workflow, index + 1)] = (dict(result.output),\n                                              bool(result.untrusted or tainted))',
     '            carried[(workflow, index + 1)] = (dict(result.output),\n                                              bool(result.untrusted))',
     'tests.test_phase5b_02.TestWhatThePipelineCarries.test_the_taint_survives_a_step_that_does_not_mention_it'),
    ('a .csv deck is read as Markdown',
     'core/agents/teams/education.py',
     '    if suffix == ".csv":',
     '    if False:',
     'tests.test_phase5b_01.TestTheEducationTeam.test_every_exported_deck_reads_back_as_the_same_deck'),
    ('a .json deck is read as Markdown',
     'core/agents/teams/education.py',
     '    elif suffix == ".json":',
     '    elif False:',
     'tests.test_phase5b_01.TestTheEducationTeam.test_every_exported_deck_reads_back_as_the_same_deck'),
    ('any extension is read as Markdown',
     'core/agents/teams/education.py',
     '    elif suffix == ".md":\n        # The Markdown exporter writes',
     '    elif True:\n        # The Markdown exporter writes',
     'tests.test_phase5b_01.TestTheEducationTeam.test_a_deck_in_a_format_it_does_not_read_is_refused'),
    ('a budget under one slot returns an empty plan',
     'core/agents/teams/education.py',
     '    if slots == 0:',
     '    if False:',
     'tests.test_phase5b_01.TestTheEducationTeam.test_a_budget_under_one_slot_is_refused'),
    ('a .csv deck may repeat a header',
     'core/agents/teams/education.py',
     '        headers, rows = read_table(text, path)',
     '        headers, rows = [h for h in next(csv.reader(io.StringIO(text)))], []',
     'tests.test_phase5b_01.TestTheEducationTeam.test_a_csv_deck_with_a_duplicate_header_is_refused'),
    ('a loss gets a tax credit',
     'core/agents/teams/business.py',
     '    tax = ((operating * tax_rate) if operating > 0 else Decimal("0")).quantize(',
     '    tax = (operating * tax_rate).quantize(',
     'tests.test_phase5b_02.TestTheBusinessTeam.test_a_loss_carries_no_tax_credit'),
    ('channel limits are matched case-sensitively',
     'core/agents/teams/marketing.py',
     '        cap = normalised.get(counted)',
     '        cap = normalised.get(channel)',
     'tests.test_phase5b_02.TestTheMarketingTeam.test_channel_limits_are_case_insensitive'),
    ('two channel limits normalising to one name are accepted',
     'core/agents/teams/marketing.py',
     '        if key in normalised:',
     '        if False:',
     'tests.test_phase5b_02.TestTheMarketingTeam.test_channel_limits_are_case_insensitive'),
    ('a root is only found under the team key',
     'core/agents/sandbox.py',
     '    return roots.get(str(label)) or roots.get(f"{label}_root")',
     '    return roots.get(str(label))',
     'tests.test_phase5b_01.TestTheExtraRoots.test_a_root_is_found_under_either_key'),
    ('a date is compared as text',
     'core/agents/teams/business.py',
     '        return date(year, month, day).isoformat()',
     '        return text',
     'tests.test_phase5b_02.TestTheBusinessTeam.test_a_date_is_compared_as_a_date'),
    ('two undated rows match on the date',
     'core/agents/teams/business.py',
     '        same_date = (left_index[ref]["date"] is not None',
     '        same_date = (True',
     'tests.test_phase5b_02.TestTheBusinessTeam.test_two_undated_rows_do_not_match_on_the_date'),
    ('a date that is not a date is compared anyway',
     'core/agents/teams/business.py',
     '    except (ValueError, IndexError) as exc:',
     '    except () as exc:',
     'tests.test_phase5b_02.TestTheBusinessTeam.test_a_date_that_is_not_a_date_is_refused'),
    ('a .csv deck is read as a tab file',
     'core/agents/teams/education.py',
     '        headers, rows = read_table(text, path)',
     '        headers, rows = read_table(text, path, delimiter="\\t")',
     'tests.test_phase5b_01.TestTheEducationTeam.test_a_tab_inside_a_csv_field_does_not_change_the_parse'),
    (
        'a declaration widens sideways to the whole registrable domain',
        'core/browser/credentials.py',
        '    return left.endswith("." + right)',
        '    return left.endswith("." + right) or registrable_domain(left) == registrable_domain(right)',
        'tests.test_phase4b.TestCredentialBridge.'
        'test_a_declaration_widens_downwards_and_never_sideways',
    ),
    (
        'the sent summary is read from the context instead of the fetched file',
        'core/workflows.py',
        '        text = path.read_text(encoding="utf-8")',
        '        text = str(context.get("summary_text") or "")',
        'tests.test_phase4d.TestTheBrowserWorkflow.'
        'test_the_whole_workflow_runs_to_completion_after_an_approval',
    ),
    (
        'the send step sends the raw message instead of committing the draft',
        'core/workflows.py',
        '        sent = gmail.commit_draft(draft_id)',
        '        sent = gmail.send_draft(str(context.get("raw_message", "")),'
        ' str(context.get("thread_id", "")))',
        'tests.test_phase4d.TestTheGmailWorkflow.'
        'test_the_send_step_commits_the_draft_and_leaves_nothing_in_drafts',
    ),
    (
        'a send with no draft to commit sends the raw message anyway',
        'core/workflows.py',
        '        if not draft_id:\n            raise ValueError(\n                f"no draft id at {path}: this step commits the draft the previous "',
        '        if False:\n            raise ValueError(\n                f"no draft id at {path}: this step commits the draft the previous "',
        'tests.test_phase4d.TestTheGmailWorkflow.test_a_send_with_no_draft_to_commit_is_refused',
    ),
    (
        'a workflow command exits zero whatever the saga ended as',
        'main.py',
        '    if status in ("COMPLETED", "AWAITING_APPROVAL"):\n        return 0',
        '    if True:\n        return 0',
        'tests.test_phase4d_cli.TestTheWorkflowSubcommands.'
        'test_the_exit_code_follows_the_saga_instead_of_always_being_zero',
    ),
    (
        'a saga that needs a person exits like a failure',
        'main.py',
        '    if status == "NEEDS_MANUAL_REVIEW":\n        return 3',
        '    if status == "NEEDS_MANUAL_REVIEW":\n        return 1',
        'tests.test_phase4d_cli.TestTheWorkflowSubcommands.'
        'test_the_exit_code_follows_the_saga_instead_of_always_being_zero',
    ),
    (
        'a resume hands out the raw approval token whether or not it was asked for',
        'core/saga.py',
        '            if token is not None and include_token:',
        '            if token is not None:',
        'tests.test_phase4d.TestTheGmailWorkflow.'
        'test_a_resume_can_be_asked_not_to_hand_out_the_raw_token',
    ),
    (
        'a step that declares it halts on a raise is compensated instead',
        'core/saga.py',
        '                if step.halts_on_raise:',
        '                if False:',
        'tests.test_phase4d.TestAStepThatHaltsOnARaise.'
        'test_a_step_that_declares_it_stops_for_a_person_instead_of_compensating',
    ),
    (
        'a retry is on by default for an operation that never said it was safe',
        'core/browser/recovery.py',
        '    repeatable: bool = False,',
        '    repeatable: bool = True,',
        'tests.test_phase4c_01.TestRecovery.'
        'test_a_run_that_does_not_say_repeatable_is_not_retried',
    ),
    (
        'a step a runner abandoned is run again because a clock says so',
        'core/saga.py',
        '            self._abandon_locked(row, spec, index, step_row)',
        '            self._execute_locked(row, spec, index, claimed=True)',
        'tests.test_phase4c_04.TestCrashRecovery.'
        'test_a_step_left_running_is_never_run_again_on_the_strength_of_a_clock',
    ),
    (
        'an explicitly empty allowlist is read as no restriction',
        'core/browser/transfers.py',
        '        if extension not in allowed:\n            raise TransferRefused(f"{extension or \'no extension\'} is not an allowed download type")',
        '        if allowed and extension not in allowed:\n            raise TransferRefused(f"{extension or \'no extension\'} is not an allowed download type")',
        'tests.test_phase4c_01.TestDeclaredMimeMatrix.'
        'test_an_explicitly_empty_allowlist_allows_nothing',
    ),
    (
        'a name keeps the characters Windows refuses',
        'core/browser/transfers.py',
        '    name = _WINDOWS_ILLEGAL.sub("_", name)',
        '    name = name',
        'tests.test_phase4c_01.TestDownloadHardening.test_a_name_windows_refuses_is_not_a_name',
    ),
    (
        'the approval store keeps every nonce it has ever issued',
        'core/browser/policy.py',
        '        self._prune()\n        self._issued[nonce] = expires_at',
        '        self._issued[nonce] = expires_at',
        'tests.test_phase4b.TestApprovalPolicy.test_the_token_store_does_not_grow_without_bound',
    ),
    (
        'an ambiguous selector is narrowed to the first match',
        'core/browser/driver.py',
        '        if self._is_main(frame_id):\n            return self._page.locator(scoped)',
        '        if self._is_main(frame_id):\n            return self._page.locator(scoped).first',
        'tests.test_phase4c_01.TestPre4C2ReviewFixes.'
        'test_the_driver_does_not_narrow_an_ambiguous_selector_to_the_first_match',
    ),
    (
        'a handler attached after the filter is installed is not covered',
        'core/secrets.py',
        '            logging.setLogRecordFactory(redacting_factory)',
        '            pass',
        'tests.test_phase4a.TestSecretRedactor.'
        'test_a_handler_attached_after_the_filter_still_gets_redacted_records',
    ),
    (
        'the CLI spends an approval the audit log never recorded',
        'main.py',
        '                gate = DurableApprovalGate(runtime.audit.path, audit=runtime.audit,',
        '                gate = DurableApprovalGate(Path(state_dir) / "approvals.db",',
        'tests.test_phase5_02.TestDiscoveryAndTheCLI.'
        'test_the_cli_exits_non_zero_when_a_plugin_is_unavailable',
    ),
    (
        'an export may overwrite the vault it is a copy of',
        'core/vault.py',
        '        if resolved == self.path.resolve():',
        '        if False:',
        'tests.test_phase4a.TestEncryptedVault.'
        'test_an_export_cannot_overwrite_the_vault_or_go_through_a_symlink',
    ),
    (
        'an export is written through a symlinked directory',
        'core/vault.py',
        '        if target.parent.is_symlink():',
        '        if False:',
        'tests.test_phase4a.TestEncryptedVault.'
        'test_an_export_cannot_overwrite_the_vault_or_go_through_a_symlink',
    ),
    (
        'a draft created without an id is recorded as a clean failure',
        'core/workflows.py',
        '                 max_retries=0, compensate=delete_draft, halts_on_raise=True),',
        '                 max_retries=0, compensate=delete_draft),',
        'tests.test_phase4d.TestTheGmailWorkflow.test_a_draft_created_without_an_id_stops_for_a_person',
    ),
    (
        'a credential is filled on a public suffix',
        'core/browser/credentials.py',
        '        if registrable_domain(host) == public_suffix(host):',
        '        if False:',
        'tests.test_phase4b.TestCredentialBridge.test_a_credential_is_never_filled_on_a_public_suffix',
    ),
    (
        'a step that can neither be undone nor repeated is accepted',
        'core/saga.py',
        '        if (self.compensate is None and not self.idempotent and not self.halts_on_raise\n                and not self.reads_only):',
        '        if False:',
        'tests.test_phase4d.TestAStepThatHaltsOnARaise.test_a_step_that_declares_nothing_is_refused_before_it_runs',
    ),
    (
        'a running step never says it is alive',
        'core/saga.py',
        '                with heartbeat:',
        '                if True:',
        'tests.test_phase4c_04.TestTheHeartbeat.test_a_running_step_keeps_its_own_stamp_fresh',
    ),
]


#: What a mutated tree says when it could not even be loaded. A mutation that
#: leaves a module unparseable, or a test module unimportable, makes unittest exit
#: non-zero without any test having run its assertions - and that is the shape of
#: the entry this rule exists to reject, not a kill.
_IMPORT_FAILURE = re.compile(
    r"SyntaxError|ModuleNotFoundError|ImportError|Failed to import test module|"
    r"unittest\.loader\._FailedTest|IndentationError", re.M)

#: A traceback frame that is the module body rather than a function. A module that
#: crashes while it is being imported - an AttributeError, a NameError, a TypeError
#: from a call at module level - prints an ERROR line naming the test and contains
#: none of the words above, so it used to read as a kill. The frame is what
#: separates the two: the test never started, the module died on the way in.
_MODULE_FRAME = re.compile(r'^\s*File "[^"]+", line \d+, in <module>\s*$', re.M)


def import_failure(output: str) -> str:
    """The first sign that the mutated tree could not be loaded, or "".

    Two shapes, both meaning no test ran its assertions: a named import or parse
    failure, and a traceback whose frame is ``in <module>`` from a repository file,
    which is a module that died while it was being imported.
    """
    found = _IMPORT_FAILURE.search(output)
    if found:
        return found.group(0)
    frame = _MODULE_FRAME.search(output)
    return "a module crashed while it was being imported" if frame else ""


def failed_test(output: str) -> str:
    """The test id unittest printed a FAIL line for, or "" when nothing failed.

    A non-zero exit is not a kill. An import error, a SyntaxError in the mutated
    module or a collection failure also exits non-zero, and two entries in this
    list were counted as kills for exactly that reason: one of them mutated
    nothing, the other produced code that could not be parsed. A kill is the
    named test failing on its own assertion, and nothing else counts.
    """
    found = re.search(r"^FAIL: (\S+) \((\S+)\)", output, re.M)
    return f"{found.group(2)}.{found.group(1)}" if found else ""


def errored_test(output: str) -> str:
    """The test id unittest printed an ERROR line for, or "" when none errored."""
    found = re.search(r"^ERROR: (\S+) \((\S+)\)", output, re.M)
    return f"{found.group(2)}.{found.group(1)}" if found else ""


def tests_run(output: str) -> int:
    """How many tests the runner says it executed, or 0 when it says nothing.

    `unittest` writes "Ran 3 tests in 0.01s" for a real run and "Ran 0 tests" when
    it could not load what it was asked for. The count is the difference between a
    kill and a typo in a test path.
    """
    found = re.search(r"^Ran (\d+) tests? in ", output, re.M)
    return int(found.group(1)) if found else 0


def _run_test(cwd: Path, test: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["python3", "-m", "unittest", test, "-q"], cwd=cwd, capture_output=True, text=True)


def environment_note() -> str:
    """What this machine is missing, when it is missing something the suite needs.

    Some of these entries name tests that skip without Node, jsdom or a launchable
    Chromium. A skipped test cannot fail, so its entry reports MISMATCH - and that
    reads like a broken list when it is a missing dependency. This is printed
    before the run so nobody has to work that out from the entries themselves.
    """
    import os

    missing = []
    if shutil.which("node") is None:
        missing.append("node (the in-page JavaScript tests)")
    else:
        for candidate in (os.environ.get("JSDOM_HOME"), "/tmp/jsh", str(ROOT)):
            if candidate and (Path(candidate) / "node_modules" / "jsdom").is_dir():
                break
        else:
            missing.append("jsdom (JSDOM_HOME, /tmp/jsh or the project's node_modules)")
    if not any(shutil.which(name) for name in
               ("google-chrome", "chromium", "chromium-browser", "google-chrome-stable")):
        missing.append("a launchable Chromium")
    if not missing:
        return ""
    return ("WARNING: this machine has no " + ", no ".join(missing) + ". Entries whose "
            "tests need them will report MISMATCH because the test skipped, which is the "
            "environment and not the mutation list. Run it where the suite runs whole.")


def run(start: int = 0, end: int = None) -> int:
    """Check the entries in ``MUTATIONS[start:end]``, all of them by default.

    A slice runs the same code as a full pass, so a long list can be checked in
    parts without a second implementation of the rule.
    """
    failures = 0
    note = environment_note()
    if note:
        print(note)
    for name, path, old, new, test in MUTATIONS[start:end]:
        with tempfile.TemporaryDirectory() as scratch:
            copy = Path(scratch) / "repo"
            shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns(".git", "__pycache__"))
            target = copy / path
            text = target.read_text(encoding="utf-8")
            occurrences = text.count(old)
            if occurrences != 1:
                print(f"MISMATCH {name}: the guard text occurs {occurrences} times in {path}; "
                      "an entry has to name exactly one site, so widen it with the "
                      "surrounding lines")
                failures += 1
                continue
            if old not in text:
                # Loud on purpose: a substitution that no longer applies means the
                # code moved and this mutation stopped proving anything.
                print(f"MISMATCH {name}: the guard text was not found in {path}; "
                      "the mutation is stale and this run fails")
                failures += 1
                continue
            # Before the break: the test has to exist and pass. Without this a
            # misspelled class name fails to load, exits non-zero, and reads as a
            # kill - which is how one entry printed OK without running at all.
            clean = _run_test(copy, test)
            if clean.returncode != 0 or tests_run(clean.stdout + clean.stderr) == 0:
                print(f"MISMATCH {name}: the test does not pass on the clean tree "
                      f"({tests_run(clean.stdout + clean.stderr)} run); the entry names "
                      "a test that is missing or broken")
                failures += 1
                continue
            target.write_text(text.replace(old, new, 1), encoding="utf-8")
            done = _run_test(copy, test)
            ran = tests_run(done.stdout + done.stderr)
            if ran == 0:
                print(f"MISMATCH {name}: the mutated tree ran no test at all, so this "
                      "entry proves nothing; check the test path before trusting it")
                failures += 1
            elif done.returncode == 0:
                print(f"MISMATCH {name}: the test still passes with the guard broken")
                failures += 1
            elif import_failure(done.stdout + done.stderr):
                # A mutation that leaves the tree unparseable or unimportable proves
                # nothing: no test ran its assertions. This is the shape of a broken
                # entry, not of a guard.
                print(f"MISMATCH {name}: the mutated tree could not be loaded "
                      f"({import_failure(done.stdout + done.stderr)}); a test that never "
                      "ran is not a kill")
                failures += 1
            elif failed_test(done.stdout + done.stderr) == test:
                print(f"OK       {name}: ran {ran}, passes clean, fails when the guard "
                      "is broken")
            elif errored_test(done.stdout + done.stderr) == test:
                # The named test ran and the mutated code raised inside it. That is
                # the guard being load-bearing, and it is labelled apart from an
                # assertion failure so the report can say how many of each there are.
                print(f"OK(err)  {name}: ran {ran}, passes clean, raises inside the test")
            else:
                print(f"MISMATCH {name}: the mutated tree failed "
                      f"{failed_test(done.stdout + done.stderr) or errored_test(done.stdout + done.stderr) or 'no test'}"
                      f", not {test}; a kill has to be this entry's own test")
                failures += 1
    return failures


if __name__ == "__main__":
    args = sys.argv[1:]
    start = int(args[args.index("--start") + 1]) if "--start" in args else 0
    end = int(args[args.index("--end") + 1]) if "--end" in args else None
    raise SystemExit(1 if run(start, end) else 0)
