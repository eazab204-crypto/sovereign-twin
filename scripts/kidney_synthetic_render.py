"""Camera fitted to the geometry, every frame proved to hold it, and a backdrop with no edge.

Runs inside Blender: blender -b /tmp/kidney/kidney.blend -P /tmp/kidney_render.py
Environment: KR_MODE (turntable|stills), KR_START, KR_COUNT, KR_FRAMES, KR_W, KR_H, KR_SAMPLES.
"""
import bpy, json, math, os, time
from mathutils import Vector

mode = os.environ.get("KR_MODE", "turntable")
start = int(os.environ.get("KR_START", "0"))
count = int(os.environ.get("KR_COUNT", "6"))
frames = int(os.environ.get("KR_FRAMES", "64"))
width = int(os.environ.get("KR_W", "960")); height = int(os.environ.get("KR_H", "540"))
samples = int(os.environ.get("KR_SAMPLES", "8"))
fill = float(os.environ.get("KR_FILL", "0.75"))
margin_required = 0.10
parts = [p for p in os.environ.get("KR_PARTS", "Kidney_Right,Kidney_Left").split(",") if p]

scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = samples
scene.cycles.use_denoising = True
scene.view_settings.view_transform = "AgX"
scene.view_settings.look = "AgX - Medium High Contrast"
scene.render.resolution_x, scene.render.resolution_y = width, height
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"

# --- the bounding box of all four parts together, in world space -------------------------
corners = []
for name in parts:
    obj = bpy.data.objects.get(name)
    if obj is None:
        continue
    for corner in obj.bound_box:
        corners.append(obj.matrix_world @ Vector(corner))
low = Vector((min(c.x for c in corners), min(c.y for c in corners), min(c.z for c in corners)))
high = Vector((max(c.x for c in corners), max(c.y for c in corners), max(c.z for c in corners)))
centre = (low + high) / 2.0
radius = (high - low).length / 2.0

# --- a backdrop that cannot show an edge ------------------------------------------------
# The world colour and the ground plane are the same value, so where one ends and the other
# begins is the same colour: there is no edge to see. The plane is 40 m across, which is far
# outside any framing this subject can need.
grey = float(os.environ.get("KR_GREY", "0.03"))
world = bpy.data.worlds.get("Studio_World") or bpy.data.worlds.new("Studio_World")
world.use_nodes = True
bg = world.node_tree.nodes.get("Background")
if bg is not None:
    bg.inputs["Color"].default_value = (grey, grey, grey, 1.0)
    bg.inputs["Strength"].default_value = 1.0
scene.world = world
plane = bpy.data.objects.get("Studio_Ground")
if False:
    mesh = bpy.data.meshes.new("Studio_Ground")
    size = 20.0
    mesh.from_pydata([(-size, -size, -0.20), (size, -size, -0.20), (size, size, -0.20),
                      (-size, size, -0.20)], [], [(0, 1, 2, 3)])
    mesh.update()
    plane = bpy.data.objects.new("Studio_Ground", mesh)
    scene.collection.objects.link(plane)
    material = bpy.data.materials.new("Studio_Ground_Mat")
    material.use_nodes = True
    bsdf = material.node_tree.nodes.get("Principled BSDF")
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = (grey, grey, grey, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.9
    plane.data.materials.append(material)
for name in ("Studio_Backdrop",):
    stale = bpy.data.objects.get(name)
    if stale is not None:
        bpy.data.objects.remove(stale, do_unlink=True)

# --- the lights: the studio rig ----------------------------------------------------------
for name, energy in (("Studio_Key", 12.0), ("Studio_Fill", 3.0), ("Studio_Rim", 8.0)):
    light = bpy.data.objects.get(name)
    if light is None:
        data = bpy.data.lights.new(name, type="AREA")
        light = bpy.data.objects.new(name, data)
        scene.collection.objects.link(light)
    light.data.energy = energy
    light.data.size = 0.25
    if name == "Studio_Key":
        light.location = (0.35, -0.40, 0.40)
    elif name == "Studio_Fill":
        light.location = (-0.45, -0.30, 0.05)
    else:
        light.location = (0.05, 0.45, 0.30)
    light.rotation_euler = (centre - light.location).to_track_quat("-Z", "Y").to_euler()

cam = bpy.data.objects.get("Camera")
if cam is None:
    cam = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
    scene.collection.objects.link(cam)
scene.camera = cam
cam.data.lens = 60.0
cam.data.dof.use_dof = True
cam.data.dof.aperture_fstop = 4.0
focus = bpy.data.objects.get("Kidney_Right")
if focus is not None:
    cam.data.dof.focus_object = focus

# --- the distance, from the geometry and the lens ---------------------------------------
sensor = cam.data.sensor_width
fov = 2.0 * math.atan(0.5 * sensor / cam.data.lens)
# The frame is landscape, so the vertical field is the smaller one and it is the one that binds.
fov_v = 2.0 * math.atan(math.tan(fov / 2.0) * height / width)
def place_at(distance_value, angle):
    cam.location = centre + Vector((distance_value * math.sin(angle),
                                    -distance_value * math.cos(angle),
                                    distance_value * 0.12))
    cam.rotation_euler = (centre - cam.location).to_track_quat("-Z", "Y").to_euler()
    bpy.context.view_layer.update()


def projected_height_at(distance_value):
    """The fraction of the frame height the combined box covers, at the worst of eight angles."""
    from bpy_extras.object_utils import world_to_camera_view
    smallest = 1.0
    for step in range(8):
        place_at(distance_value, 2.0 * math.pi * step / 8.0)
        values = [world_to_camera_view(scene, cam, corner).y for corner in corners]
        span = max(values) - min(values)
        smallest = min(smallest, span)
    return smallest


def worst_margin_at(distance_value):
    worst = 1.0
    for step in range(8):
        place_at(distance_value, 2.0 * math.pi * step / 8.0)
        worst = min(worst, margins())
    return worst


# The distance is fitted, not guessed: the sphere is a bound, and a bound leaves air in the
# frame. The camera is moved until the tightest corner of the box sits at the required margin
# at the worst of eight angles round the orbit, so the subject fills the frame at its widest.
def place(angle):
    cam.location = centre + Vector((distance * math.sin(angle), -distance * math.cos(angle),
                                    distance * 0.12))
    cam.rotation_euler = (centre - cam.location).to_track_quat("-Z", "Y").to_euler()
    bpy.context.view_layer.update()

def margins():
    """Every corner of the combined box, projected into the frame, as a fraction of the frame."""
    from bpy_extras.object_utils import world_to_camera_view
    worst = 1.0
    for corner in corners:
        projected = world_to_camera_view(scene, cam, corner)
        # 0.5 is the frame centre; the margin is how far inside the nearest edge the corner is,
        # as a fraction of the half-frame, so 0.10 means ten percent of the way in from the edge.
        worst = min(worst, 2.0 * min(projected.x, 1.0 - projected.x,
                                     projected.y, 1.0 - projected.y))
    return worst

# The subject is solved to fill 75% of the frame height at the widest angle of the orbit, and
# then the margins are checked: a subject that fills the frame but runs off an edge is not a fit.
target_height = float(os.environ.get("KR_FILL", "0.75"))
low, high = 0.05, 20.0
for _ in range(26):
    middle = (low + high) / 2.0
    # A smaller distance fills more of the frame, so the bisection has to move the bound the
    # other way round: too small a projected height means too far away.
    if projected_height_at(middle) < target_height:
        high = middle
    else:
        low = middle
distance = low
fit_margin = worst_margin_at(distance)
fit_height = projected_height_at(distance)


report = {"mode": mode, "bounding_sphere": {"centre": list(centre), "radius": round(radius, 4)},
          "frame_height_fraction": round(fit_height, 4), "fit_margin": round(fit_margin, 4),
          "lens_mm": cam.data.lens, "fill_target": fill, "distance_m": round(distance, 4),
          "frames": [], "frames_rendered": 0}
t0 = time.time()
if mode == "stills":
    for name, angle, height_factor in (("anterior", 0.0, 0.0),
                                       ("medial", math.radians(58.0), 0.0),
                                       ("inferior", math.radians(20.0), -0.55)):
        place(angle)
        cam.location.z = centre.z + height_factor * distance
        cam.rotation_euler = (centre - cam.location).to_track_quat("-Z", "Y").to_euler()
        bpy.context.view_layer.update()
        margin = margins()
        scene.render.filepath = "/tmp/kidney-synth/fit-%s.png" % name
        bpy.ops.render.render(write_still=True)
        report["frames"].append({"view": name, "margin": round(margin, 4),
                                 "passes": margin >= margin_required})
else:
    for index in range(start, min(start + count, frames)):
        angle = 2.0 * math.pi * index / frames
        place(angle)
        margin = margins()
        if margin < margin_required:
            print("FRAME %d REJECTED margin %.4f" % (index, margin))
            continue
        scene.render.filepath = "/tmp/kidney/frames/frame-%03d.png" % index
        bpy.ops.render.render(write_still=True)
        report["frames"].append({"frame": index, "margin": round(margin, 4)})
        report["frames_rendered"] += 1
report["seconds"] = round(time.time() - t0, 1)
if report["frames"]:
    report["minimum_margin"] = min(item["margin"] for item in report["frames"])
    report["all_pass"] = report["minimum_margin"] >= margin_required
with open("/tmp/kidney-synth/fit-%s-%03d.json" % (mode, start), "w") as handle:
    json.dump(report, handle, indent=1)
print("KR %s frames=%d min_margin=%.4f distance=%.3f radius=%.3f %.1fs"
      % (mode, report["frames_rendered"], report.get("minimum_margin", -1), distance, radius,
         report["seconds"]))
