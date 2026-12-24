#!/usr/bin/env python3
"""Build the partitioned L3 in Blender, colour it, render it, and write the record beside it.

The point of this script is that the anatomy work leaves artifacts a person can look at: a
.blend holding twelve separately selectable structures under one root, a JSON record with every
measurement and comparison, and two renders - one from behind and above, where the arch, the
spinous process and the four articular processes are visible, and one from the side, where the
body, the pedicle and the canal line up.

    python3 scripts/partition_l3_demo.py --parts /tmp/bp3d/FJ3162.obj --out /tmp/l3

Exit codes: 0 = built, rendered and saved; 1 = the build failed, with Blender's own words.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.blender import anatomy_l3  # noqa: E402
from core.blender.bridge import BlenderBridge  # noqa: E402

#: One colour per structure, so a render says which piece is which without a legend.
COLOURS = {
    "L3_Body": [0.86, 0.80, 0.66, 1.0],
    "L3_Pedicle_Left": [0.80, 0.42, 0.32, 1.0],
    "L3_Pedicle_Right": [0.72, 0.36, 0.28, 1.0],
    "L3_Lamina_Left": [0.38, 0.55, 0.72, 1.0],
    "L3_Lamina_Right": [0.32, 0.47, 0.63, 1.0],
    "L3_SpinousProcess": [0.35, 0.62, 0.42, 1.0],
    "L3_TransverseProcess_Left": [0.78, 0.66, 0.30, 1.0],
    "L3_TransverseProcess_Right": [0.70, 0.58, 0.26, 1.0],
    "L3_ArticularProcessSuperior_Left": [0.66, 0.42, 0.70, 1.0],
    "L3_ArticularProcessSuperior_Right": [0.58, 0.36, 0.62, 1.0],
    "L3_ArticularProcessInferior_Left": [0.86, 0.52, 0.66, 1.0],
    "L3_ArticularProcessInferior_Right": [0.78, 0.44, 0.58, 1.0],
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--parts", default=os.environ.get("P4_BP3D_DIR", "") + "/FJ3162.obj")
    parser.add_argument("--out", default="/tmp/l3")
    parser.add_argument("--blender", default=os.environ.get("BLENDER_PATH", ""))
    arguments = parser.parse_args()
    if not arguments.blender:
        print("no Blender: set BLENDER_PATH", file=sys.stderr)
        return 2

    out = Path(arguments.out)
    out.mkdir(parents=True, exist_ok=True)
    record = anatomy_l3.partition(arguments.parts)
    geometry = anatomy_l3.geometry(arguments.parts)
    (out / "l3-partition.json").write_text(json.dumps(record, indent=2))

    bridge = BlenderBridge(executable=arguments.blender, timeout_s=600.0)
    # One process, one sequence: a second Blender would open an empty scene, so the build,
    # the materials, the three camera placements and the three renders all happen here.
    steps = [("anatomy.partition", {
        "structures": {name: {"vertices": part["vertices"], "faces": part["faces"],
                              "rule": next((item["rule"] for item in record["structures"]
                                            if item["name"] == name), "")}
                       for name, part in geometry["structures"].items()},
        "record": {"source": record["source"], "part": record["part"],
                   "validation": record["validation"],
                   "annotations": record["annotations"]},
    })]
    for name, colour in COLOURS.items():
        steps.append(("material.create", {"name": "Mat_" + name, "object": name,
                                          "inputs": {"Base Color": colour,
                                                     "Roughness": 0.55}}))
    # A key sun and a soft fill: the first attempt used area lights at 60 W a hand's width
    # from a bone 8 cm across and rendered a white silhouette with no structure in it.
    steps.append(("light.create", {"type": "SUN", "location": [0.15, 0.20, 0.25],
                                   "energy": 2.5}))
    steps.append(("light.create", {"type": "AREA", "location": [-0.18, -0.14, 0.10],
                                   "energy": 1.5, "size": 0.25}))
    steps.append(("light.create", {"type": "AREA", "location": [0.0, 0.05, -0.20],
                                   "energy": 0.8, "size": 0.25}))
    views = (("posterior", {"location": [0.055, 0.22, 0.13], "look_at": [0.0, 0.0, 0.0],
                            "lens": 55.0}),
             ("lateral", {"location": [0.26, -0.03, 0.05], "look_at": [0.0, 0.0, 0.0],
                          "lens": 55.0}),
             ("superior", {"location": [0.02, 0.03, 0.30], "look_at": [0.0, 0.0, 0.0],
                           "lens": 55.0}))
    for view, camera in views:
        steps.append(("camera.create", camera))
        steps.append(("render.still", {"path": str(out / ("l3-%s.png" % view)),
                                       "engine": "CYCLES", "samples": 24,
                                       "resolution": [1100, 800]}))
    steps.append(("scene.save", {"path": str(out / "l3-partition.blend")}))

    built = bridge.run_many(steps, empty_scene=True)
    if built.status != "ok":
        print("failed: %s" % (built.error,), file=sys.stderr)
        return 1
    for step in built.steps:
        if step["operation"] == "render.still":
            print("rendered %s" % (step["result"]["path"],))
        if step["operation"] == "scene.save":
            print("saved %s (%d bytes)" % (step["result"]["path"], step["result"]["size"]))
    print("structures %d, annotations %d" % (built.steps[0]["result"]["count"],
                                             len(built.steps[0]["result"]["annotations"])))
    print("record %s" % (out / "l3-partition.json",))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
