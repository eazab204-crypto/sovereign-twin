#!/usr/bin/env python3
"""Export a sourced anatomical model as FBX and have the Unity Editor import it and measure it.

An export that writes a file proves the exporter ran. It does not prove Unity reads the file,
that the model arrives at the size it was authored at, that the structures stay separate, or
that the materials survive. This script does both halves in one run: Blender writes the FBX,
the file goes into a copy of the fixture project, and the Editor's own bridge reports the
hierarchy, the sizes and the materials it found.

    python3 scripts/unity_model_import.py --project fixtures/unity-mini \\
        --docker-image unityci/editor:ubuntu-2022.3.22f1-linux-il2cpp-3 \\
        --docker-license-dir "$RUNNER_TEMP/unity-license"

Exit codes: 0 = the Editor read the model and every check passed; 1 = a check failed, with the
Editor's own numbers printed; 2 = the model could not be built or the Editor did not answer.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.blender import anatomy  # noqa: E402
from core.blender.bridge import BlenderBridge  # noqa: E402

#: What the model is supposed to be, in metres, from the reference the plan cites: the upper
#: end-plate is 44.82 mm wide and the lower 49.12 mm, so the body's own width is between them.
EXPECTED = {"L3_VertebralBody": {"axis": 0, "min_m": 0.0430, "max_m": 0.0500}}


def build_fbx(blender: str, path: Path) -> dict:
    """Build the sourced L3 plan in Blender and write it as FBX."""
    bridge = BlenderBridge(executable=blender, timeout_s=600.0)
    plan = anatomy.record()
    result = bridge.run_many([
        ("anatomy.build", {"plan": plan}),
        ("asset.export", {"format": "fbx", "path": str(path),
                          "objects": [item["name"] for item in plan["structures"]]}),
    ], empty_scene=True)
    if result.status != "ok":
        raise RuntimeError("Blender could not build and export the model: %s" % (result.error,))
    return {"export": result.steps[-1]["result"], "structures": len(plan["structures"])}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", default="fixtures/unity-mini")
    parser.add_argument("--blender", default=os.environ.get("BLENDER_PATH", ""))
    parser.add_argument("--docker-image", default="")
    parser.add_argument("--docker-license-dir", default="")
    parser.add_argument("--asset-path", default="Assets/Models/L3_Sourced.fbx")
    parser.add_argument("--work", default="")
    arguments = parser.parse_args()
    if not arguments.blender:
        print("no Blender: set BLENDER_PATH", file=sys.stderr)
        return 2

    work = Path(arguments.work or (Path(arguments.project).parent / "unity-model-import"))
    work.mkdir(parents=True, exist_ok=True)
    fbx = work / "L3_Sourced.fbx"
    built = build_fbx(arguments.blender, fbx)
    print("exported %s (%d bytes), %d structures" % (fbx, fbx.stat().st_size,
                                                     built["structures"]))

    # The project is copied so the checkout stays clean, and the file goes where Unity will
    # import it from: under Assets/.
    project = work / "project"
    if project.exists():
        shutil.rmtree(project)
    shutil.copytree(arguments.project, project)
    target = project / arguments.asset_path
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(fbx, target)

    from core.unity import docker as docker_bridge
    result = docker_bridge.run_operation(
        arguments.docker_image, project, "model.import",
        parameters={"path": arguments.asset_path},
        license_dir=Path(arguments.docker_license_dir) if arguments.docker_license_dir else None,
        timeout_s=900.0)
    if result.status != "ok" or not result.operations:
        print("the Editor did not read the model: %s" % (result.error,), file=sys.stderr)
        return 2
    operation = result.operations[0]
    if not operation.ok:
        print("the Editor refused the import: %s" % (operation.error,), file=sys.stderr)
        return 2
    reported = operation.result
    print(json.dumps({key: reported[key] for key in
                      ("asset_path", "name", "transform_count", "mesh_count",
                       "renderer_count", "size_m", "importer")}, indent=2))

    problems = []
    if reported["mesh_count"] < 4:
        problems.append("the Editor found %d meshes, not the four structures that were exported"
                        % (reported["mesh_count"],))
    names = [item["name"] for item in reported["structures"]]
    for expected in ("L3_VertebralBody", "L3_Pedicle_Left", "L3_Pedicle_Right"):
        if expected not in names:
            problems.append("the structure %s did not survive the import; the Editor saw %r"
                            % (expected, names))
    for item in reported["structures"]:
        rule = EXPECTED.get(item["name"])
        if not rule or "local_size_m" not in item:
            continue
        measured = item["local_size_m"][rule["axis"]]
        if not rule["min_m"] <= measured <= rule["max_m"]:
            problems.append("%s is %.5f m across, outside the cited %.4f-%.4f m"
                            % (item["name"], measured, rule["min_m"], rule["max_m"]))
        if not item.get("materials"):
            problems.append("%s arrived with no material" % (item["name"],))
    if problems:
        for problem in problems:
            print("FAILED: %s" % (problem,), file=sys.stderr)
        return 1
    print("PASSED: the Editor imported the model, found %d meshes, %d transforms, and measured "
          "the body inside the cited range" % (reported["mesh_count"],
                                               reported["transform_count"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
