#!/usr/bin/env python3
"""Drive a Unity project through the bridge, end to end, and print what came back.

This is the demonstration the phase is judged on, in the smallest honest form: the host
writes a request, Unity's own ``-executeMethod`` entry point runs inside the Editor, the
Editor writes a response, and the host prints what it found with the provenance of every
fact. It works the same way against the stand-in, and ``--require-editor`` is how a CI job
refuses to accept the stand-in's word as evidence about a real Editor.

Exit codes: 0 when every operation answered ok; 3 when no Editor is available; 4 when an
operation failed or was unsupported; 5 when only the stand-in answered and
``--require-editor`` was asked for.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.host import engines  # noqa: E402
from core.unity.bridge import bridge_for  # noqa: E402
from core.unity.provenance import VERIFIED  # noqa: E402

OPERATIONS = (
    ("project.info", {}),
    ("scene.inspect", {"scene": "Assets/Scenes/Main.unity"}),
    ("prefab.inspect", {"prefab": "Assets/Prefabs/Player.prefab"}),
)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", default="fixtures/unity-mini")
    parser.add_argument("--stand-in", action="store_true",
                        help="use the stand-in instead of a real Editor")
    parser.add_argument("--require-editor", action="store_true",
                        help="fail unless a real Unity Editor answered")
    parser.add_argument("--json", action="store_true", help="print the raw results as JSON")
    parser.add_argument("--timeout", type=float, default=900.0)
    parser.add_argument("--docker-image", default="",
                        help="run the Editor in this container image instead of a local install")
    parser.add_argument("--docker-license-dir", default="",
                        help="a directory mounted as the Editor's license home, shared by "
                             "the activation and the bridge run")
    parser.add_argument("--activate", action="store_true",
                        help="activate the Editor in the container first, from UNITY_EMAIL "
                             "and UNITY_PASSWORD in the environment")
    parser.add_argument("--unity-path", default="",
                        help="the Editor executable; sets UNITY_PATH for this run when given")
    args = parser.parse_args(argv)

    # The path is used where it is given, not written into the environment for another
    # module to read back: a container step that exports a variable and the Python process
    # that is supposed to see it are two different places, and only one of them is checkable
    # from here.
    profile = None
    if args.unity_path:
        profile = engines.EngineProfile(name="unity", executable=args.unity_path,
                                        configured_by="--unity-path",
                                        headless_flags=("-batchmode", "-nographics", "-quit"))

    project = Path(args.project)
    stand_in = ROOT / "tools" / "unity_standin.py" if args.stand_in else None
    bridge = bridge_for(project, stand_in=stand_in, profile=profile)

    results = []
    if args.docker_image:
        # The host runs here, where Python and pip are; the Editor runs in the container,
        # where Unity is. Both see the same two files through a mount.
        from core.unity import docker as docker_bridge

        license_dir = Path(args.docker_license_dir) if args.docker_license_dir else None

        # What the container actually has, before it is asked to do anything. A run that
        # fails here never reached Unity, which is a different problem from a refusal.
        found = docker_bridge.probe(args.docker_image, project, timeout_s=args.timeout)
        print(f"probe: {found['status']} (exit {found.get('exit_code')})")
        for stream in ("stdout_tail", "stderr_tail"):
            for line in found.get(stream, []):
                print(f"  {stream[:-5]}| {line}")

        state = docker_bridge.license_state(license_dir)
        print(f"license: {'usable' if state['usable'] else 'not usable'} - {state['reason']}")
        if args.activate and state["usable"]:
            print("activation: not needed, the cached license is usable")
        elif args.activate:
            email = os.environ.get("UNITY_EMAIL", "")
            password = os.environ.get("UNITY_PASSWORD", "")
            if not email or not password:
                print("--activate needs UNITY_EMAIL and UNITY_PASSWORD in the environment",
                      file=sys.stderr)
                return 2
            # The image's entrypoint does the activation; the Editor cannot do it from its
            # own command line in 2022.3, which is what two red runs established.
            activation = docker_bridge.activate(args.docker_image, license_dir=license_dir,
                                                timeout_s=args.timeout)
            hide = (email, password)
            print(f"activation: {activation['status']} (exit {activation.get('exit_code')})")
            print(f"  argv: {docker_bridge.redact_text(' '.join(activation.get('argv', [])), hide)}")
            shown = 0
            for line in activation.get("stdout_head", []):
                print(f"  out | {docker_bridge.redact_text(line, hide)}")
                shown += 1
            for stream in ("stdout_diagnostic", "stderr_diagnostic"):
                for line in activation.get(stream, []):
                    print(f"  {stream[:6]}| {docker_bridge.redact_text(line, hide)}")
                    shown += 1
            if not shown:
                print("  (the container printed nothing at all)")
            if activation["status"] != "completed":
                # The Editor's own log says it was not licensed; the licensing client's log
                # says why. Without it the reason is a guess, and a guess costs a run.
                print("the Editor did not activate, so nothing was executed", file=sys.stderr)
                if license_dir is not None:
                    forensic = docker_bridge.license_forensics(args.docker_image,
                                                               license_dir=license_dir,
                                                               timeout_s=args.timeout)
                    print(f"licensing client: {forensic['status']} "
                          f"(exit {forensic.get('exit_code')})")
                    for line in (forensic.get("stdout_tail") or [])[-60:]:
                        print(f"  log | {docker_bridge.redact_text(line, hide)}")
                return 4
            after = docker_bridge.license_state(license_dir)
            print(f"license after activation: {'usable' if after['usable'] else 'not usable'}"
                  f" - {after['reason']}")
        for operation, parameters in OPERATIONS:
            result = docker_bridge.run_operation(args.docker_image, project, operation,
                                                 parameters=parameters, license_dir=license_dir,
                                                 timeout_s=args.timeout)
            results.append((operation, result))
        bridge = None
    else:
        for operation, parameters in OPERATIONS:
            result = bridge.run(operation, parameters=parameters, timeout_s=args.timeout)
            results.append((operation, result))

    if args.json:
        print(json.dumps([{"operation": name, "result": result.as_dict()}
                          for name, result in results], indent=2))
    else:
        first = results[0][1]
        print(f"implementation: {first.implementation}")
        print(f"unity version:  {first.unity_version or '(not reported)'}")
        print(f"provenance:     {first.provenance}")
        if bridge is not None:
            print(f"command:        {' '.join(bridge.command_line())}")
        for name, result in results:
            print(f"\n{name}: {result.status}" + (f" — {result.error}" if result.error else ""))
            operation = result.operation(name)
            if operation is None or not operation.ok:
                # The container's own last lines are the only place the Editor says why it
                # refused, and a failed run that prints nothing costs another cycle.
                receipt = result.receipt or {}
                print(f"  exit: {receipt.get('exit_code')}")
                for stream in ("stdout_diagnostic", "stderr_diagnostic"):
                    for line in (receipt.get(stream) or [])[:20]:
                        print(f"  {stream[:6]}| {line}")
                for stream in ("stdout_tail", "stderr_tail"):
                    for line in (receipt.get(stream) or [])[-4:]:
                        print(f"  {stream[:-5]}| {line}")
                continue
            payload = operation.result
            # The response the Editor wrote, verbatim: this is the evidence, not a
            # summary of it. The host's own reading of it comes after.
            print(f"  response: {json.dumps(payload, sort_keys=True)}")
            if name == "project.info":
                print(f"  {payload.get('assets', '?')} assets, "
                      f"{len(payload.get('build_scenes', []))} build scene(s): "
                      f"{payload.get('build_scenes', [])}")
            elif name in ("scene.inspect", "prefab.inspect"):
                roots = payload.get("root_count")
                print(f"  {payload.get('path', '')}"
                      + (f", {roots} root(s)" if roots is not None else ""))
                # The Editor reports objects with component dictionaries; the stand-in
                # reports the same thing as text lines. Both are printed as they are.
                for line in payload.get("hierarchy", []):
                    print(f"    {line}")
                for item in payload.get("objects", []):
                    types = ", ".join(component if isinstance(component, str)
                                      else component.get("type", "?")
                                      for component in item.get("components", []))
                    where = item.get("path") or item.get("name") or "?"
                    print(f"    {where} [{types}]")
                for override in payload.get("overrides", []):
                    print(f"    override {override.get('property_path')} = {override.get('value')}")

    statuses = {name: result.status for name, result in results}
    if all(status == "unavailable" for status in statuses.values()):
        print("\nno Unity Editor is available here, so nothing was executed", file=sys.stderr)
        return 3
    if args.require_editor and results[0][1].provenance != VERIFIED:
        print(f"\n--require-editor was asked for and the provenance is "
              f"{results[0][1].provenance}: only the stand-in answered", file=sys.stderr)
        return 5
    if any(status != "ok" for status in statuses.values()):
        print(f"\nnot every operation answered ok: {statuses}", file=sys.stderr)
        return 4
    print("\nevery operation answered ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
