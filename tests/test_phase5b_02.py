"""Phase 5B-2: marketing, the handoff into comms, business, and the Wave-2 CLI.

The handoff test runs a real saga with a real gate: the marketing draft is approved
and spent, the comms step is approved and spent, and the GitHub adapter is called
exactly once with the path the handoff produced.
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List

from core.agents.contract import ContractError
from core.agents.sandbox import AgentContext
from core.agents.teams.business import BusinessAgent
from core.agents.teams.marketing import MarketingAgent, MarketingHandoffAgent
from core.secrets import SecretRedactor


def context(agent: Any, *, roots: Dict[str, Any], capability: str,
            adapters: Dict[str, Any] = None) -> AgentContext:
    return AgentContext(agent.manifest, adapters=adapters or {},
                        redactor=SecretRedactor({}), extra_roots=roots,
                        capability=capability)


class TestTheMarketingTeam(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="5b-mkt-"))
        self.addCleanup(shutil.rmtree, str(self.root), True)
        self.agent = MarketingAgent()

    def run_action(self, action: str, inputs: Dict[str, Any]) -> Any:
        payload = dict(inputs)
        payload["action"] = action
        return self.agent.run(context(self.agent, roots={"marketing": self.root},
                                      capability=action), payload)

    def brief(self, **overrides: Any) -> Dict[str, Any]:
        inputs = {"campaign_name": "Spring", "objective": "signups", "audience": "students",
                  "channels": ["email", "social"], "budget": "1000.50", "currency": "USD",
                  "start_date": "2026-03-01", "end_date": "2026-03-31",
                  "cta_url": "https://example.test/join", "key_messages": ["save time"]}
        inputs.update(overrides)
        return inputs

    def test_a_brief_is_validated_and_written(self):
        result = self.run_action("campaign_brief", self.brief(output_path="brief.md"))
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.output["brief"]["budget"], "1000.50")
        self.assertTrue((self.root / "brief.md").exists())

    def test_a_brief_refuses_a_bad_window_a_bad_url_or_a_repeated_channel(self):
        for broken in ({"end_date": "2026-02-01"}, {"cta_url": "javascript://example.test/x"},
                       {"cta_url": "https://user:pass@example.test/x"},
                       {"cta_url": "https://example.test/x\r\nHost: evil"},
                       {"channels": ["email", "email"]}, {"currency": "usd"},
                       {"budget": "1000,50"}, {"key_messages": []}):
            self.assertEqual(self.run_action("campaign_brief", self.brief(**broken)).status,
                             "failed", broken)

    def test_utm_build_preserves_other_parameters_and_replaces_collisions(self):
        result = self.run_action("utm_build", {
            "base_url": "https://example.test/p?ref=abc&utm_source=old",
            "utm_source": "news", "utm_medium": "email", "utm_campaign": "spring"})
        self.assertEqual(result.status, "completed")
        url = result.output["url"]
        self.assertIn("ref=abc", url)
        self.assertIn("utm_source=news", url)
        self.assertNotIn("utm_source=old", url)

    def test_utm_build_refuses_what_is_not_a_link(self):
        base = {"base_url": "https://example.test/x", "utm_source": "news",
                "utm_medium": "email", "utm_campaign": "spring"}
        for broken in ({"base_url": "javascript://example.test/x"},
                       {"base_url": "file://example.test/etc/passwd"},
                       {"base_url": "https://user:pass@example.test/x"},
                       {"base_url": "https://example.test/x\r\n"},
                       {"utm_source": ""}, {"utm_medium": "Not A Slug"}):
            inputs = dict(base)
            inputs.update(broken)
            self.assertEqual(self.run_action("utm_build", inputs).status, "failed", broken)

    def test_a_calendar_catches_its_window_its_duplicates_and_its_limits(self):
        entries = [{"date": "2026-03-02", "channel": "email", "title": "a", "copy": "x"},
                   {"date": "2026-03-03", "channel": "email", "title": "b", "copy": "y"}]
        base = {"start_date": "2026-03-01", "end_date": "2026-03-31", "entries": entries}
        self.assertEqual(self.run_action("content_calendar", base).status, "completed")
        for broken in ({"entries": [{"date": "2026-04-01", "channel": "email",
                                     "title": "a", "copy": "x"}]},
                       {"entries": [entries[0], dict(entries[0], title="A")]},
                       {"channel_limits": {"email": 1}},
                       {"channel_limits": {"email": -1}}):
            inputs = dict(base)
            inputs.update(broken)
            self.assertEqual(self.run_action("content_calendar", inputs).status, "failed",
                             broken)

    def test_channel_limits_are_case_insensitive(self):
        result = self.run_action("content_calendar", {
            "start_date": "2026-03-01", "end_date": "2026-03-31",
            "channel_limits": {"Email": 1},
            "entries": [{"date": "2026-03-02", "channel": "email", "title": "a", "copy": "x"},
                        {"date": "2026-03-03", "channel": "EMAIL", "title": "b", "copy": "y"}]})
        self.assertEqual(result.status, "failed")
        self.assertIn("over its limit", result.error)
        collision = self.run_action("content_calendar", {
            "start_date": "2026-03-01", "end_date": "2026-03-31",
            "channel_limits": {"email": 1, "Email": 2},
            "entries": [{"date": "2026-03-02", "channel": "email", "title": "a", "copy": "x"}]})
        self.assertEqual(collision.status, "failed")
        self.assertIn("twice", collision.error)

    def test_a_calendar_is_sorted_and_checks_its_assets(self):
        (self.root / "asset.png").write_bytes(b"png")
        result = self.run_action("content_calendar", {
            "start_date": "2026-03-01", "end_date": "2026-03-31",
            "entries": [{"date": "2026-03-05", "channel": "social", "title": "b", "copy": "y",
                         "asset_path": "asset.png"},
                        {"date": "2026-03-02", "channel": "email", "title": "a", "copy": "x"}]})
        self.assertEqual(result.status, "completed")
        self.assertEqual([entry["title"] for entry in result.output["entries"]], ["a", "b"])
        outside = self.run_action("content_calendar", {
            "start_date": "2026-03-01", "end_date": "2026-03-31",
            "entries": [{"date": "2026-03-02", "channel": "email", "title": "a", "copy": "x",
                         "asset_path": "../asset.png"}]})
        self.assertEqual(outside.status, "failed")
        # Inside the root and still not there: a calendar that lists an asset it
        # cannot see is a calendar somebody will publish with a broken image.
        missing = self.run_action("content_calendar", {
            "start_date": "2026-03-01", "end_date": "2026-03-31",
            "entries": [{"date": "2026-03-02", "channel": "email", "title": "a", "copy": "x",
                         "asset_path": "missing.png"}]})
        self.assertEqual(missing.status, "failed", missing.output)

    def test_the_linter_reports_what_it_can_point_at(self):
        result = self.run_action("copy_check", {"copy": "Guaranteed profit! sk-abcdefghij",
                                                "sponsored": True})
        self.assertEqual(result.status, "completed")
        warnings = " ".join(result.output["warnings"])
        self.assertIn("#ad", warnings)
        self.assertIn("guaranteed profit", warnings)
        self.assertIn("credential", warnings)

    def test_a_sponsored_post_keeps_its_disclosure_whatever_else_was_asked_for(self):
        result = self.run_action("copy_check", {"copy": "Acme is great", "sponsored": True,
                                                "required_terms": ["Acme"]})
        self.assertEqual(result.status, "completed")
        self.assertIn("#ad", " ".join(result.output["warnings"]),
                      "a custom term list switched the disclosure check off")

    def test_a_currency_with_a_line_break_is_refused(self):
        result = self.run_action("campaign_brief", self.brief(currency="USD\n"))
        self.assertEqual(result.status, "failed")
        self.assertIn("currency", result.error)

    def test_the_linter_reads_a_file_and_marks_it_untrusted(self):
        (self.root / "copy.txt").write_text("plain copy", encoding="utf-8")
        result = self.run_action("copy_check", {"source_path": "copy.txt", "max_chars": 3})
        self.assertEqual(result.status, "completed")
        self.assertTrue(result.untrusted)
        self.assertTrue(result.output["warnings"])

    def test_a_copy_file_over_the_read_cap_is_refused(self):
        (self.root / "long.txt").write_text("a" * 200_005, encoding="utf-8")
        result = self.run_action("copy_check", {"source_path": "long.txt"})
        self.assertEqual(result.status, "failed")
        self.assertIn("read cap", result.error)

    def test_the_plugin_refuses_a_dispatch_under_another_capability(self):
        result = self.agent.run(context(self.agent, roots={"marketing": self.root},
                                        capability="copy_check"),
                                {"action": "utm_build", "base_url": "https://example.test/x",
                                 "utm_source": "a", "utm_medium": "b", "utm_campaign": "c"})
        self.assertEqual(result.status, "failed")


class TestTheMarketingHandoff(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="5b-handoff-"))
        self.addCleanup(shutil.rmtree, str(self.root), True)
        self.agent = MarketingHandoffAgent()

    def run_handoff(self, inputs: Dict[str, Any]) -> Any:
        return self.agent.run(context(self.agent, roots={"marketing": self.root},
                                      capability="marketing_handoff"), inputs)

    def test_a_body_is_read_from_its_own_root_and_marked_untrusted(self):
        (self.root / "body.md").write_text("hello from marketing", encoding="utf-8")
        result = self.run_handoff({"operation": "send_email", "target": "owner@example.test",
                                   "body_path": "body.md"})
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.output["payload"]["raw"], "hello from marketing")
        self.assertTrue(result.untrusted)

    def test_the_handoff_refuses_what_comms_would_refuse(self):
        for inputs in ({"operation": "post_github", "target": "acme/repo"},
                       {"operation": "send_email", "target": "owner@example.test"},
                       {"operation": "delete_draft", "target": "x"},
                       {"operation": "send_telegram", "target": ""},
                       {"operation": "send_email", "target": "a@b.test",
                        "body_path": "../body.md"}):
            self.assertEqual(self.run_handoff(inputs).status, "failed", inputs)

    def test_a_body_over_the_read_cap_is_never_forwarded(self):
        (self.root / "long.md").write_text("a" * 200_005, encoding="utf-8")
        result = self.run_handoff({"operation": "send_email", "target": "owner@example.test",
                                   "body_path": "long.md"})
        self.assertEqual(result.status, "failed")
        self.assertIn("read cap", result.error)

    def test_the_handoff_output_type_checks_into_comms(self):
        from core.agents.orchestrator import check_handoff
        from core.agents.teams.comms import MANIFEST as COMMS

        check_handoff(self.agent.manifest, COMMS)


class TestTheHandoffThroughASaga(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="5b-saga-"))
        self.addCleanup(shutil.rmtree, str(self.root), True)

    def saga(self, body: str = "a post body"):
        from core.agents.orchestrator import SubAgentBridge, build_handoff_spec
        from core.agents.registry import SubAgentRegistry
        from core.agents.teams.comms import CommsAgent
        from core.saga import SagaOrchestrator, SagaStore

        class Github:
            def __init__(self) -> None:
                self.calls: List[Any] = []

            def request(self, method: str, path: str, payload: Any = None) -> Dict[str, Any]:
                self.calls.append((method, path, payload))
                return {"ok": True}

        class Audit:
            def __init__(self) -> None:
                self.events: List[Dict[str, Any]] = []

            def append(self, event: str, **fields: Any) -> None:
                self.events.append({"event": event, **fields})

        class Runtime:
            audit = Audit()

        (self.root / "body.md").write_text(body, encoding="utf-8")
        registry = SubAgentRegistry()
        registry.register(MarketingHandoffAgent())
        registry.register(CommsAgent())
        github = Github()
        bridge = SubAgentBridge(registry=registry, runtime=Runtime(),
                                redactor=SecretRedactor({}))
        spec = build_handoff_spec("marketing_to_comms", [
            {"task_type": "marketing_handoff",
             "inputs": {"operation": "post_github", "target": "acme/repo",
                        "body_path": "body.md",
                        "payload": {"path": "/repos/acme/repo/issues"}}},
            {"task_type": "post_github", "agent": "comms"},
        ], bridge=bridge, adapters={"github": github}, extra_roots={"marketing": self.root})
        store = SagaStore(self.root / "saga.db")
        self.addCleanup(store.close)
        return SagaOrchestrator(store), store, spec, github

    def run_to_the_end(self, orch: Any, store: Any, spec: Any) -> Any:
        orch.create("wf", spec, {"workflow_id": "wf"})
        state = orch.resume("wf", spec, include_token=True)
        grants = 0
        while state["status"] == "AWAITING_APPROVAL":
            self.assertTrue(store.gate.grant(str(state["approval_token"])))
            grants += 1
            state = orch.resume("wf", spec, include_token=True)
            self.assertLessEqual(grants, 3, "the saga kept asking for approvals")
        return state, grants

    def test_an_approved_handoff_runs_the_write_exactly_once(self):
        orch, store, spec, github = self.saga()
        state, grants = self.run_to_the_end(orch, store, spec)
        self.assertEqual(state["status"], "COMPLETED", state.get("error"))
        self.assertEqual([(call[0], call[1]) for call in github.calls],
                         [("POST", "/repos/acme/repo/issues")])
        # Two gated steps, so two approvals: the handoff and the write it produces.
        self.assertEqual(grants, 2)
        # The body the marketing team read is the body GitHub is asked to post:
        # comms hands payload["payload"] to the adapter as the request body, so a
        # body parked anywhere else is silently dropped.
        self.assertEqual(github.calls[0][2]["body"], "a post body")

    def test_the_handoff_is_carried_per_workflow(self):
        orch, store, spec, github = self.saga(body="first body")
        state, _ = self.run_to_the_end(orch, store, spec)
        self.assertEqual(state["status"], "COMPLETED", state.get("error"))
        # The same spec object, a second workflow: its first step must not pick up
        # the output the first workflow's first step left behind.
        orch.create("wf2", spec, {"workflow_id": "wf2"})
        state = orch.resume("wf2", spec, include_token=True)
        grants = 0
        while state["status"] == "AWAITING_APPROVAL":
            self.assertTrue(store.gate.grant(str(state["approval_token"])))
            grants += 1
            state = orch.resume("wf2", spec, include_token=True)
        self.assertEqual(state["status"], "COMPLETED", state.get("error"))
        self.assertEqual(len(github.calls), 2)
        self.assertEqual(github.calls[1][2]["body"], "first body")
        # And a workflow this process never started must not be handed another
        # workflow's step output: the step before it produced nothing here, and it
        # says so instead of writing something it was never given.
        with self.assertRaises(ContractError) as caught:
            spec.steps[1].execute({"workflow_id": "wf-never-run"})
        self.assertIn("nothing this process can see", str(caught.exception))

    def test_a_direct_execute_outside_the_saga_is_refused(self):
        from core.agents.orchestrator import SubAgentBridge, build_handoff_spec
        from core.agents.registry import SubAgentRegistry
        from core.agents.teams.comms import CommsAgent

        class Github:
            def __init__(self) -> None:
                self.calls: List[Any] = []

            def request(self, method: str, path: str, payload: Any = None) -> Dict[str, Any]:
                self.calls.append((method, path))
                return {"ok": True}

        registry = SubAgentRegistry()
        registry.register(MarketingHandoffAgent())
        registry.register(CommsAgent())
        github = Github()
        bridge = SubAgentBridge(registry=registry, redactor=SecretRedactor({}))
        spec = build_handoff_spec("marketing_to_comms", [
            {"task_type": "marketing_handoff",
             "inputs": {"operation": "post_github", "target": "acme/repo",
                        "payload": {"path": "/repos/acme/repo/issues"}}},
            {"task_type": "post_github", "agent": "comms"},
        ], bridge=bridge, adapters={"github": github})
        with self.assertRaises(ContractError):
            spec.steps[1].execute({"workflow_id": "wf",
                                   "__handoff__": {"operation": "post_github",
                                                   "target": "acme/repo",
                                                   "payload": {"path": "/repos/acme/repo/issues"}}})
        self.assertEqual(github.calls, [])

    def test_untrusted_travels_from_the_body_to_the_write(self):
        orch, store, spec, github = self.saga(body="hello from marketing")
        state, _ = self.run_to_the_end(orch, store, spec)
        self.assertEqual(state["status"], "COMPLETED", state.get("error"))
        # The taint is set when the body is read, and it is still set on the step
        # that made the write: a body nobody wrote is never a trusted instruction.
        self.assertTrue(state["steps"][1]["result"]["untrusted"],
                        "a write issued from tainted input stayed trusted")
        self.assertEqual(github.calls[0][2]["body"], "hello from marketing")


class TestWhatThePipelineCarries(unittest.TestCase):
    """The carry is only a completed step's, and the taint survives a step that hides it."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="5b-carry-"))
        self.addCleanup(shutil.rmtree, str(self.root), True)

    def manifest(self, name: str, capability: str) -> Any:
        from core.agents.contract import SubAgentManifest

        return SubAgentManifest(
            name=name, team="education", version="1.0.0", description="a fake",
            capabilities=(capability,), allowed_tools=(), allowed_adapters=(),
            side_effects="read_only", requires_approval=False, timeout_s=10.0,
            max_output_bytes=4096,
            input_schema={"type": "object", "properties": {}},
            output_schema={"type": "object", "properties": {}, "additionalProperties": False})

    def bridge(self, first_status: str = "completed") -> Any:
        from core.agents.contract import AgentResult
        from core.agents.orchestrator import SubAgentBridge
        from core.agents.registry import SubAgentRegistry

        class First:
            manifest = None

            def run(self, context: Any, inputs: Dict[str, Any]) -> Any:
                # A step that never mentions the taint it was handed.
                return AgentResult(ok=first_status == "completed", agent="first_edu",
                                   team="education", status=first_status, output={},
                                   error="it did not work" if first_status != "completed" else "")

        class Second:
            manifest = None

            def run(self, context: Any, inputs: Dict[str, Any]) -> Any:
                return AgentResult(ok=True, agent="second_edu", team="education",
                                   status="completed", output={})

        First.manifest = self.manifest("first_edu", "study_plan")
        Second.manifest = self.manifest("second_edu", "quiz_build")
        registry = SubAgentRegistry()
        registry.register(First())
        registry.register(Second())
        return SubAgentBridge(registry=registry, redactor=SecretRedactor({}))

    def spec(self, bridge: Any) -> Any:
        from core.agents.orchestrator import build_handoff_spec

        return build_handoff_spec("carry", [
            {"task_type": "study_plan", "agent": "first_edu"},
            {"task_type": "quiz_build", "agent": "second_edu"},
        ], bridge=bridge)

    def test_a_failed_step_carries_nothing_to_the_next(self):
        spec = self.spec(self.bridge("failed"))
        with self.assertRaises(ContractError):
            spec.steps[0].execute({"workflow_id": "wf-failed"})
        # The step before it produced nothing that may be handed on, so the next
        # one refuses instead of running on a failed step's empty answer.
        with self.assertRaises(ContractError) as caught:
            spec.steps[1].execute({"workflow_id": "wf-failed"})
        self.assertIn("nothing this process can see", str(caught.exception))

    def test_the_taint_survives_a_step_that_does_not_mention_it(self):
        from core.agents.contract import AgentResult

        first_manifest = self.manifest("first_edu", "study_plan")
        second_manifest = self.manifest("second_edu", "quiz_build")

        class Router:
            def route(self, task_type: str, agent: Any = None) -> Any:
                return first_manifest if task_type == "study_plan" else second_manifest

        class Bridge:
            """A bridge whose results never mention the taint they were handed."""

            router = Router()

            def run(self, task_type: str, inputs: Any, **kwargs: Any) -> Any:
                return AgentResult(ok=True, agent=first_manifest.name,
                                   team="education", status="completed", output={},
                                   untrusted=False)

        spec = self.spec(Bridge())
        first = spec.steps[0].execute({"workflow_id": "wf-taint", "untrusted": True})
        self.assertTrue(first["untrusted"])
        # The step's own result said untrusted False; the carry keeps the taint it
        # was given, so the next step is still acting on tainted input.
        second = spec.steps[1].execute({"workflow_id": "wf-taint"})
        self.assertTrue(second["untrusted"],
                        "the upstream taint was lost between two steps")


class TestTheBusinessTeam(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="5b-biz-"))
        self.addCleanup(shutil.rmtree, str(self.root), True)
        self.agent = BusinessAgent()

    def run_action(self, action: str, inputs: Dict[str, Any]) -> Any:
        payload = dict(inputs)
        payload["action"] = action
        return self.agent.run(context(self.agent, roots={"business": self.root},
                                      capability=action), payload)

    def test_a_margin_is_exact_decimal_arithmetic(self):
        result = self.run_action("margin_calc", {
            "currency": "USD", "revenue": "100.10", "cogs": "40.05", "opex": "10.00",
            "tax_rate": "0.2", "units": 3})
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.output["gross_profit"], "60.05")
        self.assertEqual(result.output["operating_profit"], "50.05")
        self.assertEqual(result.output["tax_amount"], "10.01")
        self.assertEqual(result.output["net_profit"], "40.04")
        self.assertEqual(result.output["unit_contribution"], "16.68")

    def test_a_currency_that_is_not_three_capitals_is_refused(self):
        for currency in ("usd", "USD\n", "US", "US1", ""):
            result = self.run_action("margin_calc", {
                "currency": currency, "revenue": "100", "cogs": "10"})
            self.assertEqual(result.status, "failed", currency)
            self.assertIn("currency", result.error)

    def test_a_date_is_compared_as_a_date(self):
        result = self.run_action("ledger_reconcile", {
            "currency": "USD",
            "left_entries": [{"ref": "a", "amount": "10", "date": "2026-01-01"}],
            "right_entries": [{"ref": "a", "amount": "10", "date": "2026-1-1"}]})
        self.assertEqual(result.status, "completed", result.error)
        self.assertEqual(result.output["matched"], ["a"])

    def test_two_undated_rows_do_not_match_on_the_date(self):
        result = self.run_action("ledger_reconcile", {
            "currency": "USD",
            "left_entries": [{"ref": "a", "amount": "10"}],
            "right_entries": [{"ref": "a", "amount": "10"}]})
        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.output["mismatched"][0]["reason"], "date")

    def test_a_date_that_is_not_a_date_is_refused(self):
        for broken in ("2026-13-01", "01/02/2026", "2026-02-30"):
            result = self.run_action("ledger_reconcile", {
                "currency": "USD",
                "left_entries": [{"ref": "a", "amount": "10", "date": broken}],
                "right_entries": [{"ref": "a", "amount": "10", "date": "2026-01-01"}]})
            self.assertEqual(result.status, "failed", broken)
            self.assertIn("date", result.error)

    def test_a_date_only_mismatch_says_it_is_the_date(self):
        result = self.run_action("ledger_reconcile", {
            "currency": "USD",
            "left_entries": [{"ref": "a", "amount": "10", "date": "2026-01-01"}],
            "right_entries": [{"ref": "a", "amount": "10", "date": "2026-01-02"}]})
        self.assertEqual(result.status, "blocked")
        row = result.output["mismatched"][0]
        self.assertEqual(row["reason"], "date")
        self.assertEqual((row["left"], row["right"]), ("10.00", "10.00"))
        self.assertEqual((row["left_date"], row["right_date"]),
                         ("2026-01-01", "2026-01-02"))

    def test_an_empty_currency_in_a_row_is_refused(self):
        result = self.run_action("ledger_reconcile", {
            "currency": "USD",
            "left_entries": [{"ref": "a", "amount": "10", "currency": ""}],
            "right_entries": [{"ref": "a", "amount": "10"}]})
        self.assertEqual(result.status, "failed")
        self.assertIn("currency", result.error)

    def test_a_loss_carries_no_tax_credit(self):
        result = self.run_action("margin_calc", {
            "currency": "USD", "revenue": "100", "cogs": "50", "opex": "100",
            "tax_rate": "0.2"})
        self.assertEqual(result.status, "completed", result.error)
        self.assertEqual(result.output["operating_profit"], "-50.00")
        # A negative tax would raise net_profit above the loss the period made.
        self.assertEqual(result.output["tax_amount"], "0.00")
        self.assertEqual(result.output["net_profit"], "-50.00")

    def test_a_margin_refuses_a_float_or_a_rate_above_one(self):
        base = {"currency": "USD", "revenue": "100", "cogs": "10"}
        for broken in ({"revenue": 100.0}, {"revenue": True}, {"tax_rate": "1.5"},
                       {"revenue": "0"}, {"cogs": "-1"}, {"units": 0}, {"units": True}):
            inputs = dict(base)
            inputs.update(broken)
            self.assertEqual(self.run_action("margin_calc", inputs).status, "failed", broken)

    def test_a_tenth_plus_a_tenth_is_a_tenth(self):
        result = self.run_action("margin_calc", {
            "currency": "USD", "revenue": "0.30", "cogs": "0.10"})
        self.assertEqual(result.output["gross_profit"], "0.20")

    def test_break_even_counts_units_past_float_precision(self):
        result = self.run_action("break_even", {
            "currency": "USD", "fixed_costs": "9007199254740993",
            "unit_price": "2", "unit_variable_cost": "1"})
        self.assertEqual(result.status, "completed", result.error)
        self.assertEqual(result.output["break_even_units"], 9007199254740993)
        self.assertEqual(result.output["break_even_revenue"], "18014398509481986.00")

    def test_break_even_refuses_a_price_that_does_not_beat_its_cost(self):
        result = self.run_action("break_even", {
            "currency": "USD", "fixed_costs": "100", "unit_price": "4",
            "unit_variable_cost": "4"})
        self.assertEqual(result.status, "failed")
        self.assertIn("does not exceed", result.error)
        ok = self.run_action("break_even", {"currency": "USD", "fixed_costs": "100",
                                            "unit_price": "10", "unit_variable_cost": "4"})
        self.assertEqual(ok.output["break_even_units"], 17)
        self.assertEqual(ok.output["break_even_revenue"], "170.00")

    def test_a_positive_flow_has_no_runway_and_no_infinity(self):
        result = self.run_action("cashflow_summary", {
            "currency": "USD", "starting_cash": "1000", "periods": 3,
            "entries": [{"amount": "100"}]})
        self.assertEqual(result.status, "completed")
        self.assertIsNone(result.output["runway_periods"])
        self.assertIsNone(result.output["burn_per_period"])
        self.assertEqual(result.output["ending_cash"], "1100.00")

    def test_a_burn_is_reported_with_its_runway(self):
        result = self.run_action("cashflow_summary", {
            "currency": "USD", "starting_cash": "1000", "periods": 2,
            "entries": [{"amount": "-400"}]})
        self.assertEqual(result.output["burn_per_period"], "200.00")
        self.assertEqual(result.output["runway_periods"], "3")

    def test_a_one_cent_discrepancy_blocks_the_invoice(self):
        result = self.run_action("invoice_check", {
            "invoice_id": "INV-1", "currency": "USD", "issue_date": "2026-01-01",
            "due_date": "2026-01-31",
            "line_items": [{"description": "a", "quantity": "2", "unit_price": "10.00",
                            "tax_rate": "0.1"}],
            "declared_subtotal": "20.00", "declared_tax": "2.01", "declared_total": "22.01"})
        self.assertEqual(result.status, "blocked")
        self.assertFalse(result.ok)
        self.assertEqual(len(result.output["discrepancies"]), 2)

    def test_a_matching_invoice_completes(self):
        result = self.run_action("invoice_check", {
            "invoice_id": "INV-2", "currency": "USD", "issue_date": "2026-01-01",
            "due_date": "2026-01-31",
            "line_items": [{"description": "a", "quantity": "2", "unit_price": "10.00",
                            "tax_rate": "0.1"}],
            "declared_subtotal": "20.00", "declared_tax": "2.00", "declared_total": "22.00"})
        self.assertEqual(result.status, "completed")
        self.assertTrue(result.ok)

    def test_a_ledger_reconciles_or_says_exactly_why_not(self):
        good = self.run_action("ledger_reconcile", {
            "currency": "USD",
            "left_entries": [{"ref": "a", "amount": "10", "date": "2026-01-01"}],
            "right_entries": [{"ref": "a", "amount": "10", "date": "2026-01-01"}]})
        self.assertEqual(good.status, "completed")
        self.assertEqual(good.output["matched"], ["a"])
        bad = self.run_action("ledger_reconcile", {
            "currency": "USD",
            "left_entries": [{"ref": "a", "amount": "10", "date": "2026-01-01"},
                             {"ref": "b", "amount": "5", "date": "2026-01-02"}],
            "right_entries": [{"ref": "a", "amount": "11", "date": "2026-01-01"},
                              {"ref": "c", "amount": "5", "date": "2026-01-02"}]})
        self.assertEqual(bad.status, "blocked")
        self.assertEqual([row["ref"] for row in bad.output["mismatched"]], ["a"])
        self.assertEqual(bad.output["only_left"], ["b"])
        self.assertEqual(bad.output["only_right"], ["c"])

    def test_a_ledger_refuses_mixed_currencies_and_duplicate_refs(self):
        mixed = self.run_action("ledger_reconcile", {
            "currency": "USD",
            "left_entries": [{"ref": "a", "amount": "10", "currency": "EUR"}],
            "right_entries": [{"ref": "a", "amount": "10"}]})
        self.assertEqual(mixed.status, "failed")
        duplicate = self.run_action("ledger_reconcile", {
            "currency": "USD",
            "left_entries": [{"ref": "a", "amount": "10"}, {"ref": "a", "amount": "10"}],
            "right_entries": []})
        self.assertEqual(duplicate.status, "failed")

    def test_cash_flow_runs_through_the_bridge(self):
        from core.agents.orchestrator import (SubAgentBridge, active_receipt,
                                              approval_binding, receipt_for)
        from core.agents.registry import SubAgentRegistry

        class Audit:
            def __init__(self) -> None:
                self.events: List[Dict[str, Any]] = []

            def append(self, event: str, **fields: Any) -> None:
                self.events.append({"event": event, **fields})

        class Runtime:
            audit = Audit()

        manifest = BusinessAgent().manifest
        registry = SubAgentRegistry()
        registry.register(BusinessAgent())
        bridge = SubAgentBridge(registry=registry, runtime=Runtime(),
                                redactor=SecretRedactor({}))
        for inputs, expected in (
                ({"action": "cashflow_summary", "currency": "USD",
                  "starting_cash": "1000.00", "periods": 3,
                  "entries": [{"amount": "10.00"}]}, None),
                ({"action": "cashflow_summary", "currency": "USD",
                  "starting_cash": "1000.00", "periods": 2,
                  "entries": [{"amount": "-300.00"}]}, "4")):
            digest = approval_binding(manifest, "cashflow_summary", inputs).digest()
            with receipt_for(digest, "a cash flow step"):
                result = bridge.run("cashflow_summary", inputs,
                                    extra_roots={"business": self.root},
                                    approval_receipt=active_receipt())
            self.assertEqual(result.status, "completed", result.error)
            self.assertEqual(result.output["runway_periods"], expected)

    def test_a_cash_flow_answer_passes_its_own_output_schema(self):
        from core.agents.contract import validate_output

        positive = self.run_action("cashflow_summary", {
            "currency": "USD", "starting_cash": "1000.00", "periods": 3,
            "entries": [{"amount": "10.00"}]})
        self.assertEqual(positive.status, "completed", positive.error)
        checked = validate_output(self.agent.manifest, positive,
                                  redactor=SecretRedactor({}))
        # No burn and no runway, and the schema accepts both being absent of value.
        self.assertIsNone(checked.output["burn_per_period"])
        self.assertIsNone(checked.output["runway_periods"])
        negative = self.run_action("cashflow_summary", {
            "currency": "USD", "starting_cash": "1000.00", "periods": 2,
            "entries": [{"amount": "-300.00"}]})
        self.assertEqual(negative.status, "completed", negative.error)
        checked = validate_output(self.agent.manifest, negative, redactor=SecretRedactor({}))
        self.assertEqual(checked.output["burn_per_period"], "150.00")
        self.assertEqual(checked.output["runway_periods"], "4")

    def test_a_burn_that_rounds_to_a_cent_still_has_a_runway(self):
        result = self.run_action("cashflow_summary", {
            "currency": "USD", "starting_cash": "1000.00", "periods": 1000,
            "entries": [{"amount": "-0.01"}]})
        self.assertEqual(result.status, "completed", result.error)
        self.assertEqual(result.output["net_change"], "-0.01")
        self.assertEqual(result.output["burn_per_period"], "0.00")
        # The rounded burn is zero; the runway is not, and saying nothing here
        # would read as though the cash flow were positive.
        self.assertEqual(result.output["runway_periods"], "99999000")

    def test_a_csv_with_duplicate_headers_is_refused(self):
        (self.root / "dup.csv").write_text("amount,amount\n10,999\n", encoding="utf-8")
        for action, inputs in (
                ("cashflow_summary", {"currency": "USD", "starting_cash": "1", "periods": 1,
                                      "source_path": "dup.csv"}),
                ("ledger_reconcile", {"currency": "USD", "left_path": "dup.csv",
                                      "right_entries": []})):
            result = self.run_action(action, inputs)
            self.assertEqual(result.status, "failed", action)
            self.assertIn("duplicate headers", result.error)

    def test_a_csv_row_with_an_unnamed_column_is_refused(self):
        (self.root / "wide.csv").write_text("amount\n10,999\n", encoding="utf-8")
        result = self.run_action("cashflow_summary", {
            "currency": "USD", "starting_cash": "1", "periods": 1, "source_path": "wide.csv"})
        self.assertEqual(result.status, "failed")
        self.assertIn("no column name", result.error)

    def test_an_entry_that_is_not_an_object_is_refused_not_unavailable(self):
        result = self.run_action("cashflow_summary", {
            "currency": "USD", "starting_cash": "1", "periods": 1,
            "entries": ["10.00"]})
        self.assertEqual(result.status, "failed", result.status)
        self.assertIn("is not an object", result.error)

    def test_figures_read_from_a_file_are_marked_untrusted(self):
        (self.root / "flow.csv").write_text("amount\n10.00\n-3.00\n", encoding="utf-8")
        flow = self.run_action("cashflow_summary", {
            "currency": "USD", "starting_cash": "100.00", "periods": 2,
            "source_path": "flow.csv"})
        self.assertEqual(flow.status, "completed", flow.error)
        self.assertTrue(flow.untrusted, "a figure read from a file stayed trusted")
        (self.root / "left.csv").write_text("ref,amount,date\nA,10.00,2026-01-01\n",
                                            encoding="utf-8")
        (self.root / "right.csv").write_text("ref,amount,date\nA,10.00,2026-01-01\n",
                                             encoding="utf-8")
        ledger = self.run_action("ledger_reconcile", {
            "currency": "USD", "left_path": "left.csv", "right_path": "right.csv"})
        self.assertEqual(ledger.status, "completed", ledger.error)
        self.assertTrue(ledger.untrusted, "a ledger read from files stayed trusted")

    def test_a_file_over_the_read_cap_is_refused_rather_than_half_read(self):
        (self.root / "huge.csv").write_text("amount\n" + "1\n" * 100_005, encoding="utf-8")
        for action, inputs in (
                ("cashflow_summary", {"currency": "USD", "starting_cash": "1",
                                      "periods": 1, "source_path": "huge.csv"}),
                ("ledger_reconcile", {"currency": "USD", "left_path": "huge.csv",
                                      "right_entries": []})):
            result = self.run_action(action, inputs)
            self.assertEqual(result.status, "failed", action)
            self.assertIn("read cap", result.error)

    def test_the_plugin_refuses_a_dispatch_under_another_capability(self):
        result = self.agent.run(context(self.agent, roots={"business": self.root},
                                        capability="margin_calc"),
                                {"action": "break_even", "currency": "USD",
                                 "fixed_costs": "1", "unit_price": "2",
                                 "unit_variable_cost": "1"})
        self.assertEqual(result.status, "failed")


class TestTheWave2CLI(unittest.TestCase):
    def setUp(self) -> None:
        import main as cli

        self.cli = cli
        self.root = Path(tempfile.mkdtemp(prefix="5b-cli-"))
        self.addCleanup(shutil.rmtree, str(self.root), True)
        for name in ("education", "office", "marketing", "business"):
            (self.root / name).mkdir()

    class Args:
        def __init__(self, **kwargs: Any) -> None:
            self.stage_root = kwargs.get("stage_root")
            self.workspace_root = kwargs.get("workspace_root")
            self.education_root = kwargs.get("education_root")
            self.office_root = kwargs.get("office_root")
            self.marketing_root = kwargs.get("marketing_root")
            self.business_root = kwargs.get("business_root")
            self.state_dir = kwargs.get("state_dir")
            self.token_stdin = bool(kwargs.get("token_stdin", False))
            self.capability = kwargs.get("capability")

    def system(self, **tools: Any) -> Dict[str, Any]:
        return {"tools": dict(tools), "redactor": SecretRedactor({})}

    def test_each_root_registers_its_own_team_and_nothing_else(self):
        expected = {"education": ["education"], "office": ["office"],
                    "marketing": ["marketing", "marketing_handoff"],
                    "business": ["business"]}
        for team, names in expected.items():
            registry = self.cli.discover_agents(
                self.system(), **{f"{team}_root": self.root / team})
            self.assertEqual(registry.names(), names, team)
        self.assertEqual(self.cli.discover_agents(self.system()).names(), [])

    def test_the_phase_5a_flags_still_register_what_they_did(self):
        registry = self.cli.discover_agents(self.system(), stage_root=self.root)
        self.assertEqual(registry.names(), ["gamedev_3d", "media"])

    def test_the_cli_lists_and_runs_a_wave2_team(self):
        import contextlib
        import io

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = self.cli.agent_command(self.system(), "list", [],
                                          self.Args(education_root=self.root / "education"))
        self.assertEqual(code, 0)
        self.assertIn("education", buffer.getvalue())

    def test_a_wrong_capability_is_refused_before_the_gate(self):
        import contextlib
        import io

        errors = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(errors):
            code = self.cli.agent_command(
                self.system(), "run",
                ["education", '{"action": "quiz_build", "items": []}'],
                self.Args(education_root=self.root / "education",
                          capability="study_plan"))
        self.assertEqual(code, 1)
        self.assertIn("quiz_build", errors.getvalue())

    def test_a_wave2_team_runs_through_the_cli(self):
        import contextlib
        import io
        import json

        payload = json.dumps({"action": "study_plan",
                              "topics": [{"name": "a", "weight": 1}],
                              "total_hours": 2, "days": 1})
        buffer = io.StringIO()
        errors = io.StringIO()
        with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(errors):
            code = self.cli.agent_command(
                self.system(), "run", ["education", payload],
                self.Args(education_root=self.root / "education",
                          capability="study_plan"))
        # The team is gated, so an unapproved run reports needs_approval and exits 1.
        self.assertEqual(code, 1, errors.getvalue())
        self.assertIn('"status": "needs_approval"', buffer.getvalue())

    def test_a_phase_5a_team_resolves_its_capability_and_runs(self):
        from core.agents.teams.engineering import EngineeringAgent
        from core.agents.teams.gamedev_3d import GameDev3DAgent
        from core.agents.teams.media import MediaAgent
        from core.agents.teams.research import ResearchAgent

        # Every Phase 5A team is outside the Wave-2 operation table. The resolver
        # has to say so with None; anything else unpacks a string and crashes.
        for agent in (EngineeringAgent(), GameDev3DAgent(), MediaAgent(), ResearchAgent()):
            manifest = agent.manifest
            self.assertIsNone(self.cli._operation_resolver(manifest), manifest.team)
            declared = tuple(sorted(manifest.capabilities))
            self.assertEqual(
                self.cli._capability_for(manifest, {}, declared[0]), declared[0], manifest.team)
        import contextlib
        import io

        errors = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(errors):
            code = self.cli.agent_command(
                self.system(), "run",
                ["engineering", '{"action": "tree", "path": "."}'],
                self.Args(workspace_root=self.root, capability="code_inspect"))
        # Gated, so an unapproved run reports needs_approval and exits 1 - but it
        # got that far, which is the point: no unpacking error on the way in.
        self.assertEqual(code, 1, errors.getvalue())
        self.assertNotIn("not enough values to unpack", errors.getvalue())

    def test_a_marketing_handoff_pipeline_validates(self):
        import contextlib
        import io

        plan = ('{"steps": [{"task_type": "marketing_handoff", "inputs": '
                '{"operation": "post_github", "target": "acme/repo", '
                '"payload": {"path": "/repos/acme/repo/issues"}}}, '
                '{"task_type": "post_github", "agent": "comms"}]}')
        buffer = io.StringIO()
        errors = io.StringIO()
        # comms is registered only when a connector client is present, and the
        # pipeline's second step is a comms write.
        with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(errors):
            code = self.cli.agent_command(
                self.system(github=object()), "validate", [plan],
                self.Args(marketing_root=self.root / "marketing"))
        self.assertEqual(code, 0, errors.getvalue())
        self.assertIn("validated", buffer.getvalue())


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
