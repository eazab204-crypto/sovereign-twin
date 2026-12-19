"""Phase 5A-4: the five first-wave teams, held to what they claim.

Every test here is about honesty rather than features: a walk that is not proven
complete must not say it is, a missing engine must say so instead of inventing an
artefact, and a read must not become a write because a payload asked nicely.
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.agents.contract import AgentResult, SubAgentManifest
from core.agents.sandbox import AgentContext
from core.agents.teams.comms import CommsAgent
from core.agents.teams.engineering import EngineeringAgent
from core.agents.teams.gamedev_3d import GameDev3DAgent
from core.agents.teams.media import MediaAgent
from core.agents.teams.research import ResearchAgent
from core.secrets import SecretRedactor


def context(agent: Any, *, adapters: Optional[Dict[str, Any]] = None,
            stage_root: Any = None, workspace_root: Any = None) -> AgentContext:
    return AgentContext(agent.manifest, adapters=adapters or {}, stage_root=stage_root,
                        workspace_root=workspace_root, redactor=SecretRedactor({}))


class FakeBrowser:
    def __init__(self, payload: Dict[str, Any]) -> None:
        self.payload = payload

    def fetch(self, url: str, *, workflow_id: str = "") -> Dict[str, Any]:
        return {"ok": True, "result": dict(self.payload)}


class TestTheResearchTeam(unittest.TestCase):
    def run_agent(self, payload: Dict[str, Any]) -> AgentResult:
        return ResearchAgent().run(context(ResearchAgent(), adapters={"browser": FakeBrowser(payload)}),
                                   {"url": "https://example.test/a"})

    def test_a_page_is_reported_as_untrusted(self):
        result = self.run_agent({"summary": "a page", "pagination_status": "completed",
                                 "complete": True})
        self.assertTrue(result.untrusted)

    def test_a_proven_completion_is_reported_as_complete(self):
        result = self.run_agent({"summary": "a page", "pagination_status": "completed",
                                 "complete": True})
        self.assertTrue(result.output["complete"])

    def test_no_next_is_never_complete(self):
        for status in ("no_next", "next_selector_missing", "next_unusable", "unknown"):
            result = self.run_agent({"summary": "a page", "pagination_status": status,
                                     "complete": True})
            self.assertFalse(result.output["complete"],
                             f"{status} was reported as a complete walk")
            self.assertTrue(result.warnings, f"{status} came back without a warning")

    def test_the_operator_verdict_is_carried_verbatim(self):
        result = self.run_agent({"summary": "a page", "pagination_status": "max_pages",
                                 "complete": False})
        self.assertEqual(result.output["pagination_status"], "max_pages")
        self.assertFalse(result.output["complete"])

    def test_a_failed_fetch_is_a_failed_result_not_an_exception(self):
        class Broken:
            def fetch(self, url: str, *, workflow_id: str = "") -> Dict[str, Any]:
                raise RuntimeError("the page did not load")

        result = ResearchAgent().run(context(ResearchAgent(), adapters={"browser": Broken()}),
                                     {"url": "https://example.test/a"})
        self.assertEqual(result.status, "failed")
        self.assertIn("did not load", result.error)


class TestTheEngineeringTeam(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="5a-workspace-"))
        self.addCleanup(shutil.rmtree, str(self.root), True)
        (self.root / "pkg").mkdir()
        (self.root / "pkg" / "module.py").write_text("x = 1\n", encoding="utf-8")

    def test_without_a_workspace_root_it_is_unavailable(self):
        result = EngineeringAgent().run(context(EngineeringAgent()), {"action": "tree"})
        self.assertEqual(result.status, "unavailable")

    def test_a_tree_lists_what_is_there(self):
        result = EngineeringAgent().run(context(EngineeringAgent(), workspace_root=self.root),
                                        {"action": "tree"})
        self.assertIn("pkg/module.py", result.output["entries"])

    def test_a_read_inside_the_root_works(self):
        result = EngineeringAgent().run(context(EngineeringAgent(), workspace_root=self.root),
                                        {"action": "read", "path": "pkg/module.py"})
        self.assertIn("x = 1", result.output["content"])

    def test_a_read_outside_the_root_is_refused(self):
        result = EngineeringAgent().run(context(EngineeringAgent(), workspace_root=self.root),
                                        {"action": "read", "path": "../etc/passwd"})
        self.assertEqual(result.status, "failed")

    def test_a_plan_needs_no_root_and_writes_nothing(self):
        result = EngineeringAgent().run(context(EngineeringAgent()), {"action": "plan"})
        self.assertEqual(result.status, "completed")
        self.assertTrue(result.output["plan"])


class TestThe3DTeam(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="5a-stage-"))
        self.addCleanup(shutil.rmtree, str(self.root), True)

    def test_a_missing_engine_is_reported_as_unavailable(self):
        result = GameDev3DAgent().run(context(GameDev3DAgent(), stage_root=self.root),
                                      {"assets": [{"name": "chair", "triangles": 10}]})
        self.assertEqual(result.status, "unavailable")
        self.assertIn("no 3D engine", result.error)

    def test_validation_still_reports_problems_without_an_engine(self):
        result = GameDev3DAgent().run(context(GameDev3DAgent(), stage_root=self.root),
                                      {"assets": [{"name": "chair", "triangles": 10_000_000}]})
        self.assertFalse(result.output["valid"])
        self.assertTrue(any("budget" in problem for problem in result.output["problems"]))

    def test_a_bad_name_is_a_problem(self):
        result = GameDev3DAgent().run(context(GameDev3DAgent(), stage_root=self.root),
                                      {"assets": [{"name": "ch air!", "triangles": 10}]})
        self.assertFalse(result.output["valid"])

    def test_an_asset_outside_the_stage_root_is_a_problem(self):
        result = GameDev3DAgent().run(context(GameDev3DAgent(), stage_root=self.root),
                                      {"assets": [{"name": "chair", "triangles": 10,
                                                   "path": "../outside.fbx"}]})
        self.assertFalse(result.output["valid"])

    def test_an_asset_inside_the_root_is_hashed(self):
        (self.root / "chair.obj").write_bytes(b"o chair")
        result = GameDev3DAgent().run(context(GameDev3DAgent(), stage_root=self.root),
                                      {"assets": [{"name": "chair", "triangles": 10,
                                                   "path": "chair.obj"}]})
        self.assertEqual(len(result.output["assets"][0]["sha256"]), 64)


class TestTheMediaTeam(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="5a-media-"))
        self.addCleanup(shutil.rmtree, str(self.root), True)
        (self.root / "report.pdf").write_bytes(b"%PDF-1.4 data")

    def test_a_staged_file_gets_a_digest(self):
        result = MediaAgent().run(context(MediaAgent(), stage_root=self.root),
                                  {"path": "report.pdf"})
        self.assertEqual(result.status, "completed")
        self.assertEqual(len(result.output["sha256"]), 64)
        self.assertTrue(result.untrusted)

    def test_a_missing_file_is_a_failure(self):
        result = MediaAgent().run(context(MediaAgent(), stage_root=self.root),
                                  {"path": "nope.pdf"})
        self.assertEqual(result.status, "failed")

    def test_a_dangerous_extension_is_refused_by_the_existing_guard(self):
        (self.root / "setup.exe").write_bytes(b"MZ\x00\x00")
        result = MediaAgent().run(context(MediaAgent(), stage_root=self.root),
                                  {"path": "setup.exe"})
        self.assertEqual(result.status, "failed")

    def test_rendering_is_unavailable_rather_than_faked(self):
        result = MediaAgent().run(context(MediaAgent(), stage_root=self.root),
                                  {"path": "report.pdf", "render": True})
        self.assertEqual(result.status, "unavailable")
        self.assertIn("no rendering engine", result.error)


class TestTheCommsTeam(unittest.TestCase):
    class Github:
        def __init__(self) -> None:
            self.calls: List[str] = []

        def list_issues(self, **kwargs: Any) -> Dict[str, Any]:
            self.calls.append("list_issues")
            return {"issues": []}

        def post_github(self, target: str, **kwargs: Any) -> Dict[str, Any]:
            self.calls.append("post_github")
            return {"posted": target}

    def test_a_read_runs_and_is_marked_read_only(self):
        github = self.Github()
        result = CommsAgent().run(context(CommsAgent(), adapters={"github": github}),
                                  {"operation": "list_issues"})
        self.assertTrue(result.output["read_only"])
        self.assertEqual(github.calls, ["list_issues"])

    def test_a_write_is_marked_as_one(self):
        github = self.Github()
        result = CommsAgent().run(context(CommsAgent(), adapters={"github": github}),
                                  {"operation": "post_github", "target": "acme/repo"})
        self.assertFalse(result.output["read_only"])
        self.assertTrue(result.warnings)

    def test_a_missing_adapter_is_unavailable(self):
        result = CommsAgent().run(context(CommsAgent(), adapters={}),
                                  {"operation": "list_issues"})
        self.assertEqual(result.status, "unavailable")

    def test_a_connector_that_raises_is_a_failed_result(self):
        class Broken:
            def list_issues(self, **kwargs: Any) -> Dict[str, Any]:
                raise RuntimeError("the API said no")

        result = CommsAgent().run(context(CommsAgent(), adapters={"github": Broken()}),
                                  {"operation": "list_issues"})
        self.assertEqual(result.status, "failed")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
