"""A stand-in that speaks the Blender bridge's contract without Blender.

It exists so the contract, the host side and CI can be tested where no Blender is
installed. Every response says ``"implementation": "stand-in"``, so a receipt from it can
never be mistaken for a real Blender run, and the host marks its facts as inferred rather
than verified.
"""
import json
import sys


def _scene():
    return {
        "scene": "Stand-in",
        "objects": [
            {"name": "Cube", "type": "MESH", "parent": None, "collections": ["Collection"],
             "location": [0, 0, 0], "scale": [1, 1, 1], "hide_render": False,
             "mesh": {"vertices": 8, "edges": 12, "polygons": 6, "materials": [],
                      "uv_layers": ["UVMap"]}},
        ],
        "root_objects": ["Cube"],
        "camera": None,
        "frame": 1,
        "render": {"engine": "BLENDER_EEVEE_NEXT", "resolution": [1920, 1080],
                   "filepath": "/tmp/", "file_format": "PNG"},
    }


def answer(operation, parameters):
    if operation == "blender.info":
        return {"version": "0.0.0", "version_string": "stand-in", "binary_path": "",
                "engine": "BLENDER_EEVEE_NEXT", "engines_available": ["BLENDER_EEVEE_NEXT"],
                "background": True, "file": ""}
    if operation == "project.inspect":
        return {"file": "", "is_saved": False, "scene": "Stand-in",
                "counts": {"objects": 1, "meshes": 1}, "collections": ["Collection"],
                "scenes": ["Stand-in"], "materials": [], "engine": "BLENDER_EEVEE_NEXT",
                "unit_system": "METRIC", "unit_scale": 1.0, "frame_range": [1, 250]}
    if operation == "scene.inspect":
        return _scene()
    if operation == "object.inspect":
        name = parameters.get("name", "")
        if name != "Cube":
            raise KeyError("there is no object named %r" % (name,))
        return {"name": "Cube", "type": "MESH", "modifiers": [],
                "mesh": {"vertices": 8, "edges": 12, "polygons": 6}}
    if operation == "mesh.validate":
        return {"object": parameters.get("name", "Cube"), "vertices": 8, "edges": 12,
                "faces": 6, "non_manifold_edges": 0, "loose_vertices": 0,
                "degenerate_faces": 0, "triangles": 12, "has_uv": True, "materials": []}
    if operation == "material.inspect":
        raise KeyError("this stand-in has no materials")
    if operation == "scene.save":
        return {"path": parameters.get("path", ""), "size": 0}
    if operation == "scene.open":
        return {"path": parameters.get("path", ""), "objects": 1}
    if operation == "render.still":
        return {"path": parameters.get("path", ""), "exists": False, "size": 0,
                "engine": "BLENDER_EEVEE_NEXT", "resolution": [64, 64]}
    raise KeyError("unknown operation %r" % (operation,))


def main(argv):
    arguments = argv[argv.index("--") + 1:] if "--" in argv else argv[1:]
    request_path, response_path = arguments[0], arguments[1]
    with open(request_path, "r", encoding="utf-8") as handle:
        request = json.load(handle)
    operation = request.get("operation", "")
    response = {"operation": operation, "implementation": "stand-in",
                "blender_version": "stand-in", "status": "ok", "result": {}, "error": ""}
    try:
        response["result"] = answer(operation, request.get("parameters") or {})
    except Exception as failure:
        response["status"] = "failed"
        response["error"] = "%s: %s" % (type(failure).__name__, failure)
    with open(response_path, "w", encoding="utf-8") as handle:
        json.dump(response, handle, indent=2, sort_keys=True)
    print("sovereign-twin blender stand-in: %s -> %s" % (operation, response["status"]))
    return 0 if response["status"] == "ok" else 3


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
