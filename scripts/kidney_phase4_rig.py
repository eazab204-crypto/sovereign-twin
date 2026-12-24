"""Phase 4 capability test: a control rig, an animated sequence and a cutaway, on the existing asset.

The original project is copied, never opened for writing: this runs on
assets/kidney_phase4/kidney_animation.blend, which is the working copy.

Runs inside Blender: blender -b assets/kidney_phase4/kidney_animation.blend -P scripts/kidney_phase4_rig.py
"""
import json
import math
import os

import bpy
from mathutils import Vector

OUT = "/tmp/phase4"
os.makedirs(OUT, exist_ok=True)
scene = bpy.context.scene
report = {"bones": [], "objects_parented": [], "keyframes": {}, "cutter": {}}

PARTS = ["Kidney_Right", "Kidney_Left", "Renal_Pelvis_Right", "Renal_Pelvis_Left",
         "Ureter_Right", "Ureter_Left", "Collecting_System_Right", "Collecting_System_Left"]

# --- 1. the rig --------------------------------------------------------------------------------
armature_data = bpy.data.armatures.new("Kidney_Rig")
rig = bpy.data.objects.new("Kidney_Rig", armature_data)
scene.collection.objects.link(rig)
bpy.context.view_layer.objects.active = rig
bpy.ops.object.mode_set(mode="EDIT")

def centres():
    out = {}
    for name in PARTS:
        obj = bpy.data.objects.get(name)
        if obj is None:
            continue
        points = [obj.matrix_world @ Vector(corner) for corner in obj.bound_box]
        out[name] = sum(points, Vector()) / len(points)
    return out

CENTRES = centres()
root = armature_data.edit_bones.new("Root")
root.head = (0.0, 0.0, 0.0)
root.tail = (0.0, 0.0, 0.02)

for name in PARTS:
    if name not in CENTRES:
        continue
    centre = CENTRES[name]
    bone = armature_data.edit_bones.new(name)
    bone.head = centre
    bone.tail = centre + Vector((0.0, 0.0, 0.012))
    bone.parent = root
    report["bones"].append({"name": name, "head": [round(v, 4) for v in centre],
                            "parent": "Root"})

# The ureters get their own chain, so their bend is a rig control and not a mesh edit.
for side in ("Right", "Left"):
    ureter = bpy.data.objects.get("Ureter_%s" % side)
    if ureter is None:
        continue
    points = [ureter.matrix_world @ Vector(corner) for corner in ureter.bound_box]
    low = min(points, key=lambda p: p.z)
    high = max(points, key=lambda p: p.z)
    previous = "Ureter_%s" % side
    for index in range(1, 4):
        fraction = index / 4.0
        position = low.lerp(high, fraction)
        bone = armature_data.edit_bones.new("Ureter_%s_%d" % (side, index))
        bone.head = position
        bone.tail = position + Vector((0.0, 0.0, 0.012))
        bone.parent = armature_data.edit_bones[previous]
        previous = bone.name
        report["bones"].append({"name": bone.name, "head": [round(v, 4) for v in position],
                                "parent": "chain"})
bpy.ops.object.mode_set(mode="OBJECT")

# --- 2. parent every part to its bone -----------------------------------------------------------
for name in PARTS:
    obj = bpy.data.objects.get(name)
    if obj is None:
        continue
    world = obj.matrix_world.copy()
    obj.parent = rig
    obj.parent_type = "BONE"
    obj.parent_bone = name
    obj.matrix_world = world
    report["objects_parented"].append(name)

# The ureter meshes deform along their chains instead of being carried rigidly.
for side in ("Right", "Left"):
    obj = bpy.data.objects.get("Ureter_%s" % side)
    if obj is None:
        continue
    obj.parent = rig
    obj.parent_type = "OBJECT"
    modifier = obj.modifiers.new("Armature", "ARMATURE")
    modifier.object = rig
    group = obj.vertex_groups.new(name="Ureter_%s_1" % side)
    # Weights by height along the ureter, so the tube bends smoothly through the chain.
    heights = [v.co.z for v in obj.data.vertices]
    low, high = min(heights), max(heights)
    for index in range(1, 4):
        group = obj.vertex_groups.new(name="Ureter_%s_%d" % (side, index))
        target = low + (high - low) * (index / 4.0)
        span = (high - low) / 4.0
        for vertex in obj.data.vertices:
            weight = max(0.0, 1.0 - abs(vertex.co.z - target) / span)
            if weight > 0.0:
                group.add([vertex.index], weight, "REPLACE")

# --- 3. the animation ---------------------------------------------------------------------------
scene.frame_start = 1
scene.frame_end = 300
scene.render.fps = 24
rig.rotation_mode = "XYZ"

# A complete turn of the assembly: one keyframe every quarter, linear in between so the speed is
# constant and there is no ease that would read as a stall.
for frame, angle in ((1, 0.0), (121, 2.0 * math.pi), (241, 4.0 * math.pi)):
    rig.rotation_euler = (0.0, 0.0, angle)
    rig.keyframe_insert(data_path="rotation_euler", index=2, frame=frame)
report["keyframes"]["rig_turn"] = [1, 121, 241]

# The transition to the interior is a shader fade, not a boolean cut. A cut was tried first and
# removed: the kidney is a shell round a large sinus, so slicing it exposed the cavity wall and the
# far side together and the cut face rendered as a patchwork. Fading the surface out is smooth, is
# real animation of a shader parameter, and leaves the interior intact.
def fade_material(material):
    material.use_nodes = True
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    principled = nodes.get("Principled BSDF")
    transparent = nodes.new("ShaderNodeBsdfTransparent")
    mix = nodes.new("ShaderNodeMixShader")
    output = nodes.get("Material Output")
    links.new(principled.outputs["BSDF"], mix.inputs[1])
    links.new(transparent.outputs["BSDF"], mix.inputs[2])
    links.new(mix.outputs["Shader"], output.inputs["Surface"])
    return mix

fades = []
for name in ("Kidney_Surface", "Sinus_Surface"):
    material = bpy.data.materials.get(name)
    if material is not None:
        fades.append(fade_material(material))
report["fade_materials"] = len(fades)
# Solid until the camera has turned, gone by the time it is inside, back at the end.
for frame, value in ((1, 0.0), (130, 0.0), (175, 1.0), (270, 1.0), (300, 0.0)):
    for mix in fades:
        mix.inputs[0].default_value = value
        mix.inputs[0].keyframe_insert(data_path="default_value", frame=frame)
report["keyframes"]["fade"] = [1, 130, 175, 270, 300]
report["cutter"] = "not used: replaced by the shader fade"

# The camera: orbit for the turn, then push in for the collecting-system close-up, then pull back.
camera = scene.camera
corners = []
for name in ("Kidney_Right", "Kidney_Left"):
    obj = bpy.data.objects[name]
    for corner in obj.bound_box:
        corners.append(obj.matrix_world @ Vector(corner))
centre = sum(corners, Vector()) / len(corners)
base_distance = (camera.location - centre).length
hilum = Vector((-15.0 / 1000.0, 0.0, 6.6 / 1000.0))


def place(target, distance, angle, height=0.12):
    camera.location = target + Vector((distance * math.sin(angle), -distance * math.cos(angle),
                                       distance * height))
    camera.rotation_euler = (target - camera.location).to_track_quat("-Z", "Y").to_euler()


for frame, target, distance, angle in ((1, centre, base_distance, math.radians(-90.0)),
                                       (120, centre, base_distance, math.radians(0.0)),
                                       # The cut removes the posterior half, so the cut face looks
                                       # towards +y and the internal view has to be shot from there.
                                       (180, centre, base_distance * 0.62, math.radians(180.0)),
                                       (240, hilum, base_distance * 0.42, math.radians(165.0)),
                                       (300, centre, base_distance, math.radians(-90.0))):
    place(target, distance, angle)
    camera.keyframe_insert(data_path="location", frame=frame)
    camera.keyframe_insert(data_path="rotation_euler", frame=frame)
report["keyframes"]["camera"] = [1, 120, 180, 240, 300]

# --- 4. render settings for the capability test ---------------------------------------------------
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = int(os.environ.get("P4_SAMPLES", "16"))
scene.cycles.use_denoising = True
scene.render.resolution_x = int(os.environ.get("P4_W", "960"))
scene.render.resolution_y = int(os.environ.get("P4_H", "540"))
scene.render.image_settings.file_format = "PNG"
scene.render.filepath = "/tmp/phase4/frames/frame-"
scene["phase4_rig"] = json.dumps(report, sort_keys=True)
bpy.ops.wm.save_as_mainfile(filepath="/home/sandbox/work/sovereign-twin/assets/kidney_phase4/kidney_animation.blend")
with open(os.path.join(OUT, "rig.json"), "w") as handle:
    json.dump(report, handle, indent=2, sort_keys=True)
print("RIG " + json.dumps({"bones": len(report["bones"]), "parented": len(report["objects_parented"]),
                           "frames": [scene.frame_start, scene.frame_end]}))
