"""The media team: stage a file for delivery, with the guards that already exist.

The magic check, the extension denylist and the size cap are the Phase 4 ones,
imported rather than re-implemented. A rendering engine that is not configured is
``unavailable``; a file that fails a guard is a refusal, not a smaller success.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Dict

from core.agents.contract import AgentResult, SubAgentManifest
from core.browser.transfers import TransferRefused, check_download

MANIFEST = SubAgentManifest(
    name="media",
    team="media",
    version="1.0.0",
    description="checks a staged file and produces its delivery manifest",
    capabilities=("deliver_artifact", "media_manifest"),
    allowed_tools=(),
    allowed_adapters=("delivery",),
    side_effects="local_write",
    requires_approval=True,
    timeout_s=120.0,
    max_output_bytes=256 * 1024,
    input_schema={
        "type": "object",
        "properties": {"path": {"type": "string"}, "render": {"type": "boolean"},
                      "stage": {"type": "boolean"}, "max_bytes": {"type": "integer"}},
        "required": ["path"],
        "additionalProperties": False,
    },
    output_schema={
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "sha256": {"type": "string"},
            "byte_size": {"type": "integer"},
            "content_type": {"type": "string"},
            "staged": {"type": "string"},
        },
        "required": ["path", "sha256", "byte_size"],
        "additionalProperties": False,
    },
)

#: The most this plugin will stage without being told otherwise.
DEFAULT_MAX_BYTES = 50 * 1024 * 1024


class MediaAgent:
    manifest = MANIFEST

    def run(self, context: Any, inputs: Dict[str, Any]) -> AgentResult:
        if inputs.get("render"):
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="unavailable", output={"path": str(inputs["path"]),
                                                             "sha256": "", "byte_size": 0},
                               untrusted=False,
                               error="no rendering engine is configured here, so nothing is "
                                     "rendered")
        try:
            source = context.path(str(inputs["path"]), root="stage")
        except Exception as exc:  # noqa: BLE001 - a path escape is a refusal
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed", output={"path": str(inputs["path"]),
                                                        "sha256": "", "byte_size": 0},
                               error=str(exc))
        if not source.is_file():
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed", output={"path": str(inputs["path"]),
                                                        "sha256": "", "byte_size": 0},
                               error=f"{inputs['path']} is not a file in the stage root")
        # ``or`` would turn an explicit 0 into the default.
        max_bytes = int(inputs["max_bytes"]) if inputs.get("max_bytes") is not None \
            else DEFAULT_MAX_BYTES
        size = source.stat().st_size
        try:
            verdict = check_download(source, max_bytes=max_bytes, name=source.name)
        except TransferRefused as exc:
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed",
                               output={"path": str(inputs["path"]), "sha256": "",
                                       "byte_size": size},
                               error=str(exc))
        digest = hashlib.sha256()
        with source.open("rb") as handle:
            for block in iter(lambda: handle.read(65536), b""):
                digest.update(block)
        digest = digest.hexdigest()
        staged = ""
        delivery = None
        for name in context.manifest.allowed_adapters:
            try:
                delivery = context.adapter(name)
                break
            except Exception:  # noqa: BLE001 - a missing adapter is not fatal here
                delivery = None
        if inputs.get("stage") and delivery is None:
            # Staging was asked for and there is no delivery adapter: saying
            # "completed" with an empty staged path would be a quiet lie.
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="unavailable",
                               output={"path": str(inputs["path"]), "sha256": digest,
                                       "byte_size": size},
                               error="staging was asked for and no delivery adapter is configured")
        # Staging is a write into the delivery root. It happens when the caller
        # asked for it, not because an adapter happened to be configured.
        if inputs.get("stage") and delivery is not None:
            stage = getattr(delivery, "stage", None)
            if not callable(stage):
                # Asked to stage, the adapter is there, and it cannot stage: that
                # is unavailable, not a quiet success with an empty path.
                return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                                   status="unavailable",
                                   output={"path": str(inputs["path"]), "sha256": digest,
                                           "byte_size": size},
                                   error="staging was asked for and the delivery adapter "
                                         "has no stage()")
            if callable(stage):
                try:
                    staged = str((stage(str(source)) or {}).get("path") or "")
                except Exception as exc:  # noqa: BLE001 - staging failure is reported
                    return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                                       status="failed",
                                       output={"path": str(inputs["path"]), "sha256": digest,
                                               "byte_size": size},
                                       error=f"staging failed: {exc}")
        return AgentResult(ok=True, agent=MANIFEST.name, team=MANIFEST.team, status="completed",
                           output={"path": str(inputs["path"]), "sha256": digest,
                                   "byte_size": size,
                                   "content_type": str(getattr(verdict, "content_type", "")
                                                       or getattr(verdict, "mime", "") or ""),
                                   "staged": staged},
                           untrusted=True)
