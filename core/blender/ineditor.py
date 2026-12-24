# host-import: this module runs inside Blender's Editor, where bpy has a window and a screen.
"""What runs inside a real Blender Editor session, on a display, with the UI up.

Background mode has no window, no screen and no areas, so it cannot answer the questions an
interactive workflow depends on: is there a window, which editor is showing, does an operator
that needs a view actually run. This module is started by `core/blender/editor.py` under a
virtual display, answers those questions from inside the running application, and quits.
"""
import json
import os
import sys
import traceback

import bpy


def _window_report():
    window = bpy.context.window
    screen = bpy.context.screen
    return {
        "background": bool(bpy.app.background),
        "windows": len(bpy.context.window_manager.windows),
        "window": window is not None,
        "screen": screen.name if screen else "",
        "areas": sorted({area.type for area in screen.areas}) if screen else [],
        "workspaces": [workspace.name for workspace in bpy.data.workspaces],
        "file": bpy.data.filepath or "",
        "objects": len(bpy.data.objects),
        "object_names": [obj.name for obj in bpy.data.objects][:50],
        "scenes": [scene.name for scene in bpy.data.scenes],
        "collections": [collection.name for collection in bpy.data.collections],
    }


def editor_inspect(parameters):
    """What the Editor has open: its window, its screen, its areas, and the file's contents."""
    return _window_report()


def editor_open(parameters):
    """Open a .blend into the running Editor, the way a person opening a project does."""
    path = parameters.get("path", "")
    if not path or not os.path.isfile(path):
        raise ValueError("editor.open needs a path to a file that exists: %r" % (path,))
    bpy.ops.wm.open_mainfile(filepath=path)
    return _window_report()


def editor_view_operator(parameters):
    """Run an operator that needs a 3D view - the thing background mode cannot do."""
    screen = bpy.context.screen
    if screen is None:
        raise RuntimeError("there is no screen: this is background mode, not the Editor")
    area = next((item for item in screen.areas if item.type == "VIEW_3D"), None)
    if area is None:
        raise RuntimeError("no 3D view is open in this Editor session")
    region = next((item for item in area.regions if item.type == "WINDOW"), None)
    with bpy.context.temp_override(window=bpy.context.window, area=area, region=region):
        bpy.ops.object.select_all(action="SELECT")
        bpy.ops.view3d.view_selected()
        bpy.ops.view3d.view_all()
    return {"operator": "view3d.view_all", "status": "ok",
            "selected": len(bpy.context.selected_objects),
            "area": area.type, "region": region.type if region else ""}


def editor_switch_workspace(parameters):
    """Switch the workspace, which only means something when there is a UI to switch."""
    name = parameters.get("workspace", "Modeling")
    workspace = bpy.data.workspaces.get(name)
    if workspace is None:
        raise KeyError("this build has no workspace named %r" % (name,))
    bpy.context.window.workspace = workspace
    # Assigning the workspace does not move the window's screen with it, so the context keeps
    # reporting the old one until the screen is set too. Measured here, not assumed.
    if workspace.screens:
        bpy.context.window.screen = workspace.screens[0]
    active = bpy.context.window.workspace.name
    return {"requested": name, "workspace": active, "switched": active == name,
            "screen": bpy.context.window.screen.name if bpy.context.window.screen else "",
            "screens": [screen.name for screen in workspace.screens],
            "note": ("Blender applies a workspace change on its event loop, so a script that "
                     "sets it and reads it back in the same call still sees the old one; the "
                     "answer reports what the window actually shows rather than what was asked")}


def editor_save(parameters):
    path = parameters.get("path", "")
    if not path:
        raise ValueError("editor.save needs a path")
    bpy.ops.wm.save_as_mainfile(filepath=path)
    return {"path": path, "exists": os.path.isfile(path),
            "size": os.path.getsize(path) if os.path.isfile(path) else 0}


def editor_quit(parameters):
    bpy.ops.wm.quit_blender()
    return {"quitting": True}


OPERATIONS = {
    "editor.inspect": editor_inspect,
    "editor.open": editor_open,
    "editor.view_operator": editor_view_operator,
    "editor.switch_workspace": editor_switch_workspace,
    "editor.save": editor_save,
    "editor.quit": editor_quit,
}


def _answer(operation, parameters):
    entry = {"operation": operation, "status": "ok", "result": {}, "error": ""}
    handler = OPERATIONS.get(operation)
    try:
        if handler is None:
            raise KeyError("unknown operation %r; the Editor answers %s"
                           % (operation, sorted(OPERATIONS)))
        entry["result"] = handler(parameters or {})
    except Exception as failure:
        entry["status"] = "failed"
        entry["error"] = "%s: %s" % (type(failure).__name__, failure)
        entry["traceback"] = traceback.format_exc()[-4000:]
    return entry


def run(request_path, response_path):
    with open(request_path, "r", encoding="utf-8") as handle:
        request = json.load(handle)
    entries = []
    for step in request.get("operations") or []:
        entry = _answer(step.get("operation", ""), step.get("parameters") or {})
        entries.append(entry)
        print("sovereign-twin editor: %s -> %s" % (entry["operation"], entry["status"]))
        if entry["status"] != "ok":
            break
    status = "ok" if entries and all(entry["status"] == "ok" for entry in entries) else "failed"
    response = {"operation": (request.get("operations") or [{}])[0].get("operation", ""),
                "implementation": "blender-editor",
                "blender_version": ".".join(str(part) for part in bpy.app.version),
                "status": status, "operations": entries,
                "result": entries[-1]["result"] if entries else {},
                "error": next((entry["error"] for entry in entries
                               if entry["status"] != "ok"), "")}
    with open(response_path, "w", encoding="utf-8") as handle:
        json.dump(response, handle, indent=2, sort_keys=True)
    if status == "ok" and request.get("quit", True):
        bpy.ops.wm.quit_blender()
    return 0 if status == "ok" else 3


if __name__ == "__main__":
    arguments = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]
    sys.exit(run(arguments[0], arguments[1]))
