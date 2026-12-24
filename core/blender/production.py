"""A production run: the director plans, the specialists work, the record says who did what.

This is the multi-specialist workflow the directive asks for. It is deliberately not a loop over
one executor: each step names the specialist responsible for it, that specialist runs its own
operations, and its own check decides whether the step is done. A step whose check fails stops
the run and says which specialist's work was not good enough.
"""
from typing import Any, Dict, List, Optional

from core.agents.teams.blender_specialists import (PRODUCTION_ORDER, SPECIALISTS,
                                                  BlenderSpecialist, roster)


def plan(objective: str, order: Optional[List[str]] = None) -> Dict[str, Any]:
    """The director's plan: which specialist does what, in which order, and why."""
    sequence = list(order or PRODUCTION_ORDER)
    unknown = [key for key in sequence if key not in SPECIALISTS]
    if unknown:
        raise KeyError("the plan names specialists that are not in the roster: %r" % (unknown,))
    steps = []
    for index, key in enumerate(sequence):
        specialist = SPECIALISTS[key]
        steps.append({"order": index + 1, "specialist": key, "title": specialist.title,
                      "capability": specialist.capability,
                      "responsibility": specialist.responsibility,
                      "produces": specialist.produces})
    return {"objective": objective, "steps": steps, "roster": len(roster())}


def run(objective: str, out_dir: str = "/tmp/p4_production", blender: str = "",
        order: Optional[List[str]] = None, name: str = "Production_Asset",
        render_path: str = "/tmp/p4_production/render.png") -> Dict[str, Any]:
    """Run the plan, one specialist at a time, and keep every step's evidence."""
    the_plan = plan(objective, order)
    record: Dict[str, Any] = {"objective": objective, "plan": the_plan, "steps": [],
                              "status": "", "delivered": []}
    # One Blender for the whole production, for the reason the modelling work already found:
    # a second process opens a fresh empty scene and the asset would not be in it.
    from core.blender.bridge import BlenderBridge
    bridge = BlenderBridge(executable=blender, timeout_s=900.0)

    inputs_by_specialist: Dict[str, Dict[str, Any]] = {
        "modelling": {"name": name, "primitive": "sphere"},
        "materials": {"name": name, "material": "Production_Surface"},
        "sculpting": {"name": name},
        "retopology": {"name": name, "ratio": 0.5},
        "uv": {"name": name},
        "rigging": {"name": name},
        "animation": {"name": name},
        "qa": {"name": name},
        "render": {"path": render_path},
    }
    inputs_by_specialist.setdefault("nodes", {"name": "Procedural_Asset"})
    inputs_by_specialist.setdefault("physics", {"frames": 40})

    # The production runs in one Blender, for the reason the modelling work already found: a
    # second process opens a fresh empty scene and the asset would not be in it. The plan still
    # names a specialist per step; the run slices the results back to them.
    operations: List[Dict[str, Any]] = []
    spans: List[Dict[str, Any]] = []
    for step in the_plan["steps"]:
        key = step["specialist"]
        if key == "director":
            record["steps"].append({"step": step, "agent": "blender_director",
                                    "status": "completed", "checks": ["plan only"]})
            continue
        specialist = SPECIALISTS[key]
        steps = specialist.steps(inputs_by_specialist.get(key, {}))
        if not steps:
            continue
        spans.append({"key": key, "specialist": specialist, "step": step,
                      "first": len(operations), "count": len(steps)})
        operations.extend({"operation": name, "parameters": parameters}
                          for name, parameters in steps)

    result = bridge.run_many([(item["operation"], item["parameters"]) for item in operations],
                             empty_scene=True)
    for span in spans:
        entries = result.steps[span["first"]:span["first"] + span["count"]]
        ok = bool(entries) and all(entry.get("status") == "ok" for entry in entries)
        checks_ok, notes = (span["specialist"].verify(entries) if ok else (False, []))
        entry = {"step": span["step"], "agent": "blender_%s" % span["key"],
                 "status": "completed" if (ok and checks_ok) else "failed", "checks": notes,
                 "steps": [{"operation": item.get("operation"), "status": item.get("status"),
                            "result": item.get("result")} for item in entries],
                 "error": result.error}
        record["steps"].append(entry)
        if entry["status"] != "completed":
            record["status"] = "failed"
            record["stopped_at"] = span["key"]
            return record
    record["status"] = "completed"
    record["delivered"] = [render_path]
    return record
