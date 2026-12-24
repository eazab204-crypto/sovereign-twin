"""Run one critic cycle: produce, measure, judge, choose the next fix - all through the bridge.

Each invocation is one cycle, so a cycle that takes a minute does not have to finish inside one
call. The state file carries the fixes forward; the log carries every cycle's receipts and reasons.

Run: PYTHONPATH=<repo>:<packages> python3 scripts/phase4_critic_run.py --cycle 1
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from core.agents.teams.model_critic import (Cycle, judge, load_rubric, next_state, passed,
                                            DEFAULT_STATE)
from core.blender.bridge import BlenderBridge

BLENDER = os.environ.get("BLENDER_PATH", "/tmp/sovereign-twin-tools/blender-4.2.9-linux-x64/blender")
WORK = "/tmp/p4prod"
CRITIC = "/tmp/p4critic"
OBJ = os.path.join(WORK, "extracted", "partof_BP3D_4.0_obj_99", "FJ3147.obj")
os.makedirs(CRITIC, exist_ok=True)
STATE_PATH = os.path.join(CRITIC, "state.json")
LOG_PATH = os.path.join(CRITIC, "critic-log.json")
TARGET = [0.72, 0.32, 0.28]


def load_state():
    if os.path.exists(STATE_PATH):
        return json.load(open(STATE_PATH))
    return dict(DEFAULT_STATE)


def build_steps(state, out_dir, resolution=(960, 540), samples=16):
    scale = float(state.get("light_scale", 1.0))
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
    ]
    if state.get("smooth_shading"):
        steps.append(("shade.smooth", {"objects": ["FJ3147"], "angle_degrees": 60.0}))
    if state.get("subdivision_levels"):
        steps.append(("mesh.subdivide", {"objects": ["FJ3147"],
                                         "levels": int(state["subdivision_levels"])}))
    steps += [
        ("camera.create", {"name": "Camera_judge", "location": [0.0, -0.5, 0.03],
                           "look_at": [0.0, 0.0, 0.0], "lens": 70.0}),
        ("camera.frame_object", {"camera": "Camera_judge", "object": "FJ3147",
                                 "fill": float(state.get("camera_fill", 0.75)),
                                 "angle_degrees": 0.0, "elevation": 0.10}),
        ("mesh.inspect", {"objects": ["FJ3147"]}),
        ("render.still", {"path": os.path.join(out_dir, "judge.png"), "engine": "CYCLES",
                          "resolution": list(resolution), "samples": samples}),
        ("render.analyze", {"path": os.path.join(out_dir, "judge.png"),
                            "target_color": TARGET, "tolerance": 0.12, "stride": 4}),
        ("scene.save", {"path": os.path.join(out_dir, "scene.blend")}),
    ]
    return steps


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cycle", type=int, required=True)
    arguments = parser.parse_args()
    state = load_state()
    out_dir = os.path.join(CRITIC, "cycle-%02d" % arguments.cycle)
    os.makedirs(out_dir, exist_ok=True)

    steps = build_steps(state, out_dir)
    bridge = BlenderBridge(executable=BLENDER, timeout_s=1800.0)
    result = bridge.run_many(steps, empty_scene=True)

    by_operation = {}
    for entry in result.steps:
        by_operation.setdefault(entry["operation"], []).append(entry.get("result", {}))
    analysis = (by_operation.get("render.analyze") or [{}])[0]
    inspect = (by_operation.get("mesh.inspect") or [{}])[0].get("objects", [{}])[0]
    framing = (by_operation.get("camera.frame_object") or [{}])[0]
    scene_facts = {"mesh_objects": 1, "polygons": inspect.get("polygons"),
                   "frame_height_fraction": framing.get("frame_height_fraction"),
                   "subdivision_levels": state.get("subdivision_levels", 0),
                   "smooth_shading": state.get("smooth_shading", False)}

    criteria = load_rubric()
    verdicts = judge(analysis, scene_facts, criteria)
    cycle = Cycle(number=arguments.cycle, state=dict(state),
                  operations=[step[0] for step in steps], analysis=analysis,
                  verdicts=verdicts, passed=passed(verdicts),
                  receipt={"status": result.status, "error": result.error,
                           "command": result.receipt.get("command", [])})
    updated = next_state(state, verdicts) if not cycle.passed else dict(state)
    cycle.remedy = updated.get("last_remedy", "")

    log = json.load(open(LOG_PATH)) if os.path.exists(LOG_PATH) else {"cycles": []}
    log["cycles"].append({"number": cycle.number, "state": cycle.state, "passed": cycle.passed,
                          "verdicts": cycle.verdicts, "analysis": cycle.analysis,
                          "remedy": cycle.remedy, "receipt": cycle.receipt,
                          "steps": result.steps})
    json.dump(log, open(LOG_PATH, "w"), indent=2)
    json.dump(updated, open(STATE_PATH, "w"), indent=2)

    print("CYCLE %d status=%s passed=%s" % (cycle.number, result.status, cycle.passed))
    for verdict in verdicts:
        print("  %-20s %-6s measured=%s" % (verdict["id"], verdict["passed"], verdict["measured"]))
    print("  next: %s" % cycle.remedy)
    if result.status != "ok":
        print("  FAILED AT: %s" % result.error)
        sys.exit(1)


if __name__ == "__main__":
    main()
