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
}


def run(request_path, response_path):
    with open(request_path, "r", encoding="utf-8") as handle:
        request = json.load(handle)
    operation = request.get("operation", "")
    parameters = request.get("parameters") or {}
    response = {"operation": operation, "implementation": "blender",
                "blender_version": _version(), "status": "ok", "result": {},
                "error": ""}
    handler = OPERATIONS.get(operation)
    try:
        if handler is None:
            raise KeyError("unknown operation %r; this bridge answers %s"
                           % (operation, sorted(OPERATIONS)))
        response["result"] = handler(parameters)
    except Exception as failure:  # the Editor's own words, not a summary
        response["status"] = "failed"
        response["error"] = "%s: %s" % (type(failure).__name__, failure)
        response["traceback"] = traceback.format_exc()[-4000:]
    with open(response_path, "w", encoding="utf-8") as handle:
        json.dump(response, handle, indent=2, sort_keys=True)
    print("sovereign-twin blender bridge: %s -> %s" % (operation, response["status"]))
    return 0 if response["status"] == "ok" else 3


if __name__ == "__main__":
    arguments = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]
    sys.exit(run(arguments[0], arguments[1]))
