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
