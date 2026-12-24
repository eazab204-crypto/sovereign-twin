"""The accepted state, rendered from the four views the brief asks for - through the bridge."""
import json
import os

from core.blender.bridge import BlenderBridge

BLENDER = os.environ.get("BLENDER_PATH", "/tmp/sovereign-twin-tools/blender-4.2.9-linux-x64/blender")
OBJ = "/tmp/p4prod/extracted/partof_BP3D_4.0_obj_99/FJ3147.obj"
OUT = "/tmp/p4critic/final"
STATE = json.load(open("/tmp/p4critic/state.json"))
TARGET = [0.72, 0.32, 0.28]
os.makedirs(OUT, exist_ok=True)

scale = float(STATE.get("light_scale", 1.0))
steps = [
    ("asset.import_obj", {"path": OBJ, "scale": 0.001, "up_axis": "Z",
                          "forward_axis": "NEGATIVE_Y"}),
    ("object.transform", {"object": "FJ3147", "apply": True,
                          "location": [-0.0590015, -0.0882775, -1.019026]}),
    ("material.create", {"name": "Kidney_Anatomy", "object": "FJ3147",
                         "inputs": {"Base Color": TARGET + [1.0], "Roughness": 0.55}}),
    ("material.cleanup", {"objects": ["FJ3147"], "material": "Kidney_Anatomy"}),
    ("world.setup", {"color": [0.03, 0.03, 0.03], "strength": 1.0}),
    ("light.create", {"name": "Key", "type": "AREA", "location": [0.25, -0.30, 0.30],
                      "energy": 12.0 * scale, "size": 0.35}),
    ("light.create", {"name": "Fill", "type": "AREA", "location": [-0.30, -0.20, 0.05],
                      "energy": 4.0 * scale, "size": 0.40}),
    ("light.create", {"name": "Rim", "type": "AREA", "location": [0.05, 0.30, 0.22],
                      "energy": 8.0 * scale, "size": 0.30}),
    ("shade.smooth", {"objects": ["FJ3147"], "angle_degrees": 60.0}),
    ("mesh.subdivide", {"objects": ["FJ3147"], "levels": int(STATE.get("subdivision_levels", 1))}),
]
for name, angle in (("anterior", 0.0), ("posterior", 180.0), ("medial", 90.0),
                    ("lateral", 270.0)):
    steps.append(("camera.create", {"name": "Camera_%s" % name, "location": [0.0, -0.5, 0.03],
                                    "look_at": [0.0, 0.0, 0.0], "lens": 70.0}))
    steps.append(("camera.frame_object", {"camera": "Camera_%s" % name, "object": "FJ3147",
                                          "fill": float(STATE.get("camera_fill", 0.75)),
                                          "angle_degrees": angle, "elevation": 0.10}))
    steps.append(("render.still", {"path": os.path.join(OUT, "%s.png" % name), "engine": "CYCLES",
                                   "resolution": [1280, 720], "samples": 32}))
    steps.append(("render.analyze", {"path": os.path.join(OUT, "%s.png" % name),
                                     "target_color": TARGET, "tolerance": 0.12, "stride": 4}))
steps.append(("mesh.inspect", {"objects": ["FJ3147"]}))
steps.append(("scene.save", {"path": os.path.join(OUT, "kidney_accepted.blend")}))

result = BlenderBridge(executable=BLENDER, timeout_s=1800.0).run_many(steps, empty_scene=True)
log = {"status": result.status, "error": result.error, "receipt": result.receipt,
       "state": STATE, "steps": result.steps}
json.dump(log, open(os.path.join(OUT, "final-log.json"), "w"), indent=2)
print("FINAL %s (%d steps)" % (result.status, len(result.steps)))
for entry in result.steps:
    if entry["operation"] in ("render.analyze", "mesh.inspect", "camera.frame_object"):
        print("  %-22s %s" % (entry["operation"], json.dumps(entry["result"])[:150]))
