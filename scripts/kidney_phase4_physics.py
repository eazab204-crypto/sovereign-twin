"""Test B: soft-body deformation, collision, and stability, in a scene of its own.

The animation project is opened read-only to take the kidney mesh from it; the simulation runs in a
minimal scene, so the physics test is fast and cannot disturb the animation. Nothing here is a
validated tissue model: the parameters are Blender's, tuned to bend the surface without collapsing
it, and every number reported is measured from the run.

Runs inside Blender: blender -b --factory-startup -P scripts/kidney_phase4_physics.py
"""
import json
import math
import os
import sys
import time

import bpy
from mathutils import Vector

SOURCE = "/home/sandbox/work/sovereign-twin/assets/kidney_phase4/kidney_animation.blend"
OUT = "/tmp/phase4"
FRAMES = int(os.environ.get("PHYS_FRAMES", "30"))
VOXEL_MM = float(os.environ.get("PHYS_VOXEL", "5.0"))
os.makedirs(OUT, exist_ok=True)

with bpy.data.libraries.load(SOURCE, link=False) as (data_from, data_to):
    data_to.objects = ["Kidney_Right"]
kidney = data_to.objects[0]
scene = bpy.context.scene
scene.collection.objects.link(kidney)
report = {}

# A coarse copy: the soft-body solver cost scales with vertex count, and a deformation test does
# not need the production density.
kidney.parent = None
kidney.matrix_world.identity()
for modifier in list(kidney.modifiers):
    kidney.modifiers.remove(modifier)
bpy.context.view_layer.objects.active = kidney
bpy.ops.object.select_all(action="DESELECT")
kidney.select_set(True)
kidney.data.remesh_voxel_size = VOXEL_MM / 1000.0
bpy.ops.object.voxel_remesh()
report["simulation_mesh"] = {"vertices": len(kidney.data.vertices),
                             "polygons": len(kidney.data.polygons),
                             "voxel_mm": VOXEL_MM}

settings = kidney.modifiers.new("Softbody", "SOFT_BODY").settings
settings.use_goal = True
settings.use_edges = True
settings.pull = 0.6
settings.push = 0.4
settings.bend = 0.6
settings.goal_default = 0.92
settings.goal_spring = 0.99
settings.mass = 0.4
settings.friction = 5.0
settings.damping = 8.0          # edge damping: without it the first attempt ran away
settings.use_self_collision = False
settings.effector_weights.gravity = 0.0
kidney.modifiers.new("Collision", "COLLISION")

bpy.ops.mesh.primitive_uv_sphere_add(radius=0.012, location=(-0.020, -0.060, 0.0))
sphere = bpy.context.active_object
sphere.name = "Collision_Sphere"
sphere.modifiers.new("Collision", "COLLISION")
# The sphere waits outside the surface while the soft body settles, then presses in: without the
# settle phase the first two frames are a relaxation jump and read as instability.
for frame, y in ((1, -0.080), (8, -0.080), (FRAMES // 2, -0.020), (FRAMES, -0.020)):
    sphere.location = (-0.020, y, 0.0)
    sphere.keyframe_insert(data_path="location", index=1, frame=frame)

scene.frame_start = 1
scene.frame_end = FRAMES
baseline = [v.co.copy() for v in kidney.data.vertices]
positions_by_frame = []
penetration_frames = 0
max_penetration = 0.0
start_time = time.time()
for frame in range(1, FRAMES + 1):
    scene.frame_set(frame)
    evaluated = kidney.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    positions = [kidney.matrix_world @ v.co for v in mesh.vertices]
    positions_by_frame.append([tuple(p) for p in positions])
    centre = sphere.matrix_world.translation
    deepest = max(12.0 - (p - centre).length * 1000.0 for p in positions)
    if deepest > 0.5:
        penetration_frames += 1
        max_penetration = max(max_penetration, deepest)
    evaluated.to_mesh_clear()
report["seconds"] = round(time.time() - start_time, 1)
report["seconds_per_frame"] = round((time.time() - start_time) / FRAMES, 2)

flat = []
per_frame_max = []
for frame_positions in positions_by_frame:
    frame_values = [(Vector(p) - b).length * 1000.0 for p, b in zip(frame_positions, baseline)]
    flat.extend(frame_values)
    per_frame_max.append(max(frame_values))
report["deformation"] = {"max_displacement_mm": round(max(flat), 3),
                         "mean_displacement_mm": round(sum(flat) / len(flat), 3),
                         "peak_frame": int(max(range(len(per_frame_max)), key=lambda i: per_frame_max[i])) + 1,
                         "per_frame_max_mm": [round(v, 2) for v in per_frame_max]}
report["collision"] = {"frames_with_penetration_over_0_5mm": penetration_frames,
                       "max_penetration_mm": round(max_penetration, 3),
                       "sphere_radius_mm": 12.0, "frames": FRAMES}

finite = all(math.isfinite(value) for frame in positions_by_frame for point in frame for value in point)
corners = [Vector(corner) for corner in kidney.bound_box]
low = Vector((min(c.x for c in corners), min(c.y for c in corners), min(c.z for c in corners)))
high = Vector((max(c.x for c in corners), max(c.y for c in corners), max(c.z for c in corners)))
escaped = 0
for frame in positions_by_frame:
    for point in frame:
        p = Vector(point)
        if any([p.x < low.x - 0.02, p.x > high.x + 0.02, p.y < low.y - 0.02,
                p.y > high.y + 0.02, p.z < low.z - 0.02, p.z > high.z + 0.02]):
            escaped += 1
largest_step = 0.0
steps_over = 0
settled = []
for index in range(1, len(positions_by_frame)):
    if index >= 8:
        settled.append(max((Vector(b) - Vector(a)).length * 1000.0
                           for a, b in zip(positions_by_frame[index - 1], positions_by_frame[index])))
    for a, b in zip(positions_by_frame[index - 1], positions_by_frame[index]):
        step = (Vector(b) - Vector(a)).length * 1000.0
        largest_step = max(largest_step, step)
        if step > 5.0:
            steps_over += 1
report["stability"] = {"settle_frames": 8,
                       "largest_step_after_settling_mm": round(max(settled) if settled else 0.0, 3),
                       "all_coordinates_finite": finite, "vertices_escaping_bounds": escaped,
                       "frame_steps_over_5mm": steps_over,
                       "largest_single_step_mm": round(largest_step, 3)}

scene.frame_set(FRAMES // 2)
bpy.ops.wm.save_as_mainfile(filepath="/home/sandbox/work/sovereign-twin/assets/kidney_phase4/kidney_physics_test.blend")
with open(os.path.join(OUT, "physics.json"), "w") as handle:
    json.dump(report, handle, indent=2, sort_keys=True)
print("PHYSICS " + json.dumps(report, sort_keys=True))
