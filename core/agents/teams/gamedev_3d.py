"""The 3D team: check an asset manifest and build a build manifest, honestly.

The work here is validation: budgets, naming, and whether the files a scene
claims are actually inside the stage root. Nothing is rendered and nothing is
executed. An engine that is not installed is reported as ``unavailable`` - a
plugin that pretended to build would be worse than one that says it cannot.
"""
from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from typing import Any, Dict, List

from core.agents.contract import AgentResult, SubAgentManifest

MANIFEST = SubAgentManifest(
    name="gamedev_3d",
    team="gamedev_3d",
    version="1.0.0",
    description="validates a 3D asset manifest and reports a build manifest",
    capabilities=("asset_validate", "build_manifest"),
    allowed_tools=(),
    allowed_adapters=(),
    side_effects="local_write",
    requires_approval=True,
    timeout_s=120.0,
    max_output_bytes=512 * 1024,
    input_schema={
        "type": "object",
        "properties": {
            "assets": {"type": "array", "items": {"type": "object"}},
            "max_triangles": {"type": "integer"},
            "max_lod": {"type": "integer"},
        },
        "required": ["assets"],
        "additionalProperties": False,
    },
    output_schema={
        "type": "object",
        "properties": {
            "valid": {"type": "boolean"},
            "problems": {"type": "array", "items": {"type": "string"}},
            "assets": {"type": "array", "items": {"type": "object"}},
            "engine": {"type": "string"},
        },
        "required": ["valid", "problems"],
        "additionalProperties": False,
    },
)

#: Engines this plugin knows how to look for, and never runs.
ENGINES = ("blender", "unity")


def _engine() -> str:
    for name in ENGINES:
        if shutil.which(name):
            return name
    return ""


class GameDev3DAgent:
    manifest = MANIFEST

    def run(self, context: Any, inputs: Dict[str, Any]) -> AgentResult:
        assets = list(inputs.get("assets") or [])
        # ``or`` would turn an explicit 0 into the default, which is the opposite of
        # what a caller who asked for a zero budget meant.
        max_triangles = int(inputs["max_triangles"]) if inputs.get("max_triangles") is not None \
            else 250_000
        max_lod = int(inputs["max_lod"]) if inputs.get("max_lod") is not None else 4
        if isinstance(inputs.get("max_triangles"), bool) or isinstance(inputs.get("max_lod"), bool):
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed", output={"action": "build_manifest"},
                               error="a budget is an integer, not a boolean")
        if max_lod < 0:
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed", output={"action": "build_manifest"},
                               error=f"max_lod cannot be negative, not {max_lod}")
        if max_triangles < 0:
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed", output={"action": "build_manifest"},
                               error=f"max_triangles cannot be negative, not {max_triangles}")
        problems: List[str] = []
        checked: List[Dict[str, Any]] = []
        for index, asset in enumerate(assets):
            if not isinstance(asset, dict):
                problems.append(f"asset {index} is not an object")
                continue
            name = str(asset.get("name") or "")
            if not name:
                problems.append(f"asset {index} has no name")
            elif not all(part.replace("_", "").replace("-", "").isalnum()
                         for part in name.split(".")):
                problems.append(f"{name}: the name must be alphanumeric with _ or -")
            triangles = asset.get("triangles")
            if not isinstance(triangles, int) or isinstance(triangles, bool):
                problems.append(f"{name or index}: triangles must be an integer")
            elif triangles < 0:
                problems.append(f"{name or index}: triangles cannot be negative")
            elif triangles > max_triangles:
                problems.append(f"{name}: {triangles} triangles is over the {max_triangles} budget")
            lod = asset.get("lod")
            if lod is not None and (not isinstance(lod, int) or isinstance(lod, bool)
                                    or lod < 0 or lod > max_lod):
                problems.append(f"{name or index}: lod {lod!r} is outside 0..{max_lod}")
            path = asset.get("path")
            entry = {"name": name,
                     "triangles": triangles if isinstance(triangles, int)
                     and not isinstance(triangles, bool) else 0}
            if path:
                try:
                    resolved = context.path(str(path), root="stage")
                except Exception as exc:  # noqa: BLE001 - an escape is a problem, not a crash
                    problems.append(f"{name or index}: {exc}")
                    checked.append(entry)
                    continue
                if not resolved.is_file():
                    problems.append(f"{name or index}: {path} is not in the stage root")
                else:
                    digest = hashlib.sha256()
                    with resolved.open("rb") as handle:
                        for block in iter(lambda: handle.read(65536), b""):
                            digest.update(block)
                    entry["sha256"] = digest.hexdigest()
                    entry["byte_size"] = resolved.stat().st_size
            checked.append(entry)
        engine = _engine()
        if not engine:
            # The manifest is still validated - that part needs no engine - but the
            # build half is not claimed.
            return AgentResult(
                # Unavailable is not a success: the validation may have passed, but
                # the build this agent exists to describe did not happen.
                ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                status="unavailable", output={"valid": not problems, "problems": problems,
                                              "assets": checked, "engine": ""},
                untrusted=False,
                error="no 3D engine is installed here (looked for "
                      + ", ".join(ENGINES) + "), so nothing is built")
        return AgentResult(ok=bool(not problems), agent=MANIFEST.name, team=MANIFEST.team,
                           status="completed" if not problems else "blocked",
                           output={"valid": not problems, "problems": problems,
                                   "assets": checked, "engine": engine},
                           untrusted=False)
