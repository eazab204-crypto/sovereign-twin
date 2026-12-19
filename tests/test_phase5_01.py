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
from typing import Any, Dict, Optional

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
        with self.assertRaises(ContractError):
            validate_output(manifest(), result(output={"summary": "s", "token": "t"}))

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


if __name__ == "__main__":  # pragma: no cover
    unittest.main()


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
