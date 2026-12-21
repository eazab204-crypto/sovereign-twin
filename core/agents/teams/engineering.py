"""The engineering team: look at a workspace, and propose - never run.

Two tiers, kept apart on purpose. Reading a tree or a file is ``read_only`` and
runs under the workspace root the caller named. Writing a patch is ``local_write``
and is gated, and nothing here executes a shell or reaches the network: a plugin
that could run what it read would make the read tier meaningless.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from core.agents.contract import AgentResult, SubAgentManifest

MANIFEST = SubAgentManifest(
    name="engineering",
    team="engineering",
    version="1.0.0",
    description="inspects a workspace and proposes changes inside it",
    capabilities=("code_inspect", "code_plan"),
    allowed_tools=(),
    allowed_adapters=(),
    side_effects="local_write",
    requires_approval=True,
    timeout_s=120.0,
    max_output_bytes=512 * 1024,
    input_schema={
        "type": "object",
        "properties": {
            "action": {"enum": ["tree", "read", "plan"]},
            "path": {"type": "string"},
            "max_entries": {"type": "integer"},
        },
        "required": ["action"],
        "additionalProperties": False,
    },
    output_schema={
        "type": "object",
        "properties": {
            "action": {"type": "string"},
            "entries": {"type": "array", "items": {"type": "string"}},
            "content": {"type": "string"},
            "plan": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["action"],
        "additionalProperties": False,
    },
)

#: How many directory entries one tree read may return.
DEFAULT_ENTRIES = 200


class EngineeringAgent:
    manifest = MANIFEST

    def run(self, context: Any, inputs: Dict[str, Any]) -> AgentResult:
        action = str(inputs.get("action") or "tree")
        if action == "plan":
            # A plan is a proposal, not an edit: no path is touched.
            steps = [f"inspect {inputs.get('path') or 'the workspace'}",
                     "write the change behind an approval",
                     "run the offline suite"]
            return AgentResult(ok=True, agent=MANIFEST.name, team=MANIFEST.team,
                               status="completed", output={"action": "plan", "plan": steps},
                               untrusted=False)
        root = context.workspace_root
        if root is None:
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="unavailable", output={"action": action},
                               untrusted=False,
                               error="no workspace_root was given, so there is nothing to inspect")
        if action == "tree":
            # ``or`` would turn an explicit 0 into the default.
            limit = int(inputs["max_entries"]) if inputs.get("max_entries") is not None \
                else DEFAULT_ENTRIES
            if isinstance(inputs.get("max_entries"), bool):
                return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                                   status="failed", output={"action": "tree"},
                                   error="max_entries is an integer, not a boolean")
            if limit < 0:
                return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                                   status="failed", output={"action": "tree"},
                                   error=f"max_entries cannot be negative, not {limit}")
            entries: List[str] = []
            for path in sorted(root.rglob("*")):
                relative = path.relative_to(root)
                if any(part.startswith(".") for part in relative.parts):
                    continue
                if len(entries) >= limit:
                    break
                # as_posix: the entry is data another step compares, so it reads
                # the same on Windows as on Linux.
                entries.append(relative.as_posix())
            return AgentResult(ok=True, agent=MANIFEST.name, team=MANIFEST.team,
                               status="completed", output={"action": "tree", "entries": entries},
                               untrusted=False)
        try:
            target = context.path(str(inputs.get("path") or ""), root="workspace")
        except Exception as exc:  # noqa: BLE001 - a path escape is a refusal, not a crash
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed", output={"action": "read"}, error=str(exc))
        if not target.is_file():
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed", output={"action": "read"},
                               error=f"{inputs.get('path')!r} is not a file in the workspace")
        # Read what is going to be returned, not the whole file and then a slice
        # of it: a 2 GB log would be read into memory to hand back 100 KB.
        import codecs

        with target.open("rb") as handle:
            chunk = handle.read(200_000)
        # The incremental decoder buffers a partial multi-byte sequence instead of
        # failing on it, and ``final`` is True only when the read ended before the
        # cap: a character cut in half at exactly the cap is then reported as one
        # replacement character rather than as a decode error.
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        text = decoder.decode(chunk, final=len(chunk) < 200_000)
        return AgentResult(ok=True, agent=MANIFEST.name, team=MANIFEST.team, status="completed",
                           output={"action": "read", "content": text[:100_000]},
                           untrusted=False)
