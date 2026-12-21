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


class TestCommsInstallsWhenThereIsSomethingToTalkTo(BootCase):
    def system_with_github(self):
        self.system["tools"] = {"github": StubGithub()}
        return self.system

    def test_comms_installs_once_a_connector_client_exists(self):
        self.system_with_github()
        self.assertIn("comms", self.teams())

    def test_a_comms_dispatch_completes_through_the_wired_tool(self):
        import argparse

        self.system_with_github()
        args = argparse.Namespace(workspace_root=None, stage_root=None, education_root=None,
                                  office_root=None, marketing_root=None, business_root=None)
        cli.wire_teams(self.system, args, state_dir=self.root)
        tool = self.system["orchestrator"]._resolve_tool("dispatch_team")
        result = asyncio.run(tool.execute(
            action="run", team="comms", capability="comms_read",
            inputs={"operation": "list_github", "payload": {}}))
        self.assertIn(result["status"], ("completed", "needs_approval"), result.get("error"))
        if result["status"] == "completed":
            self.assertTrue(result["ok"])

