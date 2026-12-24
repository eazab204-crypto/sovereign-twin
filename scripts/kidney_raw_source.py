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
        bsdf.inputs["Base Color"].default_value = (0.72, 0.72, 0.72, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.8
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
bg.inputs["Color"].default_value = (0.62, 0.62, 0.62, 1.0)
bg.inputs["Strength"].default_value = 1.4
scene.world = world
cam_data = bpy.data.cameras.new("RawCam"); cam = bpy.data.objects.new("RawCam", cam_data)
scene.collection.objects.link(cam); scene.camera = cam
cam_data.lens = 50.0
distance = radius / math.tan(0.5 * 2.0 * math.atan(0.5 * cam_data.sensor_width / cam_data.lens) * 720.0 / 1280.0) / 0.72
cam.location = centre + Vector((0.0, -distance, 0.0))
cam.rotation_euler = (centre - cam.location).to_track_quat("-Z", "Y").to_euler()
scene.render.filepath = "/tmp/kidney/raw-source-anterior.png"
bpy.ops.render.render(write_still=True)
total_v = sum(item["vertices"] for item in counts.values())
total_p = sum(item["polygons"] for item in counts.values())
print("RAW counts", counts, "total", total_v, total_p)
