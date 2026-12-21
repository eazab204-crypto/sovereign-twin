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
          "marketing_handoff", "media", "office"}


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

    def test_the_two_that_cannot_install_say_why(self):
        import argparse

        args = argparse.Namespace(workspace_root=None, stage_root=None, education_root=None,
                                  office_root=None, marketing_root=None, business_root=None)
        cli.wire_teams(self.system, args, state_dir=self.root)
        tool = self.system["orchestrator"]._resolve_tool("dispatch_team")
        listed = asyncio.run(tool.execute(action="list"))
        self.assertEqual(set(entry["team"] for entry in listed["teams"]), ROOTED)
        self.assertIn("comms", listed["not_installed"])
        self.assertIn("connector", listed["not_installed"]["comms"])
        self.assertIn("research", listed["not_installed"])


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
        self.addCleanup(system["memory"].close)
        self.assertIn("github", system["tools"],
                      "build_system built no connector, so the teams that reach outward "
                      "had nothing to register against")
        self.assertEqual(system["tool_errors"], [])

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
