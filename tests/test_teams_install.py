"""Every team installs, and the ones that reach outward can be reached.

Before this, a team installed only when the operator passed its root as a flag,
nothing built the connectors, and comms could therefore never install at all. The
tests here are about the boot path, not about the plugins.
"""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

import main as cli
from config.settings import Settings

ROOTED = {"business", "education", "engineering", "gamedev_3d", "marketing",
          "marketing_handoff", "media", "office", "research"}


class StubGithub:
    """A connector client that answers without a network."""

    def __init__(self) -> None:
        self.calls = []

    def request(self, method, path, payload=None, **kwargs):
        self.calls.append((method, path))
        return {"result": {"ok": True, "items": []}}


class BootCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.settings = Settings(data_dir=self.root)
        self.settings.ensure_dirs()
        self.system = cli.build_system(self.settings)
        self.addCleanup(self.system["close"])
        self.addCleanup(self.system["memory"].close)

    def teams(self, **kwargs):
        return sorted(m.name for m in cli.discover_agents(self.system, **kwargs).manifests())


class TestTheBootPathInstallsThem(BootCase):
    def test_the_rooted_teams_install_with_no_flags_at_all(self):
        self.assertEqual(set(self.teams()), ROOTED)

    def test_each_teams_default_root_is_a_real_directory_under_the_workspace(self):
        for setting in ("stage_dir", "education_dir", "office_dir", "marketing_dir",
                        "business_dir"):
            path = Path(getattr(self.settings, setting))
            self.assertTrue(path.is_dir(), f"{setting} was not created")
            self.assertEqual(path.parent.name, "teams")

    def test_a_flag_still_overrides_the_default(self):
        chosen = self.root / "chosen-workspace"
        chosen.mkdir()
        registry = cli.discover_agents(self.system, workspace_root=str(chosen))
        self.assertIn("engineering", [m.name for m in registry.manifests()])

    def test_the_one_that_cannot_install_says_why(self):
        import argparse

        args = argparse.Namespace(workspace_root=None, stage_root=None, education_root=None,
                                  office_root=None, marketing_root=None, business_root=None)
        cli.wire_teams(self.system, args, state_dir=self.root)
        tool = self.system["orchestrator"]._resolve_tool("dispatch_team")
        listed = asyncio.run(tool.execute(action="list"))
        self.assertEqual(set(entry["team"] for entry in listed["teams"]), ROOTED)
        self.assertIn("comms", listed["not_installed"])
        self.assertIn("connector", listed["not_installed"]["comms"])
        self.assertNotIn("research", listed["not_installed"],
                         "research reads pages through a client that now exists")


class FakeTelegram:
    """The Bot API, with nothing leaving the machine."""

    def __init__(self) -> None:
        self.sent = []

    def send_message(self, chat_id, text):
        self.sent.append(text)
        return {"ok": True}


class TestTheConnectorsTheTeamsNeedAreBuilt(BootCase):
    def test_the_boot_path_builds_the_connector_clients(self):
        settings = Settings(data_dir=self.root, github_token="ghp_a_token_that_is_never_used")
        settings.ensure_dirs()
        system = cli.build_system(settings)
        self.addCleanup(system["close"])
        self.addCleanup(system["memory"].close)
        self.assertIn("github", system["tools"],
                      "build_system built no connector, so the teams that reach outward "
                      "had nothing to register against")
        self.assertEqual(system["tool_errors"], [])

    def test_check_reports_the_connectors_and_the_browser(self):
        import contextlib
        import io

        settings = Settings(data_dir=self.root / "check",
                            github_token="ghp_a_token_that_is_never_used")
        settings.ensure_dirs()
        system = cli.build_system(settings)
        self.addCleanup(system["close"])
        self.addCleanup(system["memory"].close)
        self.addCleanup(system["tools"]["browser"].close)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.check_environment(system)
        printed = out.getvalue()
        self.assertIn("connectors", printed)
        self.assertIn("browser", printed)
        self.assertIn("not launched", printed)
        self.assertIn("github", printed)
        self.assertFalse(system["tools"]["browser"].launched,
                         "--check started a browser")

    def test_a_connector_that_will_not_build_is_recorded_and_boot_continues(self):
        from tools import github_connector

        def explode(*args, **kwargs):
            raise RuntimeError("token rejected at construction")

        original = github_connector.GitHubConnectorTool
        github_connector.GitHubConnectorTool = explode
        self.addCleanup(setattr, github_connector, "GitHubConnectorTool", original)
        settings = Settings(data_dir=self.root / "broken", github_token="ghp_nope")
        settings.ensure_dirs()
        system = cli.build_system(settings)
        self.addCleanup(system["close"])
        self.addCleanup(system["memory"].close)
        self.assertNotIn("github", system["tools"])
        self.assertEqual([entry["tool"] for entry in system["tool_errors"]], ["github"])
        self.assertIn("token rejected", system["tool_errors"][0]["error"])
        lines = cli.describe_tools(system)
        self.assertIn("connector failed to build", lines, "--check did not say it out loud")


class TestCommsInstallsWhenThereIsSomethingToTalkTo(BootCase):
    def system_with_github(self):
        """Boot with a token set, so build_system builds a github client itself."""
        settings = Settings(data_dir=self.root / "with-token",
                            github_token="ghp_a_token_that_is_never_used")
        settings.ensure_dirs()
        system = cli.build_system(settings)
        self.addCleanup(system["close"])
        self.addCleanup(system["memory"].close)
        return system

    def test_comms_installs_from_the_boot_path_when_a_client_exists(self):
        system = self.system_with_github()
        names = sorted(m.name for m in cli.discover_agents(system).manifests())
        self.assertIn("comms", names,
                      "comms still could not install with a connector client present")

    def test_a_comms_dispatch_completes_after_the_owner_taps_approve(self):
        import argparse

        from core.approval import DurableApprovalGate
        from core.connectors import TelegramOwnerApprovalChannel

        system = self.system_with_github()
        # The client's own transport is the only thing replaced: a dispatch that
        # reached api.github.com is not a test. Everything else - the team, the
        # bridge, the tool, the approval gate - is the product's own.
        system["tools"]["github"] = StubGithub()
        gate = DurableApprovalGate(self.root / "saga.db")
        self.addCleanup(gate.close)
        channel = TelegramOwnerApprovalChannel(
            FakeTelegram(), owner_chat_id=7, owner_user_id=7, gate=gate,
            memory=system["memory"], state_path=self.root / "approvals.json")
        args = argparse.Namespace(workspace_root=None, stage_root=None, education_root=None,
                                  office_root=None, marketing_root=None, business_root=None)
        cli.wire_teams(system, args, channel=channel, state_dir=self.root)
        tool = system["orchestrator"]._resolve_tool("dispatch_team")
        listed = asyncio.run(tool.execute(action="list"))
        self.assertIn("comms", {entry["team"] for entry in listed["teams"]})
        self.assertNotIn("comms", listed["not_installed"])
        first = asyncio.run(tool.execute(
            action="run", team="comms", capability="comms_read",
            inputs={"operation": "list_issues",
                    "payload": {"path": "/repos/o/r/issues"}}))
        self.assertEqual(first["status"], "needs_approval", first.get("error"))
        self.assertTrue(first.get("reference"), "the tool never asked the owner")
        channel = tool.channel
        channel.api = FakeTelegram()
        self.assertTrue(channel.handle_update({
            "callback_query": {"data": f"approve:{first['reference']}",
                               "from": {"id": 7}, "chat": {"id": 7}}}))
        second = asyncio.run(tool.execute(
            action="run", team="comms", capability="comms_read",
            inputs={"operation": "list_issues",
                    "payload": {"path": "/repos/o/r/issues"}}))
        self.assertEqual(second["status"], "completed", second.get("error"))
        self.assertTrue(second["ok"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()


class FakeOperator:
    """An operator that answers without a browser: only the calls are counted."""

    def __init__(self) -> None:
        self.navigations = []

    async def navigate(self, url):
        self.navigations.append(url)
        return {"ok": True, "action": "navigate", "url": url}

    async def page(self):
        return self

    async def evaluate(self, expression):
        return "a page that was read"

    async def observe(self, include_screenshot=True, full_page=False):
        return {"ok": True, "action": "observe", "text": "a page that was read"}


class FakeManager:
    def __init__(self) -> None:
        self.opened = 0
        self.closed = 0
        self.last_operator = FakeOperator()

    async def session(self):
        self.opened += 1
        return self.last_operator

    async def close(self):
        self.closed += 1


class TestTheBrowserLaunchesOnlyWhenUsed(unittest.TestCase):
    def setUp(self) -> None:
        from tools.browser_tool import BrowserTool

        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.settings = Settings(data_dir=self.root)
        self.settings.ensure_dirs()
        self.BrowserTool = BrowserTool

    def test_the_boot_path_has_a_browser_client_and_starts_nothing(self):
        system = cli.build_system(self.settings)
        self.addCleanup(system["close"])
        self.addCleanup(system["memory"].close)
        self.addCleanup(system["tools"]["browser"].close)
        browser = system["tools"]["browser"]
        self.assertFalse(browser.launched, "boot launched a browser nobody asked for")
        self.assertIsNone(browser.unavailable)
        self.assertIn("not launched", cli.describe_tools(system),
                      "--check did not say the browser was idle")

    def test_the_first_use_opens_one_session_and_the_next_reuses_it(self):
        manager = FakeManager()
        tool = self.BrowserTool(
            self.settings, manager_factory=lambda: manager,
            operator_factory=lambda settings, session, redactor: manager.last_operator)
        self.addCleanup(tool.close)
        tool.fetch("https://example.test/a")
        tool.fetch("https://example.test/b")
        self.assertEqual(manager.opened, 1, "a second call started a second browser")
        self.assertEqual(manager.last_operator.navigations,
                         ["https://example.test/a", "https://example.test/b"])

    def test_constructing_the_client_opens_no_session(self):
        calls = []

        def factory():
            calls.append(1)
            raise AssertionError("constructing the client opened a browser")

        tool = self.BrowserTool(self.settings, manager_factory=factory)
        self.addCleanup(tool.close)
        self.assertEqual(calls, [], "the client touched the browser at construction")
        self.assertFalse(tool.launched)

    def test_closing_a_browser_that_never_launched_starts_nothing(self):
        manager = FakeManager()
        tool = self.BrowserTool(self.settings, manager_factory=lambda: manager)
        tool.close()
        tool.close()
        self.assertEqual(manager.opened, 0)
        self.assertEqual(manager.closed, 0)
        self.assertIn("closed", tool.describe())

    def test_a_browser_that_will_not_launch_is_a_recorded_reason(self):
        from tools.browser_tool import BrowserUnavailable

        def explode():
            raise RuntimeError("no browser binary here")

        tool = self.BrowserTool(self.settings, manager_factory=explode)
        self.addCleanup(tool.close)
        with self.assertRaises(BrowserUnavailable):
            tool.fetch("https://example.test/a")
        self.assertIn("no browser binary here", tool.unavailable or "")
        self.assertIn("unavailable", tool.describe(),
                      "the reason never reached the operator")

    def test_a_failing_browser_reaches_the_planner_as_a_failure_with_the_reason(self):
        import argparse

        system = cli.build_system(self.settings)
        self.addCleanup(system["close"])
        self.addCleanup(system["memory"].close)
        system["tools"]["browser"].close()
        system["tools"]["browser"] = self.BrowserTool(
            self.settings, manager_factory=lambda: (_ for _ in ()).throw(
                RuntimeError("no browser binary here")))
        args = argparse.Namespace(workspace_root=None, stage_root=None, education_root=None,
                                  office_root=None, marketing_root=None, business_root=None)
        cli.wire_teams(system, args, state_dir=self.root)
        tool = system["orchestrator"]._resolve_tool("dispatch_team")
        result = asyncio.run(tool.execute(action="run", team="research",
                                          capability="fetch_page",
                                          inputs={"url": "https://example.test/a"}))
        self.assertEqual(result["status"], "failed", result)
        self.assertFalse(result["ok"], "a dispatch with no browser claimed it worked")
        self.assertIn("no browser binary here", str(result.get("error") or ""))


class TestResearchReadsARealPage(BootCase):
    """A page, served from this machine, read through the product path."""

    def serve(self, html: str):
        import http.server
        import threading

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = html.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}/"

    def test_a_dispatch_through_the_product_path_reads_the_page(self):
        import argparse
        import importlib.util

        if importlib.util.find_spec("playwright") is None:
            self.skipTest("Playwright is not installed here; the recorded-reason test "
                          "covers the no-browser path")

        settings = Settings(data_dir=self.root / "page",
                            browser_allow_local_test_urls=True)
        settings.ensure_dirs()
        system = cli.build_system(settings)
        self.addCleanup(system["close"])
        self.addCleanup(system["memory"].close)
        self.addCleanup(system["tools"]["browser"].close)
        url = self.serve("<html><head><title>The fixture page</title></head>"
                         "<body><h1>nothing but a heading</h1></body></html>")
        args = argparse.Namespace(workspace_root=None, stage_root=None, education_root=None,
                                  office_root=None, marketing_root=None, business_root=None)
        cli.wire_teams(system, args, state_dir=self.root / "page-state")
        tool = system["orchestrator"]._resolve_tool("dispatch_team")
        self.assertIn("research", {entry["team"] for entry in
                                   asyncio.run(tool.execute(action="list"))["teams"]})
        result = asyncio.run(tool.execute(action="run", team="research",
                                          capability="fetch_page",
                                          inputs={"url": url}))
        self.assertEqual(result["status"], "completed", result.get("error"))
        output = result["output"]
        self.assertEqual(output["url"], url)
        self.assertIn("nothing but a heading", output["summary"],
                      "the browser did not actually read the page")
        self.assertFalse(output["complete"],
                         "a single page claimed a completed walk")
        self.assertEqual(output["pagination_status"], "single_page")


class TestTheDispatchedRootIsTheInstalledRoot(BootCase):
    """The reviewer's blocker: a team installed against a root it was not handed."""

    def wire(self):
        import argparse

        from core.approval import DurableApprovalGate
        from core.connectors import TelegramOwnerApprovalChannel

        system = cli.build_system(self.settings)
        self.addCleanup(system["close"])
        self.addCleanup(system["memory"].close)
        self.addCleanup(system["tools"]["browser"].close)
        gate = DurableApprovalGate(self.root / "saga.db")
        self.addCleanup(gate.close)
        channel = TelegramOwnerApprovalChannel(
            FakeTelegram(), owner_chat_id=7, owner_user_id=7, gate=gate,
            memory=system["memory"], state_path=self.root / "approvals.json")
        args = argparse.Namespace(workspace_root=None, stage_root=None, education_root=None,
                                  office_root=None, marketing_root=None, business_root=None)
        cli.wire_teams(system, args, channel=channel, state_dir=self.root)
        return system, system["orchestrator"]._resolve_tool("dispatch_team")

    def approve(self, tool, first):
        channel = tool.channel
        channel.api = FakeTelegram()
        return channel.handle_update({
            "callback_query": {"data": f"approve:{first['reference']}",
                               "from": {"id": 7}, "chat": {"id": 7}}})

    def test_the_tool_is_handed_the_roots_the_teams_were_installed_against(self):
        system, tool = self.wire()
        self.assertEqual(tool.roots["workspace"], self.settings.workspace_dir)
        self.assertEqual(tool.roots["stage"], self.settings.stage_dir)
        for team in ("education", "office", "marketing", "business"):
            self.assertEqual(tool.roots["extra"][team],
                             getattr(self.settings, f"{team}_dir"))

    def test_engineering_runs_with_no_flags_because_its_root_is_now_handed_over(self):
        system, tool = self.wire()
        first = asyncio.run(tool.execute(action="run", team="engineering",
                                         capability="code_inspect",
                                         inputs={"action": "tree"}))
        self.assertEqual(first["status"], "needs_approval", first.get("error"))
        self.approve(tool, first)
        second = asyncio.run(tool.execute(action="run", team="engineering",
                                          capability="code_inspect",
                                          inputs={"action": "tree"}))
        self.assertEqual(second["status"], "completed", second.get("error"))
        self.assertNotIn("no workspace_root", str(second.get("error") or ""))

    def test_office_reads_a_file_from_its_own_default_directory(self):
        system, tool = self.wire()
        office = Path(self.settings.office_dir)
        target = office / "note.txt"
        target.write_text("a line from the office root", encoding="utf-8")
        first = asyncio.run(tool.execute(action="run", team="office",
                                         capability="doc_inspect",
                                         inputs={"action": "doc_inspect",
                                                 "source_path": "note.txt"}))
        self.assertEqual(first["status"], "needs_approval", first.get("error"))
        self.approve(tool, first)
        second = asyncio.run(tool.execute(action="run", team="office",
                                          capability="doc_inspect",
                                          inputs={"action": "doc_inspect",
                                                  "source_path": "note.txt"}))
        self.assertEqual(second["status"], "completed", second.get("error"))
        self.assertEqual(second["output"]["byte_size"],
                         len("a line from the office root"),
                         "the office team did not read the file in its own root")

    def test_media_stages_a_file_because_a_delivery_client_now_exists(self):
        system, tool = self.wire()
        target = Path(self.settings.stage_dir) / "artifact.txt"
        target.write_text("a staged artifact", encoding="utf-8")
        self.assertIn("delivery", tool.adapters or {},
                      "media declares a delivery adapter and none was built")
        first = asyncio.run(tool.execute(action="run", team="media",
                                         capability="deliver_artifact",
                                         inputs={"path": "artifact.txt", "stage": True}))
        self.assertEqual(first["status"], "needs_approval", first.get("error"))
        self.approve(tool, first)
        second = asyncio.run(tool.execute(action="run", team="media",
                                          capability="deliver_artifact",
                                          inputs={"path": "artifact.txt", "stage": True}))
        self.assertEqual(second["status"], "completed", second.get("error"))
        self.assertTrue(second["output"]["staged"],
                        "staging was asked for and nothing was staged")
