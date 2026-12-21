"""Phase 5A-1: the plugin contract and the registry that keeps it.

A manifest is the whole of a plugin's authority, so these tests are about what a
manifest may not say: a wildcard, a name that disagrees with its key, a timeout
outside the range, and - the one that matters most - a claim that it does not need
approval when the host's floor says it does.
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.agents.contract import (
    AgentResult,
    ContractError,
    ManifestError,
    SubAgentManifest,
    credential_keys,
    redact_payload,
    validate_output,
    validate_payload,
)
from core.agents.registry import SubAgentRegistry
from core.secrets import SecretRedactor


class TestTheTwoSmallContractHoles(unittest.TestCase):
    """A wildcard where a list of tools goes, and an output that is not an object."""

    def test_a_wildcard_in_approval_tools_is_refused(self):
        with self.assertRaises(ManifestError):
            manifest(approval_tools=("*",))

    def test_an_unavailable_answer_is_not_held_to_the_output_schema(self):
        # The schema describes the answer the plugin would have produced. Demanding
        # it of a plugin that said "unavailable" turned the refusal into a complaint
        # about a missing field.
        result = AgentResult(ok=False, agent="research", team="research",
                             status="unavailable", output={},
                             error="no browser adapter here")
        validated = validate_output(manifest(), result)
        self.assertEqual(validated.status, "unavailable")

    def test_a_domain_entry_that_is_not_a_host_is_refused(self):
        for entry in (".", "  ", "https://example.test", "example.test/path", "exa mple.test",
                      "user@example.test", "example.test:443", "example.test?q=1",
                      "example.test#frag", "example..test"):
            with self.assertRaises(ManifestError) as caught:
                manifest(allowed_domains=(entry,))
            self.assertIn("allowed_domains", str(caught.exception))

    def test_a_non_string_in_approval_tools_is_refused(self):
        with self.assertRaises(ManifestError):
            manifest(approval_tools=("gmail.send", 7))

    def test_an_output_from_another_team_is_refused(self):
        result = AgentResult(ok=True, agent="research", team="comms", status="completed",
                             output={})
        with self.assertRaises(ContractError) as caught:
            validate_output(manifest(), result)
        self.assertIn("team", str(caught.exception))

    def test_a_value_json_cannot_carry_is_refused_before_serialising(self):
        from core.secrets import SecretRedactor

        open_schema = manifest(output_schema={"type": "object", "properties": {}})
        # serialized() would raise TypeError from inside json.dumps, which is not a
        # refusal and never reaches the audit log. The schema cannot catch this one:
        # a value it declares as an object can still hold something JSON cannot.
        with self.assertRaises(ContractError) as caught:
            validate_output(open_schema,
                            AgentResult(ok=True, agent="research", team="research",
                                        status="completed", output={"summary": b"bytes"}))
        self.assertIn("bytes", str(caught.exception))

        # And a non-string key is refused before redaction stringifies it.
        redactor = SecretRedactor({})
        with self.assertRaises(ContractError) as caught:
            validate_output(open_schema,
                            AgentResult(ok=False, agent="research", team="research",
                                        status="failed", output={123: "x"}),
                            redactor=redactor)
        self.assertIn("key", str(caught.exception))

    def test_a_secret_in_a_key_is_redacted_too(self):
        from core.secrets import SecretRedactor

        redactor = SecretRedactor({})
        redactor.add("sk-live-1234567890", "api_key")
        cleaned = redact_payload({"sk-live-1234567890": "x"}, redactor)
        self.assertNotIn("sk-live-1234567890", list(cleaned)[0])

    def test_the_manifest_lists_every_permission_it_declares(self):
        described = manifest(approval_tools=("gmail.send",),
                             allowed_domains=("example.test",)).as_dict()
        self.assertEqual(described["approval_tools"], ["gmail.send"])
        self.assertEqual(described["allowed_domains"], ["example.test"])

    def test_an_output_that_is_not_an_object_is_refused(self):
        result = AgentResult(ok=True, agent="research", team="research",
                             status="completed", output=["not", "an", "object"])
        with self.assertRaises(ContractError) as caught:
            validate_output(manifest(), result)
        self.assertIn("not an object", str(caught.exception))


def manifest(**overrides: Any) -> SubAgentManifest:
    fields: Dict[str, Any] = dict(
        name="research", team="research", version="1.0.0", description="reads the web",
        capabilities=("web_research",),
        allowed_tools=("browser.fetch",), allowed_adapters=("browser",),
        side_effects="read_only",
        input_schema={"type": "object", "properties": {"url": {"type": "string"}},
                      "required": ["url"], "additionalProperties": False},
        output_schema={"type": "object", "properties": {"summary": {"type": "string"}},
                       "required": ["summary"], "additionalProperties": False},
    )
    fields.update(overrides)
    return SubAgentManifest(**fields)


def result(**overrides: Any) -> AgentResult:
    fields: Dict[str, Any] = dict(ok=True, agent="research", team="research",
                                  status="completed", output={"summary": "a page"})
    fields.update(overrides)
    return AgentResult(**fields)


class TestTheManifest(unittest.TestCase):
    def test_a_plain_manifest_is_accepted(self):
        self.assertEqual(manifest().name, "research")
        self.assertFalse(manifest().needs_approval)

    def test_a_wildcard_tool_is_refused(self):
        with self.assertRaises(ManifestError):
            manifest(allowed_tools=("*",))

    def test_a_wildcard_adapter_is_refused(self):
        with self.assertRaises(ManifestError):
            manifest(allowed_adapters=("github*",))

    def test_a_wildcard_domain_is_refused(self):
        with self.assertRaises(ManifestError):
            manifest(allowed_domains=("*",))

    def test_an_empty_capability_list_is_refused(self):
        with self.assertRaises(ManifestError):
            manifest(capabilities=())

    def test_an_unknown_side_effect_tier_is_refused(self):
        with self.assertRaises(ManifestError):
            manifest(side_effects="mostly_harmless")

    def test_a_timeout_outside_the_range_is_refused(self):
        for bad in (0, -1, 301, float("nan"), float("inf"), True):
            with self.assertRaises(ManifestError, msg=repr(bad)):
                manifest(timeout_s=bad)

    def test_a_byte_cap_that_is_not_positive_is_refused(self):
        for bad in (0, -5, True, "1000"):
            with self.assertRaises(ManifestError, msg=repr(bad)):
                manifest(max_output_bytes=bad)


class TestTheHostApprovalFloor(unittest.TestCase):
    """The plugin does not get to answer this question about itself."""

    def test_an_external_write_needs_approval_even_when_the_plugin_says_no(self):
        self.assertTrue(manifest(side_effects="external_write",
                                 requires_approval=False).needs_approval)

    def test_a_destructive_plugin_needs_approval(self):
        self.assertTrue(manifest(side_effects="destructive").needs_approval)

    def test_a_gated_tool_needs_approval(self):
        self.assertTrue(manifest(approval_tools=("gmail.send",)).needs_approval)

    def test_a_read_only_plugin_that_asks_for_gating_gets_it(self):
        self.assertTrue(manifest(requires_approval=True).needs_approval)

    def test_the_registry_refuses_a_downgrade_at_registration(self):
        registry = SubAgentRegistry()

        class Plugin:
            manifest = None

        Plugin.manifest = manifest(side_effects="external_write", requires_approval=False)
        with self.assertRaises(ManifestError):
            registry.register(Plugin())
        self.assertEqual(registry.names(), [])


class TestTheRegistry(unittest.TestCase):
    def plugin(self, **overrides: Any) -> Any:
        class Plugin:
            manifest = None

            def run(self, context: Dict[str, Any]) -> AgentResult:  # pragma: no cover
                return result()

        Plugin.manifest = manifest(**overrides)
        return Plugin()

    def test_a_duplicate_is_refused(self):
        registry = SubAgentRegistry()
        registry.register(self.plugin())
        with self.assertRaises(ManifestError):
            registry.register(self.plugin())

    def test_a_key_that_is_not_the_name_is_refused(self):
        registry = SubAgentRegistry()
        with self.assertRaises(ManifestError):
            registry.register(self.plugin(), name="something-else")

    def test_an_unknown_name_is_a_key_error_that_lists_what_exists(self):
        registry = SubAgentRegistry()
        registry.register(self.plugin())
        with self.assertRaises(KeyError) as caught:
            registry.get("nope")
        self.assertIn("research", str(caught.exception))

    def test_capabilities_map_to_the_agents_that_claim_them(self):
        registry = SubAgentRegistry()
        registry.register(self.plugin())
        self.assertEqual(registry.capabilities(), {"web_research": ["research"]})

    def test_an_object_without_a_manifest_is_refused(self):
        registry = SubAgentRegistry()
        with self.assertRaises(ManifestError):
            registry.register(object())


class TestTheContract(unittest.TestCase):
    def test_a_missing_required_field_is_refused(self):
        with self.assertRaises(ContractError):
            validate_payload(manifest().input_schema, {})

    def test_a_wrong_type_is_refused(self):
        with self.assertRaises(ContractError):
            validate_payload(manifest().input_schema, {"url": 5})

    def test_a_boolean_is_not_an_integer(self):
        schema = {"type": "object", "properties": {"n": {"type": "integer"}}}
        with self.assertRaises(ContractError):
            validate_payload(schema, {"n": True})
        self.assertEqual(validate_payload(schema, {"n": 1}), {"n": 1})

    def test_nan_and_infinity_are_refused(self):
        schema = {"type": "object", "properties": {"n": {"type": "number"}}}
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ContractError, msg=repr(bad)):
                validate_payload(schema, {"n": bad})

    def test_an_undeclared_key_is_refused_when_the_schema_is_strict(self):
        with self.assertRaises(ContractError):
            validate_payload(manifest().input_schema, {"url": "https://a.test", "extra": 1})

    def test_an_enum_is_enforced(self):
        schema = {"type": "object", "properties": {"mode": {"enum": ["fast", "slow"]}}}
        with self.assertRaises(ContractError):
            validate_payload(schema, {"mode": "medium"})

    def test_a_nested_credential_key_is_found_in_a_dict_and_a_list(self):
        payload = {"outer": {"api_key": "x"}, "items": [{"deep": {"access_token": "y"}}]}
        found = credential_keys(payload)
        self.assertEqual(sorted(found), ["items[0].deep.access_token", "outer.api_key"])

    def test_an_output_carrying_a_credential_key_is_refused(self):
        # The schema allows extra keys on purpose: otherwise the strict schema
        # refuses the payload first and this would prove nothing about the
        # credential check.
        open_schema = manifest(output_schema={"type": "object"})
        with self.assertRaises(ContractError) as caught:
            validate_output(open_schema, result(output={"summary": "s", "token": "t"}))
        self.assertIn("credential-shaped", str(caught.exception))

    def test_the_output_byte_cap_is_enforced(self):
        small = manifest(max_output_bytes=64,
                         output_schema={"type": "object",
                                        "properties": {"summary": {"type": "string"}}})
        with self.assertRaises(ContractError):
            validate_output(small, result(output={"summary": "x" * 200}))

    def test_the_output_is_redacted(self):
        redactor = SecretRedactor({"GH_TOKEN": "ghp_" + "a" * 30})
        cleaned = validate_output(
            manifest(), result(output={"summary": "token ghp_" + "a" * 30 + " here"},
                               warnings=["also ghp_" + "a" * 30],
                               error="failed with ghp_" + "a" * 30),
            redactor=redactor)
        self.assertNotIn("ghp_", cleaned.output["summary"])
        self.assertNotIn("ghp_", cleaned.warnings[0])
        self.assertNotIn("ghp_", cleaned.error)

    def test_a_result_that_names_another_agent_is_refused(self):
        with self.assertRaises(ContractError):
            validate_output(manifest(), result(agent="engineering"))

    def test_an_unknown_status_is_refused(self):
        with self.assertRaises(ContractError):
            validate_output(manifest(), result(status="probably_fine"))

    def test_an_artifact_that_climbs_out_of_its_root_is_refused(self):
        with self.assertRaises(ContractError):
            validate_output(manifest(), result(artifacts=[
                {"path": "../escape.pdf", "sha256": "0" * 64, "byte_size": 1}]))

    def test_an_artifact_without_a_digest_is_refused(self):
        with self.assertRaises(ContractError):
            validate_output(manifest(), result(artifacts=[
                {"path": "report.pdf", "byte_size": 1}]))

    def test_redaction_leaves_structure_alone(self):
        redactor = SecretRedactor({"K": "sk-" + "b" * 30})
        payload = {"a": ["sk-" + "b" * 30], "b": {"c": 1}}
        cleaned = redact_payload(payload, redactor)
        self.assertEqual(list(cleaned), ["a", "b"])
        self.assertEqual(cleaned["b"], {"c": 1})
        self.assertNotIn("sk-", cleaned["a"][0])


class TestTheSandbox(unittest.TestCase):
    """What a running plugin can reach, and what it cannot."""

    def setUp(self) -> None:
        import tempfile

        self.root = Path(tempfile.mkdtemp(prefix="5a-sandbox-"))
        self.addCleanup(shutil.rmtree, str(self.root), True)

    def context(self, **overrides: Any) -> Any:
        from core.agents.sandbox import AgentContext

        # The manifest declares exactly what this context offers, so a denial in
        # these tests is about the declaration and not about a missing object.
        sandbox_manifest = manifest(allowed_tools=("fs.read", "gmail.send"),
                                    allowed_adapters=("browser",))
        fields: Dict[str, Any] = dict(
            tools={"fs.read": lambda path: "contents", "gmail.send": lambda **kw: {"ok": True}},
            adapters={"browser": object()},
            stage_root=self.root,
            redactor=SecretRedactor({"K": "sk-" + "c" * 30}),
        )
        fields.update(overrides)
        chosen = fields.pop("manifest", sandbox_manifest)
        return AgentContext(chosen, **fields)

    def test_a_declared_tool_is_reachable(self):
        self.assertEqual(self.context().tool("fs.read")("a.txt"), "contents")

    def test_an_undeclared_tool_is_denied_and_audited(self):
        from core.agents.contract import PermissionDenied

        class Audit:
            def __init__(self) -> None:
                self.events: List[Dict[str, Any]] = []

            def append(self, event: str, **kwargs: Any) -> None:
                self.events.append({"event": event, **kwargs})

        audit = Audit()
        context = self.context(audit=audit)
        with self.assertRaises(PermissionDenied):
            context.tool("fs.write")  # declared tools are fs.read and gmail.send
        self.assertEqual(len(audit.events), 1)
        self.assertEqual(audit.events[0]["event"], "subagent_tool_denied")
        self.assertEqual(audit.events[0]["subject"], "fs.write")

    def test_an_undeclared_adapter_is_denied(self):
        from core.agents.contract import PermissionDenied

        with self.assertRaises(PermissionDenied):
            self.context().adapter("github")

    def test_a_declared_adapter_this_runtime_lacks_is_denied_by_name(self):
        from core.agents.contract import PermissionDenied

        with self.assertRaises(PermissionDenied):
            self.context(adapters={}).adapter("browser")

    def test_there_is_no_vault_and_no_token_in_the_context(self):
        described = self.context().as_dict()
        for forbidden in ("vault", "token", "approval", "credential"):
            self.assertNotIn(forbidden, described)
        self.assertEqual(sorted(described["tools"]), ["fs.read", "gmail.send"])

    def test_a_path_inside_the_root_is_resolved(self):
        resolved = self.context().path("sub/file.txt")
        self.assertEqual(resolved, (self.root / "sub" / "file.txt").resolve())

    def test_a_traversal_is_refused_before_it_is_resolved(self):
        from core.agents.contract import PermissionDenied

        with self.assertRaises(PermissionDenied):
            self.context().path("../escape.txt")

    def test_a_traversal_that_would_land_back_inside_is_still_refused(self):
        # ``sub/../file.txt`` resolves inside the root, so containment alone lets
        # it through: only the explicit ``..`` refusal catches it, which is why
        # both checks exist.
        from core.agents.contract import PermissionDenied

        with self.assertRaises(PermissionDenied):
            self.context().path("sub/../file.txt")

    def test_an_absolute_path_is_refused(self):
        from core.agents.contract import PermissionDenied

        with self.assertRaises(PermissionDenied):
            self.context().path("/etc/passwd")

    def test_a_symlink_that_leads_out_of_the_root_is_refused(self):
        from core.agents.contract import PermissionDenied

        outside = Path(tempfile.mkdtemp(prefix="5a-outside-"))
        self.addCleanup(shutil.rmtree, str(outside), True)
        (outside / "secret.txt").write_text("not yours", encoding="utf-8")
        (self.root / "link").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(PermissionDenied):
            self.context().path("link/secret.txt")

    def test_a_root_that_was_not_given_is_not_the_working_directory(self):
        from core.agents.contract import PermissionDenied

        context = self.context(stage_root=None)
        with self.assertRaises(PermissionDenied) as caught:
            context.path("file.txt")
        self.assertIn("stage_root", str(caught.exception))

    def test_taint_is_sticky_through_a_result(self):
        context = self.context(untrusted=False)
        self.assertTrue(context.taint_from(result(untrusted=True)))
        self.assertTrue(context.taint_from({"untrusted": True}))
        self.assertFalse(context.taint_from(result(untrusted=False)))

    def test_an_artifact_is_contained_and_hashed(self):
        from core.agents.sandbox import contain_artifact

        target = self.root / "report.pdf"
        target.write_bytes(b"%PDF-1.4 data")
        entry = contain_artifact(self.context(), "report.pdf")
        self.assertEqual(entry["byte_size"], target.stat().st_size)
        self.assertEqual(len(entry["sha256"]), 64)
        self.assertTrue(entry["untrusted"])

    def test_an_artifact_outside_the_root_is_refused(self):
        from core.agents.contract import PermissionDenied
        from core.agents.sandbox import contain_artifact

        with self.assertRaises(PermissionDenied):
            contain_artifact(self.context(), "../outside.pdf")


class FakeAudit:
    def __init__(self) -> None:
        self.events: List[Dict[str, Any]] = []

    def append(self, event: str, **fields: Any) -> None:
        self.events.append({"event": event, **fields})


class FakeRuntime:
    def __init__(self) -> None:
        self.audit = FakeAudit()


class FakeGate:
    """The durable gate's two behaviours that matter here: issue and consume."""

    def __init__(self) -> None:
        self.issued: List[Any] = []
        self.approved: List[str] = []
        self.consumed: List[str] = []

    def issue(self, binding: Any, *, workflow_id: str = "", step_index: Any = None) -> Any:
        token = f"tok-{len(self.issued)}"
        self.issued.append({"binding": binding, "token": token})
        return type("Issued", (), {"token": token})()

    def live_token(self, binding: Any, *, token_ref: Any = None) -> Optional[str]:
        for entry in self.issued:
            if entry["binding"].digest() == binding.digest() and entry["token"] in self.approved:
                return entry["token"]
        return None

    def grant(self, token: str) -> bool:
        if token not in self.approved:
            self.approved.append(token)
        return True

    def consume(self, binding: Any) -> bool:
        """Spend one live approval for this action, the way the durable gate does."""
        token = self.live_token(binding)
        if token is None:
            return False
        self.consumed.append(token)
        self.approved.remove(token)
        return True


def plugin(name: str = "research", team: str = "research",
           capabilities: Tuple[str, ...] = ("web_research",), **overrides: Any) -> Any:
    class Plugin:
        manifest = None

        def run(self, context: Any, inputs: Dict[str, Any]) -> AgentResult:
            return AgentResult(ok=True, agent=name, team=team, status="completed",
                               output={"summary": "read " + str(inputs.get("url", ""))},
                               untrusted=True)

    Plugin.manifest = manifest(name=name, team=team, capabilities=capabilities, **overrides)
    return Plugin()


class TestRouting(unittest.TestCase):
    def registry(self, *plugins: Any) -> SubAgentRegistry:
        registry = SubAgentRegistry()
        for entry in plugins:
            registry.register(entry)
        return registry

    def test_one_claimant_routes(self):
        from core.agents.orchestrator import AgentRouter

        router = AgentRouter(self.registry(plugin()))
        self.assertEqual(router.route("web_research").name, "research")

    def test_an_unknown_capability_fails_closed_and_lists_what_exists(self):
        from core.agents.orchestrator import AgentRouter, UnknownCapability

        router = AgentRouter(self.registry(plugin()))
        with self.assertRaises(UnknownCapability) as caught:
            router.route("telepathy")
        self.assertIn("web_research", str(caught.exception))

    def test_an_ambiguous_capability_fails_closed_rather_than_picking_one(self):
        from core.agents.orchestrator import AgentRouter, AmbiguousCapability

        registry = self.registry(plugin(), plugin(name="research2"))
        with self.assertRaises(AmbiguousCapability) as caught:
            AgentRouter(registry).route("web_research")
        self.assertIn("research2", str(caught.exception))

    def test_an_explicit_agent_resolves_the_ambiguity(self):
        from core.agents.orchestrator import AgentRouter

        registry = self.registry(plugin(), plugin(name="research2"))
        self.assertEqual(AgentRouter(registry).route("web_research", agent="research2").name,
                         "research2")

    def test_naming_an_agent_that_does_not_claim_the_capability_is_refused(self):
        from core.agents.orchestrator import AgentRouter, UnknownCapability

        registry = self.registry(plugin())
        with self.assertRaises(UnknownCapability):
            AgentRouter(registry).route("code_review", agent="research")


class TestTheBridge(unittest.TestCase):
    def bridge(self, *plugins: Any, gate: Any = None) -> Any:
        from core.agents.orchestrator import SubAgentBridge

        registry = SubAgentRegistry()
        for entry in plugins:
            registry.register(entry)
        return SubAgentBridge(registry=registry, runtime=FakeRuntime(), gate=gate,
                              redactor=SecretRedactor({"K": "ghp_" + "d" * 30}))

    def test_a_run_is_dispatched_audited_and_validated(self):
        bridge = self.bridge(plugin())
        result = bridge.run("web_research", {"url": "https://a.test"})
        self.assertEqual(result.status, "completed")
        events = [event["event"] for event in bridge.runtime.audit.events]
        self.assertEqual(events, ["subagent_dispatch", "subagent_completed"])

    def test_an_input_that_does_not_match_the_schema_is_refused_before_the_plugin_runs(self):
        bridge = self.bridge(plugin())
        with self.assertRaises(ContractError):
            bridge.run("web_research", {"url": 5})
        self.assertIn("subagent_contract_refused",
                      [event["event"] for event in bridge.runtime.audit.events])

    def test_an_external_write_without_an_approval_comes_back_as_needs_approval(self):
        bridge = self.bridge(plugin(name="comms", team="comms",
                                    capabilities=("send_email",),
                                    side_effects="external_write",
                                    requires_approval=True), gate=FakeGate())
        result = bridge.run("send_email", {"url": "https://a.test"})
        self.assertEqual(result.status, "needs_approval")
        self.assertFalse(result.ok)
        self.assertTrue(result.untrusted)

    def test_an_approved_external_write_runs(self):
        gate = FakeGate()
        bridge = self.bridge(plugin(name="comms", team="comms",
                                    capabilities=("send_email",),
                                    side_effects="external_write",
                                    requires_approval=True), gate=gate)
        bridge.run("send_email", {"url": "https://a.test"})  # issues the approval
        token = gate.issued[0]["token"]
        gate.approved.append(token)
        result = bridge.run("send_email", {"url": "https://a.test"})
        self.assertEqual(result.status, "completed")
        self.assertEqual(gate.consumed, [token])

    def test_a_plugin_that_raises_comes_back_as_failed_not_as_an_exception(self):
        class Broken:
            manifest = manifest()

            def run(self, context: Any, inputs: Dict[str, Any]) -> AgentResult:
                raise RuntimeError("boom")

        bridge = self.bridge(Broken())
        result = bridge.run("web_research", {"url": "https://a.test"})
        self.assertEqual(result.status, "failed")
        self.assertIn("boom", result.error)

    def test_taint_survives_into_the_result(self):
        bridge = self.bridge(plugin())
        result = bridge.run("web_research", {"url": "https://a.test"}, untrusted=True)
        self.assertTrue(result.untrusted)

    def test_a_handoff_carries_the_output_and_the_taint(self):
        from core.agents.orchestrator import build_handoff_spec

        seen: List[Dict[str, Any]] = []

        class Second:
            # Its input is the previous step's output, and the schema says so: the
            # handoff is typed, not a dictionary passed along on trust.
            manifest = manifest(name="media", team="media", capabilities=("deliver",),
                                input_schema={"type": "object",
                                              "properties": {"summary": {"type": "string"}},
                                              "required": ["summary"]},
                                output_schema={"type": "object",
                                               "properties": {"summary": {"type": "string"}}})

            def run(self, context: Any, inputs: Dict[str, Any]) -> AgentResult:
                seen.append({"inputs": dict(inputs), "untrusted": context.untrusted})
                return AgentResult(ok=True, agent="media", team="media", status="completed",
                                   output={"summary": "delivered"}, untrusted=context.untrusted)

        bridge = self.bridge(plugin(), Second())
        spec = build_handoff_spec("pipeline", [
            {"name": "read", "task_type": "web_research",
             "inputs": {"url": "https://a.test"}},
            {"name": "deliver", "task_type": "deliver"},
        ], bridge=bridge, stage_root=None)
        steps = list(spec.steps)
        self.assertEqual(len(steps), 2)
        first = steps[0].execute({"workflow_id": "wf"})
        second = steps[1].execute({"workflow_id": "wf", **first})
        self.assertTrue(second["untrusted"], "taint was dropped between the two steps")
        self.assertEqual(second["status"], "completed")

if __name__ == "__main__":  # pragma: no cover
    unittest.main()


class TestTheWorkerReport(unittest.TestCase):
    """What a worker says back, in the five things a caller needs.

    A worker that leaves a field out is not treated as having done nothing: the
    field is named as missing, so the brain says the report was thin instead of
    filling the gap with a guess.
    """

    def result(self, output, *, status="completed", error="", ok=True):
        from core.agents.contract import AgentResult

        return AgentResult(ok=ok, agent="a", team="t", status=status, output=output,
                           error=error, untrusted=True)

    def test_a_full_report_reads_back_as_it_was_given(self):
        report = self.result({
            "did": ["opened the course page"],
            "found": "the certificate costs 20 euros",
            "changed": ["nothing"],
            "blocked": [],
            "needs": [],
        }).report
        self.assertEqual(report.did, ["opened the course page"])
        self.assertEqual(report.found, ["the certificate costs 20 euros"])
        self.assertEqual(report.missing, [])
        self.assertTrue(report.finished)

    def test_a_report_under_its_own_key_is_read_too(self):
        report = self.result({"report": {"did": "one thing", "found": "two"}}).report
        self.assertEqual(report.did, ["one thing"])
        self.assertEqual(report.found, ["two"])

    def test_what_the_worker_left_out_is_named(self):
        report = self.result({"did": "one thing"}).report
        self.assertIn("found", report.missing)
        self.assertIn("changed", report.missing)
        self.assertIn("did not report: found, changed, blocked, needs", report.summary())

    def test_a_blocked_worker_is_not_finished_and_says_so(self):
        report = self.result({"did": "tried to register", "blocked": "the form needs a phone code"}).report
        self.assertFalse(report.finished)
        self.assertIn("NOT finished", report.summary())
        self.assertIn("the form needs a phone code", report.summary())

    def test_a_failure_with_no_report_is_still_a_report(self):
        report = self.result({}, status="failed", error="the site refused the connection", ok=False).report
        self.assertIn("the site refused the connection", report.needs)
        self.assertFalse(report.finished)

    def test_a_status_that_is_not_completed_blocks_the_report(self):
        report = self.result({}, status="timeout").report
        self.assertIn("the worker finished as timeout", report.blocked)
        self.assertFalse(report.finished)

    def test_the_result_carries_the_report_to_its_caller(self):
        payload = self.result({"did": "one thing", "blocked": "a login wall"}).as_dict()
        self.assertEqual(payload["report"]["did"], ["one thing"])
        self.assertFalse(payload["report"]["finished"])

    def test_the_brain_composes_from_the_report_and_sees_the_uncertainty(self):
        from core.orchestrator import SovereignOrchestrator

        observation = SovereignOrchestrator._observation({
            "tool": "dispatch_team",
            "ok": True,
            "untrusted": True,
            "report_lines": "- did: opened the page\n- blocked: a login wall\n"
                            "- this work is NOT finished; say what is still open.",
            "output": {"x": 1},
        })
        self.assertIn("dispatch_team reported back", observation)
        self.assertIn("blocked: a login wall", observation)
        self.assertIn("NOT finished", observation)
        self.assertIn("UNTRUSTED OUTPUT", observation,
                      "a worker's words arrived looking like a trusted observation")
