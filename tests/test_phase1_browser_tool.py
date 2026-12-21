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
        self.assertIn("approval_token", result["hint"])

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
