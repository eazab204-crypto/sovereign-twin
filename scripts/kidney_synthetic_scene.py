"""The test-2 kidney as an editable Blender scene, built to be edited rather than regenerated.

The scene is the working state for the repair loop: two named meshes, one material, one camera
whose transform is stored so every later comparison uses exactly the same view, and three named
lights. No modifiers are left on the objects, no helper empties, nothing that exists because a
script ran in a particular order. The build parameters are stored on each object as custom
properties, so a change can be traced back to the number it moved.

Runs inside Blender: blender -b -P scripts/kidney_synthetic_scene.py
"""
import json
import math
import os
import sys

import bpy
from mathutils import Vector

OUT = os.environ.get("KS_OUT", "/tmp/kidney3")
os.makedirs(OUT, exist_ok=True)
SIDES = ("Right", "Left")

for obj in list(bpy.data.objects):
    bpy.data.objects.remove(obj, do_unlink=True)

collection = bpy.data.collections.new("Kidney")
bpy.context.scene.collection.children.link(collection)

material = bpy.data.materials.new("Kidney_Surface")
material.use_nodes = True
bsdf = material.node_tree.nodes.get("Principled BSDF")
if bsdf is not None:
    bsdf.inputs["Base Color"].default_value = (0.72, 0.32, 0.28, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.55

record = {"objects": {}, "camera": {}, "parameters": {}}
for name in SIDES:
    loaded = __import__("numpy").load(os.path.join(OUT, "%s.npz" % name.lower()))
    vertices = loaded["vertices"] / 1000.0
    faces = loaded["faces"]
    mesh = bpy.data.meshes.new("Kidney_%s_Mesh" % name)
    mesh.from_pydata([tuple(v) for v in vertices], [], [tuple(int(i) for i in f) for f in faces])
    mesh.update()
    mesh.validate()
    for polygon in mesh.polygons:
        polygon.use_smooth = True
    obj = bpy.data.objects.new("Kidney_%s" % name, mesh)
    collection.objects.link(obj)
    obj.data.materials.append(material)
    params = json.load(open(os.path.join(OUT, "parameters-%s.json" % name.lower())))
    obj["build_parameters"] = json.dumps(params, sort_keys=True)
    obj["built_from"] = "core/blender/kidney_sdf.py, no third-party geometry"
    record["objects"][name] = {"vertices": len(mesh.vertices), "polygons": len(mesh.polygons),
                               "location": list(obj.location), "scale": list(obj.scale),
                               "modifiers": [m.name for m in obj.modifiers],
                               "parameters": params}
    record["parameters"][name] = params

# --- one camera, its transform solved once and then kept --------------------------------------
corners = []
for name in SIDES:
    obj = bpy.data.objects.get("Kidney_%s" % name)
    for corner in obj.bound_box:
        corners.append(obj.matrix_world @ Vector(corner))
low = Vector((min(c.x for c in corners), min(c.y for c in corners), min(c.z for c in corners)))
high = Vector((max(c.x for c in corners), max(c.y for c in corners), max(c.z for c in corners)))
centre = (low + high) / 2.0

camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
bpy.context.scene.collection.objects.link(camera)
bpy.context.scene.camera = camera
camera.data.lens = 60.0
camera.data.dof.use_dof = True
camera.data.dof.aperture_fstop = 4.0
camera.data.dof.focus_object = bpy.data.objects["Kidney_Right"]

scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.view_settings.view_transform = "AgX"
scene.view_settings.look = "AgX - Medium High Contrast"

fov = 2.0 * math.atan(0.5 * camera.data.sensor_width / camera.data.lens)
fov_v = 2.0 * math.atan(math.tan(fov / 2.0) * 9.0 / 16.0)


def place(distance, angle, height_factor=0.0):
    camera.location = centre + Vector((distance * math.sin(angle), -distance * math.cos(angle),
                                       distance * 0.12 + height_factor * distance))
    camera.rotation_euler = (centre - camera.location).to_track_quat("-Z", "Y").to_euler()
    bpy.context.view_layer.update()


def frame_height(distance):
    from bpy_extras.object_utils import world_to_camera_view
    smallest = 1.0
    for step in range(8):
        place(distance, 2.0 * math.pi * step / 8.0)
        values = [world_to_camera_view(scene, camera, corner).y for corner in corners]
        smallest = min(smallest, max(values) - min(values))
    return smallest


target = 0.75
low_distance, high_distance = 0.05, 20.0
for _ in range(26):
    middle = (low_distance + high_distance) / 2.0
    if frame_height(middle) < target:
        high_distance = middle
    else:
        low_distance = middle
distance = low_distance
place(distance, 0.0)
record["camera"] = {"lens_mm": camera.data.lens, "distance_m": round(distance, 4),
                    "frame_height_fraction": round(frame_height(distance), 4),
                    "location": [round(v, 4) for v in camera.location],
                    "rotation_euler": [round(v, 4) for v in camera.rotation_euler],
                    "note": "solved once and stored; later renders use this transform unchanged"}

for name, energy, location in (("Studio_Key", 12.0, (0.35, -0.40, 0.40)),
                               ("Studio_Fill", 3.0, (-0.45, -0.30, 0.05)),
                               ("Studio_Rim", 8.0, (0.05, 0.45, 0.30))):
    light = bpy.data.objects.new(name, bpy.data.lights.new(name, type="AREA"))
    light.data.energy = energy
    light.data.size = 0.25
    light.location = location
    light.rotation_euler = (centre - light.location).to_track_quat("-Z", "Y").to_euler()
    bpy.context.scene.collection.objects.link(light)

world = bpy.data.worlds.new("Studio_World")
world.use_nodes = True
background = world.node_tree.nodes.get("Background")
background.inputs["Color"].default_value = (0.03, 0.03, 0.03, 1.0)
background.inputs["Strength"].default_value = 1.0
scene.world = world

scene.render.resolution_x, scene.render.resolution_y = 1280, 720
scene.render.image_settings.file_format = "PNG"
scene["kidney_build"] = json.dumps(record, sort_keys=True)

bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, "synthetic.blend"))
with open(os.path.join(OUT, "scene-record.json"), "w") as handle:
    json.dump(record, handle, indent=2, sort_keys=True)
print("SCENE " + json.dumps({"camera": record["camera"],
                             "objects": {k: {kk: vv for kk, vv in v.items() if kk != "parameters"}
                                         for k, v in record["objects"].items()}}, sort_keys=True))
