# host-import: this module runs inside Blender, where bpy and bmesh exist, and is never
# imported by the host process; the marker is what the two import checks look for.
"""What runs inside Blender: one request, one response, no dependencies but bpy.

Blender is started with this file and two paths - the request it must answer and the
response it must write. It is deliberately self-contained: the host's package imports its
dependencies at import time and Blender's bundled Python has none of them, so anything this
file needs it gets from `bpy`, `bmesh`, `mathutils` or the standard library.

Every answer says which Blender answered it, and an operation that cannot be done is
reported as an error with the exception's own text - never as an empty success.
"""
import json
import os
import sys
import traceback

import bpy
import bmesh
import math
import mathutils
import mathutils.bvhtree


def _version():
    return ".".join(str(part) for part in bpy.app.version)


def _object_row(obj):
    row = {
        "name": obj.name,
        "type": obj.type,
        "parent": obj.parent.name if obj.parent else None,
        "collections": [collection.name for collection in obj.users_collection],
        "location": [round(value, 6) for value in obj.location],
        "scale": [round(value, 6) for value in obj.scale],
        "hide_render": obj.hide_render,
    }
    if obj.type == "MESH" and obj.data is not None:
        mesh = obj.data
        row["mesh"] = {
            "vertices": len(mesh.vertices),
            "edges": len(mesh.edges),
            "polygons": len(mesh.polygons),
            "materials": [slot.material.name if slot.material else None
                          for slot in obj.material_slots],
            "uv_layers": [layer.name for layer in mesh.uv_layers],
        }
    if obj.type == "ARMATURE" and obj.data is not None:
        row["armature"] = {
            "bones": len(obj.data.bones),
            "names": [bone.name for bone in obj.data.bones][:200],
        }
    if obj.animation_data and obj.animation_data.action:
        action = obj.animation_data.action
        row["action"] = {"name": action.name, "fcurves": len(action.fcurves),
                         "range": [round(value, 4) for value in action.frame_range]}
    return row


def blender_info(parameters):
    scene = bpy.context.scene
    return {
        "version": _version(),
        "version_string": bpy.app.version_string,
        "binary_path": bpy.app.binary_path,
        "engine": scene.render.engine,
        "engines_available": [item.identifier for item in
                              bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items],
        "background": bpy.app.background,
        "file": bpy.data.filepath or "",
    }


def project_inspect(parameters):
    """Everything the file holds, by type, with the counts that matter."""
    counts = {}
    for attribute in ("objects", "meshes", "materials", "node_groups", "armatures",
                      "actions", "cameras", "lights", "images", "textures", "collections"):
        collection = getattr(bpy.data, attribute, None)
        if collection is not None:
            counts[attribute] = len(collection)
    scene = bpy.context.scene
    return {
        "file": bpy.data.filepath or "",
        "is_saved": bool(bpy.data.filepath),
        "scene": scene.name,
        "counts": counts,
        "collections": [collection.name for collection in bpy.data.collections],
        "scenes": [item.name for item in bpy.data.scenes],
        "materials": [material.name for material in bpy.data.materials],
        "engine": scene.render.engine,
        "unit_system": scene.unit_settings.system,
        "unit_scale": scene.unit_settings.scale_length,
        "frame_range": [scene.frame_start, scene.frame_end],
    }


def scene_inspect(parameters):
    scene = bpy.context.scene
    return {
        "scene": scene.name,
        "objects": [_object_row(obj) for obj in scene.objects],
        "root_objects": [obj.name for obj in scene.objects if obj.parent is None],
        "camera": scene.camera.name if scene.camera else None,
        "frame": scene.frame_current,
        "render": {
            "engine": scene.render.engine,
            "resolution": [scene.render.resolution_x, scene.render.resolution_y],
            "filepath": scene.render.filepath,
            "file_format": scene.render.image_settings.file_format,
        },
    }


def object_inspect(parameters):
    name = parameters.get("name", "")
    obj = bpy.data.objects.get(name)
    if obj is None:
        raise KeyError("there is no object named %r" % (name,))
    row = _object_row(obj)
    row["dimensions"] = [round(value, 6) for value in obj.dimensions]
    row["rotation_euler"] = [round(value, 6) for value in obj.rotation_euler]
    row["modifiers"] = [{"name": modifier.name, "type": modifier.type}
                        for modifier in obj.modifiers]
    if obj.type == "MESH" and obj.data is not None:
        row["mesh"]["vertices_detail"] = [
            [round(value, 6) for value in vertex.co] for vertex in obj.data.vertices[:50]]
    return row


def mesh_validate(parameters):
    """The integrity questions a 3D asset is judged on, answered by bmesh."""
    name = parameters.get("name", "")
    obj = bpy.data.objects.get(name)
    if obj is None or obj.type != "MESH":
        raise KeyError("there is no mesh object named %r" % (name,))
    mesh = bmesh.new()
    mesh.from_mesh(obj.data)
    non_manifold = [edge.index for edge in mesh.edges if not edge.is_manifold]
    loose = [vertex.index for vertex in mesh.verts if not vertex.link_edges]
    degenerate = [face.index for face in mesh.faces if face.calc_area() < 1e-9]
    result = {
        "object": name,
        "vertices": len(mesh.verts),
        "edges": len(mesh.edges),
        "faces": len(mesh.faces),
        "non_manifold_edges": len(non_manifold),
        "loose_vertices": len(loose),
        "degenerate_faces": len(degenerate),
        "triangles": sum(len(face.verts) - 2 for face in mesh.faces),
        "has_uv": bool(obj.data.uv_layers),
        "materials": [slot.material.name if slot.material else None
                      for slot in obj.material_slots],
    }
    mesh.free()
    return result


def material_inspect(parameters):
    name = parameters.get("name", "")
    material = bpy.data.materials.get(name)
    if material is None:
        raise KeyError("there is no material named %r" % (name,))
    nodes = []
    if material.use_nodes and material.node_tree is not None:
        for node in material.node_tree.nodes:
            nodes.append({"name": node.name, "type": node.bl_idname,
                          "inputs": [item.name for item in node.inputs][:12]})
    return {"name": material.name, "use_nodes": material.use_nodes, "nodes": nodes,
            "users": material.users}


def scene_save(parameters):
    path = parameters.get("path", "")
    if not path:
        raise ValueError("scene.save needs a path")
    directory = os.path.dirname(path)
    if directory and not os.path.isdir(directory):
        os.makedirs(directory, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=path)
    return {"path": bpy.data.filepath, "size": os.path.getsize(bpy.data.filepath)}


def scene_open(parameters):
    path = parameters.get("path", "")
    if not path or not os.path.isfile(path):
        raise FileNotFoundError("there is no .blend at %r" % (path,))
    bpy.ops.wm.open_mainfile(filepath=path)
    return {"path": bpy.data.filepath, "objects": len(bpy.context.scene.objects)}


def render_still(parameters):
    scene = bpy.context.scene
    path = parameters.get("path", "")
    if not path:
        raise ValueError("render.still needs a path")
    if parameters.get("engine"):
        scene.render.engine = parameters["engine"]
    if parameters.get("resolution"):
        width, height = parameters["resolution"]
        scene.render.resolution_x, scene.render.resolution_y = int(width), int(height)
    if parameters.get("samples") and scene.render.engine.startswith("CYCLES"):
        scene.cycles.samples = int(parameters["samples"])
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    return {"path": path, "exists": os.path.isfile(path),
            "size": os.path.getsize(path) if os.path.isfile(path) else 0,
            "engine": scene.render.engine,
            "resolution": [scene.render.resolution_x, scene.render.resolution_y]}


def mesh_create(parameters):
    """Build a mesh from a primitive, with the parameters the caller actually asked for."""
    kind = parameters.get("primitive", "cube")
    location = tuple(parameters.get("location", (0, 0, 0)))
    builders = {
        "cube": lambda: bpy.ops.mesh.primitive_cube_add(location=location),
        "sphere": lambda: bpy.ops.mesh.primitive_uv_sphere_add(
            segments=int(parameters.get("segments", 32)),
            ring_count=int(parameters.get("rings", 16)),
            radius=float(parameters.get("radius", 1.0)), location=location),
        "cylinder": lambda: bpy.ops.mesh.primitive_cylinder_add(
            vertices=int(parameters.get("vertices", 32)),
            radius=float(parameters.get("radius", 1.0)),
            depth=float(parameters.get("depth", 2.0)), location=location),
        "cone": lambda: bpy.ops.mesh.primitive_cone_add(
            vertices=int(parameters.get("vertices", 32)),
            radius1=float(parameters.get("radius1", 1.0)),
            radius2=float(parameters.get("radius2", 0.0)),
            depth=float(parameters.get("depth", 2.0)), location=location),
        "torus": lambda: bpy.ops.mesh.primitive_torus_add(
            major_radius=float(parameters.get("major_radius", 1.0)),
            minor_radius=float(parameters.get("minor_radius", 0.25)),
            major_segments=int(parameters.get("major_segments", 48)),
            minor_segments=int(parameters.get("minor_segments", 12)), location=location),
    }
    if kind not in builders:
        raise ValueError("unknown primitive %r; this bridge builds %s"
                         % (kind, sorted(builders)))
    builders[kind]()
    obj = bpy.context.active_object
    if parameters.get("name"):
        obj.name = parameters["name"]
        if obj.data is not None:
            obj.data.name = parameters["name"]
    if parameters.get("scale"):
        obj.scale = tuple(parameters["scale"])
    if parameters.get("smooth"):
        bpy.ops.object.shade_smooth()
    return {"object": obj.name, "primitive": kind,
            "vertices": len(obj.data.vertices), "polygons": len(obj.data.polygons)}


def modifier_add(parameters):
    name = parameters.get("name", "")
    kind = parameters.get("modifier", "")
    obj = bpy.data.objects.get(name)
    if obj is None:
        raise KeyError("there is no object named %r" % (name,))
    settings = dict(parameters.get("settings") or {})
    modifier = obj.modifiers.new(name=kind or "Modifier", type=kind)
    applied = {}
    for key, value in settings.items():
        if hasattr(modifier, key):
            setattr(modifier, key, value)
            applied[key] = getattr(modifier, key)
        else:
            raise AttributeError("%s has no setting %r" % (kind, key))
    return {"object": name, "modifier": modifier.name, "type": modifier.type,
            "settings": applied,
            "modifiers": [item.type for item in obj.modifiers]}


def asset_fetch(parameters):
    """Fetch a published asset, keep its bytes, and record what it is.

    The URL, the file name, the byte size and the SHA-256 all go into the answer, because a
    fetched asset without its hash is a claim that the file that arrived is the file that was
    meant. An archive is extracted when a destination is named, and the members are listed.
    """
    import hashlib
    import urllib.request
    url = parameters.get("url", "")
    if not url:
        raise ValueError("asset.fetch needs a url")
    destination = parameters.get("path", "")
    if not destination:
        raise ValueError("asset.fetch needs a path to write the bytes to")
    directory = os.path.dirname(destination)
    if directory and not os.path.isdir(directory):
        os.makedirs(directory, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "sovereign-twin/phase4"})
    digest = hashlib.sha256()
    size = 0
    with urllib.request.urlopen(request, timeout=float(parameters.get("timeout_s", 120))) as source:
        with open(destination, "wb") as handle:
            while True:
                chunk = source.read(65536)
                if not chunk:
                    break
                handle.write(chunk)
                digest.update(chunk)
                size += len(chunk)
    answer = {"url": url, "path": os.path.abspath(destination),
              "bytes": size, "sha256": digest.hexdigest(),
              "licence": parameters.get("licence", ""),
              "attribution": parameters.get("attribution", "")}
    extract_to = parameters.get("extract_to", "")
    if extract_to:
        import zipfile
        if not zipfile.is_zipfile(destination):
            raise RuntimeError("asset.fetch was asked to extract %r, which is not a zip"
                               % (destination,))
        os.makedirs(extract_to, exist_ok=True)
        with zipfile.ZipFile(destination) as archive:
            names = archive.namelist()
            archive.extractall(extract_to)
        answer["extracted_to"] = os.path.abspath(extract_to)
        answer["members"] = names[:50]
        answer["member_count"] = len(names)
    return answer


def object_transform(parameters):
    """Scale, rotate and place named objects, and report where each one ended up."""
    names = parameters.get("objects") or ([parameters["object"]] if parameters.get("object") else [])
    if not names:
        raise ValueError("object.transform needs objects")
    import mathutils
    rows = []
    for name in names:
        obj = bpy.data.objects.get(name)
        if obj is None:
            raise KeyError("there is no object %r" % (name,))
        if "scale" in parameters:
            value = parameters["scale"]
            obj.scale = (float(value),) * 3 if isinstance(value, (int, float)) else tuple(value)
        if "rotation_euler" in parameters:
            obj.rotation_euler = tuple(float(v) for v in parameters["rotation_euler"])
        if "location" in parameters:
            obj.location = tuple(float(v) for v in parameters["location"])
        if parameters.get("apply"):
            bpy.context.view_layer.objects.active = obj
            bpy.ops.object.select_all(action="DESELECT")
            obj.select_set(True)
            bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
        rows.append({"object": obj.name, "scale": [round(v, 6) for v in obj.scale],
                     "rotation_euler": [round(v, 6) for v in obj.rotation_euler],
                     "location": [round(v, 6) for v in obj.location]})
    return {"objects": rows, "applied": bool(parameters.get("apply"))}


def material_cleanup(parameters):
    """One material on every face, and the imported file's own materials gone.

    An imported OBJ arrives with whatever its exporter wrote - `mtl1` and its friends - and those
    override whatever is assigned afterwards on the faces that kept them. This removes them and
    puts a single named material on every polygon of every named object, then reports both counts.
    """
    keep = parameters.get("keep") or []
    targets = parameters.get("objects") or [o.name for o in bpy.data.objects if o.type == "MESH"]
    assigned = 0
    for name in targets:
        obj = bpy.data.objects.get(name)
        if obj is None:
            raise KeyError("there is no object %r" % (name,))
        material = bpy.data.materials.get(parameters.get("material", "")) \
            if parameters.get("material") else None
        if material is None:
            raise KeyError("material.cleanup needs a material that exists: %r"
                           % (parameters.get("material"),))
        obj.data.materials.clear()
        obj.data.materials.append(material)
        for polygon in obj.data.polygons:
            polygon.material_index = 0
            assigned += 1
    removed = []
    for material in list(bpy.data.materials):
        if material.name in keep:
            continue
        if material.users == 0:
            removed.append(material.name)
            bpy.data.materials.remove(material)
    return {"objects": targets, "faces_assigned": assigned,
            "materials_removed": removed, "materials_left": [m.name for m in bpy.data.materials]}


def shade_smooth(parameters):
    """Smooth shading with an angle above which edges stay sharp.

    Blender 4.1 removed the mesh's own auto-smooth flag and replaced it with the operator that
    writes sharp edges from an angle, so both routes are tried and the answer says which one ran.
    """
    angle = float(parameters.get("angle_degrees", 60.0))
    targets = parameters.get("objects") or [o.name for o in bpy.data.objects if o.type == "MESH"]
    rows = []
    for name in targets:
        obj = bpy.data.objects.get(name)
        if obj is None:
            raise KeyError("there is no object %r" % (name,))
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        route = "mesh.use_auto_smooth"
        if hasattr(obj.data, "use_auto_smooth"):
            obj.data.use_auto_smooth = True
            obj.data.auto_smooth_angle = math.radians(angle)
            bpy.ops.object.shade_smooth()
        else:
            bpy.ops.object.shade_smooth()
            try:
                bpy.ops.object.shade_smooth_by_angle(angle=math.radians(angle))
                route = "object.shade_smooth_by_angle"
            except (AttributeError, RuntimeError):
                route = "object.shade_smooth only (no angle operator in this build)"
        rows.append({"object": obj.name, "angle_degrees": angle, "route": route,
                     "smooth_faces": sum(1 for p in obj.data.polygons if p.use_smooth)})
    return {"objects": rows}


def mesh_subdivide(parameters):
    """Catmull-Clark subdivision, applied, with the polygon count before and after."""
    levels = int(parameters.get("levels", 1))
    if levels < 0 or levels > 3:
        raise ValueError("mesh.subdivide takes levels 0 to 3, not %r" % (levels,))
    targets = parameters.get("objects") or [o.name for o in bpy.data.objects if o.type == "MESH"]
    rows = []
    for name in targets:
        obj = bpy.data.objects.get(name)
        if obj is None:
            raise KeyError("there is no object %r" % (name,))
        before = {"vertices": len(obj.data.vertices), "polygons": len(obj.data.polygons)}
        if levels:
            bpy.context.view_layer.objects.active = obj
            bpy.ops.object.select_all(action="DESELECT")
            obj.select_set(True)
            modifier = obj.modifiers.new("Subdivision", "SUBSURF")
            modifier.subdivision_type = "CATMULL_CLARK"
            modifier.levels = levels
            modifier.render_levels = levels
            bpy.ops.object.modifier_apply(modifier=modifier.name)
        rows.append({"object": obj.name, "levels": levels, "before": before,
                     "after": {"vertices": len(obj.data.vertices),
                               "polygons": len(obj.data.polygons)}})
    return {"objects": rows}


def camera_frame_object(parameters):
    """Place a camera so a named object fills a fraction of the frame, and centre it there.

    The distance is solved from the object's own bounding box and the camera's field of view, not
    guessed: the box's diagonal is projected through the lens at a trial distance and the distance
    is bisected until the projected height matches the fraction asked for.
    """
    camera = bpy.data.objects.get(parameters.get("camera", "")) if parameters.get("camera") else \
        bpy.context.scene.camera
    if camera is None:
        raise ValueError("camera.frame_object needs a camera")
    name = parameters.get("object", "")
    obj = bpy.data.objects.get(name)
    if obj is None:
        raise KeyError("there is no object %r" % (name,))
    fraction = float(parameters.get("fill", 0.75))
    angle_degrees = float(parameters.get("angle_degrees", 0.0))
    elevation = float(parameters.get("elevation", 0.0))
    scene = bpy.context.scene
    corners = [obj.matrix_world @ mathutils.Vector(corner) for corner in obj.bound_box]
    centre = sum(corners, mathutils.Vector()) / len(corners)
    from bpy_extras.object_utils import world_to_camera_view
    aspect = scene.render.resolution_y / scene.render.resolution_x

    def place(distance):
        camera.location = centre + mathutils.Vector((
            distance * math.sin(angle_degrees), -distance * math.cos(angle_degrees),
            distance * elevation))
        camera.rotation_euler = (centre - camera.location).to_track_quat("-Z", "Y").to_euler()
        bpy.context.view_layer.update()

    def projected_height(distance):
        place(distance)
        values = [world_to_camera_view(scene, camera, corner).y for corner in corners]
        return max(values) - min(values)

    low, high = 0.02, 20.0
    for _ in range(40):
        middle = (low + high) / 2.0
        if projected_height(middle) < fraction:
            high = middle
        else:
            low = middle
    distance = low
    place(distance)
    values_x = [world_to_camera_view(scene, camera, corner).x for corner in corners]
    values_y = [world_to_camera_view(scene, camera, corner).y for corner in corners]
    return {"camera": camera.name, "object": obj.name, "distance_m": round(distance, 4),
            "frame_height_fraction": round(max(values_y) - min(values_y), 4),
            "centre_offset": [round((max(values_x) + min(values_x)) / 2.0 - 0.5, 4),
                              round((max(values_y) + min(values_y)) / 2.0 - 0.5, 4)],
            "lens_mm": camera.data.lens, "aspect": round(aspect, 4)}


def render_analyze(parameters):
    """Measure a rendered image: is the material's colour there, is it blown, is it grey.

    Every pixel of a 1280x720 frame is 3.7 million floats, so the image is sampled on a grid -
    the stride is reported with the answer, and the numbers are over the sampled pixels only.
    """
    path = parameters.get("path", "")
    if not path or not os.path.isfile(path):
        raise ValueError("render.analyze needs a path to a file that exists: %r" % (path,))
    target = parameters.get("target_color", [0.72, 0.32, 0.28])
    tolerance = float(parameters.get("tolerance", 0.12))
    stride = max(1, int(parameters.get("stride", 4)))
    image = bpy.data.images.load(path, check_existing=False)
    try:
        width, height = image.size
        pixels = list(image.pixels)
    finally:
        bpy.data.images.remove(image)
    def _to_srgb(value):
        value = max(0.0, min(1.0, float(value)))
        return 12.92 * value if value <= 0.0031308 else 1.055 * value ** (1 / 2.4) - 0.055

    encoded = [_to_srgb(channel) for channel in target]
    near = 0
    near_encoded = 0
    clipped = 0
    dark = 0
    total = 0
    luminance_total = 0.0
    luminance_squares = 0.0
    saturation_total = 0.0
    colours = set()
    for y in range(0, height, stride):
        for x in range(0, width, stride):
            index = 4 * (y * width + x)
            r, g, b = pixels[index], pixels[index + 1], pixels[index + 2]
            total += 1
            luminance = 0.2126 * r + 0.7152 * g + 0.0722 * b
            luminance_total += luminance
            luminance_squares += luminance * luminance
            if luminance >= 0.99:
                clipped += 1
            if luminance <= 0.02:
                dark += 1
            highest = max(r, g, b)
            lowest = min(r, g, b)
            saturation_total += 0.0 if highest <= 0.0 else (highest - lowest) / highest
            # The image's pixels may arrive linearised or as stored. Both readings are tested and
            # both are reported, because guessing which one this Blender build did is how a
            # correct render gets called white plaster.
            if (abs(r - target[0]) <= tolerance and abs(g - target[1]) <= tolerance
                    and abs(b - target[2]) <= tolerance):
                near += 1
            if (abs(r - encoded[0]) <= tolerance and abs(g - encoded[1]) <= tolerance
                    and abs(b - encoded[2]) <= tolerance):
                near_encoded += 1
            # And the honest comparison: the pixel encoded the same way the target is.
            sr, sg, sb = _to_srgb(r), _to_srgb(g), _to_srgb(b)
            if (abs(sr - encoded[0]) <= tolerance and abs(sg - encoded[1]) <= tolerance
                    and abs(sb - encoded[2]) <= tolerance):
                near_encoded += 1
            colours.add((round(r, 2), round(g, 2), round(b, 2)))
    mean = luminance_total / total
    variance = max(0.0, luminance_squares / total - mean * mean)
    # The four corners, as a tenth of the frame each: a clean field is what a stray object breaks.
    corner_patch = max(1, min(width, height) // 10)
    corner_values = []
    for corner_x, corner_y in ((0, 0), (width - corner_patch, 0), (0, height - corner_patch),
                               (width - corner_patch, height - corner_patch)):
        for y in range(corner_y, corner_y + corner_patch, stride):
            for x in range(corner_x, corner_x + corner_patch, stride):
                index = 4 * (y * width + x)
                corner_values.append(0.2126 * pixels[index] + 0.7152 * pixels[index + 1]
                                     + 0.0722 * pixels[index + 2])
    corner_mean = sum(corner_values) / len(corner_values) if corner_values else 0.0
    background = 0
    subject = 0
    for y in range(0, height, stride):
        for x in range(0, width, stride):
            index = 4 * (y * width + x)
            luminance = 0.2126 * pixels[index] + 0.7152 * pixels[index + 1] + 0.0722 * pixels[index + 2]
            if abs(luminance - corner_mean) <= 0.04:
                background += 1
            else:
                subject += 1
    return {"path": os.path.abspath(path), "width": width, "height": height,
            "corner_luminance": round(corner_mean, 4),
            "background_fraction": round(background / total, 4),
            "subject_pixels": subject,
            "near_target_fraction_of_subject": round(
                (max(near, near_encoded) / subject) if subject else 0.0, 4),
            "sampled_pixels": total, "stride": stride,
            "target_color": [float(c) for c in target], "tolerance": tolerance,
            "near_target_fraction": round(max(near, near_encoded) / total, 4),
            "near_target_fraction_linear": round(near / total, 4),
            "near_target_fraction_srgb": round(near_encoded / total, 4),
            "clipped_fraction": round(clipped / total, 4),
            "near_black_fraction": round(dark / total, 4),
            "mean_luminance": round(mean, 4),
            "std_luminance": round(math.sqrt(variance), 4),
            "mean_saturation": round(saturation_total / total, 4),
            "distinct_colours": len(colours)}


def world_setup(parameters):
    """A world with the colour and strength asked for, and nothing else."""
    world = bpy.data.worlds.get(parameters.get("name", "World")) or bpy.data.worlds.new(
        parameters.get("name", "World"))
    world.use_nodes = True
    background = world.node_tree.nodes.get("Background")
    if background is None:
        raise RuntimeError("the world has no Background node")
    colour = parameters.get("color", [0.05, 0.05, 0.05])
    background.inputs["Color"].default_value = (float(colour[0]), float(colour[1]),
                                                float(colour[2]), 1.0)
    background.inputs["Strength"].default_value = float(parameters.get("strength", 1.0))
    bpy.context.scene.world = world
    return {"world": world.name, "color": [float(c) for c in colour],
            "strength": float(parameters.get("strength", 1.0))}


def mesh_inspect(parameters):
    """Bounds, vertices, triangles and materials for named objects, in millimetres."""
    names = parameters.get("objects") or [o.name for o in bpy.data.objects if o.type == "MESH"]
    rows = []
    for name in names:
        obj = bpy.data.objects.get(name)
        if obj is None:
            raise KeyError("there is no object %r" % (name,))
        if obj.type != "MESH":
            raise TypeError("%r is a %s, not a mesh" % (name, obj.type))
        corners = [obj.matrix_world @ mathutils.Vector(corner) for corner in obj.bound_box]
        low = [min(c[i] for c in corners) * 1000.0 for i in range(3)]
        high = [max(c[i] for c in corners) * 1000.0 for i in range(3)]
        rows.append({"object": obj.name,
                     "vertices": len(obj.data.vertices),
                     "polygons": len(obj.data.polygons),
                     "triangles": sum(1 for p in obj.data.polygons if len(p.vertices) == 3),
                     "quads": sum(1 for p in obj.data.polygons if len(p.vertices) == 4),
                     "bounds_mm": {"low": [round(v, 3) for v in low],
                                   "high": [round(v, 3) for v in high],
                                   "extent": [round(high[i] - low[i], 3) for i in range(3)]},
                     "materials": [slot.material.name if slot.material else None
                                   for slot in obj.material_slots]})
    return {"objects": rows}


def material_create(parameters):
    name = parameters.get("name", "Material")
    material = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    material.use_nodes = True
    bsdf = material.node_tree.nodes.get("Principled BSDF")
    if bsdf is None:
        raise RuntimeError("%s has no Principled BSDF node" % (name,))
    for key, value in (parameters.get("inputs") or {}).items():
        socket = bsdf.inputs.get(key)
        if socket is None:
            raise KeyError("the Principled BSDF has no input %r" % (key,))
        socket.default_value = tuple(value) if isinstance(value, list) else value
    if parameters.get("object"):
        obj = bpy.data.objects.get(parameters["object"])
        if obj is None:
            raise KeyError("there is no object named %r" % (parameters["object"],))
        obj.data.materials.append(material)
    return {"material": material.name, "use_nodes": material.use_nodes,
            "nodes": [node.bl_idname for node in material.node_tree.nodes],
            "assigned_to": parameters.get("object")}


def armature_create(parameters):
    """A bone chain, because a rig that is one bone is not a rig."""
    name = parameters.get("name", "Armature")
    bones = parameters.get("bones") or []
    if not bones:
        raise ValueError("armature.create needs at least one bone")
    armature = bpy.data.armatures.new(name)
    obj = bpy.data.objects.new(name, armature)
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode="EDIT")
    created = []
    parent = None
    for entry in bones:
        bone = armature.edit_bones.new(entry.get("name", "Bone"))
        bone.head = tuple(entry.get("head", (0, 0, 0)))
        bone.tail = tuple(entry.get("tail", (0, 0, 1)))
        if parent is not None and entry.get("connected", True):
            bone.parent = parent
            bone.use_connect = True
        parent = bone
        created.append(bone.name)
    bpy.ops.object.mode_set(mode="OBJECT")
    return {"armature": obj.name, "bones": created}


def object_bind(parameters):
    """Bind a mesh to an armature with an Armature modifier, which is what rigs a mesh."""
    mesh_name = parameters.get("object", "")
    armature_name = parameters.get("armature", "")
    mesh = bpy.data.objects.get(mesh_name)
    armature = bpy.data.objects.get(armature_name)
    if mesh is None:
        raise KeyError("there is no object named %r" % (mesh_name,))
    if armature is None or armature.type != "ARMATURE":
        raise KeyError("there is no armature named %r" % (armature_name,))
    modifier = mesh.modifiers.new(name="Armature", type="ARMATURE")
    modifier.object = armature
    mesh.parent = armature
    return {"object": mesh.name, "armature": armature.name,
            "modifiers": [item.type for item in mesh.modifiers]}


def action_create(parameters):
    """Keyframe an object's property, then report the action that now exists."""
    name = parameters.get("object", "")
    obj = bpy.data.objects.get(name)
    if obj is None:
        raise KeyError("there is no object named %r" % (name,))
    path = parameters.get("property", "location")
    keys = parameters.get("keys") or []
    if not keys:
        raise ValueError("action.create needs keys: [{frame, value}, ...]")
    obj.animation_data_create()
    for entry in keys:
        frame = int(entry["frame"])
        value = entry["value"]
        current = list(getattr(obj, path))
        if isinstance(value, (int, float)):
            setattr(obj, path, [value, current[1], current[2]] if len(current) == 3 else value)
        else:
            setattr(obj, path, tuple(value))
        obj.keyframe_insert(data_path=path, frame=frame)
    action = obj.animation_data.action
    return {"object": obj.name, "action": action.name,
            "fcurves": len(action.fcurves),
            "range": [round(value, 3) for value in action.frame_range],
            "paths": sorted({curve.data_path for curve in action.fcurves})}


def camera_create(parameters):
    """A camera, aimed, and made the scene's camera so a render has something to look through."""
    bpy.ops.object.camera_add(location=tuple(parameters.get("location", (0, -5, 1.5))),
                              rotation=tuple(parameters.get("rotation", (1.45, 0, 0))))
    camera = bpy.context.active_object
    if parameters.get("name"):
        camera.name = parameters["name"]
    if parameters.get("lens"):
        camera.data.lens = float(parameters["lens"])
    if parameters.get("look_at"):
        # Aim at a point rather than at a rotation: a rotation in radians is unreadable in a
        # record and easy to get wrong, and the camera's own -Z axis is the way it looks.
        target = mathutils.Vector(tuple(parameters["look_at"]))
        direction = target - camera.location
        camera.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    if parameters.get("make_active", True):
        bpy.context.scene.camera = camera
    return {"camera": camera.name, "lens": camera.data.lens,
            "active": bpy.context.scene.camera.name if bpy.context.scene.camera else None}


def light_create(parameters):
    """A light with the energy and size asked for, placed where asked."""
    kind = parameters.get("type", "AREA")
    if kind not in ("AREA", "POINT", "SUN", "SPOT"):
        raise ValueError("unknown light type %r" % (kind,))
    bpy.ops.object.light_add(type=kind, location=tuple(parameters.get("location", (3, -3, 4))))
    light = bpy.context.active_object
    if parameters.get("name"):
        light.name = parameters["name"]
    if parameters.get("energy"):
        light.data.energy = float(parameters["energy"])
    if parameters.get("size") and hasattr(light.data, "size"):
        light.data.size = float(parameters["size"])
    return {"light": light.name, "type": light.data.type, "energy": light.data.energy}



def nodes_procedural(parameters):
    """A geometry-nodes group, wired here, whose parameters stay live on the modifier.

    Nothing is baked: the mesh the object holds is empty and every vertex comes out of the
    node group, so changing a parameter and re-reading the evaluated mesh is a real test of
    the workflow rather than a comparison of two meshes built by this function.
    """
    object_name = parameters.get("object", "Procedural_Surface")
    group_name = parameters.get("group", "ST_Procedural")
    vertices_x = int(parameters.get("vertices_x", 24))
    vertices_y = int(parameters.get("vertices_y", 24))
    size = float(parameters.get("size", 2.0))
    strength = float(parameters.get("strength", 0.25))
    noise_scale = float(parameters.get("noise_scale", 1.5))

    if bpy.data.objects.get(object_name) is not None:
        raise KeyError("an object named %r already exists" % (object_name,))
    mesh = bpy.data.meshes.new(object_name)
    obj = bpy.data.objects.new(object_name, mesh)
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj

    group = bpy.data.node_groups.new(group_name, "GeometryNodeTree")
    group.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    group.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    group.interface.new_socket("Vertices X", in_out="INPUT", socket_type="NodeSocketInt")
    group.interface.new_socket("Vertices Y", in_out="INPUT", socket_type="NodeSocketInt")
    group.interface.new_socket("Size", in_out="INPUT", socket_type="NodeSocketFloat")
    group.interface.new_socket("Strength", in_out="INPUT", socket_type="NodeSocketFloat")
    group.interface.new_socket("Noise Scale", in_out="INPUT", socket_type="NodeSocketFloat")

    nodes, links = group.nodes, group.links
    into = nodes.new("NodeGroupInput")
    into.location = (-900, 0)
    out = nodes.new("NodeGroupOutput")
    out.location = (500, 0)
    grid = nodes.new("GeometryNodeMeshGrid")
    grid.location = (-650, 100)
    position = nodes.new("GeometryNodeInputPosition")
    position.location = (-650, -150)
    noise = nodes.new("ShaderNodeTexNoise")
    noise.location = (-450, -150)
    normal = nodes.new("GeometryNodeInputNormal")
    normal.location = (-450, -350)
    strength_node = nodes.new("ShaderNodeMath")
    strength_node.operation = "MULTIPLY"
    strength_node.location = (-250, -350)
    displace = nodes.new("ShaderNodeVectorMath")
    displace.operation = "SCALE"
    displace.location = (-50, -250)
    set_position = nodes.new("GeometryNodeSetPosition")
    set_position.location = (250, 0)

    links.new(into.outputs["Vertices X"], grid.inputs["Vertices X"])
    links.new(into.outputs["Vertices Y"], grid.inputs["Vertices Y"])
    links.new(into.outputs["Size"], grid.inputs["Size X"])
    links.new(into.outputs["Size"], grid.inputs["Size Y"])
    links.new(position.outputs["Position"], noise.inputs["Vector"])
    links.new(into.outputs["Noise Scale"], noise.inputs["Scale"])
    links.new(noise.outputs["Fac"], strength_node.inputs[0])
    links.new(into.outputs["Strength"], strength_node.inputs[1])
    links.new(normal.outputs["Normal"], displace.inputs[0])
    links.new(strength_node.outputs["Value"], displace.inputs["Scale"])
    links.new(grid.outputs["Mesh"], set_position.inputs["Geometry"])
    links.new(displace.outputs["Vector"], set_position.inputs["Offset"])
    links.new(set_position.outputs["Geometry"], out.inputs["Geometry"])

    modifier = obj.modifiers.new(name=group_name, type="NODES")
    modifier.node_group = group
    modifier["Socket_2"] = vertices_x
    modifier["Socket_3"] = vertices_y
    modifier["Socket_4"] = size
    modifier["Socket_5"] = strength
    modifier["Socket_6"] = noise_scale
    # The sockets are addressed by name too, so a caller who moves them keeps working.
    for identifier, value in (("Vertices X", vertices_x), ("Vertices Y", vertices_y),
                              ("Size", size), ("Strength", strength),
                              ("Noise Scale", noise_scale)):
        for item in group.interface.items_tree:
            if getattr(item, "in_out", "") == "INPUT" and item.name == identifier:
                modifier[item.identifier] = value

    return {"object": obj.name, "group": group.name,
            "modifier": modifier.name,
            "nodes": [node.bl_idname for node in nodes],
            "links": len(links),
            "inputs": {item.name: item.identifier
                       for item in group.interface.items_tree
                       if getattr(item, "in_out", "") == "INPUT" and item.name},
            "settings": {key: modifier[key] for key in modifier.keys()
                         if key.startswith("Socket_")}}


def nodes_set(parameters):
    """Change one exposed parameter of the group and say what the evaluated mesh became.

    This is the half that makes the workflow testable: the same object, the same group, one
    number changed, and the geometry read back from Blender's own depsgraph.
    """
    object_name = parameters.get("object", "Procedural_Surface")
    obj = bpy.data.objects.get(object_name)
    if obj is None:
        raise KeyError("there is no object named %r" % (object_name,))
    modifier = next((item for item in obj.modifiers if item.type == "NODES"), None)
    if modifier is None or modifier.node_group is None:
        raise RuntimeError("%s carries no geometry-nodes modifier" % (object_name,))
    group = modifier.node_group
    changed = {}
    for name, value in (parameters.get("set") or {}).items():
        identifier = None
        for item in group.interface.items_tree:
            if getattr(item, "in_out", "") == "INPUT" and item.name == name:
                identifier = item.identifier
                break
        if identifier is None:
            raise KeyError("the group has no input named %r" % (name,))
        modifier[identifier] = value
        changed[name] = modifier[identifier]
    # Writing a modifier socket does not make the depsgraph re-run the group, and in
    # background mode nothing else does either: the evaluated mesh comes back stale and the
    # parameter reads as having done nothing. Re-assigning the group rebuilds the modifier's
    # input cache, which is the one thing measured to work here (see docs/phase4-blender.md).
    modifier.node_group = modifier.node_group
    obj.update_tag(refresh={"OBJECT"})
    bpy.context.view_layer.update()
    return dict(_evaluated_mesh(obj), changed=changed)


def nodes_inspect(parameters):
    """What the group actually is: its nodes, its links and its exposed parameters."""
    name = parameters.get("group", "")
    group = bpy.data.node_groups.get(name)
    if group is None:
        raise KeyError("there is no node group named %r" % (name,))
    obj = bpy.data.objects.get(parameters.get("object", ""))
    modifier = None
    if obj is not None:
        modifier = next((item for item in obj.modifiers if item.type == "NODES"), None)
    return {"group": group.name, "bl_idname": group.bl_idname,
            "nodes": [{"name": node.name, "type": node.bl_idname}
                      for node in group.nodes],
            "links": [{"from": link.from_node.name, "socket": link.from_socket.name,
                       "to": link.to_node.name, "into": link.to_socket.name}
                      for link in group.links],
            "inputs": [{"name": item.name, "identifier": item.identifier,
                        "default": getattr(item, "default_value", None)}
                       for item in group.interface.items_tree
                       if getattr(item, "in_out", "") == "INPUT" and item.name],
            "object": obj.name if obj is not None else "",
            "modifier": modifier.name if modifier is not None else "",
            "settings": ({key: modifier[key] for key in modifier.keys()
                          if key.startswith("Socket_")} if modifier is not None else {})}


def _evaluated_mesh(obj):
    """The mesh Blender evaluates for this object now, not the one stored on it."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        xs = [vertex.co.x for vertex in mesh.vertices]
        ys = [vertex.co.y for vertex in mesh.vertices]
        zs = [vertex.co.z for vertex in mesh.vertices]
        return {"vertices": len(mesh.vertices), "polygons": len(mesh.polygons),
                "bounds": {"x": [round(min(xs), 6), round(max(xs), 6)] if xs else [0, 0],
                           "y": [round(min(ys), 6), round(max(ys), 6)] if ys else [0, 0],
                           "z": [round(min(zs), 6), round(max(zs), 6)] if zs else [0, 0]},
                "finite": all(value == value and abs(value) != float("inf")
                              for value in xs + ys + zs)}
    finally:
        evaluated.to_mesh_clear()


def simulation_rigid_body(parameters):
    """A real rigid-body solve: a floor, a falling body, frames stepped, the motion recorded.

    The body is not moved by this function. Its positions are read after Blender has stepped
    the simulation, which is the difference between running a simulation and describing one.
    """
    scene = bpy.context.scene
    frames = int(parameters.get("frames", 40))
    drop = float(parameters.get("drop", 2.0))
    floor_name = parameters.get("floor", "Sim_Floor")
    body_name = parameters.get("body", "Sim_Body")
    body_size = float(parameters.get("size", 1.0))
    sample_every = max(1, int(parameters.get("sample_every", 4)))

    bpy.ops.mesh.primitive_plane_add(size=float(parameters.get("floor_size", 6.0)),
                                     location=(0, 0, 0))
    floor = bpy.context.active_object
    floor.name = floor_name
    bpy.ops.rigidbody.object_add(type="PASSIVE")
    bpy.ops.mesh.primitive_cube_add(size=body_size, location=(0, 0, drop))
    body = bpy.context.active_object
    body.name = body_name
    bpy.ops.rigidbody.object_add(type="ACTIVE")
    if body.rigid_body is not None:
        body.rigid_body.mass = float(parameters.get("mass", 1.0))
        body.rigid_body.friction = float(parameters.get("friction", 0.5))

    world = scene.rigidbody_world
    if world is None:
        raise RuntimeError("the scene has no rigid-body world after the objects were added")
    world.point_cache.frame_start = scene.frame_start
    world.point_cache.frame_end = scene.frame_start + frames

    samples = []
    previous = None
    for frame in range(scene.frame_start, scene.frame_start + frames + 1):
        scene.frame_set(frame)
        bpy.context.view_layer.update()
        z = float(body.matrix_world.translation.z)
        if previous is not None and z == z and abs(z - previous) < 1e-9:
            pass
        if frame % sample_every == 0 or frame == scene.frame_start + frames:
            samples.append([frame, round(z, 6)])
        previous = z

    final_z = samples[-1][1]
    first_z = samples[0][1]
    settled = len(samples) >= 2 and abs(samples[-1][1] - samples[-2][1]) < 0.01
    return {"floor": floor.name, "body": body.name,
            "frames": [scene.frame_start, scene.frame_start + frames],
            "samples": samples,
            "start_z": first_z, "final_z": final_z,
            "fell": final_z < first_z - 1e-3,
            "settled": bool(settled),
            "finite": all(value == value and abs(value) != float("inf")
                          for _, value in samples),
            "cache": {"start": world.point_cache.frame_start,
                      "end": world.point_cache.frame_end}}


def simulation_cloth(parameters):
    """A cloth solve over a pinned grid: the vertices move, and the move is measured."""
    scene = bpy.context.scene
    frames = int(parameters.get("frames", 30))
    name = parameters.get("name", "Sim_Cloth")
    grid = int(parameters.get("grid", 12))
    size = float(parameters.get("size", 2.0))

    bpy.ops.mesh.primitive_grid_add(x_subdivisions=grid, y_subdivisions=grid, size=size,
                                    location=(0, 0, float(parameters.get("height", 2.0))))
    cloth = bpy.context.active_object
    cloth.name = name
    group = cloth.vertex_groups.new(name="pinned")
    top = [vertex.index for vertex in cloth.data.vertices
           if vertex.co.y > (size / 2.0) - 1e-4]
    group.add(top, 1.0, "REPLACE")
    modifier = cloth.modifiers.new(name="Cloth", type="CLOTH")
    modifier.settings.vertex_group_mass = "pinned"
    modifier.settings.quality = int(parameters.get("quality", 5))

    rest = [tuple(vertex.co) for vertex in cloth.data.vertices]
    scene.frame_start, scene.frame_end = 1, frames
    for frame in range(1, frames + 1):
        scene.frame_set(frame)
        bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = cloth.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        moved = [max(abs(vertex.co.x - rest[index][0]), abs(vertex.co.y - rest[index][1]),
                     abs(vertex.co.z - rest[index][2]))
                 for index, vertex in enumerate(mesh.vertices)]
        lowest = min(vertex.co.z for vertex in mesh.vertices)
        moved_count = sum(1 for value in moved if value > 1e-3)
        pinned_moved = max((moved[index] for index in top), default=0.0)
        return {"object": cloth.name, "frames": [1, frames],
                "vertices": len(mesh.vertices), "pinned": len(top),
                "moved_vertices": moved_count,
                "max_displacement": round(max(moved), 6),
                "lowest_z": round(lowest, 6),
                "pinned_displacement": round(pinned_moved, 6),
                "pins_held": pinned_moved < 1e-3,
                "finite": all(value == value and abs(value) != float("inf")
                              for value in moved)}
    finally:
        evaluated.to_mesh_clear()


def render_verify(parameters):
    """Read the written PNG back through Blender and say what is actually in it."""
    path = parameters.get("path", "")
    if not path or not os.path.isfile(path):
        raise ValueError("render.verify needs a path to a file that exists: %r" % (path,))
    image = bpy.data.images.load(path, check_existing=False)
    try:
        width, height = image.size
        pixels = list(image.pixels)
    finally:
        bpy.data.images.remove(image)
    channels = 4
    luminance = []
    for index in range(0, len(pixels), channels):
        red, green, blue = pixels[index], pixels[index + 1], pixels[index + 2]
        luminance.append(0.2126 * red + 0.7152 * green + 0.0722 * blue)
    if not luminance:
        raise ValueError("%s decoded to no pixels" % (path,))
    corner = luminance[0]
    distinct = len({round(value, 3) for value in luminance})
    lit = sum(1 for value in luminance if abs(value - corner) > 0.02)
    mean = sum(luminance) / len(luminance)
    return {"path": path, "width": width, "height": height, "pixels": len(luminance),
            "mean_luminance": round(mean, 6),
            "min_luminance": round(min(luminance), 6),
            "max_luminance": round(max(luminance), 6),
            "distinct_luminance": distinct,
            "corner_luminance": round(corner, 6),
            "non_background_fraction": round(lit / len(luminance), 6),
            "size": os.path.getsize(path)}


# --- medical anatomy ---------------------------------------------------------------------
#
# The plan arrives from core/blender/anatomy.py, which is where every dimension's source,
# licence and confidence live. This half builds exactly what the plan names and refuses a
# structure that arrives without a reference: the refusal is the rule, not a formality.

ANATOMY_COLLECTION = "Anatomy/L3"
MM = 0.001  # the model is built in metres and the scene is set to read millimetres


def _collection(path):
    """A collection, nested by the path's segments, created if it is not there yet."""
    parent = bpy.context.scene.collection
    for segment in path.split("/"):
        found = bpy.data.collections.get(segment)
        if found is None:
            found = bpy.data.collections.new(segment)
            parent.children.link(found)
        parent = found
    return parent


def _object_from_bmesh(name, bm, collection):
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    _collection(collection).objects.link(obj)
    return obj


def _ring(segments, width, depth, z_of):
    points = []
    for index in range(segments):
        angle = 2.0 * math.pi * index / segments
        x = math.cos(angle) * width / 2.0
        y = math.sin(angle) * depth / 2.0
        points.append((x, y, z_of(y, depth)))
    return points


def _lofted(name, rings, collection, segments=48):
    bm = bmesh.new()
    loops = [[bm.verts.new(point) for point in ring] for ring in rings]
    for lower, upper in zip(loops, loops[1:]):
        for index in range(segments):
            nxt = (index + 1) % segments
            bm.faces.new((lower[index], lower[nxt], upper[nxt], upper[index]))
    bm.faces.new(list(reversed(loops[0])))
    bm.faces.new(loops[-1])
    return _object_from_bmesh(name, bm, collection)


def _prism(name, width, depth, height, centre, collection, segments=48):
    rings = []
    for z in (centre[2] - height / 2.0, centre[2] + height / 2.0):
        rings.append([(centre[0] + math.cos(2.0 * math.pi * i / segments) * width / 2.0,
                       centre[1] + math.sin(2.0 * math.pi * i / segments) * depth / 2.0, z)
                      for i in range(segments)])
    return _lofted(name, rings, collection, segments)


def _box(name, width, depth, height, centre, collection):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for vertex in bm.verts:
        vertex.co.x = vertex.co.x * width + centre[0]
        vertex.co.y = vertex.co.y * depth + centre[1]
        vertex.co.z = vertex.co.z * height + centre[2]
    return _object_from_bmesh(name, bm, collection)


def _dimension(structure, name):
    for item in structure.get("dimensions") or []:
        if item.get("name") == name:
            return float(item["millimetres"]) * MM
    raise KeyError("structure %r has no dimension %r"
                   % (structure.get("name"), name))


def _structure_confidence(structure):
    if not structure.get("source"):
        raise ValueError("structure %r names no reference and is not built"
                         % (structure.get("name"),))
    if structure.get("confidence") not in ("measured", "derived", "assumed"):
        raise ValueError("structure %r carries confidence %r, which is not a level this "
                         "project recognises" % (structure.get("name"),
                                                 structure.get("confidence")))
    for item in structure.get("dimensions") or []:
        if not item.get("reference"):
            raise ValueError("dimension %r of %r names no reference"
                             % (item.get("name"), structure.get("name")))
        if item.get("confidence") not in ("measured", "derived", "assumed"):
            raise ValueError("dimension %r of %r carries confidence %r"
                             % (item.get("name"), structure.get("name"),
                                item.get("confidence")))


def anatomy_build(parameters):
    """Build every structure the plan names, at the size its reference reports."""
    plan = parameters.get("plan") or {}
    structures = plan.get("structures") or []
    if not structures:
        raise ValueError("anatomy.build needs a plan with at least one structure")
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.length_unit = "MILLIMETERS"
    scene.unit_settings.scale_length = 1.0

    root = bpy.data.objects.get("L3")
    if root is None:
        root = bpy.data.objects.new("L3", None)
        root.empty_display_type = "PLAIN_AXES"
        _collection(ANATOMY_COLLECTION).objects.link(root)

    by_name = {structure.get("name"): structure for structure in structures}
    built = []
    for structure in structures:
        _structure_confidence(structure)
        name = structure["name"]
        collection = structure.get("collection") or ANATOMY_COLLECTION
        if name.endswith("VertebralBody"):
            width_upper = _dimension(structure, "End-plate width upper")
            depth_upper = _dimension(structure, "End-plate depth upper")
            width_lower = _dimension(structure, "End-plate width lower")
            depth_lower = _dimension(structure, "End-plate depth lower")
            height_front = _dimension(structure, "Vertebral body height anterior")
            height_back = _dimension(structure, "Vertebral body height posterior")
            # The posterior wall is height_back tall and the anterior wall height_front, so
            # the upper end-plate rises from one to the other across the depth. Placing it
            # that way is what makes both heights come back out of the measurement; the first
            # version tilted it about the middle and lost 0.08 mm on each.
            lower = _ring(48, width_lower, depth_lower, lambda y, depth: -height_back / 2.0)
            upper = _ring(
                48, width_upper, depth_upper,
                lambda y, depth, back=height_back, front=height_front, depth_upper=depth_upper:
                back / 2.0 + (front - back) * ((y / (depth_upper / 2.0)) + 1.0) / 2.0)
            obj = _lofted(name, [lower, upper], collection)
        elif name.endswith("VertebralCanal"):
            width = _dimension(structure, "Spinal canal width")
            depth = _dimension(structure, "Spinal canal depth")
            body = by_name.get("L3_VertebralBody") or {}
            body_depth = (_dimension(body, "End-plate depth lower") if body else 0.03)
            height = (_dimension(body, "Vertebral body height posterior") if body else 0.026)
            centre = (0.0, -(body_depth / 2.0) - 0.004 - depth / 2.0, 0.0)
            obj = _prism(name, width, depth, height, centre, collection)
        elif "Pedicle" in name:
            width = _dimension(structure, "Pedicle width")
            height = _dimension(structure, "Pedicle height")
            length = _dimension(structure, "Pedicle length")
            body = by_name.get("L3_VertebralBody") or {}
            body_width = (_dimension(body, "End-plate width lower") if body else 0.045)
            body_depth = (_dimension(body, "End-plate depth lower") if body else 0.03)
            side = -1.0 if name.endswith("Left") else 1.0
            centre = (side * (body_width / 2.0 - width / 2.0),
                      -(body_depth / 2.0 + length / 2.0), 0.0)
            obj = _box(name, width, length, height, centre, collection)
        else:
            raise ValueError("the plan names structure %r, which this build does not know "
                             "how to make" % (name,))
        obj.parent = root
        obj.matrix_parent_inverse = root.matrix_world.inverted()
        built.append({"name": obj.name, "collection": collection,
                      "vertices": len(obj.data.vertices),
                      "polygons": len(obj.data.polygons),
                      "source": structure.get("source"),
                      "confidence": structure.get("confidence")})
    bpy.context.view_layer.update()
    return {"model": plan.get("model", ""), "root": root.name,
            "structures": built, "count": len(built),
            "unbuilt": plan.get("unbuilt") or [],
            "units": "millimetres"}


def _mesh_integrity(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    try:
        non_manifold = [edge for edge in bm.edges if not edge.is_manifold]
        loose = [vertex for vertex in bm.verts if not vertex.link_edges]
        degenerate = [face for face in bm.faces if face.calc_area() <= 1e-12]
        return {"vertices": len(bm.verts), "faces": len(bm.faces),
                "non_manifold_edges": len(non_manifold), "loose_vertices": len(loose),
                "degenerate_faces": len(degenerate),
                "watertight": not non_manifold and not loose}
    finally:
        bm.free()


def _extents_mm(obj):
    corners = [obj.matrix_world @ mathutils.Vector(corner) for corner in obj.bound_box]
    xs = [corner.x for corner in corners]
    ys = [corner.y for corner in corners]
    zs = [corner.z for corner in corners]
    return {"x": round((max(xs) - min(xs)) / MM, 4),
            "y": round((max(ys) - min(ys)) / MM, 4),
            "z": round((max(zs) - min(zs)) / MM, 4)}


def _world_vertices(obj):
    return [obj.matrix_world @ vertex.co for vertex in obj.data.vertices]


def _measure_mm(obj, dimension):
    """Measure the feature the reference measured, not the object's overall bounding box.

    The body is a loft between two end-plates of different sizes, so its bounding box answers
    neither the upper nor the lower width: the first attempt compared the box against both and
    reported a 4.3 mm "deviation" that was the other end-plate's width. Each dimension is
    measured where it is defined instead - a ring at the top or the bottom, or the height at
    the anterior or posterior edge.
    """
    points = _world_vertices(obj)
    if not points:
        raise ValueError("%s has no vertices to measure" % (obj.name,))
    zs = [point.z for point in points]
    ys = [point.y for point in points]
    top, bottom = max(zs), min(zs)
    band = max(1e-6, (top - bottom) * 0.02)

    def extent(values):
        return (max(values) - min(values)) / MM

    if dimension in ("End-plate width upper", "End-plate depth upper"):
        ring = [point for point in points if point.z >= top - band]
        return round(extent([point.x for point in ring]) if dimension.startswith("End-plate width")
                     else extent([point.y for point in ring]), 4)
    if dimension in ("End-plate width lower", "End-plate depth lower"):
        ring = [point for point in points if point.z <= bottom + band]
        return round(extent([point.x for point in ring]) if dimension.startswith("End-plate width")
                     else extent([point.y for point in ring]), 4)
    if dimension == "Vertebral body height anterior":
        edge = [point for point in points if point.y >= max(ys) - band]
        return round(extent([point.z for point in edge]), 4)
    if dimension == "Vertebral body height posterior":
        edge = [point for point in points if point.y <= min(ys) + band]
        return round(extent([point.z for point in edge]), 4)
    if dimension in ("Spinal canal width", "Pedicle width"):
        return round(extent([point.x for point in points]), 4)
    if dimension in ("Spinal canal depth", "Pedicle length"):
        return round(extent([point.y for point in points]), 4)
    if dimension == "Pedicle height":
        return round(extent(zs), 4)
    raise KeyError("no measurement is defined for dimension %r" % (dimension,))


def anatomy_partition(parameters):
    """Build a partitioned real vertebra: one object per anatomical structure, one root.

    The partition itself ran on the host, because it is geometry and measurement rather than
    anything Blender does. What Blender adds is the thing the brief asks for and a file cannot
    give: each structure is its own object, selectable and editable on its own, under one
    anatomical root, with the source, the licence and the cut rule written onto it.
    """
    structures = parameters.get("structures") or {}
    if not structures:
        raise ValueError("anatomy.partition needs at least one structure to build")
    record = parameters.get("record") or {}
    source = record.get("source") or {}
    root_name = parameters.get("root", "L3")
    collection_name = parameters.get("collection") or ANATOMY_COLLECTION

    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.length_unit = "MILLIMETERS"
    scene.unit_settings.scale_length = 1.0

    root = bpy.data.objects.get(root_name)
    if root is None:
        root = bpy.data.objects.new(root_name, None)
        root.empty_display_type = "PLAIN_AXES"
        _collection(collection_name).objects.link(root)

    built = []
    for name, part in structures.items():
        points = part.get("vertices") or []
        faces = part.get("faces") or []
        if not points or not faces:
            continue
        if bpy.data.objects.get(name) is not None:
            raise KeyError("an object named %r already exists" % (name,))
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata([tuple(float(value) for value in point) for point in points], [], faces)
        mesh.update()
        obj = bpy.data.objects.new(name, mesh)
        _collection(collection_name).objects.link(obj)
        bm = bmesh.new()
        bm.from_mesh(mesh)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.to_mesh(mesh)
        bm.free()
        mesh.update()
        obj.parent = root
        obj.matrix_parent_inverse = root.matrix_world.inverted()
        obj["anatomy"] = str(record.get("part", {}).get("name", "L3"))
        obj["fma"] = str(record.get("part", {}).get("fma", ""))
        obj["source"] = str(source.get("name", ""))
        obj["licence"] = str(source.get("licence", ""))
        obj["cut_rule"] = str(part.get("rule", ""))
        obj["validation_status"] = str((record.get("validation") or {}).get("status", ""))
        built.append({"name": obj.name, "vertices": len(mesh.vertices),
                      "polygons": len(mesh.polygons), "parent": root.name})

    annotations = []
    for item in record.get("annotations") or []:
        name = item.get("name")
        if not name or bpy.data.objects.get(name) is not None:
            continue
        empty = bpy.data.objects.new(name, None)
        empty.empty_display_type = "SPHERE"
        empty.empty_display_size = 0.004
        _collection(collection_name).objects.link(empty)
        empty.parent = root
        empty.matrix_parent_inverse = root.matrix_world.inverted()
        empty["kind"] = str(item.get("kind", ""))
        empty["why"] = str(item.get("why", ""))
        for key in ("measured_width_mm", "cited_mean_width_mm"):
            if item.get(key) is not None:
                empty[key] = float(item[key])
        annotations.append({"name": empty.name, "kind": item.get("kind")})
    bpy.context.view_layer.update()
    return {"root": root.name, "count": len(built), "structures": built,
            "annotations": annotations, "collection": collection_name}


def anatomy_validate(parameters):
    """Measure the built geometry against the numbers it was built from, and say so plainly.

    The comparison proves the model matches its source. It does not prove the source
    describes a patient, and it is not anatomical approval: the status returned says
    "Structurally checked" and lists the states not reached and why.
    """
    plan = parameters.get("plan") or {}
    structures = plan.get("structures") or []
    if not structures:
        raise ValueError("anatomy.validate needs the plan the model was built from")
    root = bpy.data.objects.get("L3")
    if root is None:
        raise KeyError("there is no L3 in this file: build the model before validating it")

    comparisons = []
    conforming = 0
    for structure in structures:
        name = structure.get("name", "")
        obj = bpy.data.objects.get(name)
        if obj is None:
            comparisons.append({"structure": name, "built": False,
                                "reason": "the plan names it and the file does not hold it"})
            continue
        extents = _extents_mm(obj)
        integrity = _mesh_integrity(obj)
        checks = []
        for item in structure.get("dimensions") or []:
            try:
                measured = _measure_mm(obj, item["name"])
            except KeyError as unknown:
                checks.append({"dimension": item["name"], "checked": False,
                               "reason": str(unknown)})
                continue
            expected = float(item["millimetres"])
            tolerance = float(item.get("tolerance_mm", 0.25))
            checks.append({"dimension": item["name"],
                           "expected_mm": expected, "measured_mm": measured,
                           "deviation_mm": round(measured - expected, 4),
                           "tolerance_mm": tolerance,
                           "within_tolerance": abs(measured - expected) <= tolerance})
        ok = (integrity["watertight"] and integrity["degenerate_faces"] == 0
              and all(check.get("within_tolerance", False) for check in checks
                      if check.get("checked") is not False))
        conforming += 1 if ok else 0
        comparisons.append({"structure": name, "built": True, "source": structure.get("source"),
                            "confidence": structure.get("confidence"),
                            "integrity": integrity, "extents_mm": extents,
                            "dimensions": checks, "conforms": ok})

    return {"model": plan.get("model", ""), "root": root.name,
            "structures": comparisons,
            "structures_checked": len([item for item in comparisons if item.get("built")]),
            "structures_conforming": conforming,
            "all_conform": conforming == len(structures),
            "unbuilt": plan.get("unbuilt") or [],
            "validation_status": "Structurally checked",
            "not_reached": (plan.get("validation") or {}).get("not_reached") or {},
            "warning": ("this compares the model to the means it was built from; it is not "
                        "anatomical validation and never expert approval")}



def imaging_mesh(parameters):
    """Bring a reconstructed surface into Blender, with its provenance on the object.

    The mesh arrives as points and faces because the reconstruction ran on the host: a
    surface extracted from a voxel mask is data, and Blender's job is to hold it as a real
    object that can be inspected, refined further and exported. The source and the limitation
    are written onto the object, so a .blend opened later still says what it was made from.
    """
    reconstruction = parameters.get("reconstruction") or {}
    points = reconstruction.get("vertices") or []
    faces = reconstruction.get("faces") or []
    if not points or not faces:
        raise ValueError("imaging.mesh needs a reconstruction with vertices and faces")
    name = parameters.get("name", "Reconstruction")
    if bpy.data.objects.get(name) is not None:
        raise KeyError("an object named %r already exists" % (name,))

    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([tuple(float(value) for value in point) for point in points], [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    _collection(parameters.get("collection") or "Imaging").objects.link(obj)
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()

    obj["source"] = str(reconstruction.get("source", ""))
    limitation = reconstruction.get("limitation") or {}
    obj["limitation"] = str(limitation.get("statement", ""))
    obj["patient_data"] = bool(limitation.get("patient_data", False))
    bpy.context.view_layer.objects.active = obj
    bpy.context.view_layer.update()
    return {"object": obj.name, "vertices": len(mesh.vertices), "faces": len(mesh.polygons),
            "source": obj["source"], "patient_data": obj["patient_data"],
            "limitation": obj["limitation"],
            "validation": reconstruction.get("validation") or {}}


def asset_import_fbx(parameters):
    """Import an FBX and report what it holds, without guessing at what it is.

    A licensed anatomical model arrives as a file, not as a paragraph: this operation brings it
    in and lists every object with its dimensions in millimetres, so the next step can choose
    structures by name and measure them rather than trusting a label.
    """
    path = parameters.get("path", "")
    if not path or not os.path.isfile(path):
        raise ValueError("asset.import_fbx needs a path to a file that exists: %r" % (path,))
    before = set(bpy.data.objects.keys())
    bpy.ops.import_scene.fbx(filepath=path)
    added = [bpy.data.objects[name] for name in bpy.data.objects.keys() if name not in before]
    if not added:
        raise RuntimeError("the import added no objects: %s" % (path,))
    rows = []
    for obj in added:
        rows.append({"name": obj.name, "type": obj.type,
                     "vertices": len(obj.data.vertices) if obj.type == "MESH" else 0,
                     "polygons": len(obj.data.polygons) if obj.type == "MESH" else 0,
                     "dimensions_mm": [round(value / MM, 3) for value in obj.dimensions],
                     "parent": obj.parent.name if obj.parent else None})
    return {"path": path, "imported": len(rows), "objects": rows,
            "units": "millimetres"}




def uv_unwrap(parameters):
    """Unwrap a mesh's UVs and report what the unwrap actually produced."""
    name = parameters.get("name", "")
    obj = bpy.data.objects.get(name)
    if obj is None or obj.type != "MESH":
        raise KeyError("there is no mesh named %r" % (name,))
    bpy.context.view_layer.objects.active = obj
    for other in bpy.context.selected_objects:
        other.select_set(False)
    obj.select_set(True)
    if not obj.data.uv_layers:
        obj.data.uv_layers.new(name="UVMap")
    method = parameters.get("method", "SMART_PROJECT")
    if method == "SMART_PROJECT":
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.smart_project(angle_limit=float(parameters.get("angle_limit", 66.0)),
                                 island_margin=float(parameters.get("island_margin", 0.02)))
        bpy.ops.object.mode_set(mode="OBJECT")
    else:
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.unwrap(method=method,
                          margin=float(parameters.get("island_margin", 0.02)))
        bpy.ops.object.mode_set(mode="OBJECT")
    layer = obj.data.uv_layers.active
    coordinates = [0.0] * (len(layer.data) * 2)
    layer.data.foreach_get("uv", coordinates)
    us = coordinates[0::2]
    vs = coordinates[1::2]
    inside = sum(1 for u, v in zip(us, vs) if 0.0 <= u <= 1.0 and 0.0 <= v <= 1.0)
    return {"object": obj.name, "method": method, "layers": [l.name for l in obj.data.uv_layers],
            "loops": len(layer.data), "inside_unit_square": inside,
            "fraction_inside": round(inside / max(1, len(layer.data)), 4),
            "u_range": [round(min(us), 4), round(max(us), 4)] if us else [0, 0],
            "v_range": [round(min(vs), 4), round(max(vs), 4)] if vs else [0, 0]}


def mesh_decimate(parameters):
    """Reduce a mesh's triangles and report what the reduction cost."""
    name = parameters.get("name", "")
    obj = bpy.data.objects.get(name)
    if obj is None or obj.type != "MESH":
        raise KeyError("there is no mesh named %r" % (name,))
    ratio = float(parameters.get("ratio", 0.5))
    if not 0.0 < ratio <= 1.0:
        raise ValueError("ratio must be in (0, 1], not %r" % (ratio,))
    before = {"vertices": len(obj.data.vertices), "polygons": len(obj.data.polygons)}
    modifier = obj.modifiers.new(name="Decimate", type="DECIMATE")
    modifier.ratio = ratio
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.modifier_apply(modifier=modifier.name)
    after = {"vertices": len(obj.data.vertices), "polygons": len(obj.data.polygons)}
    return {"object": obj.name, "ratio": ratio, "before": before, "after": after,
            "kept_fraction": round(after["polygons"] / max(1, before["polygons"]), 4)}


def mesh_duplicate(parameters):
    """Copy a mesh object under a new name, so a dense original can survive its own reduction."""
    name = parameters.get("name", "")
    source = bpy.data.objects.get(name)
    if source is None or source.type != "MESH":
        raise KeyError("there is no mesh named %r" % (name,))
    copy_name = parameters.get("as") or ("%s_Copy" % name)
    if bpy.data.objects.get(copy_name) is not None:
        raise KeyError("an object named %r already exists" % (copy_name,))
    copy = source.copy()
    copy.data = source.data.copy()
    copy.name = copy_name
    bpy.context.scene.collection.objects.link(copy)
    return {"source": source.name, "copy": copy.name,
            "vertices": len(copy.data.vertices), "polygons": len(copy.data.polygons)}


def bake_maps(parameters):
    """Bake the high-detail surface onto the low-detail one, and say what landed in the image.

    A bake is not a render: it projects the high-poly surface onto the low-poly UVs and writes
    the result into an image the low-poly carries. The report here is the image's own pixels -
    mean and spread per channel - because a bake that wrote a blank image is the failure that
    looks like a success, and a file on disk proves nothing about what is in it.
    """
    source_name = parameters.get("source", "")
    target_name = parameters.get("target", "")
    source = bpy.data.objects.get(source_name)
    target = bpy.data.objects.get(target_name)
    if source is None or source.type != "MESH":
        raise KeyError("there is no mesh named %r to bake from" % (source_name,))
    if target is None or target.type != "MESH":
        raise KeyError("there is no mesh named %r to bake onto" % (target_name,))
    if not target.data.uv_layers:
        raise ValueError("the target %r has no UV map: a bake needs somewhere to write"
                         % (target_name,))
    size = int(parameters.get("size", 512))
    samples = int(parameters.get("samples", 8))
    out_dir = parameters.get("out_dir", "/tmp/p4_bake")
    os.makedirs(out_dir, exist_ok=True)
    wanted = parameters.get("maps") or ["NORMAL", "AO", "DIFFUSE"]

    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.samples = samples
    scene.cycles.device = "CPU"
    if not target.data.materials:
        target.data.materials.append(bpy.data.materials.new("Bake_Target"))
    material = target.data.materials[0]
    material.use_nodes = True
    nodes = material.node_tree.nodes
    results = []
    for kind in wanted:
        image = bpy.data.images.new("bake_%s" % kind.lower(), width=size, height=size,
                                    alpha=False)
        node = nodes.new("ShaderNodeTexImage")
        node.image = image
        nodes.active = node
        for other in list(nodes):
            other.select = (other is node)
        if kind == "DIFFUSE":
            scene.render.bake.use_pass_direct = False
            scene.render.bake.use_pass_indirect = False
            scene.render.bake.use_pass_color = True
        for obj in bpy.context.selected_objects:
            obj.select_set(False)
        source.select_set(True)
        target.select_set(True)
        bpy.context.view_layer.objects.active = target
        bpy.ops.object.bake(type=kind, use_selected_to_active=True,
                            cage_extrusion=float(parameters.get("cage_extrusion", 0.004)),
                            margin=int(parameters.get("margin", 8)))
        path = os.path.join(out_dir, "%s_%s.png" % (target_name, kind.lower()))
        image.filepath_raw = path
        image.file_format = "PNG"
        image.save()
        pixels = list(image.pixels)
        channels = [pixels[index::4] for index in range(3)]
        stats = []
        for values in channels:
            stats.append({"min": round(min(values), 5), "max": round(max(values), 5),
                          "mean": round(sum(values) / max(1, len(values)), 5)})
        results.append({"map": kind, "path": path, "size": [size, size],
                        "bytes": os.path.getsize(path) if os.path.isfile(path) else 0,
                        "channels": stats,
                        "varies": any(round(item["max"] - item["min"], 5) > 0.01
                                      for item in stats)})
        nodes.remove(node)
        bpy.data.images.remove(image)
    return {"source": source.name, "target": target.name, "samples": samples,
            "maps": results, "all_vary": all(item["varies"] for item in results)}


def lod_build(parameters):
    """Build levels of detail and measure what each level cost in shape, not only in faces.

    A reduction that keeps the polygon count down and loses the transverse process is a bad
    trade in an anatomical asset, so every level is measured against LOD0: the surface-to-surface
    distance in both directions (the same idea as a Hausdorff distance, computed with Blender's
    own BVH tree), and the change in each axis of the bounding box, which is the silhouette.
    """
    name = parameters.get("name", "")
    source = bpy.data.objects.get(name)
    if source is None or source.type != "MESH":
        raise KeyError("there is no mesh named %r" % (name,))
    levels = parameters.get("levels") or [1.0, 0.5, 0.2]
    depsgraph = bpy.context.evaluated_depsgraph_get()
    base_tree = mathutils.bvhtree.BVHTree.FromObject(source, depsgraph)
    base_extent = [round(value, 6) for value in source.dimensions]
    base_polygons = len(source.data.polygons)

    built = []
    for index, ratio in enumerate(levels):
        if index == 0:
            # The original stays the original: a later step that names it must still find it.
            level = source
        else:
            level = source.copy()
            level.data = source.data.copy()
            level.name = "%s_LOD%d" % (name, index)
            bpy.context.scene.collection.objects.link(level)
            modifier = level.modifiers.new(name="Decimate", type="DECIMATE")
            modifier.ratio = float(ratio)
            bpy.context.view_layer.objects.active = level
            for obj in bpy.context.selected_objects:
                obj.select_set(False)
            level.select_set(True)
            bpy.ops.object.modifier_apply(modifier=modifier.name)
        depsgraph = bpy.context.evaluated_depsgraph_get()
        tree = mathutils.bvhtree.BVHTree.FromObject(level, depsgraph)
        worst_out = 0.0
        total_out = 0.0
        for vertex in level.data.vertices:
            hit = base_tree.find_nearest(vertex.co)
            if hit and hit[3] is not None:
                distance = hit[3]
                worst_out = max(worst_out, distance)
                total_out += distance
        worst_back = 0.0
        total_back = 0.0
        for vertex in source.data.vertices:
            hit = tree.find_nearest(vertex.co)
            if hit and hit[3] is not None:
                worst_back = max(worst_back, hit[3])
                total_back += hit[3]
        extent = [round(value, 6) for value in level.dimensions]
        built.append({
            "level": level.name if index else "%s (LOD0)" % name, "ratio": float(ratio),
            "polygons": len(level.data.polygons), "vertices": len(level.data.vertices),
            "reduction": round(1.0 - len(level.data.polygons) / max(1, base_polygons), 4),
            "deviation_mm": {
                "max_from_lod0": round(worst_out * 1000.0, 4),
                "mean_from_lod0": round(1000.0 * total_out / max(1, len(level.data.vertices)), 4),
                "max_to_lod0": round(worst_back * 1000.0, 4),
                "mean_to_lod0": round(1000.0 * total_back / max(1, len(source.data.vertices)), 4),
            },
            "extent_change_mm": [round((extent[axis] - base_extent[axis]) * 1000.0, 4)
                                 for axis in range(3)],
        })
    return {"source": name, "base_polygons": base_polygons, "levels": built}


def uv_check(parameters):
    """What the UV map is: how many islands' worth of overlap, and what is degenerate.

    An unwrap that reports success can still fold two faces on top of each other, and a bake
    onto overlapping UVs writes one of them over the other. This counts the overlaps with
    Blender's own BVH overlap test in UV space rather than trusting the unwrap.
    """
    name = parameters.get("name", "")
    obj = bpy.data.objects.get(name)
    if obj is None or obj.type != "MESH":
        raise KeyError("there is no mesh named %r" % (name,))
    if not obj.data.uv_layers:
        raise ValueError("the mesh %r has no UV map" % (name,))
    layer = obj.data.uv_layers.active
    mesh = obj.data
    mesh.calc_loop_triangles()
    triangles = []
    degenerate = 0
    outside = 0
    for polygon in mesh.polygons:
        loops = list(polygon.loop_indices)
        for index in range(1, len(loops) - 1):
            coords = []
            for loop in (loops[0], loops[index], loops[index + 1]):
                uv = layer.data[loop].uv
                coords.append((uv[0], uv[1], 0.0))
            area = abs((coords[1][0] - coords[0][0]) * (coords[2][1] - coords[0][1])
                       - (coords[2][0] - coords[0][0]) * (coords[1][1] - coords[0][1])) / 2.0
            if area < 1e-9:
                degenerate += 1
            if any(value < -1e-6 or value > 1.0 + 1e-6 for point in coords for value in point[:2]):
                outside += 1
            triangles.append(coords)
    tree = mathutils.bvhtree.BVHTree.FromPolygons(
        [point for triangle in triangles for point in triangle],
        [tuple(range(index * 3, index * 3 + 3)) for index in range(len(triangles))],
        all_triangles=True)
    overlaps = tree.overlap(tree)
    # Every triangle reports itself, and each pair is reported twice.
    touching = set()
    for a, b in overlaps:
        if a != b:
            touching.add((min(a, b), max(a, b)))
    return {"object": obj.name, "uv_layers": [item.name for item in obj.data.uv_layers],
            "triangles": len(triangles), "degenerate_triangles": degenerate,
            "outside_unit_square": outside, "overlapping_pairs": len(touching),
            "uv_bounds": [round(min(point[0] for triangle in triangles for point in triangle), 4),
                          round(max(point[0] for triangle in triangles for point in triangle), 4),
                          round(min(point[1] for triangle in triangles for point in triangle), 4),
                          round(max(point[1] for triangle in triangles for point in triangle), 4)]}


def mesh_repair(parameters):
    """Fill holes and fix normals, then report what the mesh looks like now.

    A published anatomical part is often not watertight. This is the repair step, and it
    reports the count before and after rather than declaring the mesh clean.
    """
    name = parameters.get("name", "")
    obj = bpy.data.objects.get(name)
    if obj is None or obj.type != "MESH":
        raise KeyError("there is no mesh named %r" % (name,))
    before = _mesh_integrity(obj)
    bpy.context.view_layer.objects.active = obj
    for other in bpy.context.selected_objects:
        other.select_set(False)
    obj.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    # merge_mm is millimetres and the scene is metres, so the threshold multiplies by MM.
    # The first version divided by it, which turned 0.001 mm into a one-metre threshold and
    # collapsed the vertebra to a few hundred vertices while reporting a lower non-manifold
    # count - a repair that "worked" by destroying the mesh. Caught by trying a second value.
    bpy.ops.mesh.remove_doubles(threshold=float(parameters.get("merge_mm", 0.05)) * MM)
    bpy.ops.mesh.normals_make_consistent(inside=False)
    if parameters.get("fill_holes", True):
        bpy.ops.mesh.fill_holes(sides=int(parameters.get("max_hole_edges", 64)))
    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.update()
    after = _mesh_integrity(obj)
    return {"object": obj.name, "before": before, "after": after,
            "fixed": before["non_manifold_edges"] - after["non_manifold_edges"]}


def asset_export(parameters):
    """Export the selected objects to a format, and say exactly what was written.

    Each exporter has its own ideas about scale and up-axis, so the answer reports the settings
    that were used rather than letting a reader assume them. The file is checked for existence
    and size here; whether it survived the round trip is a separate question, answered by
    re-importing it.
    """
    fmt = str(parameters.get("format", "fbx")).lower()
    path = parameters.get("path", "")
    if not path:
        raise ValueError("asset.export needs a path")
    names = parameters.get("objects") or []
    chosen = []
    for name in names:
        obj = bpy.data.objects.get(name)
        if obj is None:
            raise KeyError("there is no object named %r to export" % (name,))
        chosen.append(obj)
    for obj in bpy.context.selected_objects:
        obj.select_set(False)
    for obj in chosen:
        obj.select_set(True)
    if not chosen:
        raise ValueError("asset.export needs at least one object to export")
    bpy.context.view_layer.objects.active = chosen[0]

    settings = {}
    if fmt == "fbx":
        settings = {"global_scale": float(parameters.get("scale", 1.0)),
                    "apply_scale_options": "FBX_SCALE_ALL", "axis_forward": "-Z",
                    "axis_up": "Y", "use_selection": True, "object_types": {"MESH", "EMPTY",
                                                                           "ARMATURE"}}
        bpy.ops.export_scene.fbx(filepath=path, **settings)
    elif fmt == "obj":
        settings = {"export_selected_objects": True, "global_scale": float(parameters.get("scale", 1.0)),
                    "forward_axis": "NEGATIVE_Z", "up_axis": "Y", "export_materials": True}
        bpy.ops.wm.obj_export(filepath=path, **settings)
    elif fmt in ("gltf", "glb"):
        settings = {"export_format": "GLB" if fmt == "glb" else "GLTF_SEPARATE",
                    "use_selection": True, "export_yup": True,
                    "export_apply": bool(parameters.get("apply_modifiers", True))}
        bpy.ops.export_scene.gltf(filepath=path, **settings)
    elif fmt == "stl":
        settings = {"export_selected_objects": True, "global_scale": float(parameters.get("scale", 1.0))}
        bpy.ops.wm.stl_export(filepath=path, **settings)
    else:
        raise ValueError("unknown export format %r; this bridge writes fbx, obj, gltf, glb, stl"
                         % (fmt,))
    return {"format": fmt, "path": path, "exists": os.path.isfile(path),
            "size": os.path.getsize(path) if os.path.isfile(path) else 0,
            "objects": [obj.name for obj in chosen], "settings": {k: str(v) for k, v in settings.items()}}


def asset_import_any(parameters):
    """Import a file in any format this bridge writes, so an export can be checked by reading it."""
    path = parameters.get("path", "")
    fmt = str(parameters.get("format", "")).lower()
    if not path or not os.path.isfile(path):
        raise ValueError("asset.import_any needs a path to a file that exists: %r" % (path,))
    before = set(bpy.data.objects.keys())
    if fmt == "fbx":
        bpy.ops.import_scene.fbx(filepath=path)
    elif fmt == "obj":
        bpy.ops.wm.obj_import(filepath=path)
    elif fmt in ("gltf", "glb"):
        bpy.ops.import_scene.gltf(filepath=path)
    elif fmt == "stl":
        bpy.ops.wm.stl_import(filepath=path)
    else:
        raise ValueError("unknown import format %r" % (fmt,))
    added = [bpy.data.objects[name] for name in bpy.data.objects.keys() if name not in before]
    rows = []
    for obj in added:
        if obj.type == "MESH":
            rows.append({"name": obj.name, "vertices": len(obj.data.vertices),
                         "polygons": len(obj.data.polygons),
                         "dimensions_mm": [round(value / MM, 3) for value in obj.dimensions],
                         "materials": [slot.material.name if slot.material else None
                                       for slot in obj.material_slots]})
        else:
            rows.append({"name": obj.name, "type": obj.type})
    return {"path": path, "format": fmt, "imported": len(rows), "objects": rows}

def asset_import_obj(parameters):
    """Import an OBJ part and report what it holds, in millimetres."""
    path = parameters.get("path", "")
    if not path or not os.path.isfile(path):
        raise ValueError("asset.import_obj needs a path to a file that exists: %r" % (path,))
    before = set(bpy.data.objects.keys())
    if parameters.get("forward_axis") or parameters.get("up_axis"):
        bpy.ops.wm.obj_import(filepath=path,
                              forward_axis=parameters.get("forward_axis", "NEGATIVE_Z"),
                              up_axis=parameters.get("up_axis", "Y"))
    else:
        bpy.ops.wm.obj_import(filepath=path)
    added = [bpy.data.objects[name] for name in bpy.data.objects.keys() if name not in before]
    if not added:
        raise RuntimeError("the import added no objects: %s" % (path,))
    scale = float(parameters.get("scale", 1.0))
    rows = []
    for obj in added:
        if scale != 1.0:
            # A part published in millimetres arrives in Blender as if it were metres; the
            # caller says what the file's unit is so the object ends up the right size.
            obj.scale = (scale, scale, scale)
        if parameters.get("name") and len(added) == 1:
            obj.name = parameters["name"]
            if obj.data is not None:
                obj.data.name = obj.name
        bpy.context.view_layer.update()
        rows.append({"name": obj.name, "vertices": len(obj.data.vertices) if obj.type == "MESH" else 0,
                     "polygons": len(obj.data.polygons) if obj.type == "MESH" else 0,
                     "dimensions_mm": [round(value / MM, 3) for value in obj.dimensions]})
    return {"path": path, "imported": len(rows), "objects": rows, "units": "millimetres"}


def anatomy_import_structures(parameters):
    """Keep the structures the plan names, and put them under one anatomical root.

    The names are matched exactly against what the source calls them - an import that silently
    matched nothing, or matched everything, would be worse than one that reports what it found.
    """
    wanted = parameters.get("objects") or []
    if not wanted:
        raise ValueError("anatomy.import_structures needs the object names to keep")
    root_name = parameters.get("root", "L3")
    collection = parameters.get("collection", ANATOMY_COLLECTION)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.length_unit = "MILLIMETERS"
    scene.unit_settings.scale_length = 1.0

    root = bpy.data.objects.get(root_name)
    if root is None:
        root = bpy.data.objects.new(root_name, None)
        root.empty_display_type = "PLAIN_AXES"
        _collection(collection).objects.link(root)

    kept, missing = [], []
    for entry in wanted:
        source = bpy.data.objects.get(entry.get("source", ""))
        if source is None:
            missing.append(entry.get("source", ""))
            continue
        source.name = entry.get("name", source.name)
        if source.data is not None:
            source.data.name = source.name
        source.parent = root
        source.matrix_parent_inverse = root.matrix_world.inverted()
        for owner in list(source.users_collection):
            owner.objects.unlink(source)
        _collection(collection).objects.link(source)
        kept.append({"name": source.name, "vertices": len(source.data.vertices),
                     "polygons": len(source.data.polygons),
                     "dimensions_mm": [round(value / MM, 3) for value in source.dimensions]})
    bpy.context.view_layer.update()
    return {"root": root.name, "kept": kept, "missing": missing,
            "kept_count": len(kept), "missing_count": len(missing)}


def anatomy_measure(parameters):
    """Measure the named structures and compare each dimension with the reference's number."""
    plan = parameters.get("plan") or {}
    reference = {item["name"]: item for item in plan.get("structures") or []}
    rows = []
    for name in parameters.get("objects") or []:
        obj = bpy.data.objects.get(name)
        if obj is None:
            rows.append({"object": name, "found": False})
            continue
        extents = _extents_mm(obj)
        expected = {}
        structure = reference.get(parameters.get("reference_key", {}).get(name, ""))
        if structure:
            for item in structure.get("dimensions") or []:
                expected[item["name"]] = item["millimetres"]
        rows.append({"object": name, "found": True,
                     "integrity": _mesh_integrity(obj),
                     "extents_mm": extents, "expected_mm": expected,
                     "vertices": len(obj.data.vertices)})
    return {"objects": rows, "count": len(rows)}

#: Which measured extent answers which reference dimension. Anything not here is reported as
#: not checked rather than quietly passed.
_AXIS_FOR = {
    "End-plate width upper": "x", "End-plate width lower": "x",
    "End-plate depth upper": "y", "End-plate depth lower": "y",
    "Vertebral body height anterior": "z", "Vertebral body height posterior": "z",
    "Spinal canal width": "x", "Spinal canal depth": "y",
    "Pedicle width": "x", "Pedicle length": "y", "Pedicle height": "z",
}

OPERATIONS = {
    "blender.info": blender_info,
    "project.inspect": project_inspect,
    "scene.inspect": scene_inspect,
    "object.inspect": object_inspect,
    "mesh.validate": mesh_validate,
    "material.inspect": material_inspect,
    "scene.save": scene_save,
    "scene.open": scene_open,
    "render.still": render_still,
    "mesh.create": mesh_create,
    "modifier.add": modifier_add,
    "material.create": material_create,
    "armature.create": armature_create,
    "object.bind": object_bind,
    "action.create": action_create,
    "camera.create": camera_create,
    "light.create": light_create,
    "nodes.procedural": nodes_procedural,
    "nodes.set": nodes_set,
    "nodes.inspect": nodes_inspect,
    "simulation.rigid_body": simulation_rigid_body,
    "simulation.cloth": simulation_cloth,
    "render.verify": render_verify,
    "anatomy.build": anatomy_build,
    "anatomy.partition": anatomy_partition,
    "anatomy.validate": anatomy_validate,
    "imaging.mesh": imaging_mesh,
    "asset.import_fbx": asset_import_fbx,
    "anatomy.import_structures": anatomy_import_structures,
    "anatomy.measure": anatomy_measure,
    "asset.import_obj": asset_import_obj,
    "uv.unwrap": uv_unwrap,
    "uv.check": uv_check,
    "bake.maps": bake_maps,
    "mesh.duplicate": mesh_duplicate,
    "lod.build": lod_build,
    "mesh.decimate": mesh_decimate,
    "mesh.repair": mesh_repair,
    "asset.export": asset_export,
    "asset.import_any": asset_import_any,
    "asset.fetch": asset_fetch,
    "object.transform": object_transform,
    "world.setup": world_setup,
    "mesh.inspect": mesh_inspect,
    "material.cleanup": material_cleanup,
    "shade.smooth": shade_smooth,
    "mesh.subdivide": mesh_subdivide,
    "camera.frame_object": camera_frame_object,
    "render.analyze": render_analyze,
}


def _answer(operation, parameters):
    """One operation, with the exception's own words if it fails."""
    entry = {"operation": operation, "status": "ok", "result": {}, "error": ""}
    handler = OPERATIONS.get(operation)
    try:
        if handler is None:
            raise KeyError("unknown operation %r; this bridge answers %s"
                           % (operation, sorted(OPERATIONS)))
        entry["result"] = handler(parameters or {})
    except Exception as failure:
        entry["status"] = "failed"
        entry["error"] = "%s: %s" % (type(failure).__name__, failure)
        entry["traceback"] = traceback.format_exc()[-4000:]
    return entry


def run(request_path, response_path):
    """A request carries a sequence of operations, run in order in this one Blender.

    One Blender per operation would make every operation a fresh, empty scene - an object
    created by one call would not exist for the next - so a workflow is a sequence, and the
    response carries one entry per step with the ones that failed named.
    """
    with open(request_path, "r", encoding="utf-8") as handle:
        request = json.load(handle)
    if request.get("empty_scene"):
        # A model built in Blender's default scene ships with its Cube, Light and Camera.
        # The caller says whether it wants an empty file to build in.
        bpy.ops.wm.read_factory_settings(use_empty=True)
    steps = request.get("operations")
    if not steps:
        steps = [{"operation": request.get("operation", ""),
                  "parameters": request.get("parameters") or {}}]
    entries = []
    for step in steps:
        entry = _answer(step.get("operation", ""), step.get("parameters"))
        entries.append(entry)
        print("sovereign-twin blender bridge: %s -> %s"
              % (entry["operation"], entry["status"]))
        if entry["status"] != "ok":
            break  # a later step that depends on this one would fail for the wrong reason
    status = "ok" if entries and all(entry["status"] == "ok" for entry in entries) else "failed"
    response = {"operation": steps[0].get("operation", ""), "implementation": "blender",
                "blender_version": _version(), "status": status,
                "operations": entries,
                "result": entries[-1]["result"] if entries else {},
                "error": next((entry["error"] for entry in entries
                               if entry["status"] != "ok"), "")}
    with open(response_path, "w", encoding="utf-8") as handle:
        json.dump(response, handle, indent=2, sort_keys=True)
    return 0 if status == "ok" else 3


if __name__ == "__main__":
    arguments = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]
    sys.exit(run(arguments[0], arguments[1]))
