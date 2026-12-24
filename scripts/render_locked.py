"""Render from the camera stored in the scene, without refitting it.

The camera transform is the one solved when the scene was built, so every render in the repair
loop is from exactly the same viewpoint and a change is the only thing that differs between two
images. The other two views rotate that same camera round the subject by fixed angles.
"""
import math, os, sys
import bpy
from mathutils import Vector

out = "/tmp/kidney3"
mode = os.environ.get("KS_MODE", "stills")
samples = int(os.environ.get("KS_SAMPLES", "24"))
width = int(os.environ.get("KS_W", "1280")); height = int(os.environ.get("KS_H", "720"))
scene = bpy.context.scene
scene.render.engine = "CYCLES"; scene.cycles.device = "CPU"; scene.cycles.samples = samples
scene.cycles.use_denoising = True
scene.render.resolution_x, scene.render.resolution_y = width, height
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
camera = scene.camera

corners = []
for name in ("Kidney_Right", "Kidney_Left"):
    obj = bpy.data.objects[name]
    for corner in obj.bound_box:
        corners.append(obj.matrix_world @ Vector(corner))
centre = sum(corners, Vector((0, 0, 0))) / len(corners)
stored = camera.location.copy()
distance = (stored - centre).length


def place(angle, height_factor=0.0):
    camera.location = centre + Vector((distance * math.sin(angle), -distance * math.cos(angle),
                                       distance * 0.12 + height_factor * distance))
    camera.rotation_euler = (centre - camera.location).to_track_quat("-Z", "Y").to_euler()
    bpy.context.view_layer.update()


def margin():
    from bpy_extras.object_utils import world_to_camera_view
    worst = 1.0
    for corner in corners:
        projected = world_to_camera_view(scene, camera, corner)
        worst = min(worst, 2.0 * min(projected.x, 1.0 - projected.x,
                                     projected.y, 1.0 - projected.y))
    return worst


if mode == "stills":
    for name, angle, drop in (("anterior", 0.0, 0.0), ("medial", math.radians(-90.0), 0.0),
                              ("inferior", math.radians(-20.0), -0.55)):
        place(angle, drop)
        print("VIEW %s margin %.4f" % (name, margin()))
        scene.render.filepath = os.path.join(out, "fit-%s.png" % name)
        bpy.ops.render.render(write_still=True)
else:
    start = int(os.environ.get("KS_START", "0")); count = int(os.environ.get("KS_COUNT", "40"))
    frames = int(os.environ.get("KS_FRAMES", "40"))
    for index in range(start, min(start + count, frames)):
        place(2.0 * math.pi * index / frames)
        scene.render.filepath = os.path.join(out, "frames", "frame-%03d.png" % index)
        bpy.ops.render.render(write_still=True)
print("DONE %s" % mode)
