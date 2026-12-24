#!/usr/bin/env python3
"""A stand-in for the Unity Editor, speaking the same contract as the real one.

This is not Unity and it never pretends to be: every response it writes says
``"implementation": "stand-in"``, carries ``"stand_in": true``, and repeats in a notice
that it answered instead of an Editor. It exists so the host side of the bridge - the
request file, the command line, the response file, the receipts - is exercised end to end
on a machine with no Unity install, and so the same code path is what a real Editor runs
against when one is available.

It answers the inspection operations by reading the project with :mod:`core.unity`, which
is exactly what it can honestly do: no Editor is opened, nothing is compiled, and nothing
here can claim otherwise. Operations that need a running Editor - compile.check, test.run,
build.run, editor.refresh, scene.modify, asset.write - are answered ``unsupported`` with
the reason, because a stand-in that claimed them would be worse than one that says it
cannot.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.unity.bridge import CONTRACT, REQUEST_VAR, RESPONSE_VAR  # noqa: E402
from core.unity.project import NotAUnityProject, inspect_project  # noqa: E402

#: What a stand-in can answer, and what it cannot.
CAN_ANSWER = ("project.info", "scene.inspect", "prefab.inspect")
NEEDS_AN_EDITOR = ("asset.write", "scene.modify", "compile.check", "test.run",
                   "build.run", "editor.refresh")

NOTICE = ("This response was written by the sovereign-twin stand-in, not by Unity. It is "
          "evidence that the bridge contract works, and no evidence at all about the "
          "project as Unity sees it.")


def _ok(operation: str, result: dict) -> dict:
    return {"operation": operation, "status": "ok", "result": result, "error": ""}


def _unsupported(operation: str, reason: str) -> dict:
    return {"operation": operation, "status": "unsupported", "result": {}, "error": reason}


def answer(request: dict) -> dict:
    """The response body for one request, as this stand-in can honestly give it."""
    operation = str(request.get("operation") or "")
    project = Path(str(request.get("project") or "."))
    parameters = request.get("parameters") if isinstance(request.get("parameters"), dict) else {}

    base = {
        "contract": CONTRACT,
        "request_id": str(request.get("request_id") or ""),
        "implementation": "stand-in",
        "stand_in": True,
        "notice": NOTICE,
        "unity_version": "",
        "project": str(project),
        "diagnostics": [],
    }

    if operation in NEEDS_AN_EDITOR:
        base.update(status="unsupported", operations=[
            _unsupported(operation, f"{operation} needs a running Unity Editor; the "
                                    "stand-in cannot do it and will not pretend to")])
        base["error"] = f"{operation} needs a running Unity Editor"
        return base

    if operation not in CAN_ANSWER:
        base.update(status="failed", operations=[
            _unsupported(operation, f"the stand-in does not know {operation!r}")])
        base["error"] = f"unknown operation {operation!r}"
        return base

    try:
        project_model = inspect_project(project)
    except NotAUnityProject as exc:
        base.update(status="failed", operations=[
            {"operation": operation, "status": "failed", "result": {}, "error": str(exc)}])
        base["error"] = str(exc)
        return base

    base["unity_version"] = (project_model.editor_version.value
                             if project_model.editor_version.known else "")

    if operation == "project.info":
        base.update(status="ok", operations=[_ok(operation, project_model.summary())])
        return base

    if operation == "scene.inspect":
        name = str(parameters.get("scene") or "")
        scene = project_model.scene(name) if name else (
            project_model.scenes[0] if project_model.scenes else None)
        if scene is None:
            base.update(status="failed", operations=[
                {"operation": operation, "status": "failed", "result": {},
                 "error": f"no scene named {name!r}" if name else "the project has no scenes"}])
            base["error"] = f"no scene named {name!r}" if name else "the project has no scenes"
            return base
        base.update(status="ok", operations=[_ok(operation, {
            "path": scene.path,
            "hierarchy": scene.hierarchy(),
            "objects": [{"name": obj.name.value, "components": list(obj.component_types()),
                         "provenance": obj.name.provenance} for obj in scene.objects],
            "prefab_instances": [instance.as_dict() for instance in scene.prefab_instances],
            "problems": [problem.as_dict() for problem in scene.problems],
        })])
        return base

    name = str(parameters.get("prefab") or "")
    prefab = project_model.prefab(name) if name else (
        project_model.prefabs[0] if project_model.prefabs else None)
    if prefab is None:
        base.update(status="failed", operations=[
            {"operation": operation, "status": "failed", "result": {},
             "error": f"no prefab named {name!r}" if name else "the project has no prefabs"}])
        base["error"] = f"no prefab named {name!r}" if name else "the project has no prefabs"
        return base
    base.update(status="ok", operations=[_ok(operation, {
        "path": prefab.path,
        "hierarchy": prefab.hierarchy(),
        "variant_of": prefab.variant_of.value if prefab.variant_of and prefab.variant_of.known else None,
        "overrides": [override.as_dict() for override in prefab.overrides],
        "problems": [problem.as_dict() for problem in prefab.problems],
    })])
    return base


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    request_path = os_environ(REQUEST_VAR)
    response_path = os_environ(RESPONSE_VAR)
    if not request_path or not response_path:
        print(f"{REQUEST_VAR} and {RESPONSE_VAR} must both be set", file=sys.stderr)
        return 2
    try:
        request = json.loads(Path(request_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"the request file could not be read: {exc}", file=sys.stderr)
        return 2
    if request.get("contract") != CONTRACT:
        body = {"contract": CONTRACT, "implementation": "stand-in", "stand_in": True,
                "status": "failed", "operations": [],
                "error": f"the request names contract {request.get('contract')!r}"}
    else:
        body = answer(request)
    Path(response_path).write_text(json.dumps(body, indent=2), encoding="utf-8")
    # Unity's own flags are ignored on purpose: this program is not Unity, and the host
    # passes them because the same arguments have to work for both.
    print(f"stand-in: answered {request.get('operation')!r} for {request.get('project')!r}")
    return 0 if body.get("status") == "ok" else 3


def os_environ(name: str) -> str:
    import os
    return os.environ.get(name, "")


if __name__ == "__main__":
    raise SystemExit(main())
