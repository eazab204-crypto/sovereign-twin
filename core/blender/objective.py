"""One objective, taken through the workforce and delivered.

The brief's item K asks for a complete user objective executed through the specialist
workforce: planning, delegation, actual Blender operations, validation and delivery. This
module is that run for one objective - deliver a validated L3 vertebra - and it is written so
the same shape would carry any other.

A step is planned with the capability it needs, delegated to the specialist that declares that
capability, executed for real, and then either checked or reported. Nothing is delivered that
was not produced: the record names every file it wrote, the numbers behind each check, and any
step that did not happen.
"""
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.agents.contract import validate_output
from core.agents.teams.blender_3d import MANIFEST as BLENDER_MANIFEST
from core.agents.teams.blender_3d import Blender3DAgent
from core.blender import anatomy

#: The objective this run answers, in the words a person would use for it.
OBJECTIVE = ("Deliver a validated L3 lumbar vertebra: geometry built from a cited reference, "
             "checked against it, rendered, and handed over with its provenance and the "
             "structures it does not contain.")


@dataclass
class Step:
    """One unit of work: what it does, which capability it needs, what it is given."""

    name: str
    capability: str
    operations: List[Dict[str, Any]]
    checks: List[str] = field(default_factory=list)

    def as_record(self) -> Dict[str, Any]:
        return {"name": self.name, "capability": self.capability,
                "operations": [operation["operation"] for operation in self.operations],
                "checks": list(self.checks)}


def plan(objective: str = OBJECTIVE) -> List[Step]:
    """The plan for this objective, refused if the objective is not one this run answers."""
    if objective.strip() != OBJECTIVE.strip():
        raise ValueError("this run answers one objective and was given another: %r"
                         % (objective,))
    return [
        Step(name="build the model", capability="blender_execute",
             operations=[{"operation": "anatomy.build", "parameters": {"plan": anatomy.record()}}],
             checks=["every structure names a reference"]),
        Step(name="check it against the reference", capability="blender_execute",
             operations=[{"operation": "anatomy.validate",
                          "parameters": {"plan": anatomy.record()}}],
             checks=["4/4 structures within tolerance", "watertight", "no degenerate faces"]),
        Step(name="light and render it", capability="blender_execute",
             operations=[
                 {"operation": "camera.create",
                  "parameters": {"location": [0.0, -0.012, 0.16], "rotation": [0.0, 0.0, 0.0],
                                 "lens": 85}},
                 {"operation": "light.create",
                  "parameters": {"type": "AREA", "energy": 1.2, "size": 0.05,
                                 "location": [0.05, -0.05, 0.12]}},
                 {"operation": "light.create",
                  "parameters": {"type": "AREA", "energy": 0.4, "size": 0.02,
                                 "location": [-0.06, 0.02, 0.10]}},
                 {"operation": "render.still",
                  "parameters": {"path": "", "engine": "CYCLES", "resolution": [640, 480],
                                 "samples": 32}}]),
        Step(name="check the render", capability="blender_execute",
             operations=[{"operation": "render.verify", "parameters": {"path": ""}}],
             checks=["the frame is not blank", "it has shading"]),
        Step(name="save the file", capability="blender_execute",
             operations=[{"operation": "scene.save", "parameters": {"path": ""}}]),
    ]


def run_objective(out_dir: Path, objective: str = OBJECTIVE,
                  blender: Optional[str] = None) -> Dict[str, Any]:
    """Plan, delegate, execute, validate, deliver - and record which of those happened."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    render_path = out_dir / "l3_preview.png"
    blend_path = out_dir / "l3_vertebra.blend"
    provenance_path = out_dir / "l3_provenance.json"
    record_path = out_dir / "run_record.json"

    steps = plan(objective)
    agent = Blender3DAgent()
    record: Dict[str, Any] = {"objective": objective, "agent": BLENDER_MANIFEST.name,
                              "team": BLENDER_MANIFEST.team, "plan": [],
                              "steps": [], "delivered": [], "status": ""}

    # The paths the later steps need are filled in here rather than in the plan, so the plan
    # stays a description of the work and the run decides where the work lands.
    operations: List[Dict[str, Any]] = []
    for step in steps:
        for operation in step.operations:
            if operation["operation"] in ("render.still", "render.verify"):
                operation["parameters"]["path"] = str(render_path)
            if operation["operation"] == "scene.save":
                operation["parameters"]["path"] = str(blend_path)
            operations.append({"operation": operation["operation"],
                               "parameters": operation["parameters"], "step": step.name})
        record["plan"].append(step.as_record())

    provenance_path.write_text(json.dumps(anatomy.record(), indent=2), encoding="utf-8")
    record["delivered"].append(str(provenance_path))

    # One Blender for the whole objective, because that is what Blender requires: a second
    # process opens a fresh empty scene and the model built by the first would not be in it.
    # The plan still names the steps; this is the single delegation that carries them.
    result = agent.run(None, {"operations": [{"operation": item["operation"],
                                              "parameters": item["parameters"]}
                                             for item in operations],
                              "empty_scene": True, "blender": blender or ""})
    validate_output(BLENDER_MANIFEST, result)
    returned = result.output.get("steps", [])
    for index, step in enumerate(steps):
        first = sum(len(item.operations) for item in steps[:index])
        count = len(step.operations)
        entries = returned[first:first + count]
        ok = bool(entries) and all(entry.get("status") == "ok" for entry in entries)
        record["steps"].append({
            "step": step.name, "capability": step.capability, "agent": result.agent,
            "status": "completed" if ok else "failed", "ok": ok,
            "operations": [{"operation": entry.get("operation"),
                            "status": entry.get("status"),
                            "result": entry.get("result")} for entry in entries]})
        if not ok:
            record["status"] = "unavailable" if result.status == "unavailable" else "failed"
            record["stopped_at"] = step.name
            record["error"] = result.error or (entries[-1].get("error") if entries else "")
            record_path.write_text(json.dumps(record, indent=2, default=str), encoding="utf-8")
            record["delivered"].append(str(record_path))
            return record

    checked = record["steps"][1]["operations"][0]["result"]
    rendered = record["steps"][3]["operations"][0]["result"]
    saved = record["steps"][4]["operations"][0]["result"]
    record["validation"] = {
        "structures_checked": checked.get("structures_checked"),
        "structures_conforming": checked.get("structures_conforming"),
        "all_conform": checked.get("all_conform"),
        "validation_status": checked.get("validation_status"),
        "not_reached": list((checked.get("not_reached") or {}).keys()),
    }
    record["render"] = {"path": str(render_path), "exists": render_path.is_file(),
                        "pixels": rendered.get("pixels"),
                        "distinct_luminance": rendered.get("distinct_luminance"),
                        "non_background_fraction": rendered.get("non_background_fraction")}
    record["blend"] = {"path": str(blend_path), "exists": blend_path.is_file(),
                       "size": saved.get("size")}
    for path in (render_path, blend_path):
        if path.is_file():
            record["delivered"].append(str(path))
    record["delivered"].append(str(record_path))

    complete = (record["render"]["exists"] and record["blend"]["exists"]
                and bool(record["validation"].get("all_conform")))
    record["status"] = "delivered" if complete else "incomplete"
    if not complete:
        record["why_incomplete"] = [
            name for name, ok in (("render", record["render"]["exists"]),
                                  ("blend", record["blend"]["exists"]),
                                  ("validation", record["validation"].get("all_conform")))
            if not ok]
    record_path.write_text(json.dumps(record, indent=2, default=str), encoding="utf-8")
    return record
