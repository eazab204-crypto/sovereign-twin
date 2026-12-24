"""The source as it arrives: no smoothing, no subdivision, no material of ours."""
import bpy, math, os
from mathutils import Vector
parts = ["FJ3147", "FJ3145", "FJ3146", "FJ3144"]
scene = bpy.context.scene
for obj in list(bpy.data.objects):
    if obj.type in {"MESH", "LIGHT", "CAMERA"}:
        bpy.data.objects.remove(obj, do_unlink=True)
counts = {}
corners = []
for name in parts:
    path = "/tmp/bp3d/%s.obj" % name
    before = set(bpy.data.objects)
    bpy.ops.wm.obj_import(filepath=path)
    new = [obj for obj in bpy.data.objects if obj not in before and obj.type == "MESH"][0]
    new.name = name
    counts[name] = {"vertices": len(new.data.vertices), "polygons": len(new.data.polygons)}
    material = bpy.data.materials.new("Raw_" + name)
    material.use_nodes = True
    bsdf = material.node_tree.nodes.get("Principled BSDF")
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = (0.30, 0.30, 0.31, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.55
    new.data.materials.clear()
    new.data.materials.append(material)
    for polygon in new.data.polygons:
        polygon.use_smooth = False
    for corner in new.bound_box:
        corners.append(new.matrix_world @ Vector(corner))
low = Vector((min(c.x for c in corners), min(c.y for c in corners), min(c.z for c in corners)))
high = Vector((max(c.x for c in corners), max(c.y for c in corners), max(c.z for c in corners)))
centre = (low + high) / 2.0
radius = (high - low).length / 2.0
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = 24
scene.cycles.use_denoising = True
scene.view_settings.view_transform = "AgX"
scene.render.resolution_x, scene.render.resolution_y = 1280, 720
scene.render.image_settings.file_format = "PNG"
world = bpy.data.worlds.new("Raw_World"); world.use_nodes = True
bg = world.node_tree.nodes.get("Background")
bg.inputs["Color"].default_value = (0.85, 0.85, 0.85, 1.0)
bg.inputs["Strength"].default_value = 1.4
scene.world = world
cam_data = bpy.data.cameras.new("RawCam"); cam = bpy.data.objects.new("RawCam", cam_data)
scene.collection.objects.link(cam); scene.camera = cam
cam_data.lens = 50.0
# The source is in millimetres and the whole-body frame puts this kidney about a metre from the
# origin, so the geometry sits beyond Blender's default 100-unit far clip. That is why the first
# raw render was a flat grey rectangle: nothing was clipped *by* the frame, it was clipped by the
# camera before it.
cam_data.clip_start = 1.0
cam_data.clip_end = 100000.0
distance = radius / math.tan(0.5 * 2.0 * math.atan(0.5 * cam_data.sensor_width / cam_data.lens) * 720.0 / 1280.0) / 0.72
# The same camera the delivered anterior view used, in the source's millimetres: the two images
# have to be the same shot for the comparison to mean anything.
cam.location = centre + Vector((0.0, -950.0, 20.0))
cam.rotation_euler = (centre - cam.location).to_track_quat("-Z", "Y").to_euler()
print("RAW vis", [(o.name, o.hide_render, o.hide_viewport, list(o.location), list(o.scale))
                   for o in bpy.data.objects if o.type == "MESH"])
print("RAW camera", list(cam.location), "centre", list(centre), "radius", radius)
print("RAW scene objects", [o.name for o in scene.objects])
scene.render.filepath = "/tmp/kidney/raw-source-anterior.png"
bpy.ops.render.render(write_still=True)
# Read the frame back inside the same process: a blank render that passes a human glance is the
# failure this check exists for.
image = bpy.data.images.load("/tmp/kidney/raw-source-anterior.png")
pixels = list(image.pixels)
lums = pixels[0::4]
mean = sum(lums) / max(1, len(lums))
variance = sum((value - mean) ** 2 for value in lums[::37]) / max(1, len(lums[::37]))
print("RAW check mean=%.4f std=%.4f" % (mean, variance ** 0.5))
total_v = sum(item["vertices"] for item in counts.values())
total_p = sum(item["polygons"] for item in counts.values())
print("RAW counts", counts, "total", total_v, total_p)
