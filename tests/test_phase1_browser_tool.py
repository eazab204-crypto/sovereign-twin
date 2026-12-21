"""Phase 1: the planner can drive the browser, not just fetch a page.

Before this the planner reached the browser through one verb, `fetch`: one page,
text only. Everything the operator already did - click, type, press, select,
download, upload, and the approval gate in front of the destructive ones - was
unreachable from a goal. These tests are about that door, not about the operator.
"""

from __future__ import annotations

import asyncio
import unittest
from typing import Any, Dict, List

from tools.base_tool import ToolError
from tools.browser_actions_tool import ACTIONS, BrowserActionsTool


class ApprovalRequiredError(RuntimeError):
    """The policy's own refusal, with the question attached."""

    def __init__(self, message: str, challenge: Any = None) -> None:
        super().__init__(message)
        self.challenge = challenge


class FakeClient:
    """Records the operator calls a tool makes, and can refuse one."""

    def __init__(self, *, refuse: str = "", challenge: Any = None) -> None:
        self.calls: List[Dict[str, Any]] = []
        self.refuse = refuse
        self.challenge = challenge
        self.tokens: List[Any] = []

    def call(self, action: str, **kwargs: Any) -> Dict[str, Any]:
        self.calls.append({"action": action, **kwargs})
        if action == self.refuse:
            self.tokens.append(kwargs.get("approval_token"))
            if not kwargs.get("approval_token"):
                raise ApprovalRequiredError("needs approval", challenge=self.challenge)
        if action == "observe":
            return {"ok": True, "text": "url: about:blank | title: a page", "observation": {}}
        return {"ok": True, "action": action}

    def actions(self) -> List[str]:
        return [call["action"] for call in self.calls]


def run(tool: BrowserActionsTool, **kwargs: Any) -> Dict[str, Any]:
    return asyncio.run(tool.execute(**kwargs))


class TestThePlannerCanDriveTheBrowser(unittest.TestCase):
    def test_every_action_the_tool_declares_is_offered_to_the_model(self):
        schema = BrowserActionsTool(FakeClient()).schema()
        self.assertEqual(schema["name"], "browser")
        self.assertEqual(schema["parameters"]["properties"]["action"]["enum"], list(ACTIONS))

    def test_open_navigates_and_then_reports_what_the_page_says(self):
        client = FakeClient()
        result = run(BrowserActionsTool(client), action="open", url="https://example.test/a")
        self.assertTrue(result["ok"])
        self.assertEqual(client.actions(), ["navigate", "observe"])
        self.assertEqual(client.calls[0]["url"], "https://example.test/a")
        self.assertIn("title", result["text"])

    def test_search_uses_the_sites_own_box_and_submits_it(self):
        client = FakeClient()
        result = run(BrowserActionsTool(client), action="search",
                     selector="#q", text="Tanta")
        self.assertTrue(result["ok"])
        typing = client.calls[0]
        self.assertEqual(typing["action"], "type_text")
        self.assertTrue(typing["press_enter"], "a search that never submits is not a search")
        self.assertEqual(typing["text"], "Tanta")

    def test_upload_passes_the_file_and_the_selector_through(self):
        client = FakeClient()
        result = run(BrowserActionsTool(client), action="upload",
                     selector='input[type="file"]', file_path="/tmp/notes.txt")
        self.assertTrue(result["ok"])
        self.assertEqual(client.calls[0]["action"], "upload_file")
        self.assertEqual(client.calls[0]["file_path"], "/tmp/notes.txt")

    def test_a_critical_action_returns_the_question_instead_of_raising_it(self):
        client = FakeClient(refuse="click", challenge={"action": "click", "risk": "critical"})
        result = run(BrowserActionsTool(client), action="click", selector="#submit")
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "needs_approval")
        self.assertFalse(result["asked"],
                         "this client has no approval channel, so claiming a question was "
                         "sent would be the dead end the reviewer found")
        self.assertIn("no approval channel", result["hint"])

    def test_the_same_action_runs_when_it_carries_the_owners_token(self):
        client = FakeClient(refuse="click", challenge={"action": "click"})
        tool = BrowserActionsTool(client)
        first = run(tool, action="click", selector="#submit")
        self.assertEqual(first["status"], "needs_approval")
        second = run(tool, action="click", selector="#submit", approval_token="a-token")
        self.assertTrue(second["ok"], second.get("error"))
        self.assertEqual(client.tokens, [None, "a-token"])

    def test_a_refusal_from_the_browser_is_a_failed_result_not_a_crash(self):
        class Exploding(FakeClient):
            def call(self, action: str, **kwargs: Any) -> Dict[str, Any]:
                raise RuntimeError("the page went away")

        result = run(BrowserActionsTool(Exploding()), action="observe")
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "failed")
        self.assertIn("the page went away", result["error"])

    def test_an_unknown_action_is_refused_by_name(self):
        with self.assertRaises(ToolError):
            run(BrowserActionsTool(FakeClient()), action="teleport")

    def test_open_without_a_url_is_refused_rather_than_opening_nothing(self):
        result = run(BrowserActionsTool(FakeClient()), action="open")
        self.assertFalse(result["ok"])
        self.assertIn("needs a url", result["error"])


class TestTheProductWiresIt(unittest.TestCase):
    def test_build_system_registers_the_browser_tool_on_the_one_client(self):
        import tempfile
        from pathlib import Path

        import main as cli
        from config.settings import Settings

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = Settings(data_dir=Path(tmp.name))
        settings.ensure_dirs()
        system = cli.build_system(settings)
        self.addCleanup(system["memory"].close)
        self.addCleanup(system["tools"]["browser"].close)
        names = [tool.name for tool in system["orchestrator"].core_tools]
        self.assertIn("browser", names)
        tool = system["orchestrator"]._resolve_tool("browser")
        self.assertIs(tool.client, system["tools"]["browser"],
                      "the planner got a second browser instead of the one client")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()


class TestTheRealPolicyGradesAClickOnWhatItIs(unittest.TestCase):
    """Not a fake: the browser's own policy, asked directly.

    A page can call its commit button "Continue", so a label is a hint and not a
    grade. These are the cases the reviewer found running the real policy.
    """

    def policy(self):
        from core.browser.policy import policy_from_settings
        from config.settings import Settings

        return policy_from_settings(Settings())

    def classify(self, action, *, label="", args=None):
        from core.browser.policy import ActionContext

        return self.policy().classify(ActionContext(action=action, url="https://shop.test/x",
                                                    domain="shop.test", target_selector="#b",
                                                    target_label=label, args=dict(args or {})))

    def test_a_click_on_a_submit_control_is_critical_whatever_it_says(self):
        from core.browser.policy import CRITICAL

        for label in ("Continue", "Next", "Add to cart", "Log in", "Save changes", "→"):
            self.assertEqual(self.classify("click", label=label,
                                           args={"in_form": True, "element_type": "submit"}),
                             CRITICAL, f"a click labelled {label!r} inside a form was not critical")
            self.assertEqual(self.classify("click", label=label,
                                           args={"element_type": "submit"}),
                             CRITICAL, f"a submit control labelled {label!r} was not critical")

    def test_an_icon_only_submit_button_is_critical(self):
        from core.browser.policy import CRITICAL

        self.assertEqual(self.classify("click", label="", args={"element_type": "submit"}),
                         CRITICAL)

    def test_a_click_on_an_ordinary_link_is_not_critical(self):
        from core.browser.policy import CRITICAL

        self.assertNotEqual(self.classify("click", label="Read more", args={}), CRITICAL)

    def test_a_bare_enter_is_critical_because_nothing_proves_it_does_not_commit(self):
        from core.browser.policy import CRITICAL

        self.assertEqual(self.classify("press_key", args={"key": "Enter", "bare": True}),
                         CRITICAL)


class TestTheOwnerIsActuallyAsked(unittest.TestCase):
    """The reviewer's blocker: the tool said a question was pending and nobody
    was asked. This drives the broker with a real gate and a channel that records
    what it was told."""

    class Channel:
        def __init__(self):
            self.delivered = []

        def deliver_request(self, **kwargs):
            self.delivered.append(kwargs)

    def setUp(self):
        import tempfile
        from pathlib import Path
        from core.approval import DurableApprovalGate

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.gate = DurableApprovalGate(self.root / "saga.db")
        self.addCleanup(self.gate.close)
        self.channel = self.Channel()

    def challenge(self):
        from core.browser.policy import ApprovalChallenge

        return ApprovalChallenge(action="click", domain="shop.test", url="https://shop.test/x",
                                 target_selector="#buy", target_label="Continue",
                                 digest="a" * 64, nonce="b" * 32, expires_at=10 ** 9)

    def test_the_question_reaches_the_channel_and_is_remembered(self):
        from tools.browser_tool import BrowserApprovalBroker

        broker = BrowserApprovalBroker(self.channel, gate=self.gate)
        reference = broker.ask(self.challenge())
        self.assertTrue(self.channel.delivered, "the owner was never actually asked")
        self.assertEqual(self.channel.delivered[0]["workflow_id"], "browser")
        self.assertEqual(self.channel.delivered[0]["token_ref"], reference)
        self.assertTrue(broker.pending, "the question was not remembered at all")
        self.assertFalse((self.root / "browser-approvals.json").exists(),
                         "the policy's token was written to disk, where it can only go stale")

    def test_no_token_until_the_owner_says_yes_then_one_once(self):
        from core.approval import ActionBinding
        from tools.browser_tool import BrowserApprovalBroker

        broker = BrowserApprovalBroker(self.channel, gate=self.gate)
        broker.ask(self.challenge())
        reference = broker.last_reference
        self.assertIsNone(broker.approved_token(reference),
                          "a token appeared before the owner answered")
        durable = self.channel.delivered[0]["raw_token"]
        self.assertTrue(self.gate.grant(durable), "the owner's yes was not recorded")
        token = broker.approved_token(reference)
        self.assertEqual(token, self.challenge().token)
        self.assertIsNone(broker.approved_token(reference),
                          "the same yes was handed out twice")
        # and it is spent, not left live for the next action
        from core.approval import ActionBinding
        binding = ActionBinding(operation="click", target="https://shop.test/x", path="#buy")
        self.assertIsNone(self.gate.live_token(binding),
                          "the approval was released but never spent, so it could be used again")

    def test_another_action_cannot_spend_the_pending_yes(self):
        from tools.browser_tool import BrowserApprovalBroker

        broker = BrowserApprovalBroker(self.channel, gate=self.gate)
        broker.ask(self.challenge())
        self.assertTrue(self.gate.grant(self.channel.delivered[0]["raw_token"]))
        self.assertIsNone(broker.approved_token(""),
                          "a token was released without naming the question")
        self.assertTrue(broker.pending, "the question was dropped by an unrelated action")

    def test_no_channel_is_a_clean_refusal(self):
        from tools.browser_tool import BrowserApprovalBroker, BrowserUnavailable

        broker = BrowserApprovalBroker(None, gate=self.gate)
        with self.assertRaises(BrowserUnavailable):
            broker.ask(self.challenge())


class TestAnApprovedActionRunsOnTheRetry(unittest.TestCase):
    def test_the_tool_collects_the_owners_yes_and_spends_it(self):
        class Client(FakeClient):
            def __init__(self):
                super().__init__(refuse="click")
                self.taken = 0

            def take_approved_token(self, reference="", *, action="", path="", target=""):
                self.taken += 1
                # No reference: a run that ended cannot carry one, so the action,
                # the element and the page are what collect the yes.
                return "the-owners-token" if self.taken > 1 else None

        client = Client()
        tool = BrowserActionsTool(client)
        first = run(tool, action="click", selector="#buy")
        self.assertEqual(first["status"], "needs_approval", first.get("error"))
        second = run(tool, action="click", selector="#buy", reference="ref-1")
        self.assertTrue(second["ok"],
                        "the owner's yes was recorded and the tool never spent it")
        self.assertEqual(client.tokens[-1], "the-owners-token")


class TestOneYesIsOneAction(unittest.TestCase):
    """The reviewer's F1a and F1e, run against the real gate."""

    class Channel:
        def __init__(self):
            self.delivered = []

        def deliver_request(self, **kwargs):
            self.delivered.append(kwargs)

    def setUp(self):
        import tempfile
        from pathlib import Path
        from core.approval import DurableApprovalGate

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.gate = DurableApprovalGate(Path(tmp.name) / "saga.db")
        self.addCleanup(self.gate.close)
        self.channel = self.Channel()

    def challenge(self, action="click", selector="#buy"):
        from core.browser.policy import ApprovalChallenge

        return ApprovalChallenge(action=action, domain="shop.test", url="https://shop.test/x",
                                 target_selector=selector, target_label="Continue",
                                 digest="a" * 64, nonce="b" * 32, expires_at=10 ** 9)

    def test_a_second_attempt_with_no_new_yes_gets_no_token(self):
        from tools.browser_tool import BrowserApprovalBroker

        broker = BrowserApprovalBroker(self.channel, gate=self.gate)
        broker.ask(self.challenge())
        reference = broker.last_reference
        self.assertTrue(self.gate.grant(self.channel.delivered[0]["raw_token"]))
        self.assertIsNotNone(broker.approved_token(reference))
        self.assertIsNone(broker.approved_token(reference),
                          "one yes released a second token")

    def test_wiring_the_channel_after_the_browser_started_still_reaches_the_policy(self):
        import tempfile
        from pathlib import Path
        from config.settings import Settings
        from tools.browser_tool import BrowserTool

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        tool = BrowserTool(Settings(data_dir=Path(tmp.name)))
        self.addCleanup(tool.close)

        class Policy:
            on_challenge = None

        class Operator:
            policy = Policy()

        tool._operator = Operator()
        tool.set_approval_channel(self.channel, gate=self.gate)
        self.assertIsNotNone(tool._operator.policy.on_challenge,
                             "a browser built before the wiring kept asking nobody")


class TestAButtonLikeControlIsCritical(unittest.TestCase):
    """The narrowing reopened a real commit path; these are the cases it left."""

    def classify(self, action="click", **args):
        from core.browser.policy import ActionContext, policy_from_settings
        from config.settings import Settings

        return policy_from_settings(Settings()).classify(
            ActionContext(action=action, url="https://shop.test/x", domain="shop.test",
                          target_selector="#go", target_label=args.pop("label", ""),
                          args=args))

    def test_a_plain_button_outside_a_form_is_critical(self):
        from core.browser.policy import CRITICAL

        for label in ("Add to cart", "Log in", "Continue", ""):
            self.assertEqual(self.classify(label=label, element_type="button"), CRITICAL)

    def test_a_div_that_says_it_is_a_button_is_critical(self):
        from core.browser.policy import CRITICAL

        self.assertEqual(self.classify(label="Add to cart", role="button"), CRITICAL)

    def test_a_link_is_still_not_critical(self):
        from core.browser.policy import CRITICAL

        self.assertNotEqual(self.classify(label="Read more"), CRITICAL)


class TestTheReferenceIsWhatCollectsTheYes(unittest.TestCase):
    """F1b: five of the nine actions never matched, and a mark click never could."""

    class Channel:
        def __init__(self):
            self.delivered = []

        def deliver_request(self, **kwargs):
            self.delivered.append(kwargs)

    def setUp(self):
        import tempfile
        from pathlib import Path
        from core.approval import DurableApprovalGate

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.gate = DurableApprovalGate(Path(tmp.name) / "saga.db")
        self.addCleanup(self.gate.close)
        self.channel = self.Channel()

    def ask(self, action, selector="#go"):
        from core.browser.policy import ApprovalChallenge
        from tools.browser_tool import BrowserApprovalBroker

        broker = BrowserApprovalBroker(self.channel, gate=self.gate)
        broker.ask(ApprovalChallenge(action=action, domain="shop.test",
                                     url="https://shop.test/x", target_selector=selector,
                                     target_label="Continue", digest="a" * 64,
                                     nonce="b" * 32, expires_at=10 ** 9))
        return broker

    def test_every_action_the_policy_names_can_collect_its_own_yes(self):
        for action in ("upload_file", "type_text", "press_key", "select_option",
                       "click", "download", "navigate"):
            broker = self.ask(action)
            reference = broker.last_reference
            self.assertTrue(self.gate.grant(self.channel.delivered[-1]["raw_token"]))
            self.assertIsNotNone(broker.approved_token(reference),
                                 f"an approved {action} could never be collected")

    def test_a_click_with_no_selector_still_collects_by_reference(self):
        broker = self.ask("click")
        reference = broker.last_reference
        self.assertTrue(self.gate.grant(self.channel.delivered[-1]["raw_token"]))
        self.assertIsNotNone(broker.approved_token(reference),
                             "a click by mark id could never collect its yes")

    def test_one_questions_yes_is_not_spent_by_another_question(self):
        broker = self.ask("click", selector="#buy")
        first = broker.last_reference
        broker.ask(__import__("core.browser.policy", fromlist=["ApprovalChallenge"])
                   .ApprovalChallenge(action="click", domain="other.test",
                                      url="https://other.test/y", target_selector="#buy",
                                      target_label="Buy", digest="c" * 64, nonce="d" * 32,
                                      expires_at=10 ** 9))
        second = broker.last_reference
        self.assertTrue(self.gate.grant(self.channel.delivered[-1]["raw_token"]))
        self.assertIsNotNone(broker.approved_token(second))
        self.assertIsNone(broker.approved_token(first),
                          "one page's yes was released for another page's question")


class TestTheQuestionSurvivesTheRunThatAskedIt(unittest.TestCase):
    """The reviewer's blocker: a run ends when it asks, so the next one could not
    name the question and the owner was asked twice for one action."""

    def test_the_reference_reaches_the_transcript_of_the_run_that_asked(self):
        import tempfile
        from pathlib import Path

        from config.settings import Settings
        from core.memory_engine import MemoryEngine
        from core.orchestrator import SovereignOrchestrator

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        memory = MemoryEngine(Path(tmp.name) / "memory.db")
        self.addCleanup(memory.close)
        orchestrator = SovereignOrchestrator(settings=Settings(), memory=memory,
                                             session_id="ask")
        answer = orchestrator._awaiting_answer({
            "note": "waiting for the owner's approval: run this same action again once "
                    "he says yes",
            "reference": "ref-123"})
        self.assertIn("ref-123", answer)
        self.assertEqual(answer.count("run this same action again"), 1,
                         "the retry instruction is stated twice")
        # and a question that was never asked carries no reference
        self.assertNotIn("reference", orchestrator._awaiting_answer({"note": "refused"}))
