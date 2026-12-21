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

from core.browser.driver import chromium_available
from core.browser.operator import BrowserConfig, BrowserOperator, UrlGuardrail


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
        self.scope = ""

    def set_scope(self, url: str) -> str:
        self.scope = str(url)
        return self.scope

    def call(self, action: str, **kwargs: Any) -> Dict[str, Any]:
        self.calls.append({"action": action, **kwargs})
        if action == self.refuse:
            self.tokens.append(kwargs.get("approval_token"))
            if not kwargs.get("approval_token"):
                raise ApprovalRequiredError("needs approval", challenge=self.challenge)
        if action == "observe":
            return {"ok": True, "text": "url: about:blank | title: a page", "observation": {}}
        if action == "extract":
            return {"ok": True, "content": "Call 555 during office hours.",
                    "characters": 30, "url": "https://shop.test/contact"}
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

    def test_read_carries_the_address_of_the_page_it_read(self):
        """A read with no address cannot be told from an invented page."""
        client = FakeClient()
        result = run(BrowserActionsTool(client), action="read")
        self.assertTrue(result["ok"])
        self.assertEqual(result["text"], "Call 555 during office hours.")
        self.assertEqual(result["url"], "https://shop.test/contact")

    def test_search_uses_the_sites_own_box_and_submits_it(self):
        client = FakeClient()
        result = run(BrowserActionsTool(client), action="search",
                     selector="#q", text="Bristol")
        self.assertTrue(result["ok"])
        searching = client.calls[0]
        # Its own action, not "type and press Enter": `type_text` + Enter is the
        # comment-box hole and stays gated, so a free search cannot be that call.
        self.assertEqual(searching["action"], "search_site")
        self.assertEqual(searching["text"], "Bristol")
        self.assertEqual(searching["selector"], "#q")
        self.assertNotIn("press_enter", searching,
                         "the operator submits the search itself; the caller cannot ask it not to")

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

        # A link is a link because the page said so: an anchor with a web href.
        self.assertNotEqual(self.classify("click", label="Read more", args={
            "tag": "a", "has_href": True, "href": "https://shop.test/x"}), CRITICAL)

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

        self.assertNotEqual(self.classify(label="Read more", tag="a", has_href=True,
                                          href="https://shop.test/x"), CRITICAL)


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
                       "click", "download", "navigate", "search"):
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


class TestOpeningASiteNamesIt(unittest.TestCase):
    """The scope is set by the one thing that means "work in this site"."""

    def test_open_tells_the_client_which_site_he_named(self):
        client = FakeClient()
        run(BrowserActionsTool(client), action="open", url="https://shop.test/a")
        self.assertEqual(client.scope, "https://shop.test/a")

    def test_a_second_open_does_not_rename_the_scope(self):
        # The model is what calls open, so a scope that followed every navigation
        # would hand an approved departure the same free rein on the new site.
        # The real client is what pins it, so the real client is what is asked.
        from config.settings import Settings
        from tools.browser_tool import BrowserTool

        tool = BrowserTool(Settings())
        self.addCleanup(tool.close)
        self.assertEqual(tool.set_scope("https://shop.test/a"), "https://shop.test/a")
        tool.set_scope("https://other.test/b")
        self.assertEqual(tool.scope, "https://shop.test/a")

    def test_a_new_run_clears_the_scope(self):
        from config.settings import Settings
        from tools.browser_tool import BrowserTool

        tool = BrowserTool(Settings())
        self.addCleanup(tool.close)
        tool.begin_run("chat-1")
        tool.set_scope("https://shop.test/a")
        self.assertEqual(tool.scope, "https://shop.test/a")
        # Every run clears it, including the next goal in the same chat: the
        # session id is the same string, so a reset that waited for it to change
        # never ran.
        tool.begin_run("chat-1")
        self.assertEqual(tool.scope, "")
        self.assertEqual(tool.set_scope("https://other.test/b"), "https://other.test/b")

    def test_a_client_that_cannot_hold_a_scope_still_opens_the_page(self):
        # The planner's older doubles have no set_scope. A page that opens is
        # better than a crash, and the real client does implement it.
        class NoScope:
            def __init__(self) -> None:
                self.calls: List[Dict[str, Any]] = []

            def call(self, action: str, **kwargs: Any) -> Dict[str, Any]:
                self.calls.append({"action": action, **kwargs})
                if action == "observe":
                    return {"ok": True, "text": "url: about:blank", "observation": {}}
                return {"ok": True, "action": action}

        client = NoScope()
        result = run(BrowserActionsTool(client), action="open", url="https://shop.test/a")
        self.assertTrue(result["ok"])
        self.assertEqual([call["action"] for call in client.calls], ["navigate", "observe"])


class TestReadingAndSearchingInsideTheSiteHeNamed(unittest.TestCase):
    """The owner's rule, on the real policy.

    His request to work in a site is the permission to work in it: opening it,
    reading it, following its links and using its own search box need no yes.
    Anything that changes something on the site, and anything that leaves it,
    still asks. Each case below is one line of the grading table.
    """

    def policy(self, scope: str = "shop.test"):
        from core.browser.policy import BrowserPolicy

        policy = BrowserPolicy()
        if scope:
            policy.set_scope(f"https://{scope}/")
        return policy

    def classify(self, action: str, *, scope: str = "shop.test", label: str = "",
                 args: Any = None, page_domain: str = "shop.test") -> str:
        from urllib.parse import urlsplit

        from core.browser.policy import ActionContext

        args = dict(args or {})
        # The operator builds the domain from the URL it is navigating to, so a
        # navigation test has to say where it goes in both places.
        domain = page_domain
        if action == "navigate":
            domain = urlsplit(str(args.get("url") or "")).hostname or ""
        return self.policy(scope).classify(
            ActionContext(action=action, url="https://shop.test/x", domain=domain,
                          target_selector="#t", target_label=label, args=args))

    def link(self, href: str) -> Dict[str, Any]:
        return {"tag": "a", "has_href": True, "href": href}

    # ------------------------------------------------------------- reading
    def test_reading_and_following_links_inside_the_site_is_free(self):
        from core.browser.policy import CRITICAL

        self.assertNotEqual(self.classify("navigate", args={"url": "https://shop.test/y"}),
                            CRITICAL)
        self.assertNotEqual(self.classify("click", label="Read more",
                                          args=self.link("https://shop.test/y")), CRITICAL)
        # A subdomain of the named site is the same site.
        self.assertNotEqual(self.classify("navigate", args={"url": "https://www.shop.test/y"}),
                            CRITICAL)

    def test_the_first_site_needs_no_scope_because_nothing_is_being_left(self):
        from core.browser.policy import CRITICAL

        self.assertNotEqual(self.classify("navigate", scope="",
                                          args={"url": "https://shop.test/start"}), CRITICAL)

    # ------------------------------------------------------------ leaving
    def test_leaving_the_site_he_named_asks(self):
        from core.browser.policy import CRITICAL

        self.assertEqual(self.classify("navigate", args={"url": "https://other.test/"}), CRITICAL)
        self.assertEqual(self.classify("click", label="Read more",
                                       args=self.link("https://other.test/x")), CRITICAL)

    def test_a_suffix_is_not_a_site_and_a_link_to_it_leaves(self):
        from core.browser.policy import CRITICAL

        # "org" ends the name of the site; it is not the site.
        self.assertEqual(self.classify("click", args=self.link("https://org/")), CRITICAL)

    # ------------------------------------------------------------- search
    def test_a_search_box_inside_the_site_is_free(self):
        from core.browser.policy import SAFE

        self.assertEqual(self.classify("search", args={"search_box": True}), SAFE)

    def test_a_search_with_no_site_named_asks(self):
        from core.browser.policy import CRITICAL

        self.assertEqual(self.classify("search", scope="", args={"search_box": True}), CRITICAL)

    def test_a_box_that_is_not_a_search_box_asks(self):
        from core.browser.policy import CRITICAL

        self.assertEqual(self.classify("search", label="Add a comment",
                                       args={"search_box": False}), CRITICAL)

    def test_a_search_whose_form_posts_to_another_site_asks(self):
        from core.browser.policy import CRITICAL

        self.assertEqual(self.classify("search", args={
            "search_box": True, "form_action": "https://other.test/search"}), CRITICAL)
        # and the site's own search endpoint is not a departure
        self.assertNotEqual(self.classify("search", args={
            "search_box": True, "form_action": "https://shop.test/search"}), CRITICAL)

    # -------------------------------------------------- things that commit
    def test_a_link_that_is_not_really_a_link_asks(self):
        from core.browser.policy import CRITICAL

        # An <a> with no href is not a link: it is a control the page runs, and
        # what it runs is not on the page for the policy to read. The labels here
        # are not reading words, so the grade comes from the shape.
        self.assertEqual(self.classify("click", label="My account", args={
            "tag": "a", "has_href": False, "href": ""}), CRITICAL)
        # And an href that is not a web address is not a page it goes to.
        self.assertEqual(self.classify("click", label="My account", args={
            "tag": "a", "has_href": True, "href": "javascript:del(5)"}), CRITICAL)

    def test_a_control_that_is_not_a_link_asks_unless_its_words_are_reading_words(self):
        from core.browser.policy import CRITICAL

        # The inverted default: a bare <button> outside a form asks for the
        # ordinary commits nobody can enumerate.
        for label in ("Add to cart", "Log in", "Comment", "Follow", "Like",
                      "Save", "Join", "Register", "Apply", "Buy now", ""):
            self.assertEqual(self.classify("click", label=label, args={"tag": "button"}),
                             CRITICAL, f"a bare button labelled {label!r} ran free")
        # And the words that only mean "show me more of this page" stay free, so
        # a banner, a pager and a table are still readable.
        for label in ("Accept", "Reject all", "Allow all", "Got it", "Close",
                      "Dismiss", "No thanks", "OK", "Read more", "Show more",
                      "Load more", "See more", "Next", "Previous", "Back",
                      "Expand", "Collapse", "Filter", "Sort", "View", "Search",
                      "Skip", "Load more comments", "Close this banner", "رفض",
                      "موافق", "التالي"):
            self.assertNotEqual(self.classify("click", label=label, args={"tag": "button"}),
                                CRITICAL, f"the reading word {label!r} started asking")

    def test_a_commitment_is_not_laundered_through_a_reading_word(self):
        from core.browser.policy import CRITICAL

        # A reading word does not beat a destructive one, wherever it sits.
        for label in ("Close account", "Accept transfer", "Next: place order",
                      "Pay and close", "Got it, place order"):
            self.assertEqual(self.classify("click", label=label, args={"tag": "button"}),
                             CRITICAL, f"{label!r} ran free")
        # A link that says it commits is not a link to read, and neither is a tab.
        self.assertEqual(self.classify("click", label="Close account", args={
            "tag": "a", "has_href": True, "href": "https://shop.test/x"}), CRITICAL)
        # The reading gestures that only look like those are still free.
        for label in ("Close this banner", "Next", "Accept all cookies"):
            self.assertNotEqual(self.classify("click", label=label, args={"tag": "button"}),
                                CRITICAL, f"{label!r} started asking")

    def test_a_tab_does_not_make_a_commit_free(self):
        from core.browser.policy import CRITICAL

        self.assertEqual(self.classify("click", label="Delete account",
                                       args={"tag": "div", "role": "tab"}), CRITICAL)
        self.assertEqual(self.classify("click", label="Subscribe",
                                       args={"tag": "button", "in_tablist": True}), CRITICAL)
        self.assertEqual(self.classify("click", label="Next",
                                       args={"tag": "button", "in_tablist": True,
                                             "in_form": True}), CRITICAL)

    def test_a_search_on_a_page_outside_the_scope_asks(self):
        from core.browser.policy import CRITICAL

        self.assertEqual(self.classify("search", args={"search_box": True},
                                       page_domain="other.test"), CRITICAL)

    def test_a_tablist_is_reading_and_a_lone_tab_role_is_not(self):
        from core.browser.policy import CRITICAL

        # The claim has to be structural: a control inside a tablist shows another
        # part of the same page.
        self.assertNotEqual(self.classify("click", label="Reviews",
                                          args={"tag": "div", "in_tablist": True}), CRITICAL)
        # A role the page writes on anything is not that claim.
        self.assertEqual(self.classify("click", label="Reviews",
                                       args={"tag": "div", "role": "tab"}), CRITICAL)

    def test_a_form_control_asks_whatever_its_words_are(self):
        from core.browser.policy import CRITICAL

        # "Next" inside a form is a checkout wizard, not a pager.
        self.assertEqual(self.classify("click", label="Next",
                                       args={"tag": "button", "in_form": True}), CRITICAL)

    def test_typing_and_enter_is_still_the_gated_gesture(self):
        from core.browser.policy import CRITICAL

        # The contenteditable hole: the policy cannot tell a search box from a
        # comment box, so the generic gesture keeps asking.
        self.assertEqual(self.classify("type_text", args={"press_enter": True,
                                                          "in_form": True}), CRITICAL)
        self.assertEqual(self.classify("type_text", args={"press_enter": True}), CRITICAL)

    def test_an_element_the_page_cannot_describe_asks(self):
        from core.browser.policy import CRITICAL

        # No tag, no href, nothing: an element the probe could not describe is not
        # a link it proved, so it asks. That is the inverted default, and it is
        # why the fakes had to be made faithful rather than the rule loosened.
        self.assertEqual(self.classify("click", label="My account", args={}), CRITICAL)
        self.assertEqual(self.classify("click", label="My account",
                                       args={"tag": "a", "href": ""}), CRITICAL)


class TestTheSearchBoxTestReadsBothProbes(unittest.TestCase):
    """Two readers describe an element, and a search box must be recognised by both."""

    def test_the_probe_flag_and_the_two_attributes_both_count(self):
        from core.browser.operator import _is_search_box

        self.assertTrue(_is_search_box({"search_box": True}))
        # The mark-based reader answers with the smaller description.
        self.assertTrue(_is_search_box({"type": "search"}))
        self.assertTrue(_is_search_box({"role": "searchbox"}))
        self.assertFalse(_is_search_box({"type": "text", "role": ""}))
        self.assertFalse(_is_search_box({}))


_CHROMIUM_OK, _CHROMIUM_NOTE = chromium_available()


@unittest.skipUnless(_CHROMIUM_OK, f"no real browser here: {_CHROMIUM_NOTE}")
class TestTheGradingTableOnARealPage(unittest.IsolatedAsyncioTestCase):
    """The same table, against a real Chromium and a real DOM.

    Two loopback servers under two names, because the scope is a host: the same
    pages are reached as 127.0.0.1 and as localhost, and only the second name is
    another site. A fake page cannot prove this one - what is being graded is
    what the browser reports about an element it really resolved.
    """

    @classmethod
    def setUpClass(cls) -> None:
        import http.server
        import threading

        cls.routes: Dict[str, Any] = {}
        cls.servers: List[Any] = []
        ports: List[int] = []

        def serve() -> Any:
            class Handler(http.server.BaseHTTPRequestHandler):
                def do_GET(self) -> None:  # noqa: N802 - http.server's spelling
                    path = self.path.split("?")[0]
                    status, body = cls.routes.get(path, (404, "not found"))
                    payload = body.encode()
                    self.send_response(status)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)

                def log_message(self, *args: Any) -> None:
                    return None

            return Handler

        for _ in range(2):
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), serve())
            threading.Thread(target=server.serve_forever, daemon=True).start()
            cls.servers.append(server)
            ports.append(server.server_address[1])

        cls.site = f"http://127.0.0.1:{ports[0]}"
        cls.other = f"http://localhost:{ports[1]}"
        cls.routes.update({
            "/": (200, f"""<!doctype html><html><body>
                <form role="search" action="/search"><input id="q" name="q" type="search"></form>
                <form action="{cls.other}/search"><input id="q2" name="q2" type="search"></form>
                <input id="comment" type="text">
                <a id="next" href="/page2">next</a>
                <a id="offsite" href="{cls.other}/">somewhere else</a>
                <a id="js" href="javascript:void(0)">script</a>
                <button id="plain">Continue</button>
                <button id="more">Load more</button>
                <button id="cart">Add to cart</button>
                <button id="disguised" aria-label="Close">Place order</button>
                <div role="tablist"><button id="tab">Reviews</button></div>
                <div role="search"><input id="newsletter" type="text"></div>
                </body></html>"""),
            "/page2": (200, "<!doctype html><html><body><p id=done>done</p></body></html>"),
            "/search": (200, "<!doctype html><html><body><p id=results>results</p></body></html>"),
        })

    @classmethod
    def tearDownClass(cls) -> None:
        for server in cls.servers:
            server.shutdown()
            server.server_close()

    async def open_operator(self) -> Any:
        import shutil
        import tempfile

        from core.browser.driver import PlaywrightBrowserDriver
        from core.browser.policy import BrowserPolicy

        download_dir = tempfile.mkdtemp(prefix="scope-")
        self.addCleanup(shutil.rmtree, download_dir, True)
        config = BrowserConfig(allow_local_test_urls=True, viewport=(1000, 800))
        session = await PlaywrightBrowserDriver.launch(config)
        self.addAsyncCleanup(session.close)
        operator = BrowserOperator(session, config=config, policy=BrowserPolicy(),
                                   guardrail=UrlGuardrail(allow_local_test_urls=True),
                                   download_dir=download_dir)
        operator.policy.set_scope(self.site + "/")
        return operator

    async def test_the_table_line_by_line(self):
        from core.browser.policy import ApprovalRequiredError, GUARDED, SAFE

        operator = await self.open_operator()
        page = await operator.page()
        await operator.navigate(self.site + "/")

        # reading: following the site's own link is free, and it goes there
        self.assertEqual((await operator.click(selector="#next"))["risk"], GUARDED)
        self.assertEqual(str(page.url), self.site + "/page2")
        await operator.navigate(self.site + "/")

        # searching: the site's own box is free, and it lands inside the site
        self.assertEqual((await operator.search_site("Bristol", selector="#q"))["risk"], SAFE)
        self.assertIn("/search?q=Bristol", str(page.url))
        await operator.navigate(self.site + "/")

        # leaving the site asks, by link and by address
        with self.assertRaises(ApprovalRequiredError):
            await operator.click(selector="#offsite")
        with self.assertRaises(ApprovalRequiredError):
            await operator.navigate(self.other + "/")

        # a search whose form posts to another site is a search that leaves
        with self.assertRaises(ApprovalRequiredError):
            await operator.search_site("Bristol", selector="#q2")

        # a box that is not a search box is not a search
        with self.assertRaises(ApprovalRequiredError):
            await operator.search_site("hello", selector="#comment")

        # typing and Enter is still the gated gesture, in the site's own box
        with self.assertRaises(ApprovalRequiredError):
            await operator.type_text("hello", selector="#q", press_enter=True)

        # a link that is not a link still asks
        with self.assertRaises(ApprovalRequiredError):
            await operator.click(selector="#js")
        # a control that is not a link asks unless its own words are reading words
        with self.assertRaises(ApprovalRequiredError):
            await operator.click(selector="#plain")          # "Continue"
        with self.assertRaises(ApprovalRequiredError):
            await operator.click(selector="#cart")           # "Add to cart"
        # the visible word is the one graded: aria-label="Close" on a button that
        # reads "Place order" does not make it a dismiss
        with self.assertRaises(ApprovalRequiredError):
            await operator.click(selector="#disguised")
        self.assertEqual((await operator.click(selector="#more"))["risk"], GUARDED)  # "Load more"
        # a tab shows another part of the same page
        self.assertEqual((await operator.click(selector="#tab"))["risk"], GUARDED)
        # a search landmark does not make an arbitrary input a search box
        with self.assertRaises(ApprovalRequiredError):
            await operator.search_site("hi", selector="#newsletter")


class _OneToolRouter:
    """A planner that makes the calls it was given, then answers."""

    def __init__(self, calls: List[Dict[str, Any]]) -> None:
        self.calls = list(calls)

    def require_provider(self) -> None:
        return None

    async def aplan_tool_call(self, **kwargs: Any) -> Dict[str, Any]:
        if self.calls:
            return self.calls.pop(0)
        return {"type": "final", "content": "The suite is green."}


class _Manager:
    """The launch seam: one session, counted."""

    def __init__(self, session: Any) -> None:
        self._session = session
        self.opened = 0

    async def session(self) -> Any:
        self.opened += 1
        return self._session

    async def close(self) -> None:
        return None


class TestTheScopeResetsThroughTheOrchestrator(unittest.TestCase):
    """The reset has to run, not only exist.

    Two goals in one session about two different sites, driven through
    ``run_goal`` - the path the daemon and the console both take. A test that
    calls ``begin_run`` itself proves the mechanism and not the wiring, which is
    exactly the defect this replaces: the session id does not change between two
    goals in a chat, so a reset keyed to it never happened.
    """

    def build(self):
        import tempfile
        from pathlib import Path

        from config.settings import Settings
        from core.memory_engine import MemoryEngine
        from core.orchestrator import SovereignOrchestrator
        from core.approval import AllowAllGate
        from core.browser.operator import BrowserConfig, BrowserOperator, UrlGuardrail
        from core.browser.policy import BrowserPolicy
        from tests.test_phase4b import FakePage, FakeSession
        from tools.browser_tool import BrowserTool

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = Settings(data_dir=Path(tmp.name))
        settings.ensure_dirs()
        page = FakePage()
        # A real operator over a fake page: the policy that grades the navigation
        # is the real one, so "asks" here is the product's answer.
        # Two loopback host names, because the scope is a host and nothing is
        # fetched: the fake page answers whatever it is asked.
        operator = BrowserOperator(
            FakeSession(page), config=BrowserConfig(allow_local_test_urls=True),
            policy=BrowserPolicy(gate=AllowAllGate()),
            guardrail=UrlGuardrail(allow_local_test_urls=True),
            download_dir=Path(tmp.name),
        )
        manager = _Manager(FakeSession(page))
        browser = BrowserTool(
            settings,
            manager_factory=lambda: manager,
            operator_factory=lambda s, session, redactor: operator,
        )
        self.addCleanup(browser.close)
        memory = MemoryEngine(Path(tmp.name) / "memory.db")
        self.addCleanup(memory.close)
        router = _OneToolRouter([
            {"type": "tool_call", "tool": "browser",
             "arguments": {"action": "open", "url": "http://127.0.0.1:9/start"}},
            {"type": "final", "content": "The suite is green."},
            {"type": "tool_call", "tool": "browser",
             "arguments": {"action": "open", "url": "http://localhost:9/start"}},
            {"type": "final", "content": "The suite is green."},
            # A third goal: its own site first (free), then somewhere else (asks).
            {"type": "tool_call", "tool": "browser",
             "arguments": {"action": "open", "url": "http://localhost:9/again"}},
            {"type": "tool_call", "tool": "browser",
             "arguments": {"action": "open", "url": "http://127.0.0.1:9/back"}},
            {"type": "final", "content": "The suite is green."},
        ])
        orchestrator = SovereignOrchestrator(settings=settings, router=router, memory=memory,
                                             session_id="chat-1", browser=browser)
        return orchestrator, browser

    def test_each_goal_names_its_own_site_and_leaving_it_still_asks(self):
        orchestrator, browser = self.build()
        first = asyncio.run(orchestrator.run_goal("read site a"))
        self.assertTrue(first["ok"], first)
        self.assertEqual(browser.scope, "http://127.0.0.1:9/start")

        # The second goal in the same chat names its own site, and that is free:
        # the first site of *this* run is the site this run is about. With the
        # reset keyed to the session id it never ran, so this navigation asked and
        # every later one on the new site asked for the life of the process.
        second = asyncio.run(orchestrator.run_goal("read site b"))
        self.assertTrue(second["ok"], second)
        self.assertEqual(browser.scope, "http://localhost:9/start")

        # And the run's own scope still bites: going back to the first site is a
        # departure and asks.
        third = asyncio.run(orchestrator.run_goal("back to site a"))
        steps = third.get("steps") or []
        self.assertTrue(steps, third)
        self.assertEqual(steps[-1].get("status"), "awaiting_approval",
                         "leaving the site this run named was free")
        self.assertEqual(browser.scope, "http://localhost:9/again")
