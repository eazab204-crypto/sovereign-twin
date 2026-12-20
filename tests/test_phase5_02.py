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

from core.agents.contract import (AgentResult, SubAgentManifest, validate_output,
                                  validate_payload)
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


    def test_a_url_outside_the_declared_domains_is_refused_before_the_browser_is_asked(self):
        from core.agents.sandbox import AgentContext

        class Browser:
            def __init__(self) -> None:
                self.calls: List[str] = []

            def fetch(self, url: str, workflow_id: str = "") -> Dict[str, Any]:
                self.calls.append(url)
                return {"result": {}}

        browser = Browser()
        allowed = _manifest(allowed_domains=("example.test",),
                            allowed_adapters=("browser",))
        result = ResearchAgent().run(
            AgentContext(allowed, adapters={"browser": browser}),
            {"url": "https://elsewhere.test/x"})
        self.assertEqual(result.status, "failed")
        self.assertIn("example.test", result.error)
        self.assertEqual(browser.calls, [], "the browser was asked for a domain the manifest denies")


    def test_only_http_and_https_on_an_allowed_host_are_fetched(self):
        from core.agents.sandbox import AgentContext

        class Browser:
            def __init__(self) -> None:
                self.calls: List[str] = []

            def fetch(self, url: str, workflow_id: str = "") -> Dict[str, Any]:
                self.calls.append(url)
                return {"result": {"summary": "s", "pagination_status": "completed",
                                   "complete": True}}

        allowed = _manifest(allowed_domains=("example.test",), allowed_adapters=("browser",))
        refused = ["file://example.test/etc/passwd",
                   "javascript://example.test/%0aalert(1)",
                   "https://notexample.test/",
                   "https://example.test@evil.test/"]
        for url in refused:
            browser = Browser()
            result = ResearchAgent().run(AgentContext(allowed, adapters={"browser": browser}),
                                         {"url": url})
            self.assertEqual(result.status, "failed", url)
            self.assertEqual(browser.calls, [], url)

        # A trailing dot is the same host to DNS.
        browser = Browser()
        result = ResearchAgent().run(AgentContext(allowed, adapters={"browser": browser}),
                                     {"url": "https://example.test./x"})
        self.assertEqual(result.status, "completed")
        self.assertEqual(browser.calls, ["https://example.test./x"])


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

    def test_an_explicit_zero_budget_lists_nothing(self):
        # ``or DEFAULT_ENTRIES`` turned 0 into 200: a caller who asked for no
        # entries got a listing anyway.
        result = EngineeringAgent().run(context(EngineeringAgent(), workspace_root=self.root),
                                        {"action": "tree", "max_entries": 0})
        self.assertEqual(result.output["entries"], [])

    def test_a_boolean_entry_budget_is_refused(self):
        result = EngineeringAgent().run(context(EngineeringAgent(), workspace_root=self.root),
                                        {"action": "tree", "max_entries": True})
        self.assertEqual(result.status, "failed")

    def test_a_negative_entry_budget_is_refused(self):
        result = EngineeringAgent().run(context(EngineeringAgent(), workspace_root=self.root),
                                        {"action": "tree", "max_entries": -1})
        self.assertEqual(result.status, "failed")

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


    def test_a_boolean_or_negative_budget_is_refused(self):
        for inputs in ({"assets": [], "max_triangles": True},
                       {"assets": [], "max_lod": False},
                       {"assets": [], "max_lod": -1}):
            result = GameDev3DAgent().run(context(GameDev3DAgent()), inputs)
            self.assertEqual(result.status, "failed", inputs)

    def test_a_negative_triangle_budget_is_refused(self):
        result = GameDev3DAgent().run(context(GameDev3DAgent()),
                                      {"assets": [], "max_triangles": -1})
        self.assertEqual(result.status, "failed")

    def test_a_boolean_triangle_count_is_not_written_as_one(self):
        result = GameDev3DAgent().run(context(GameDev3DAgent()),
                                      {"assets": [{"name": "a.glb", "triangles": True}]})
        self.assertTrue(result.output.get("assets"))
        self.assertEqual(result.output["assets"][0]["triangles"], 0)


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

    def test_an_explicit_zero_byte_cap_refuses_the_file(self):
        result = MediaAgent().run(context(MediaAgent(), stage_root=self.root),
                                  {"path": "report.pdf", "max_bytes": 0})
        self.assertEqual(result.status, "failed")

    def test_a_file_is_only_staged_when_staging_was_asked_for(self):
        class Delivery:
            def __init__(self) -> None:
                self.staged: List[str] = []

            def stage(self, path: str) -> Dict[str, Any]:
                self.staged.append(path)
                return {"path": "/delivered/report.pdf"}

        delivery = Delivery()
        result = MediaAgent().run(
            context(MediaAgent(), stage_root=self.root, adapters={"delivery": delivery}),
            {"path": "report.pdf"})
        self.assertEqual(result.status, "completed")
        self.assertEqual(delivery.staged, [],
                         "the file was written into the delivery root without being asked")

    def test_staging_asked_for_with_an_adapter_that_cannot_stage_is_unavailable(self):
        class Delivery:
            pass

        result = MediaAgent().run(
            context(MediaAgent(), stage_root=self.root, adapters={"delivery": Delivery()}),
            {"path": "report.pdf", "stage": True})
        self.assertEqual(result.status, "unavailable")
        self.assertIn("stage", result.error)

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


    def test_an_absolute_path_is_refused_and_recorded(self):
        from core.agents.sandbox import AgentContext

        class Audit:
            def __init__(self) -> None:
                self.events: List[Dict[str, Any]] = []

            def append(self, event: str, **fields: Any) -> None:
                self.events.append({"event": event, **fields})

        root = Path(tempfile.mkdtemp(prefix="5a-abs-"))
        self.addCleanup(shutil.rmtree, str(root), True)
        audit = Audit()
        ctx = AgentContext(MediaAgent().manifest, stage_root=root, audit=audit)
        with self.assertRaises(Exception):
            ctx.path("/etc/passwd", root="stage")
        self.assertIn("subagent_path_denied", [e["event"] for e in audit.events])


class TestTheCommsTeam(unittest.TestCase):
    class Github:
        """The shape GitHubAdapter actually has: request(method, path, payload)."""

        def __init__(self) -> None:
            self.calls: List[Any] = []

        def request(self, method: str, path: str, payload: Any = None) -> Dict[str, Any]:
            self.calls.append((method, path, payload))
            return {"ok": True}

    def test_a_read_runs_and_is_marked_read_only(self):
        github = self.Github()
        result = CommsAgent().run(context(CommsAgent(), adapters={"github": github}),
                                  {"operation": "list_issues",
                                   "payload": {"path": "/repos/acme/repo/issues"}})
        self.assertTrue(result.output["read_only"])
        self.assertEqual(github.calls, [("GET", "/repos/acme/repo/issues", None)])

    def test_a_write_is_marked_as_one(self):
        github = self.Github()
        result = CommsAgent().run(context(CommsAgent(), adapters={"github": github}),
                                  {"operation": "post_github", "target": "acme/repo",
                                   "payload": {"path": "/repos/acme/repo/issues",
                                               "payload": {"title": "hi"}}})
        self.assertFalse(result.output["read_only"])
        self.assertTrue(result.warnings)
        self.assertEqual(github.calls, [("POST", "/repos/acme/repo/issues", {"title": "hi"})])

    def test_a_write_without_the_path_the_adapter_needs_is_refused(self):
        result = CommsAgent().run(context(CommsAgent(), adapters={"github": self.Github()}),
                                  {"operation": "post_github", "target": "acme/repo"})
        self.assertEqual(result.status, "failed")
        self.assertIn("path", result.error)

    def test_a_bridge_dispatch_under_the_wrong_capability_is_refused(self):
        from core.agents.orchestrator import SubAgentBridge
        from core.agents.registry import SubAgentRegistry

        class Github:
            def __init__(self) -> None:
                self.calls: List[Any] = []

            def request(self, method: str, path: str, payload: Any = None) -> Dict[str, Any]:
                self.calls.append((method, path))
                return {"ok": True}

        class Audit:
            def append(self, event: str, **fields: Any) -> None:
                return None

        class Runtime:
            audit = Audit()

        github = Github()
        registry = SubAgentRegistry()
        registry.register(CommsAgent())
        # The approval is real and is for this exact mislabelled action: the plugin
        # still refuses it, because the operation belongs to another capability.
        import tempfile

        from core.agents.orchestrator import approval_binding
        from core.approval import DurableApprovalGate

        root = Path(tempfile.mkdtemp(prefix="5a-cap-"))
        self.addCleanup(shutil.rmtree, str(root), True)
        gate = DurableApprovalGate(root / "gate.db")
        self.addCleanup(gate.close)
        labelled = {"operation": "post_github", "target": "acme/repo",
                    "payload": {"path": "/repos/acme/repo/issues"}}
        token = str(gate.issue(approval_binding(CommsAgent().manifest, "comms_read",
                                                labelled)).token)
        self.assertTrue(gate.grant(token))
        bridge = SubAgentBridge(registry=registry, runtime=Runtime(),
                                redactor=SecretRedactor({}), gate=gate)
        result = bridge.run("comms_read",
                            {"operation": "post_github", "target": "acme/repo",
                             "payload": {"path": "/repos/acme/repo/issues"}},
                            agent="comms", adapters={"github": github})
        self.assertEqual(result.status, "failed")
        self.assertIn("post_github", result.error)
        self.assertEqual(github.calls, [], "a write ran under a read's capability")

    def test_a_plugin_run_under_the_wrong_capability_is_refused(self):
        from core.agents.sandbox import AgentContext

        class Github:
            def __init__(self) -> None:
                self.calls: List[Any] = []

            def request(self, method: str, path: str, payload: Any = None) -> Dict[str, Any]:
                self.calls.append((method, path))
                return {"ok": True}

        github = Github()
        ctx = AgentContext(CommsAgent().manifest, adapters={"github": github},
                           capability="comms_read")
        result = CommsAgent().run(ctx, {"operation": "post_github", "target": "acme/repo",
                                        "payload": {"path": "/repos/acme/repo/issues"}})
        self.assertEqual(result.status, "failed")
        self.assertEqual(github.calls, [])

    def test_a_github_path_with_whitespace_around_it_is_refused(self):
        class Github:
            def __init__(self) -> None:
                self.calls: List[Any] = []

            def request(self, method: str, path: str, payload: Any = None) -> Dict[str, Any]:
                self.calls.append(path)
                return {"ok": True}

        for path in ("  /repos/acme/repo/issues", "/repos/acme/repo/issues\n", "   "):
            github = Github()
            result = CommsAgent().run(
                context(CommsAgent(), adapters={"github": github}),
                {"operation": "list_issues", "payload": {"path": path}})
            self.assertEqual(result.status, "failed", repr(path))
            self.assertEqual(github.calls, [], repr(path))

    def test_a_github_read_cannot_be_sent_as_a_write(self):
        class Github:
            def __init__(self) -> None:
                self.calls: List[Any] = []

            def request(self, method: str, path: str, payload: Any = None) -> Dict[str, Any]:
                self.calls.append((method, path))
                return {"ok": True}

        for operation, method in (("list_issues", "DELETE"), ("list_issues", "POST"),
                                  ("post_github", "DELETE")):
            github = Github()
            result = CommsAgent().run(
                context(CommsAgent(), adapters={"github": github}),
                {"operation": operation, "target": "acme/repo",
                 "payload": {"method": method, "path": "/repos/acme/repo/issues/1"}})
            self.assertEqual(result.status, "failed", f"{operation} accepted {method}")
            self.assertEqual(github.calls, [], f"{operation} sent {method} to the adapter")

    def test_a_credential_shaped_input_is_refused_before_the_plugin_runs(self):
        from core.agents.orchestrator import SubAgentBridge
        from core.agents.registry import SubAgentRegistry

        class Audit:
            def __init__(self) -> None:
                self.events: List[Dict[str, Any]] = []

            def append(self, event: str, **fields: Any) -> None:
                self.events.append({"event": event, **fields})

        class Runtime:
            audit = Audit()

        registry = SubAgentRegistry()
        registry.register(CommsAgent())
        bridge = SubAgentBridge(registry=registry, runtime=Runtime(),
                                redactor=SecretRedactor({}))
        with self.assertRaises(Exception) as caught:
            bridge.run("comms_read", {"operation": "list_issues", "api_key": "sk-live",
                                      "payload": {"path": "/repos/acme/repo/issues"}},
                       agent="comms", adapters={"github": object()})
        self.assertIn("credential", str(caught.exception))
        self.assertIn("subagent_contract_refused",
                      [event["event"] for event in Runtime.audit.events])

    def test_a_list_answer_is_a_result_not_an_empty_object(self):
        class Github:
            def request(self, method: str, path: str, payload: Any = None) -> Any:
                return [{"number": 1, "title": "an issue"}]

        result = CommsAgent().run(context(CommsAgent(), adapters={"github": Github()}),
                                  {"operation": "list_issues",
                                   "payload": {"path": "/repos/acme/repo/issues"}})
        # The old code turned anything that was not a dict into {}, which reported
        # an empty answer as if the service had said nothing.
        self.assertEqual(result.output["result"], {"items": [{"number": 1, "title": "an issue"}]})

    def test_a_missing_adapter_is_unavailable(self):
        result = CommsAgent().run(context(CommsAgent(), adapters={}),
                                  {"operation": "list_issues",
                                   "payload": {"path": "/repos/acme/repo/issues"}})
        self.assertEqual(result.status, "unavailable")

    def test_a_connector_that_raises_is_a_failed_result(self):
        class Broken:
            def request(self, method: str, path: str, payload: Any = None) -> Dict[str, Any]:
                raise RuntimeError("the API said no")

        result = CommsAgent().run(context(CommsAgent(), adapters={"github": Broken()}),
                                  {"operation": "list_issues",
                                   "payload": {"path": "/repos/acme/repo/issues"}})
        self.assertEqual(result.status, "failed")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()


class TestDiscoveryAndTheCLI(unittest.TestCase):
    """5-5: a plugin appears only when the thing it needs was given."""

    def setUp(self) -> None:
        import main as cli

        self.cli = cli
        self.stage = Path(tempfile.mkdtemp(prefix="5a-cli-stage-"))
        self.workspace = Path(tempfile.mkdtemp(prefix="5a-cli-ws-"))
        self.addCleanup(shutil.rmtree, str(self.stage), True)
        self.addCleanup(shutil.rmtree, str(self.workspace), True)

    def system(self, **tools: Any) -> Dict[str, Any]:
        return {"tools": tools, "redactor": SecretRedactor({})}

    def test_nothing_is_registered_without_a_root(self):
        registry = self.cli.discover_agents(self.system())
        self.assertEqual(registry.names(), [])

    def test_a_stage_root_registers_the_three_that_need_one(self):
        # A root alone is not enough for research: it needs a browser client too.
        alone = self.cli.discover_agents(self.system(), stage_root=self.stage)
        self.assertEqual(alone.names(), ["gamedev_3d", "media"])
        with_browser = self.cli.discover_agents(self.system(browser=object()),
                                                stage_root=self.stage)
        self.assertEqual(with_browser.names(), ["gamedev_3d", "media", "research"])

    def test_a_workspace_root_registers_engineering(self):
        registry = self.cli.discover_agents(self.system(), workspace_root=self.workspace)
        self.assertEqual(registry.names(), ["engineering"])

    def test_comms_appears_only_when_a_client_is_present(self):
        self.assertNotIn("comms", self.cli.discover_agents(self.system()).names())
        registry = self.cli.discover_agents(self.system(github=object()))
        self.assertIn("comms", registry.names())
        manifest = registry.get("comms").manifest
        self.assertEqual(tuple(manifest.allowed_adapters), ("github",))
        self.assertNotIn("send_email", manifest.capabilities)

    def test_the_cli_lists_what_is_registered(self):
        import contextlib
        import io

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = self.cli.agent_command(self.system(browser=object()), "list", [],
                                           _Args(stage_root=self.stage))
        self.assertEqual(code, 0)
        self.assertIn("research", buffer.getvalue())
        self.assertIn("approval=", buffer.getvalue())

    def test_the_cli_runs_a_research_task_through_the_bridge(self):
        import contextlib
        import io

        class Browser:
            def fetch(self, url: str, *, workflow_id: str = "") -> Dict[str, Any]:
                return {"ok": True, "result": {"summary": "a page",
                                               "pagination_status": "no_next",
                                               "complete": False}}

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = self.cli.agent_command(self.system(browser=Browser()), "run",
                                          ["research", '{"url": "https://a.test"}'],
                                          _Args(stage_root=self.stage,
                                                capability="web_research"))
        self.assertEqual(code, 0)
        self.assertIn('"complete": false', buffer.getvalue())

    def test_the_cli_exits_non_zero_when_a_plugin_is_unavailable(self):
        # gamedev_3d is gated, so the run is approved first (the gate lives in the
        # state dir), and then it answers "unavailable" because no engine is
        # installed here. That status is not a completed run and must not exit 0.
        import contextlib
        import io

        from core.approval import DurableApprovalGate
        from core.agents.orchestrator import approval_binding

        state = self.stage / "state"
        args = _Args(stage_root=self.stage, state_dir=state, capability="asset_validate")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            first = self.cli.agent_command(self.system(), "run",
                                           ["gamedev_3d", '{"assets": []}'], args)
        self.assertEqual(first, 1)

        # The CLI's gate and its audit log are one file: a spend and the entry
        # that records it commit together, so the token is issued where the CLI
        # will look for it.
        gate = DurableApprovalGate(state / "agents-audit.db")
        manifest = self.cli.discover_agents(self.system(), stage_root=self.stage).get(
            "gamedev_3d").manifest
        token = str(gate.issue(approval_binding(manifest, "asset_validate",
                                                {"assets": []})).token)
        self.assertTrue(gate.grant(token))
        gate.close()

        buffer = io.StringIO()
        import sys as _sys

        original = _sys.stdin
        _sys.stdin = io.StringIO(token + "\n")
        try:
            with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(io.StringIO()):
                code = self.cli.agent_command(self.system(), "run",
                                              ["gamedev_3d", '{"assets": []}'],
                                              _Args(stage_root=self.stage, state_dir=state,
                                                    token_stdin=True,
                                                    capability="asset_validate"))
        finally:
            _sys.stdin = original
        self.assertEqual(code, 1)
        self.assertIn('"status": "unavailable"', buffer.getvalue())

    def test_a_run_without_a_capability_says_which_ones_it_could_be(self):
        import contextlib
        import io

        # research declares two capabilities, so the run has to say which one it
        # is. The old code took the alphabetically first and audited and bound the
        # dispatch under it, which for comms meant a GitHub post was recorded as
        # "comms_read".
        errors = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(errors):
            code = self.cli.agent_command(self.system(browser=object()), "run",
                                          ["research", '{"url": "https://a.test"}'],
                                          _Args(stage_root=self.stage))
        self.assertEqual(code, 1)
        self.assertIn("fetch_page", errors.getvalue())
        self.assertIn("web_research", errors.getvalue())

    def test_a_capability_the_plugin_does_not_declare_is_refused(self):
        import contextlib
        import io

        errors = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(errors):
            code = self.cli.agent_command(self.system(browser=object()), "run",
                                          ["research", '{"url": "https://a.test"}'],
                                          _Args(stage_root=self.stage, capability="post_github"))
        self.assertEqual(code, 1)
        self.assertIn("does not declare", errors.getvalue())

    def test_a_state_dir_given_as_a_string_works(self):
        import contextlib
        import io

        # argparse hands agent_command a str. Every other CLI test passes a Path,
        # which is how a str-only bug in the runtime survived: this one passes the
        # str, and the run has to reach the plugin and report it as unavailable
        # rather than crash on str / str.
        class Browser:
            def fetch(self, url: str, workflow_id: str = "") -> Dict[str, Any]:
                return {"result": {"summary": "a page", "pagination_status": "completed",
                                   "complete": True}}

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(io.StringIO()):
            code = self.cli.agent_command(self.system(browser=Browser()), "run",
                                          ["research", '{"url": "https://a.test"}'],
                                          _Args(stage_root=str(self.stage),
                                                state_dir=str(self.stage / "state-str"),
                                                capability="web_research"))
        self.assertEqual(code, 0, buffer.getvalue())
        self.assertIn('"status": "completed"', buffer.getvalue())
        self.assertTrue((self.stage / "state-str" / "agents-audit.db").exists())

    def test_a_missing_browser_adapter_is_unavailable_not_failed(self):
        from core.agents.teams.research import ResearchAgent

        result = ResearchAgent().run(context(ResearchAgent()), {"url": "https://a.test"})
        self.assertEqual(result.status, "unavailable")
        self.assertIn("browser", result.error)

    def test_the_cli_audit_log_is_the_hash_chained_one(self):
        import contextlib
        import io

        from core.approval import AuditLog

        state = self.stage / "state-audit"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.cli.agent_command(self.system(browser=object()), "run",
                                   ["research", '{"url": "https://a.test"}'],
                                   _Args(stage_root=self.stage, state_dir=state,
                                         capability="web_research"))
        # The dispatch lands in the same chain the rest of the runtime writes, not
        # in a second JSONL file nothing verifies.
        log = AuditLog(state / "agents-audit.db")
        self.addCleanup(log.close)
        ok, reason = log.verify_chain()
        self.assertTrue(ok, reason)
        self.assertIn("subagent_dispatch", [row["event"] for row in log.entries()])

    def test_a_capability_that_disagrees_with_the_operation_is_refused(self):
        from core.agents.contract import ContractError
        from core.agents.teams.comms import CommsAgent
        from core.agents.teams.research import ResearchAgent

        # Comms goes through its own table; every other team goes through the
        # generic rule, and both have to refuse the disagreement.
        with self.assertRaises(ContractError) as caught:
            self.cli._capability_for(CommsAgent().manifest,
                                     {"operation": "post_github", "target": "acme/repo"},
                                     "comms_read")
        self.assertIn("post_github", str(caught.exception))
        with self.assertRaises(ContractError) as generic:
            self.cli._capability_for(ResearchAgent().manifest,
                                     {"operation": "fetch_page"}, "web_research")
        self.assertIn("fetch_page", str(generic.exception))
        self.assertEqual(
            self.cli._capability_for(CommsAgent().manifest,
                                     {"operation": "post_github", "target": "acme/repo"},
                                     "post_github"), "post_github")

    def test_a_comms_operation_is_refused_under_the_wrong_capability(self):
        from core.agents.contract import ContractError
        from core.agents.teams.comms import CommsAgent

        manifest = CommsAgent().manifest
        for requested, operation in (("comms_read", "delete_draft"),
                                     ("comms_read", "create_draft"),
                                     ("send_telegram", "create_draft"),
                                     ("send_email", "list_issues")):
            with self.assertRaises(ContractError) as caught:
                self.cli._capability_for(manifest, {"operation": operation}, requested)
            self.assertIn(operation, str(caught.exception))

    def test_a_comms_operation_resolves_to_its_own_capability(self):
        from core.agents.teams.comms import CommsAgent

        manifest = CommsAgent().manifest
        self.assertEqual(
            self.cli._capability_for(manifest, {"operation": "delete_draft"}, None),
            "send_email")
        self.assertEqual(
            self.cli._capability_for(manifest, {"operation": "list_issues"}, None),
            "comms_read")

    def test_the_comms_capabilities_are_derived_from_the_operation_table(self):
        # A Telegram-only runtime has no read operation, so it does not advertise
        # comms_read; a GitHub-only one does, and has no send_email.
        from core.agents.teams.comms import MANIFEST

        telegram = tuple(name for name in MANIFEST.capabilities
                         if self.cli._comms_capability_is_reachable(name, ("telegram",)))
        github = tuple(name for name in MANIFEST.capabilities
                       if self.cli._comms_capability_is_reachable(name, ("github",)))
        gmail = tuple(name for name in MANIFEST.capabilities
                      if self.cli._comms_capability_is_reachable(name, ("gmail",)))
        self.assertEqual(telegram, ("send_telegram",))
        self.assertEqual(github, ("comms_read", "post_github"))
        self.assertEqual(gmail, ("send_email",))

    def test_an_unknown_agent_exits_one_instead_of_raising(self):
        import contextlib
        import io

        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = self.cli.agent_command(self.system(), "run", ["nobody", "{}"],
                                          _Args(stage_root=self.stage))
        self.assertEqual(code, 1)

    def test_an_input_that_is_not_an_object_exits_two(self):
        import contextlib
        import io

        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = self.cli.agent_command(self.system(), "run", ["research", "[1, 2]"],
                                          _Args(stage_root=self.stage))
        self.assertEqual(code, 2)

    def test_a_pipeline_step_that_is_not_an_object_exits_two(self):
        import contextlib
        import io

        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = self.cli.agent_command(self.system(), "validate",
                                          ['{"steps": ["web_research"]}'],
                                          _Args(stage_root=self.stage))
        self.assertEqual(code, 2)

    def test_a_pipeline_that_names_an_unknown_capability_is_refused(self):
        import contextlib
        import io

        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = self.cli.agent_command(
                self.system(), "validate",
                ['{"steps": [{"task_type": "telepathy"}]}'], _Args(stage_root=self.stage))
        self.assertEqual(code, 1)

    def test_a_pipeline_that_routes_is_validated(self):
        import contextlib
        import io

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = self.cli.agent_command(
                self.system(browser=object()), "validate",
                ['{"steps": [{"task_type": "web_research"}]}'], _Args(stage_root=self.stage))
        self.assertEqual(code, 0)
        self.assertIn("validated", buffer.getvalue())


class _Args:
    def __init__(self, **kwargs: Any) -> None:
        self.stage_root = kwargs.get("stage_root")
        self.workspace_root = kwargs.get("workspace_root")
        self.state_dir = kwargs.get("state_dir")
        self.token_stdin = bool(kwargs.get("token_stdin", False))
        self.capability = kwargs.get("capability")


class TestAnApprovalSurvivesARestart(unittest.TestCase):
    """5-6: a gated sub-agent, approved after the process that asked is gone."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="5a-gate-"))
        self.addCleanup(shutil.rmtree, str(self.root), True)
        self.stage = self.root / "stage"
        self.stage.mkdir()
        self.db = self.root / "gate.db"

    def registry(self) -> Any:
        from core.agents.registry import SubAgentRegistry

        class Github:
            def request(self, method: str, path: str, payload: Any = None) -> Dict[str, Any]:
                return {"ok": True, "method": method, "path": path}

        registry = SubAgentRegistry()
        registry.register(CommsAgent())
        return registry

    def bridge(self, gate: Any) -> Any:
        from core.agents.orchestrator import SubAgentBridge

        class Audit:
            def __init__(self) -> None:
                self.events: List[Dict[str, Any]] = []

            def append(self, event: str, **fields: Any) -> None:
                self.events.append({"event": event, **fields})

        class Runtime:
            # A gated action is only allowed when its audit record can be written,
            # so the bridge is given a log here - and there is a test below for the
            # case where there is none.
            audit = Audit()

        return SubAgentBridge(registry=self.registry(), gate=gate, runtime=Runtime(),
                              redactor=SecretRedactor({}))

    def test_a_gated_action_with_no_audit_log_does_not_run(self):
        from core.agents.contract import ContractError
        from core.agents.orchestrator import SubAgentBridge, approval_binding
        from core.approval import DurableApprovalGate

        gate = DurableApprovalGate(self.db)
        self.addCleanup(gate.close)
        inputs = {"operation": "post_github", "target": "acme/repo"}
        manifest = self.registry().get("comms").manifest
        binding = approval_binding(manifest, "post_github", inputs)
        # Approved first, so the run reaches the point where an allowed gated
        # action has to be recorded - which is the thing this test is about.
        token = str(gate.issue(binding).token)
        self.assertTrue(gate.grant(token))

        class Spy:
            # A spy, not ``object()``: the previous version passed an object with
            # no post_github at all, so it could not tell whether the plugin had
            # run before the audit record was written.
            def __init__(self) -> None:
                self.calls: List[Any] = []

            def request(self, method: str, path: str, payload: Any = None) -> Dict[str, Any]:
                self.calls.append((method, path, payload))
                return {"ok": True}

        spy = Spy()
        bridge = SubAgentBridge(registry=self.registry(), gate=gate,
                                redactor=SecretRedactor({}))
        with self.assertRaises(ContractError) as caught:
            bridge.run("post_github", inputs, agent="comms", adapters={"github": spy})
        self.assertIn("audit", str(caught.exception))
        self.assertEqual(spy.calls, [], "the plugin ran before its audit record was written")
        self.assertTrue(gate.consume(binding),
                        "the approval was spent by a run that never happened")

    def test_a_token_for_one_action_does_not_approve_another(self):
        from core.agents.orchestrator import approval_binding
        from core.approval import DurableApprovalGate

        gate = DurableApprovalGate(self.db)
        self.addCleanup(gate.close)
        manifest = self.registry().get("comms").manifest
        github_inputs = {"operation": "post_github", "target": "acme/repo"}
        telegram_inputs = {"operation": "send_telegram", "target": "chat-1"}
        github_binding = approval_binding(manifest, "post_github", github_inputs)
        telegram_binding = approval_binding(manifest, "send_telegram", telegram_inputs)
        github_token = str(gate.issue(github_binding).token)
        gate.issue(telegram_binding)

        class Telegram:
            def send_message(self, target: str, **payload: Any) -> Dict[str, Any]:
                return {"sent": target}

        # The owner's yes was for the GitHub post. It arrives while the Telegram
        # send is being dispatched, and it must not approve the GitHub action.
        result = self.bridge(gate).run("send_telegram", telegram_inputs, agent="comms",
                                       adapters={"telegram": Telegram()},
                                       approval_token=github_token)
        self.assertEqual(result.status, "needs_approval")
        self.assertEqual(gate.pending_token(github_binding), github_token,
                         "the other action's token was granted as a side effect")
        self.assertFalse(gate.consume(github_binding),
                         "the other action was approved by a token meant for this one")

    def test_a_gated_write_is_approved_after_a_restart(self):
        from core.agents.orchestrator import SubAgentBridge
        from core.approval import ActionBinding, DurableApprovalGate

        class Github:
            def request(self, method: str, path: str, payload: Any = None) -> Dict[str, Any]:
                return {"ok": True}

        first = DurableApprovalGate(self.db)
        result = self.bridge(first).run(
            "post_github", {"operation": "post_github", "target": "acme/repo",
                            "payload": {"path": "/repos/acme/repo/issues"}},
            agent="comms", adapters={"github": Github()})
        self.assertEqual(result.status, "needs_approval")
        first.close()

        # A new process, the same gate file: the approval it issued is still there.
        second = DurableApprovalGate(self.db)
        self.addCleanup(second.close)
        # The binding carries the payload now, so the approval is for this exact
        # action and not for "anything comms does under post_github".
        from core.agents.orchestrator import approval_binding

        manifest = self.registry().get("comms").manifest
        binding = approval_binding(manifest, "post_github",
                                   {"operation": "post_github", "target": "acme/repo",
                                    "payload": {"path": "/repos/acme/repo/issues"}})
        token = second.pending_token(binding)
        self.assertIsNotNone(token, "the approval the first process issued was lost")
        self.assertTrue(second.grant(str(token)))
        approved = self.bridge(second).run(
            "post_github", {"operation": "post_github", "target": "acme/repo",
                            "payload": {"path": "/repos/acme/repo/issues"}},
            agent="comms", adapters={"github": Github()})
        self.assertEqual(approved.status, "completed")

    def test_an_approval_for_one_payload_cannot_spend_for_another(self):
        from core.agents.orchestrator import approval_binding

        class Github:
            def request(self, method: str, path: str, payload: Any = None) -> Dict[str, Any]:
                return {"ok": True}

        from core.approval import DurableApprovalGate

        gate = DurableApprovalGate(self.db)
        self.addCleanup(gate.close)
        manifest = self.registry().get("comms").manifest
        approved_inputs = {"operation": "post_github", "target": "acme/repo"}
        binding = approval_binding(manifest, "post_github", approved_inputs)
        token = str(gate.issue(binding).token)
        self.assertTrue(gate.grant(token))
        # The same plugin and capability, a different target: not the action the
        # owner approved, so it must not spend that approval.
        other = self.bridge(gate).run(
            "post_github", {"operation": "post_github", "target": "acme/other",
                            "payload": {"path": "/repos/acme/other/issues"}},
            agent="comms", adapters={"github": Github()})
        self.assertEqual(other.status, "needs_approval")

    def test_the_anchor_is_reconciled_on_open_while_a_gated_step_waits(self):
        from core.master_agent import MasterAgent
        from core.saga import SagaSpec, SagaStep

        def execute(context: Dict[str, Any]) -> Dict[str, Any]:
            return {"asked": True}

        def undo(context: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, Any]:
            return {"undone": True}

        spec = SagaSpec("wf", (SagaStep("ask", execute, undo),))
        agent = MasterAgent.open(self.root / "state", specs={"wf": spec})
        agent.runtime.anchor.advance(agent.runtime.audit.head_anchor())
        agent.orchestrator.create("wf", spec, {})
        agent.close()
        reopened = MasterAgent.open(self.root / "state", specs={"wf": spec})
        self.addCleanup(reopened.close)
        report = reopened.verify_integrity()
        self.assertEqual(report["anchor"]["seq"], report["head"]["seq"])
        self.assertTrue(report["anchor_reconciliation"]["reconciled"])


class TestTheFixesFromReview(unittest.TestCase):
    """The 5A-fix pass: binding, redaction, routing and audit."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="5afix-"))
        self.addCleanup(shutil.rmtree, str(self.root), True)

    class Audit:
        def __init__(self) -> None:
            self.events: List[Dict[str, Any]] = []

        def append(self, event: str, **fields: Any) -> None:
            self.events.append({"event": event, **fields})

    def bridge(self, registry: Any, *, gate: Any = None, audit: Any = None) -> Any:
        from core.agents.orchestrator import SubAgentBridge

        class Runtime:
            pass

        runtime = Runtime()
        runtime.audit = audit if audit is not None else self.Audit()
        return SubAgentBridge(registry=registry, gate=gate, runtime=runtime,
                              redactor=SecretRedactor({"GH": "ghp_" + "z" * 30}))

    def comms_registry(self) -> Any:
        from core.agents.registry import SubAgentRegistry

        registry = SubAgentRegistry()
        registry.register(CommsAgent())
        return registry

    def test_send_email_goes_to_gmail_and_not_to_telegram(self):
        calls: List[str] = []

        class Gmail:
            def send_draft(self, raw: str, thread_id: str = "") -> Dict[str, Any]:
                calls.append("gmail")
                return {"sent": True}

        class Telegram:
            def send_message(self, *args: Any, **kwargs: Any) -> Dict[str, Any]:
                calls.append("telegram")
                return {"sent": True}

        result = CommsAgent().run(
            context(CommsAgent(), adapters={"gmail": Gmail(), "telegram": Telegram()}),
            {"operation": "send_email", "target": "owner@example.test",
             "payload": {"raw": "From: a\n\nhello"}})
        self.assertEqual(calls, ["gmail"], "send_email was routed to the wrong service")
        self.assertEqual(result.status, "completed")

    def test_an_unknown_operation_is_refused_and_names_what_it_can_do(self):
        class Telegram:
            def send_message(self, *args: Any, **kwargs: Any) -> Dict[str, Any]:
                return {"sent": True}

        result = CommsAgent().run(context(CommsAgent(), adapters={"telegram": Telegram()}),
                                  {"operation": "delete_everything"})
        self.assertEqual(result.status, "failed")
        # The refusal has to be the plugin's own sentence and name what it can do,
        # not a KeyError that happens to mention a service.
        self.assertIn("is not an operation this agent performs", result.error)
        self.assertIn("send_email", result.error)

    def test_an_external_read_is_untrusted_and_a_write_is_not(self):
        class Github:
            def request(self, method: str, path: str, payload: Any = None) -> Dict[str, Any]:
                return {"ok": True}

        read = CommsAgent().run(context(CommsAgent(), adapters={"github": Github()}),
                                {"operation": "list_issues",
                                 "payload": {"path": "/repos/acme/repo/issues"}})
        write = CommsAgent().run(context(CommsAgent(), adapters={"github": Github()}),
                                 {"operation": "post_github", "target": "acme/repo",
                                  "payload": {"path": "/repos/acme/repo/issues"}})
        self.assertTrue(read.untrusted, "text from someone else's service is not trusted")
        self.assertFalse(write.untrusted)

    def read_only_manifest(self) -> Any:
        from core.agents.teams.research import MANIFEST

        return MANIFEST

    def test_a_plugin_error_is_redacted_before_it_is_returned(self):
        class Leaky:
            manifest = self.read_only_manifest()

            def run(self, context: Any, inputs: Dict[str, Any]) -> AgentResult:
                raise RuntimeError("failed with ghp_" + "z" * 30)

        from core.agents.registry import SubAgentRegistry

        registry = SubAgentRegistry()
        registry.register(Leaky())
        result = self.bridge(registry).run("web_research", {"url": "https://a.test"},
                                           adapters={})
        self.assertEqual(result.status, "failed")
        self.assertNotIn("ghp_", result.error, "the error carried the secret out")

    def test_a_refused_output_is_audited(self):
        from core.agents.contract import SubAgentManifest
        from core.agents.registry import SubAgentRegistry

        open_schema = SubAgentManifest(
            name="leaky", team="research", version="1", description="returns a secret",
            capabilities=("web_research",), allowed_tools=(), allowed_adapters=(),
            side_effects="read_only",
            input_schema={"type": "object"},
            output_schema={"type": "object"})

        class Wrong:
            manifest = open_schema

            def run(self, context: Any, inputs: Dict[str, Any]) -> AgentResult:
                return AgentResult(ok=True, agent="leaky", team="research", status="completed",
                                   output={"token": "nope"})

        registry = SubAgentRegistry()
        registry.register(Wrong())
        audit = self.Audit()
        with self.assertRaises(Exception):
            self.bridge(registry, audit=audit).run("web_research", {"url": "https://a.test"},
                                                   adapters={})
        self.assertIn("subagent_output_refused",
                      [event["event"] for event in audit.events])

    def test_an_unknown_explicit_agent_is_refused_and_audited(self):
        audit = self.Audit()
        with self.assertRaises(Exception):
            self.bridge(self.comms_registry(), audit=audit).run(
                "comms_read", {"operation": "list_issues"}, agent="nobody")
        self.assertIn("subagent_routing_refused",
                      [event["event"] for event in audit.events])


class TestTheHandoffIsTyped(unittest.TestCase):
    """Finding 3: a pipeline that cannot type-check is refused when it is built."""

    def setUp(self) -> None:
        from core.agents.registry import SubAgentRegistry
        from core.agents.teams.media import MediaAgent
        from core.agents.teams.research import ResearchAgent

        self.registry = SubAgentRegistry()
        self.registry.register(ResearchAgent())
        self.registry.register(MediaAgent())

    def bridge(self) -> Any:
        from core.agents.orchestrator import SubAgentBridge

        class Audit:
            # A gated dispatch is only allowed when its record can be written, and
            # a saga-cleared step is a gated dispatch.
            def __init__(self) -> None:
                self.events: List[Dict[str, Any]] = []

            def append(self, event: str, **fields: Any) -> None:
                self.events.append({"event": event, **fields})

        class Runtime:
            audit = Audit()

        return SubAgentBridge(registry=self.registry, redactor=SecretRedactor({}),
                              runtime=Runtime())

    def test_research_into_media_is_refused_because_media_wants_a_path(self):
        from core.agents.contract import ContractError
        from core.agents.orchestrator import build_handoff_spec

        with self.assertRaises(ContractError) as caught:
            build_handoff_spec("pipeline", [
                {"task_type": "web_research"},
                {"task_type": "deliver_artifact"},
            ], bridge=self.bridge())
        self.assertIn("path", str(caught.exception))

    def test_a_compatible_pipeline_is_built_and_carries_its_flags(self):
        from core.agents.orchestrator import build_handoff_spec

        spec = build_handoff_spec("pipeline", [
            {"task_type": "web_research", "inputs": {"url": "https://a.test"}},
            {"task_type": "fetch_page", "inputs": {"url": "https://a.test"}},
        ], bridge=self.bridge())
        self.assertEqual(len(spec.steps), 2)
        # A read-only step may be retried and needs no owner. Both flags are read
        # from that step's own manifest.
        self.assertTrue(spec.steps[0].idempotent)
        self.assertFalse(spec.steps[0].requires_approval)

        # comms writes outside this machine: not retryable, and the host floor
        # puts the owner in front of it. A constant in the builder would satisfy
        # the read-only case above and fail this one.
        self.registry.register(CommsAgent())
        writing = build_handoff_spec("pipeline", [{"task_type": "post_github"}],
                                     bridge=self.bridge())
        self.assertFalse(writing.steps[0].idempotent)
        self.assertTrue(writing.steps[0].requires_approval)

    def test_a_required_input_that_is_only_an_optional_output_is_refused(self):
        from core.agents.contract import ContractError
        from core.agents.orchestrator import check_handoff

        producer = _manifest(name="producer", capabilities=("produce",),
                             output_schema={"type": "object",
                                            "properties": {"summary": {"type": "string"}},
                                            "required": []})
        consumer = _manifest(name="consumer", capabilities=("consume",),
                             input_schema={"type": "object",
                                           "properties": {"summary": {"type": "string"}},
                                           "required": ["summary"],
                                           "additionalProperties": False})
        # Declared but optional upstream: the build would pass and the run would
        # fail whenever the producer did not happen to include it.
        with self.assertRaises(ContractError) as caught:
            check_handoff(producer, consumer)
        self.assertIn("optional", str(caught.exception))

    def test_a_handoff_checks_what_is_inside_the_property_too(self):
        from core.agents.contract import ContractError
        from core.agents.orchestrator import check_handoff

        def pair(produced: Any, accepted: Any) -> Any:
            producer = _manifest(
                name="producer", capabilities=("produce",),
                output_schema={"type": "object", "properties": {"value": produced},
                               "required": ["value"]})
            consumer = _manifest(
                name="consumer", capabilities=("consume",),
                input_schema={"type": "object", "properties": {"value": accepted},
                              "required": ["value"], "additionalProperties": False})
            return producer, consumer

        producer, consumer = pair({"type": "string", "enum": ["a", "b"]},
                                  {"type": "string", "enum": ["a"]})
        with self.assertRaises(ContractError) as caught:
            check_handoff(producer, consumer)
        self.assertIn("'b'", str(caught.exception))

        producer, consumer = pair({"type": "array", "items": {"type": "string"}},
                                  {"type": "array", "items": {"type": "integer"}})
        with self.assertRaises(ContractError):
            check_handoff(producer, consumer)

        producer, consumer = pair(
            {"type": "object", "properties": {"inner": {"type": "string"}},
             "required": []},
            {"type": "object", "properties": {"inner": {"type": "string"}},
             "required": ["inner"]})
        with self.assertRaises(ContractError) as caught:
            check_handoff(producer, consumer)
        self.assertIn("inner", str(caught.exception))

    def test_a_handoff_compares_enum_values_by_type_and_by_constraint(self):
        from core.agents.contract import ContractError
        from core.agents.orchestrator import check_handoff

        def pair(produced: Any, accepted: Any, required: Any = None) -> Any:
            producer = _manifest(
                name="producer", capabilities=("produce",),
                output_schema={"type": "object", "properties": {"value": produced},
                               "required": ["value"]})
            consumer = _manifest(
                name="consumer", capabilities=("consume",),
                input_schema={"type": "object", "properties": {"value": accepted},
                              "required": ["value"] if required is None else required,
                              "additionalProperties": False})
            return producer, consumer

        # True is not 1, whatever Python's == says.
        producer, consumer = pair({"type": "boolean", "enum": [True]},
                                  {"type": "boolean", "enum": [1]})
        with self.assertRaises(ContractError):
            check_handoff(producer, consumer)

        # A producer that constrains nothing cannot promise an enum's values.
        producer, consumer = pair({"type": "string"}, {"type": "string", "enum": ["a", "b"]})
        with self.assertRaises(ContractError) as caught:
            check_handoff(producer, consumer)
        self.assertIn("does not constrain", str(caught.exception))

        # A shared property the consumer does not require is compared all the same.
        producer, consumer = pair(
            {"type": "object", "properties": {"note": {"type": "string"}}, "required": []},
            {"type": "object", "properties": {"note": {"type": "integer"}}, "required": []})
        with self.assertRaises(ContractError) as caught:
            check_handoff(producer, consumer)
        self.assertIn("note", str(caught.exception))

    def test_the_second_step_runs_on_the_first_steps_output(self):
        from core.agents.orchestrator import build_handoff_spec

        class Browser:
            # The handoff used to type-check at build time and then be refused at
            # run time: research produces five keys and fetch_page declares
            # additionalProperties False. Building a pipeline nobody can run is
            # not compatibility, so this test runs it.
            def __init__(self) -> None:
                self.urls: List[str] = []

            def fetch(self, url: str, workflow_id: str = "") -> Dict[str, Any]:
                self.urls.append(url)
                return {"result": {"summary": "s", "pagination_status": "completed",
                                   "complete": True, "artifact_path": ""}}

        browser = Browser()
        spec = build_handoff_spec("pipeline", [
            {"task_type": "web_research", "inputs": {"url": "https://a.test"}},
            {"task_type": "fetch_page"},
        ], bridge=self.bridge(), adapters={"browser": browser})
        first = spec.steps[0].execute({"workflow_id": "wf"})
        second = spec.steps[1].execute(first)
        self.assertEqual(browser.urls, ["https://a.test", "https://a.test"])
        self.assertTrue(second["__handoff__"]["complete"])

    def test_a_gated_step_runs_once_the_saga_holds_the_approval(self):
        import tempfile

        from core.agents.contract import ContractError
        from core.agents.orchestrator import build_handoff_spec
        from core.saga import SagaOrchestrator, SagaStore

        class Github:
            def __init__(self) -> None:
                self.calls: List[str] = []

            def request(self, method: str, path: str, payload: Any = None) -> Dict[str, Any]:
                self.calls.append(path)
                return {"ok": True}

        self.registry.register(CommsAgent())
        github = Github()
        spec = build_handoff_spec(
            "pipeline", [{"task_type": "post_github",
                          "inputs": {"operation": "post_github", "target": "acme/repo",
                                     "payload": {"path": "/repos/acme/repo/issues"}}}],
            bridge=self.bridge(), adapters={"github": github})
        self.assertTrue(spec.steps[0].requires_approval)

        # Outside a saga there is no receipt, so the step asks instead of running.
        with self.assertRaises(ContractError):
            spec.steps[0].execute({"workflow_id": "wf"})
        self.assertEqual(github.calls, [], "a gated step ran outside the saga that gates it")

        root = Path(tempfile.mkdtemp(prefix="5a-saga-"))
        self.addCleanup(shutil.rmtree, str(root), True)
        store = SagaStore(root / "saga.db")
        self.addCleanup(store.close)
        orch = SagaOrchestrator(store)
        orch.create("wf", spec, {"workflow_id": "wf"})
        paused = orch.resume("wf", spec, include_token=True)
        self.assertEqual(paused["status"], "AWAITING_APPROVAL")
        self.assertEqual(github.calls, [], "the write ran before the owner answered")

        self.assertTrue(store.gate.grant(str(paused["approval_token"])))
        done = orch.resume("wf", spec, include_token=True)
        self.assertEqual(done["status"], "COMPLETED")
        self.assertEqual(github.calls, ["/repos/acme/repo/issues"],
                         "the step ran once, on the approval the saga spent")

    def test_a_gated_dispatch_nobody_claims_still_asks(self):
        self.registry.register(CommsAgent())
        result = self.bridge().run("post_github",
                                   {"operation": "post_github", "target": "acme/repo"},
                                   agent="comms")
        self.assertEqual(result.status, "needs_approval")

    def test_the_workflow_id_reaches_the_browser(self):
        class Browser:
            def __init__(self) -> None:
                self.workflows: List[str] = []

            def fetch(self, url: str, workflow_id: str = "") -> Dict[str, Any]:
                self.workflows.append(workflow_id)
                return {"result": {"summary": "s", "pagination_status": "completed",
                                   "complete": True, "artifact_path": ""}}

        browser = Browser()
        self.bridge().run("web_research", {"url": "https://a.test"}, agent="research",
                          adapters={"browser": browser}, workflow_id="wf-7")
        self.assertEqual(browser.workflows, ["wf-7"],
                         "the browser was not told which workflow it was fetching for")

    def test_an_empty_upstream_output_does_not_fall_back_to_static_inputs(self):
        from core.agents.contract import ContractError
        from core.agents.orchestrator import build_handoff_spec

        spec = build_handoff_spec("pipeline", [
            {"task_type": "web_research", "inputs": {"url": "https://a.test"}},
        ], bridge=self.bridge())
        step = spec.steps[0]
        # The context says a handoff happened and it was empty: the static inputs
        # must not be used again, and an empty payload fails the input schema.
        with self.assertRaises(ContractError):
            step.execute({"workflow_id": "wf", "__handoff__": {}})

    def test_an_empty_handoff_does_not_run_the_step_on_the_static_inputs(self):
        from core.agents.contract import ContractError
        from core.agents.orchestrator import build_handoff_spec

        # The step below would *succeed* on its static inputs, so a refusal can
        # only come from the empty handoff. Without this the previous test passed
        # for the wrong reason: research with no browser is unavailable, which
        # raises whether or not the static inputs were used.
        recorder = _RecordingAgent()
        self.registry.register(recorder)
        spec = build_handoff_spec("pipeline", [
            {"task_type": "record", "inputs": {"url": "https://a.test"}},
        ], bridge=self.bridge())
        with self.assertRaises(ContractError) as caught:
            spec.steps[0].execute({"workflow_id": "wf", "__handoff__": {}})
        self.assertIn("url", str(caught.exception))
        self.assertEqual(recorder.calls, [], "the step ran on the static inputs")


class _RecordingAgent:
    """A plugin that always completes, and remembers every payload it was given."""

    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []
        self.manifest = _manifest(
            name="recorder", capabilities=("record",),
            input_schema={"type": "object", "properties": {"url": {"type": "string"}},
                          "required": ["url"], "additionalProperties": False})

    def run(self, context: Any, inputs: Dict[str, Any]) -> AgentResult:
        self.calls.append(dict(inputs))
        return AgentResult(ok=True, agent="recorder", team="research", status="completed",
                           output={"summary": "done"})


def _manifest(**overrides: Any) -> Any:
    from core.agents.contract import SubAgentManifest

    fields: Dict[str, Any] = dict(
        name="research", team="research", version="1.0.0", description="d",
        capabilities=("web_research",), allowed_tools=(), allowed_adapters=(),
        side_effects="read_only",
        input_schema={"type": "object", "properties": {"url": {"type": "string"}}},
        output_schema={"type": "object", "properties": {"summary": {"type": "string"}}})
    fields.update(overrides)
    return SubAgentManifest(**fields)


class TestTheContractCleanups(unittest.TestCase):
    """Finding 5: the small ones, each with the case that would slip through."""

    def test_a_list_permission_is_refused(self):
        from core.agents.contract import ManifestError

        with self.assertRaises(ManifestError):
            _manifest(allowed_tools=["browser.fetch"])

    def test_a_boolean_does_not_match_a_numeric_enum(self):
        from core.agents.contract import ContractError

        schema = {"type": "object", "properties": {"mode": {"enum": [1, 2]}}}
        with self.assertRaises(ContractError):
            validate_payload(schema, {"mode": True})

    def test_a_digest_that_is_not_hex_is_refused(self):
        from core.agents.contract import ContractError

        with self.assertRaises(ContractError):
            validate_output(_manifest(), AgentResult(
                ok=True, agent="research", team="research", status="completed",
                output={"summary": "s"},
                artifacts=[{"path": "a.pdf", "sha256": "z" * 64, "byte_size": 1}]))

    def test_negative_triangles_are_a_problem(self):
        root = Path(tempfile.mkdtemp(prefix="5afix-3d-"))
        self.addCleanup(shutil.rmtree, str(root), True)
        from core.agents.teams.gamedev_3d import GameDev3DAgent

        out = GameDev3DAgent().run(context(GameDev3DAgent(), stage_root=root),
                                   {"assets": [{"name": "chair", "triangles": -5}]})
        self.assertFalse(out.output["valid"])
        self.assertTrue(any("negative" in problem for problem in out.output["problems"]))

    def test_an_explicit_zero_budget_is_honoured(self):
        root = Path(tempfile.mkdtemp(prefix="5afix-3d-"))
        self.addCleanup(shutil.rmtree, str(root), True)
        from core.agents.teams.gamedev_3d import GameDev3DAgent

        out = GameDev3DAgent().run(context(GameDev3DAgent(), stage_root=root),
                                   {"assets": [{"name": "chair", "triangles": 1}],
                                    "max_triangles": 0})
        self.assertFalse(out.output["valid"], "a zero budget let a triangle through")

    def test_an_unavailable_build_is_not_ok(self):
        root = Path(tempfile.mkdtemp(prefix="5afix-3d-"))
        self.addCleanup(shutil.rmtree, str(root), True)
        from core.agents.teams.gamedev_3d import GameDev3DAgent

        out = GameDev3DAgent().run(context(GameDev3DAgent(), stage_root=root),
                                   {"assets": []})
        self.assertEqual(out.status, "unavailable")
        self.assertFalse(out.ok)

    def test_staging_with_no_delivery_adapter_is_unavailable(self):
        root = Path(tempfile.mkdtemp(prefix="5afix-media-"))
        self.addCleanup(shutil.rmtree, str(root), True)
        (root / "report.pdf").write_bytes(b"%PDF-1.4 x")
        out = MediaAgent().run(context(MediaAgent(), stage_root=root),
                               {"path": "report.pdf", "stage": True})
        self.assertEqual(out.status, "unavailable")
        self.assertFalse(out.ok)


class TestTheConsumedApproval(unittest.TestCase):
    """The receipt a saga leaves for the step it spent an approval on."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="5a-receipt-"))
        self.addCleanup(shutil.rmtree, str(self.root), True)

    def bridge(self) -> Any:
        from core.agents.orchestrator import SubAgentBridge
        from core.agents.registry import SubAgentRegistry

        class Audit:
            def __init__(self) -> None:
                self.events: List[Dict[str, Any]] = []

            def append(self, event: str, **fields: Any) -> None:
                self.events.append({"event": event, **fields})

        class Runtime:
            audit = Audit()

        self.audit = Runtime.audit
        registry = SubAgentRegistry()
        registry.register(CommsAgent())
        return SubAgentBridge(registry=registry, runtime=Runtime(),
                              redactor=SecretRedactor({}))

    def inputs(self) -> Dict[str, Any]:
        return {"operation": "post_github", "target": "acme/repo",
                "payload": {"path": "/repos/acme/repo/issues"}}

    def test_a_receipt_is_spent_once(self):
        from core.agents.orchestrator import ConsumedApproval

        receipt = ConsumedApproval._issue("a" * 64, "saga step one")
        receipt.claim("a" * 64)
        with self.assertRaises(Exception) as caught:
            receipt.claim("a" * 64)
        self.assertIn("single use", str(caught.exception))

    def test_a_receipt_for_one_binding_does_not_claim_another(self):
        from core.agents.orchestrator import ConsumedApproval

        receipt = ConsumedApproval._issue("a" * 64, "saga step one")
        with self.assertRaises(Exception) as caught:
            receipt.claim("b" * 64)
        self.assertIn("does not approve", str(caught.exception))

    def test_a_string_is_not_a_receipt(self):
        from core.agents.contract import ContractError

        with self.assertRaises(ContractError) as caught:
            self.bridge().run("post_github", self.inputs(), agent="comms",
                              approval_receipt="saga step one")  # type: ignore[arg-type]
        self.assertIn("receipt", str(caught.exception))
        self.assertIn("subagent_gate_refused", [event["event"] for event in self.audit.events])

    def test_a_duck_typed_object_is_not_a_receipt(self):
        from core.agents.contract import ContractError

        class Fake:
            binding_digest = "a" * 64
            issuer = "saga step one"

            def claim(self, digest: str) -> None:
                return None

        with self.assertRaises(ContractError):
            self.bridge().run("post_github", self.inputs(), agent="comms",
                              approval_receipt=Fake())  # type: ignore[arg-type]
        self.assertIn("subagent_gate_refused", [event["event"] for event in self.audit.events])

    def test_a_receipt_for_this_binding_lets_the_dispatch_through(self):
        from core.agents.orchestrator import approval_binding, receipt_for

        manifest = CommsAgent().manifest
        digest = approval_binding(manifest, "post_github", self.inputs()).digest()

        class Github:
            def __init__(self) -> None:
                self.calls: List[str] = []

            def request(self, method: str, path: str, payload: Any = None) -> Dict[str, Any]:
                self.calls.append(path)
                return {"ok": True}

        github = Github()
        with receipt_for(digest, "saga step one"):
            from core.agents.orchestrator import active_receipt

            # What build_handoff_spec's step does: the receipt the saga left for
            # this call, forwarded as it is.
            result = self.bridge().run("post_github", self.inputs(), agent="comms",
                                       adapters={"github": github},
                                       approval_receipt=active_receipt())
        self.assertEqual(result.status, "completed")
        self.assertEqual(github.calls, ["/repos/acme/repo/issues"])


class TestAgainstTheRealAdapters(unittest.TestCase):
    """Finding 6: the plugins driven through the Phase 4 adapters, not stand-ins."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="5afix-real-"))
        self.addCleanup(shutil.rmtree, str(self.root), True)

    def bridge(self, *agents: Any) -> Any:
        from core.agents.orchestrator import SubAgentBridge
        from core.agents.registry import SubAgentRegistry

        class Audit:
            def append(self, event: str, **fields: Any) -> None:
                return None

        class Runtime:
            audit = Audit()

        registry = SubAgentRegistry()
        for agent in agents:
            registry.register(agent)
        return SubAgentBridge(registry=registry, runtime=Runtime(),
                              redactor=SecretRedactor({}))

    def approving_gate(self, manifest: Any, task_type: str, inputs: Dict[str, Any]) -> Any:
        """A gate with this exact action already approved, as the owner would leave it."""
        from core.agents.orchestrator import approval_binding
        from core.approval import DurableApprovalGate

        gate = DurableApprovalGate(self.root / "gate.db")
        self.addCleanup(gate.close)
        token = str(gate.issue(approval_binding(manifest, task_type, inputs)).token)
        self.assertTrue(gate.grant(token))
        return gate

    def test_research_through_the_real_browser_adapter(self):
        from core.connectors import BrowserAdapter
        from core.agents.teams.research import ResearchAgent

        class Client:
            def navigate(self, url: str, workflow_id: str = "") -> Dict[str, Any]:
                return {"pagination_status": "completed", "complete": True,
                        "summary": "a page", "redirect_chain": [url]}

        adapter = BrowserAdapter(Client(), allowed_domains=["example.test"])
        result = self.bridge(ResearchAgent()).run(
            "web_research", {"url": "https://example.test/a"},
            adapters={"browser": adapter})
        self.assertEqual(result.status, "completed")
        self.assertTrue(result.output["complete"])
        self.assertTrue(result.untrusted)

    def test_comms_through_the_real_github_adapter(self):
        from core.agents.teams.comms import CommsAgent
        from core.connectors import GitHubAdapter

        class Client:
            timeout = 30.0

            def __init__(self) -> None:
                self.calls: List[Any] = []

            def request(self, method: str, path: str, payload: Any = None) -> Dict[str, Any]:
                self.calls.append((method, path, payload))
                return {"ok": True, "number": 7}

        client = Client()
        inputs = {"operation": "post_github", "target": "acme/repo",
                  "payload": {"path": "/repos/acme/repo/issues", "payload": {"title": "hi"}}}
        bridge = self.bridge(CommsAgent())
        bridge.gate = self.approving_gate(CommsAgent().manifest, "post_github", inputs)
        result = bridge.run("post_github", inputs, agent="comms",
                            adapters={"github": GitHubAdapter(client)})
        self.assertEqual(result.status, "completed")
        self.assertEqual(client.calls,
                         [("POST", "/repos/acme/repo/issues", {"title": "hi"})])

    def test_comms_through_the_real_gmail_adapter(self):
        from core.agents.teams.comms import CommsAgent
        from core.connectors import GmailAdapter

        class Client:
            def __init__(self) -> None:
                self.calls: List[Any] = []

            def api(self, method: str, path: str, payload: Any = None, **kwargs: Any) -> Any:
                self.calls.append((method, path, payload, kwargs))
                return {"id": "msg-1"}

        client = Client()
        inputs = {"operation": "send_email", "target": "owner@example.test",
                  "payload": {"raw": "From: a\n\nhello"}}
        bridge = self.bridge(CommsAgent())
        bridge.gate = self.approving_gate(CommsAgent().manifest, "send_email", inputs)
        result = bridge.run("send_email", inputs, agent="comms",
                            adapters={"gmail": GmailAdapter(client)})
        self.assertEqual(result.status, "completed")
        self.assertEqual(client.calls[0][0:2], ("POST", "/gmail/v1/users/me/messages/send"))
        self.assertEqual(client.calls[0][2], {"raw": "From: a\n\nhello"})

    def test_comms_through_the_real_telegram_adapter(self):
        from core.agents.teams.comms import CommsAgent
        from core.connectors import TelegramAdapter

        class Client:
            token = "123:test"

            def __init__(self) -> None:
                self.calls: List[Any] = []

            def send_message(self, chat_id: Any, text: str) -> Dict[str, Any]:
                self.calls.append((chat_id, text))
                return {"ok": True}

        client = Client()
        inputs = {"operation": "send_telegram", "target": "chat-1",
                  "payload": {"text": "hello"}}
        bridge = self.bridge(CommsAgent())
        bridge.gate = self.approving_gate(CommsAgent().manifest, "send_telegram", inputs)
        result = bridge.run("send_telegram", inputs, agent="comms",
                            adapters={"telegram": TelegramAdapter(client)})
        self.assertEqual(result.status, "completed")
        self.assertEqual(client.calls, [("chat-1", "hello")])

    def test_media_through_the_real_delivery_adapter(self):
        from core.connectors import FileDeliveryAdapter
        from core.agents.teams.media import MediaAgent

        target = self.root / "report.pdf"
        target.write_bytes(b"%PDF-1.4 x")

        class Delivery:
            def resolve_within(self, path: str) -> Path:
                resolved = Path(path).resolve()
                if self_root not in resolved.parents:
                    raise RuntimeError("outside the root")
                return resolved

        self_root = self.root.resolve()
        adapter = FileDeliveryAdapter(Delivery())
        from core.approval import DurableApprovalGate
        from core.agents.orchestrator import approval_binding
        from core.agents.teams.media import MANIFEST as MEDIA

        # media is local_write, so the host floor gates it: approve the exact
        # payload, then run it for real.
        gate = DurableApprovalGate(self.root / "gate.db")
        self.addCleanup(gate.close)
        inputs = {"path": "report.pdf", "stage": True}
        token = str(gate.issue(approval_binding(MEDIA, "deliver_artifact", inputs)).token)
        self.assertTrue(gate.grant(token))
        bridge = self.bridge(MediaAgent())
        bridge.gate = gate
        result = bridge.run(
            "deliver_artifact", inputs,
            adapters={"delivery": adapter}, stage_root=self.root)
        self.assertEqual(result.status, "completed")
        self.assertTrue(result.output["staged"])
