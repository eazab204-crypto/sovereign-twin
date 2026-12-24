"""The critic: a render is judged against a written rubric, and the fix is chosen by code.

The point of this module is that the decision is here, not in whoever is watching. A cycle is:
produce a render through the bridge, measure it with `render.analyze`, compare the measurements
against `core/blender/render_rubric.json`, write down why each criterion passed or failed, and pick
the next fix from a table keyed by the criterion that failed. When the cycles run out the answer is
"failed", with the reasons attached - never a pass that was not measured.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

RUBRIC = Path(__file__).resolve().parents[2] / "blender" / "render_rubric.json"

#: The state a cycle can change. A fix is a change to one of these, and nothing else.
DEFAULT_STATE: Dict[str, Any] = {
    "light_scale": 1.0,
    "subdivision_levels": 0,
    "smooth_shading": False,
    "camera_fill": 0.75,
    "view": "anterior",
}

#: Which fix answers which failing criterion. A criterion with no entry cannot be fixed here,
#: and the cycle records that rather than guessing.
REMEDIES: Dict[str, str] = {
    "material_colour": "halve_lighting",
    "no_clipping": "halve_lighting",
    "subject_coverage": "adjust_framing",
    "smooth_surface": "subdivide_and_smooth",
    "no_stray_geometry": "not_available_here",
    "anatomy_readable": "not_available_here",
}


@dataclass
class Criterion:
    id: str
    question: str
    measure: str
    pass_when: str
    failure: str
    remedy: str = ""
    note: str = ""


@dataclass
class Cycle:
    number: int
    state: Dict[str, Any]
    operations: List[str] = field(default_factory=list)
    analysis: Dict[str, Any] = field(default_factory=dict)
    verdicts: List[Dict[str, Any]] = field(default_factory=list)
    passed: bool = False
    remedy: str = ""
    receipt: Dict[str, Any] = field(default_factory=dict)


def load_rubric(path: Optional[Path] = None) -> List[Criterion]:
    payload = json.loads(Path(path or RUBRIC).read_text(encoding="utf-8"))
    return [Criterion(**{key: value for key, value in item.items()
                         if key in Criterion.__dataclass_fields__})
            for item in payload["criteria"]]


def judge(analysis: Dict[str, Any], scene: Dict[str, Any],
          criteria: List[Criterion]) -> List[Dict[str, Any]]:
    """Every criterion, measured where it can be, and marked unchecked where it cannot.

    `scene` carries what the bridge reported: the object count, the polygon count, whether smooth
    shading ran. Nothing here reads an image; `analysis` is what `render.analyze` measured.
    """
    verdicts = []
    for criterion in criteria:
        measured: Any = None
        ok: Optional[bool] = None
        if criterion.id == "material_colour":
            measured = analysis.get("near_target_fraction_of_subject")
            ok = measured is not None and measured >= 0.25
        elif criterion.id == "no_clipping":
            measured = analysis.get("clipped_fraction")
            ok = measured is not None and measured <= 0.002
        elif criterion.id == "subject_coverage":
            measured = scene.get("frame_height_fraction")
            ok = measured is not None and 0.45 <= measured <= 0.92
        elif criterion.id == "no_stray_geometry":
            measured = {"mesh_objects": scene.get("mesh_objects"),
                        "background_fraction": analysis.get("background_fraction")}
            ok = (scene.get("mesh_objects") == 1
                  and (analysis.get("background_fraction") or 0.0) >= 0.30)
        elif criterion.id == "smooth_surface":
            measured = {"polygons": scene.get("polygons"),
                        "subdivision_levels": scene.get("subdivision_levels"),
                        "smooth_shading": scene.get("smooth_shading")}
            ok = bool(scene.get("smooth_shading")) and (scene.get("subdivision_levels") or 0) >= 1
        elif criterion.id == "anatomy_readable":
            measured = "not measured by code"
            ok = None            # deliberately unchecked: a vision model or a person decides
        verdicts.append({"id": criterion.id, "measured": measured, "passed": ok,
                         "reason": "" if ok else criterion.failure,
                         "remedy": REMEDIES.get(criterion.id, "not_available_here")})
    return verdicts


def next_state(state: Dict[str, Any], verdicts: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Every fix that a failing criterion has, applied in one pass.

    Applying only the first would spend one cycle per defect and run out of cycles with the others
    untouched; the criteria here do not interfere, so all the available fixes go in together and
    the record says which ones.
    """
    updated = dict(state)
    applied: List[str] = []
    unavailable: List[str] = []
    for verdict in verdicts:
        if verdict["passed"] is not False:
            continue
        remedy = verdict["remedy"]
        if remedy == "halve_lighting":
            updated["light_scale"] = round(max(0.05, updated["light_scale"] * 0.6), 4)
            applied.append("halve_lighting for %s" % verdict["id"])
        elif remedy == "adjust_framing":
            updated["camera_fill"] = round(max(0.45, min(0.90, updated["camera_fill"] - 0.15)), 3)
            applied.append("adjust_framing for %s" % verdict["id"])
        elif remedy == "subdivide_and_smooth":
            updated["subdivision_levels"] = min(2, (updated.get("subdivision_levels") or 0) + 1)
            updated["smooth_shading"] = True
            applied.append("subdivide_and_smooth for %s" % verdict["id"])
        else:
            unavailable.append("%s: %s" % (verdict["id"], remedy))
    updated["last_remedy"] = ("; ".join(applied) if applied else "none needed")
    if unavailable:
        updated["unresolved"] = unavailable
    return updated


def passed(verdicts: List[Dict[str, Any]]) -> bool:
    """A cycle passes only when every measurable criterion passed.

    The unmeasured one - whether the anatomy is readable - is never allowed to count as a pass,
    so a cycle that passes every measurement still reports `anatomy_readable: unchecked` and the
    outcome carries it forward as a caveat rather than a success.
    """
    return all(verdict["passed"] is True for verdict in verdicts
               if verdict["passed"] is not None)
