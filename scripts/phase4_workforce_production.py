"""The kidney production, run by the workforce rather than by a hand-written Blender script.

Every step goes through `BlenderBridge.run_many`, so one Blender session executes the sequence and
the log is built from the entries it returns - not from anything this file asserts. If a step
fails, the bridge stops the sequence there and the log says which step and why.

Run: PYTHONPATH=<repo>:<packages> python3 scripts/phase4_workforce_production.py
"""
from __future__ import annotations

import json
import os
import sys

from core.blender.bridge import BlenderBridge

BLENDER = os.environ.get("BLENDER_PATH", "/tmp/sovereign-twin-tools/blender-4.2.9-linux-x64/blender")
WORK = os.environ.get("P4_WORK", "/tmp/p4prod")
OUT = os.path.join(WORK, "renders")
ARCHIVE = os.path.join(WORK, "partof_BP3D_4.0_obj_99.zip")
EXTRACT = os.path.join(WORK, "extracted")
OBJ = os.path.join(EXTRACT, "partof_BP3D_4.0_obj_99", "FJ3147.obj")
URL = "https://dbarchive.biosciencedbc.jp/data/bodyparts3d/LATEST/partof_BP3D_4.0_obj_99.zip"
LICENCE = "CC BY-SA 2.1 Japan"
ATTRIBUTION = ("BodyParts3D, (c) The Database Center for Life Science licensed under "
               "CC Attribution-Share Alike 2.1 Japan. Right kidney FJ3147.")

os.makedirs(OUT, exist_ok=True)

# The four inspection views, in the project's frame: x medio-lateral, y antero-posterior,
# z cranio-caudal. The labels assume the imported model lands in that frame, which the
# mesh.inspect step checks by reporting the bounds.
# The first render pass put the camera 0.26 m from a 104 mm kidney with a 70 mm lens: the subject
# overran the frame and the three lights blew it to white. Further back, and dimmer.
VIEWS = [("anterior", (0.0, -0.52, 0.030)), ("posterior", (0.0, 0.52, 0.030)),
         ("medial", (-0.52, 0.0, 0.030)), ("lateral", (0.52, 0.0, 0.030))]

STAGE = os.environ.get("P4_STAGE", "all")
WORK_BLEND = os.path.join(WORK, "kidney_workforce.blend")

FETCH = [("asset.fetch", {"url": URL, "path": ARCHIVE, "extract_to": EXTRACT,
                          "licence": LICENCE, "attribution": ATTRIBUTION})]
BUILD = [
    ("asset.import_obj", {"path": OBJ, "scale": 0.001, "up_axis": "Z",
                          "forward_axis": "NEGATIVE_Y"}),
    ("object.transform", {"object": "FJ3147", "apply": True, "location": [0.0, 0.0, 0.0]}),
    ("material.create", {"name": "Kidney_Anatomy", "object": "FJ3147",
                         "inputs": {"Base Color": [0.72, 0.32, 0.28, 1.0], "Roughness": 0.55}}),
    ("world.setup", {"color": [0.03, 0.03, 0.03], "strength": 1.0}),
    ("light.create", {"name": "Key", "type": "AREA", "location": [0.25, -0.30, 0.30],
                      "energy": 12.0, "size": 0.35}),
    ("light.create", {"name": "Fill", "type": "AREA", "location": [-0.30, -0.20, 0.05],
                      "energy": 4.0, "size": 0.40}),
    ("light.create", {"name": "Rim", "type": "AREA", "location": [0.05, 0.30, 0.22],
                      "energy": 8.0, "size": 0.30}),
    ("mesh.inspect", {"objects": ["FJ3147"]}),
    ("scene.save", {"path": WORK_BLEND}),
]
# The import lands the part at its own place in the source's coordinate system, about a metre up
# and 60 mm to one side. Centring it is a step of its own, from the bounds the previous stage
# reported, rather than a number typed in here.
CENTRE = [float(v) for v in os.environ.get("P4_CENTRE", "59.0015,88.2775,1019.026").split(",")]
RENDER = [("object.transform", {"object": "FJ3147", "apply": True,
                                "location": [-CENTRE[0] / 1000.0, -CENTRE[1] / 1000.0,
                                             -CENTRE[2] / 1000.0]}),
          ("mesh.inspect", {"objects": ["FJ3147"]})]
for name, location in VIEWS:
    RENDER.append(("camera.create", {"name": "Camera_%s" % name, "location": list(location),
                                     "look_at": [0.0, 0.0, 0.0], "lens": 70.0}))
    RENDER.append(("render.still", {"path": os.path.join(OUT, "%s.png" % name),
                                    "engine": "CYCLES", "resolution": [1280, 720],
                                    "samples": 24}))
    RENDER.append(("render.verify", {"path": os.path.join(OUT, "%s.png" % name)}))
RENDER.append(("scene.save", {"path": os.path.join(WORK, "kidney_workforce_final.blend")}))

STAGES = {"fetch": (FETCH, True, ""), "build": (BUILD, True, ""),
          "render": (RENDER, False, WORK_BLEND)}

log_path = os.path.join(WORK, "production-log.json")
log = json.load(open(log_path)) if os.path.exists(log_path) else {"stages": []}

stages = list(STAGES) if STAGE == "all" else [STAGE]
for stage in stages:
    steps, empty, blend = STAGES[stage]
    bridge = BlenderBridge(executable=BLENDER, timeout_s=1800.0, blend=blend)
    result = bridge.run_many(steps, empty_scene=empty)
    log["stages"].append({"stage": stage, "status": result.status,
                          "implementation": result.implementation,
                          "blender_version": result.blender_version,
                          "error": result.error, "receipt": result.receipt,
                          "steps": result.steps})
    log["source"] = {"url": URL, "licence": LICENCE, "attribution": ATTRIBUTION,
                     "member": "partof_BP3D_4.0_obj_99/FJ3147.obj"}
    with open(log_path, "w") as handle:
        json.dump(log, handle, indent=2)
    print("STAGE %s -> %s (%d steps)" % (stage, result.status, len(result.steps)))
    for entry in result.steps:
        print("  %-22s %-6s %s" % (entry.get("operation"), entry.get("status"),
                                   json.dumps(entry.get("result", {}))[:110]))
    if result.status != "ok":
        print("FAILED AT: %s" % result.error)
        sys.exit(1)
