"""The host side of the Blender bridge: one request in, one response out.

Blender is a batch process with a Python interpreter of its own, so the contract is the same
shape Phase 3 proved for Unity and for the same reason: the host writes a request file, a
process with the real tool answers it into a response file, and the host reads the answer
back with the provenance it deserves. Nothing here parses a `.blend`: a file format that
Blender owns is read by Blender.

The fact model is the one Phase 3 introduced - inspected, failed-to-inspect, inferred, and
verified-through-the-real-tool - and it is imported rather than copied, because a second
copy of the same four states is how the two drift apart.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from core.unity.provenance import (FAILED, INFERRED, Fact, failed, inferred, inspected,
                                   verified_by)

#: The script Blender runs. It is inside this package so a checkout always has it.
IN_BLENDER = Path(__file__).with_name("inblender.py")

#: The operations this bridge answers, and what each one is for.
OPERATIONS: Dict[str, str] = {
    "blender.info": "which Blender answered, and what it can render with",
    "project.inspect": "what the file holds, by type",
    "scene.inspect": "every object in the scene with its mesh, rig and action",
    "object.inspect": "one object in full, including its modifiers",
    "mesh.validate": "mesh integrity: non-manifold edges, loose vertices, degenerate faces",
    "material.inspect": "one material and its node tree",
    "scene.save": "write the file, and say where and how big",
    "scene.open": "open a file, and say what is in it",
    "render.still": "render one frame to a path, and say what was written",
    "mesh.create": "build a mesh from a primitive, with the parameters asked for",
    "modifier.add": "add a modifier and the settings it was given",
    "material.create": "make a Principled BSDF material and optionally assign it",
    "armature.create": "build a bone chain",
    "object.bind": "bind a mesh to an armature with an Armature modifier",
    "action.create": "keyframe a property and report the action that now exists",
    "camera.create": "place a camera and make it the scene's camera",
    "light.create": "place a light with the energy and size asked for",
    "nodes.procedural": "wire a geometry-nodes group and hang it on an empty object",
    "nodes.set": "change one exposed parameter and report the evaluated mesh",
    "nodes.inspect": "what a node group is: its nodes, links and exposed parameters",
    "simulation.rigid_body": "solve a rigid body onto a floor and record the frames",
    "simulation.cloth": "solve a pinned cloth and measure how far its vertices moved",
    "render.verify": "read a rendered PNG back and say what is in it",
    "anatomy.build": "build the anatomical structures a sourced plan names",
    "anatomy.partition": "build a real vertebra's own structures as separate objects",
    "anatomy.validate": "measure them against the numbers they were built from",
    "imaging.mesh": "bring a reconstructed surface into Blender with its provenance",
    "asset.import_fbx": "import an FBX and report what it holds",
    "anatomy.import_structures": "keep named structures under one anatomical root",
    "anatomy.measure": "measure named structures against the reference's numbers",
    "asset.import_obj": "import an OBJ part and report what it holds",
    "uv.unwrap": "unwrap a mesh's UVs and report what the unwrap produced",
    "uv.check": "count overlapping, degenerate and out-of-range UV triangles",
    "bake.maps": "bake normal, AO and colour from a high mesh onto a low one",
    "mesh.duplicate": "copy a mesh under a new name, keeping the original",
    "lod.build": "build LOD levels and measure the shape each level cost",
    "mesh.decimate": "reduce a mesh's triangles and report what it cost",
    "mesh.repair": "fill holes and fix normals, before and after",
    "asset.export": "write the chosen objects to fbx, obj, gltf, glb or stl",
    "asset.import_any": "read one of those formats back, to check the round trip",
    "asset.fetch": "download a published asset, keep its bytes, and record size and sha256",
    "object.transform": "scale, rotate and place named objects",
    "world.setup": "a world with the colour and strength asked for",
    "mesh.inspect": "bounds, vertex and triangle counts, and materials, for named objects",
    "material.cleanup": "one material on every face, and the imported file's materials gone",
    "shade.smooth": "smooth shading with an angle above which edges stay sharp",
    "mesh.subdivide": "Catmull-Clark subdivision, applied, with counts before and after",
    "camera.frame_object": "solve the camera distance that fills the frame, and centre the subject",
    "render.analyze": "measure a render: colour match, clipping, saturation, spread, colours",
}

#: What a response must carry to be read at all.
REQUIRED_KEYS = ("operation", "implementation", "status", "result", "error")


class BridgeError(RuntimeError):
    """The response is not one this contract allows."""


class BlenderUnavailable(RuntimeError):
    """There is no Blender to run, and the message says how to get one."""


@dataclass
class BridgeResult:
    """One operation's answer, with what stands behind it."""

    status: str
    implementation: str
    blender_version: str = ""
    result: Dict[str, Any] = field(default_factory=dict)
    error: str = ""
    receipt: Dict[str, Any] = field(default_factory=dict)
    #: One entry per operation in the sequence, in order, each with its own status and
    #: result. A sequence whose middle step is what proved something needs these: `result`
    #: is only ever the last one.
    steps: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    @property
    def provenance(self) -> str:
        if self.implementation == "blender" and self.ok:
            return "verified-through-blender"
        if self.implementation == "stand-in" and self.ok:
            return INFERRED
        return FAILED

    def fact(self) -> Fact:
        detail = (f"{self.implementation} answered {self.receipt.get('operation', '')}"
                  + (f": {self.error}" if self.error else ""))
        if self.provenance == "verified-through-blender":
            return verified_by("blender", self.result, detail=detail)
        if self.provenance == INFERRED:
            return inferred(self.result, detail=detail + " (a stand-in, not Blender)")
        return failed(detail, value=self.result)

    def as_dict(self) -> Dict[str, Any]:
        return {"status": self.status, "implementation": self.implementation,
                "blender_version": self.blender_version, "result": self.result,
                "error": self.error, "provenance": self.provenance,
                "receipt": self.receipt, "steps": self.steps}


def find_blender(explicit: str = "") -> str:
    """The Blender to run: the one named, the one on PATH, or a refusal that says how.

    A phase that needs a real tool must not quietly fall back to the stand-in, so the
    refusal names both ways to get one.
    """
    for candidate in (explicit, os.environ.get("BLENDER_PATH", ""), shutil.which("blender") or ""):
        if candidate and Path(candidate).is_file():
            return candidate
    raise BlenderUnavailable(
        "no Blender binary was found. Name one with --blender, set BLENDER_PATH, or run "
        "scripts/fetch_blender.py, which downloads the version this project was built "
        "against and prints its path")


def parse_response(payload: Any, receipt: Optional[Mapping[str, Any]] = None) -> BridgeResult:
    """Read a response, and refuse one that cannot be trusted to mean anything."""
    if not isinstance(payload, Mapping):
        raise BridgeError(f"the response is not an object: {type(payload).__name__}")
    missing = [key for key in REQUIRED_KEYS if key not in payload]
    if missing:
        raise BridgeError(f"the response is missing {missing}")
    implementation = str(payload.get("implementation", ""))
    if implementation not in ("blender", "stand-in"):
        raise BridgeError(f"unknown implementation {implementation!r}")
    status = str(payload.get("status", ""))
    if status not in ("ok", "failed"):
        raise BridgeError(f"unknown status {status!r}")
    return BridgeResult(status=status, implementation=implementation,
                        blender_version=str(payload.get("blender_version", "")),
                        result=dict(payload.get("result") or {}),
                        error=str(payload.get("error") or ""),
                        receipt=dict(receipt or {}),
                        steps=[dict(step) for step in (payload.get("operations") or [])])


@dataclass
class BlenderBridge:
    """Runs one operation at a time, in a batch Blender that starts and exits."""

    executable: str = ""
    #: When set, the stand-in answers instead of Blender and every result says so.
    stand_in: Optional[Path] = None
    timeout_s: float = 900.0

    #: A .blend to open before the request is answered. Blender reads the file itself, so
    #: the file's contents are never parsed by this package.
    blend: str = ""

    def command(self, request: Path, response: Path) -> List[str]:
        if self.stand_in is not None:
            return [os.sys.executable, str(self.stand_in), "--", str(request), str(response)]
        # No --noaudio: Blender 4.x rejects it and loads it as a file name, which is how
        # the first real run failed. --factory-startup keeps a user's preferences out of
        # the answer, so two machines running the same request agree.
        command = [find_blender(self.executable), "--background", "--factory-startup"]
        if self.blend:
            command.append(str(Path(self.blend).resolve()))
        command += ["--python", str(IN_BLENDER), "--", str(request), str(response)]
        return command

    def run(self, operation: str, parameters: Optional[Mapping[str, Any]] = None,
            timeout_s: Optional[float] = None) -> BridgeResult:
        return self.run_many([(operation, parameters)], timeout_s=timeout_s)

    def run_many(self, steps, timeout_s: Optional[float] = None,
                 empty_scene: bool = False) -> BridgeResult:
        """Run a sequence of operations in one Blender, in order.

        A workflow is a sequence because the alternative is a fresh empty scene per step:
        an object made by one call would not exist for the next.
        """
        steps = [(name, dict(params or {})) for name, params in steps]
        for name, _ in steps:
            if name not in OPERATIONS:
                raise BridgeError(f"unknown operation {name!r}; this bridge answers "
                                  f"{sorted(OPERATIONS)}")
        operation = steps[0][0] if steps else ""
        timeout = self.timeout_s if timeout_s is None else timeout_s
        with tempfile.TemporaryDirectory() as directory:
            request_path = Path(directory) / "request.json"
            response_path = Path(directory) / "response.json"
            request_path.write_text(json.dumps(
                {"empty_scene": bool(empty_scene),
                 "operations": [{"operation": name, "parameters": params}
                                for name, params in steps]},
                indent=2), encoding="utf-8")
            command = self.command(request_path, response_path)
            completed = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
            receipt = {
                "operation": operation,
                "command": [part if part != self.executable else self.executable
                            for part in command],
                "exit_code": completed.returncode,
                "stdout_tail": [line for line in completed.stdout.splitlines() if line][-30:],
                "stderr_tail": [line for line in completed.stderr.splitlines() if line][-20:],
            }
            if not response_path.is_file():
                return BridgeResult(
                    status="failed", implementation="blender",
                    error=(f"the process wrote no response file; it ended with "
                           f"{completed.returncode}"), receipt=receipt)
            payload = json.loads(response_path.read_text(encoding="utf-8"))
        result = parse_response(payload, receipt=receipt)
        if result.implementation == "stand-in":
            # A stand-in that claimed to be Blender would be the worst outcome here.
            result.receipt["stand_in"] = str(self.stand_in)
        return result
