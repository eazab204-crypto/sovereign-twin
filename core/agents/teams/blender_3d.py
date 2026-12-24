"""The Blender specialist: the workforce tier that actually runs the tool.

The Phase 2 3D team validates manifests and never executes anything. This one does the other
half: it takes operations, runs them through the bridge in one Blender, and reports what came
back. It is a specialist in the same sense as the others - a manifest, a capability, an
`AgentResult` - so a plan can delegate to it and a reviewer can hold it to its contract.

When there is no Blender the agent says `unavailable` and claims nothing. That is the one
distinction this project has paid for repeatedly: a step that could not run is not a step that
passed.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List

from core.agents.contract import AgentResult, SubAgentManifest
from core.blender.bridge import BlenderBridge, BlenderUnavailable

MANIFEST = SubAgentManifest(
    name="blender_3d",
    team="blender_3d",
    version="1.0.0",
    description="runs Blender operations through the bridge and reports what came back",
    capabilities=("blender_execute",),
    allowed_tools=(),
    allowed_adapters=(),
    side_effects="local_write",
    requires_approval=True,
    timeout_s=300.0,
    max_output_bytes=4 * 1024 * 1024,
    input_schema={
        "type": "object",
        "properties": {
            "operations": {"type": "array", "items": {"type": "object"}},
            "empty_scene": {"type": "boolean"},
            "blend": {"type": "string"},
        },
        "required": ["operations"],
        "additionalProperties": False,
    },
    output_schema={
        "type": "object",
        "properties": {
            "status": {"type": "string"},
            "implementation": {"type": "string"},
            "blender_version": {"type": "string"},
            "steps": {"type": "array", "items": {"type": "object"}},
            "result": {"type": "object"},
            "error": {"type": "string"},
        },
        "required": ["status", "steps"],
        "additionalProperties": False,
    },
)


def blender_path() -> str:
    """The Blender this agent would run: BLENDER_PATH, or nothing."""
    return os.environ.get("BLENDER_PATH", "")


class Blender3DAgent:
    manifest = MANIFEST

    def run(self, context: Any, inputs: Dict[str, Any]) -> AgentResult:
        operations = inputs.get("operations") or []
        if not operations:
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed", output={"status": "failed", "steps": []},
                               error="blender_execute needs at least one operation")
        executable = inputs.get("blender") or blender_path()
        try:
            bridge = BlenderBridge(executable=executable, timeout_s=MANIFEST.timeout_s,
                                   blend=str(inputs.get("blend") or ""))
        except BlenderUnavailable as missing:  # pragma: no cover - defensive
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="unavailable", output={"status": "unavailable", "steps": []},
                               error=str(missing))
        steps = [(step.get("operation", ""), step.get("parameters") or {})
                 for step in operations]
        try:
            result = bridge.run_many(steps, empty_scene=bool(inputs.get("empty_scene")))
        except BlenderUnavailable as missing:
            return AgentResult(
                # No Blender is not a failure of the work: nothing ran, and saying
                # "unavailable" keeps a green from appearing where no step happened.
                ok=False, agent=MANIFEST.name, team=MANIFEST.team, status="unavailable",
                output={"status": "unavailable", "steps": []}, untrusted=False,
                error=str(missing))

        output = {"status": result.status, "implementation": result.implementation,
                  "blender_version": result.blender_version, "steps": result.steps,
                  "result": result.result, "error": result.error}
        return AgentResult(ok=result.ok, agent=MANIFEST.name, team=MANIFEST.team,
                           status="completed" if result.ok else "failed", output=output,
                           error=result.error,
                           artifacts=[] if result.ok else [])

    def capabilities(self) -> List[str]:
        return list(MANIFEST.capabilities)


def agent() -> Blender3DAgent:
    return Blender3DAgent()
