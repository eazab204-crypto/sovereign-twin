"""One objective, end to end, against a real Unity project.

The steps and their evidence are in :mod:`core.unity.objective`; this script only decides
where the Editor comes from. With `--docker-image` the Editor is the container, the same one
the bridge demonstration uses, so the objective runs through exactly the path that has been
proven in CI. Without it, the flow still runs and reports the missing Editor as the reason
its proof and its test are unproven.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.unity import objective as flow  # noqa: E402
from core.unity.project import inspect_project  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True)
    parser.add_argument("--field", required=True, help="Component.field, as serialized")
    parser.add_argument("--value", required=True)
    parser.add_argument("--statement", default="", help="what the objective is for")
    parser.add_argument("--script", default="", help="a C# file to change instead of a field")
    parser.add_argument("--find", default="", help="the text the script edit replaces")
    parser.add_argument("--replace", default="", help="what it becomes")
    parser.add_argument("--docker-image", default="")
    parser.add_argument("--docker-license-dir", default="")
    parser.add_argument("--timeout", type=float, default=1800.0)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--repair", action="store_true",
                        help="when the project's tests reject the change, correct it and re-run")
    parser.add_argument("--expect", choices=("complete", "regression"), default="complete",
                        help="what the flow should prove: a finished change, or a change the "
                             "project's own tests catch")
    args = parser.parse_args(argv)

    project = inspect_project(Path(args.project))
    objective = flow.Objective(args.statement or f"set {args.field} to {args.value}",
                               args.field, args.value)

    editor = None
    test_runner = None
    if args.docker_image:
        from core.unity import docker as docker_bridge
        license_dir = Path(args.docker_license_dir) if args.docker_license_dir else None

        def editor(operation, parameters):
            return docker_bridge.run_operation(args.docker_image, Path(args.project), operation,
                                               parameters=parameters, license_dir=license_dir,
                                               timeout_s=args.timeout)

        def test_runner():
            return docker_bridge.run_tests(args.docker_image, Path(args.project),
                                           license_dir=license_dir, timeout_s=args.timeout)

    script_edit = None
    if args.script:
        script_edit = flow.ScriptEdit(args.script, args.find, args.replace)
    report = flow.run(project, objective, script_edit=script_edit, roles=__import__("core.unity.workforce",
                                                           fromlist=["examine_all"]).examine_all,
                      editor=editor, test_runner=test_runner)
    payload = report.as_dict()
    if args.repair:
        # The failure is the input to the repair, and the repair is what the report is for.
        from core.unity import repair as repair_module
        from core.unity.provenance import failed as failure
        test_fact = (report.step("test") or {}).get("provenance")
        # The plan step's own record is where the edits are: re-planning now would find
        # nothing, because the change has already been written and nothing differs any more.
        planned = [flow.Edit(entry["path"], entry["field"], entry["before"], entry["after"])
                   for entry in ((report.step("plan") or {}).get("value") or [])]
        edits = planned
        candidates = [(f"restore {edit.field} to {edit.before}",
                       repair_module.revert_edit(project, edit)) for edit in edits]
        if test_fact != "failed-to-inspect" or not candidates:
            print("nothing to repair: the tests did not reject this change")
            payload["repair"] = {"corrected": False, "reason": "no failure to repair"}
        else:
            outcome = repair_module.repair(
                original_failure=failure(report.step("test")["detail"]),
                candidates=candidates, test_runner=test_runner,
                paths=[edit.path for edit in edits])
            payload["repair"] = outcome.as_dict()
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"objective: {objective.statement}")
        for step in payload["steps"]:
            print(f"  {step['step']:12} {step['provenance']:22} {step['detail']}")
            if step["step"] == "test":
                for line in step.get("log") or []:
                    print(f"    editor| {line}")
            if step["step"] == "change":
                for line in (step.get("diff") or "").splitlines():
                    if line.startswith(("+", "-")) and not line.startswith(("+++", "---")):
                        print(f"    {line}")
        print(f"complete: {payload['complete']}")
        for blocker in payload["blockers"]:
            print(f"  {'blocked' if not payload['complete'] else 'unverified'}: {blocker}")
        if "repair" in payload:
            repair_payload = payload["repair"]
            print(f"repair corrected: {repair_payload.get('corrected')}")
            for attempt in repair_payload.get("attempts", []):
                run = attempt.get("run") or {}
                print(f"  attempt: {attempt['description']} -> "
                      f"{attempt['change']['provenance']} / {run.get('provenance')}")
                print(f"    {run.get('detail')}")
    if args.repair:
        repaired = (payload.get("repair") or {}).get("corrected")
        print(f"the flow reported a failure and the repair corrected it: {repaired}")
        return 0 if repaired else 8
    if args.expect == "regression":
        # The interesting half of the demonstration: a change that the project's own tests
        # reject must be reported as rejected, not smoothed over. The step passes when the
        # flow caught it and fails when it did not.
        caught = (not report.complete
                  and (report.step("test") or {}).get("provenance") == "failed-to-inspect")
        print(f"expected a regression and the flow reported one: {caught}")
        return 0 if caught else 7
    return 0 if report.complete else 6


if __name__ == "__main__":
    raise SystemExit(main())
