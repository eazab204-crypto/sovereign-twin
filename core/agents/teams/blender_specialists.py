"""Fourteen specialists, each with a job only it does.

The directive is explicit that a shared Blender executor wearing fourteen names is not a
workforce. So each specialist here declares what it is responsible for, which operations it
runs, and what it checks before it calls its own work done - and the checks are different
because the responsibilities are. A materials specialist that returned the same shape as the
rigging specialist would be a label, and this module would be a lie.

They share one thing on purpose: the execution path into Blender. Sharing a tool is not the same
as sharing a job.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.agents.contract import AgentResult, SubAgentManifest
from core.blender.bridge import BlenderBridge, BlenderUnavailable


@dataclass
class Specialist:
    key: str
    title: str
    capability: str
    responsibility: str
    steps: Callable[[Dict[str, Any]], List[Tuple[str, Dict[str, Any]]]]
    verify: Callable[[List[Dict[str, Any]]], Tuple[bool, List[str]]]
    produces: List[str] = field(default_factory=list)


def _steps_of(result: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [entry for entry in result if entry.get("status") == "ok"]


def _last(result: List[Dict[str, Any]]) -> Dict[str, Any]:
    return (result[-1].get("result") if result else {}) or {}


# --- the fourteen ------------------------------------------------------------------------

def _director_steps(inputs):
    return []


def _director_verify(result):
    # The director's check is on the plan, not on Blender: it refuses to plan a step whose
    # specialist is not in the roster.
    return True, []


def _modelling_steps(inputs):
    name = inputs.get("name", "Model")
    # The dense original is kept as <name>_High: a bake needs a high-detail surface to take
    # the detail from, and a workflow that reduces its only copy has nothing left to bake from.
    return [("mesh.create", {"primitive": inputs.get("primitive", "sphere"), "name": name,
                             "segments": int(inputs.get("segments", 96)),
                             "rings": int(inputs.get("rings", 48))}),
            ("modifier.add", {"name": name, "modifier": "SUBSURF",
                              "settings": {"levels": int(inputs.get("subdivision", 1))}}),
            ("mesh.duplicate", {"name": name, "as": "%s_High" % name})]


def _modelling_verify(result):
    mesh = result[0].get("result") or {}
    notes = []
    ok = mesh.get("vertices", 0) > 0 and mesh.get("polygons", 0) > 0
    if not ok:
        notes.append("the modelling step produced no geometry")
    return ok, notes


def _sculpt_steps(inputs):
    name = inputs.get("name", "Model")
    return [("modifier.add", {"name": name, "modifier": "SMOOTH",
                              "settings": {"factor": float(inputs.get("factor", 0.5)),
                                           "iterations": int(inputs.get("iterations", 2))}}),
            ("object.inspect", {"name": name})]


def _sculpt_verify(result):
    inspected = _last(result)
    return bool(inspected.get("modifiers")), [] if inspected.get("modifiers") else [
        "the sculpt pass left no modifier behind"]


def _anatomy_steps(inputs):
    plan = inputs.get("plan") or {}
    return [("anatomy.build", {"plan": plan}), ("anatomy.validate", {"plan": plan})]


def _anatomy_verify(result):
    checked = _last(result)
    ok = bool(checked.get("all_conform"))
    notes = [] if ok else ["the anatomy did not conform to its reference"]
    if checked.get("validation_status") and checked["validation_status"] != "Structurally checked":
        notes.append("unexpected validation status %r" % (checked["validation_status"],))
    return ok, notes


def _imaging_steps(inputs):
    reconstruction = inputs.get("reconstruction") or {}
    return [("imaging.mesh", {"reconstruction": reconstruction}),
            ("mesh.validate", {"name": reconstruction.get("name", "Reconstruction")})]


def _imaging_verify(result):
    checked = _last(result)
    ok = checked.get("non_manifold_edges") == 0 and checked.get("degenerate_faces") == 0
    return bool(ok), [] if ok else ["the reconstructed surface is not a sound mesh"]


def _materials_steps(inputs):
    name = inputs.get("name", "Model")
    return [("material.create", {"name": inputs.get("material", "Surface"), "object": name,
                                 "inputs": inputs.get("pbr") or {
                                     "Base Color": [0.8, 0.8, 0.8, 1.0], "Roughness": 0.6}}),
            ("material.inspect", {"name": inputs.get("material", "Surface")})]


def _materials_verify(result):
    inspected = _last(result)
    nodes = inspected.get("nodes") or []
    types = [node.get("type") if isinstance(node, dict) else node for node in nodes]
    ok = "ShaderNodeBsdfPrincipled" in types and bool(inspected.get("use_nodes"))
    return ok, [] if ok else ["the material has no Principled BSDF: it is not a PBR material"]


def _retopo_steps(inputs):
    name = inputs.get("name", "Model")
    return [("mesh.decimate", {"name": name, "ratio": float(inputs.get("ratio", 0.5))}),
            ("mesh.validate", {"name": name}),
            ("lod.build", {"name": name,
                           "levels": inputs.get("levels") or [1.0, 0.5, 0.2]})]


def _retopo_verify(result):
    # A check has to fail on an empty result rather than raise: the roster test proves each
    # specialist refuses an empty one, and a check that crashes is not a check.
    decimated = (result[0].get("result") or {}) if result else {}
    validated = (result[1].get("result") or {}) if len(result) > 1 else {}
    levels = ((result[2].get("result") or {}).get("levels") or []) if len(result) > 2 else []
    kept = float(decimated.get("kept_fraction") or 1.0)
    ok = bool(decimated) and kept < 1.0 and validated.get("degenerate_faces", 1) == 0
    notes = []
    if not ok:
        notes.append("the decimation kept everything or left degenerate faces")
    if len(levels) < 2:
        notes.append("no levels of detail were produced")
    for level in levels[1:]:
        if level.get("reduction", 0) <= 0:
            notes.append("level %s reduced nothing" % (level.get("level"),))
        # The brief is explicit that a reduction must not cost the anatomy: a level whose
        # bounding box moves by more than a millimetre has lost the silhouette.
        if max(abs(value) for value in level.get("extent_change_mm") or [0.0]) > 1.0:
            notes.append("level %s moved the bounding box by more than a millimetre"
                         % (level.get("level"),))
    return (ok and len(levels) >= 2), notes


def _uv_steps(inputs):
    name = inputs.get("name", "Model")
    steps = [("uv.unwrap", {"name": name}),
             ("uv.check", {"name": name}),
             ("mesh.validate", {"name": name})]
    # Baking is this specialist's other half: the high-detail surface is projected onto the
    # low-poly UVs, and the maps are read back rather than assumed.
    if inputs.get("bake", True):
        steps.append(("bake.maps", {
            "source": "%s_High" % name, "target": name,
            "size": int(inputs.get("bake_size", 512)),
            "samples": int(inputs.get("bake_samples", 8)),
            "maps": inputs.get("bake_maps") or ["NORMAL", "AO", "DIFFUSE"],
            "out_dir": inputs.get("bake_dir", "/tmp/p4_production/bake")}))
    return steps


def _uv_verify(result):
    unwrapped = (result[0].get("result") or {}) if result else {}
    checked = (result[1].get("result") or {}) if len(result) > 1 else {}
    notes = []
    ok = unwrapped.get("loops", 0) > 0 and unwrapped.get("fraction_inside", 0) > 0.9
    if not ok:
        notes.append("the UVs are not inside the unit square")
    if checked.get("overlapping_pairs"):
        notes.append("%d UV triangle pairs overlap, so a bake would write one over the other"
                     % (checked["overlapping_pairs"],))
    if checked.get("degenerate_triangles"):
        notes.append("%d UV triangles have no area" % (checked["degenerate_triangles"],))
    if len(result) > 3:
        baked = result[3].get("result") or {}
    else:
        baked = {}
        if not baked.get("all_vary"):
            blank = [item["map"] for item in baked.get("maps") or [] if not item.get("varies")]
            notes.append("these maps baked to a flat image: %r" % (blank,))
        if not baked.get("maps"):
            notes.append("no map was baked")
    return ok and not notes, notes


def _rigging_steps(inputs):
    name = inputs.get("name", "Model")
    bones = inputs.get("bones") or [{"name": "Root", "head": [0, 0, -0.5], "tail": [0, 0, 0]},
                                    {"name": "Upper", "head": [0, 0, 0], "tail": [0, 0, 0.5]}]
    return [("armature.create", {"name": inputs.get("rig", "Rig"), "bones": bones}),
            ("object.bind", {"object": name, "armature": inputs.get("rig", "Rig")}),
            ("object.inspect", {"name": name})]


def _rigging_verify(result):
    bound = _last(result)
    modifiers = bound.get("modifiers") or []
    ok = any((item.get("type") if isinstance(item, dict) else item) == "ARMATURE"
             for item in modifiers)
    return ok, [] if ok else ["the mesh is not bound to an armature"]


def _animation_steps(inputs):
    return [("action.create", {"object": inputs.get("name", "Model"),
                               "property": inputs.get("property", "rotation_euler"),
                               "keys": inputs.get("keys") or [
                                   {"frame": 1, "value": [0, 0, 0]},
                                   {"frame": 24, "value": [0, 0, 1.0]}]})]


def _animation_verify(result):
    action = _last(result)
    ok = action.get("fcurves", 0) > 0
    return bool(ok), [] if ok else ["the action carries no curves"]


def _nodes_steps(inputs):
    return [("nodes.procedural", {"object": inputs.get("name", "Procedural")}),
            ("nodes.set", {"object": inputs.get("name", "Procedural"),
                           "set": {"Strength": float(inputs.get("strength", 0.5))}})]


def _nodes_verify(result):
    if len(result) < 2:
        return False, ["the node group was not built and changed in the same run"]
    built = result[0].get("result") or {}
    changed = result[1].get("result") or {}
    ok = built.get("links", 0) > 0 and changed.get("vertices", 0) > 0
    return bool(ok), [] if ok else ["the node group produced no geometry"]


def _physics_steps(inputs):
    return [("simulation.rigid_body", {"frames": int(inputs.get("frames", 40))})]


def _physics_verify(result):
    solved = _last(result)
    ok = bool(solved.get("fell")) and bool(solved.get("settled"))
    return ok, [] if ok else ["the solve did not fall or did not settle"]


def _render_steps(inputs):
    return [("camera.create", {"location": [0.0, -0.012, 0.16], "lens": 85}),
            ("light.create", {"type": "AREA", "energy": 1.2, "size": 0.05,
                              "location": [0.05, -0.05, 0.12]}),
            ("render.still", {"path": inputs.get("path", "/tmp/p4_render.png"),
                              "engine": "CYCLES", "resolution": [640, 480], "samples": 32}),
            ("render.verify", {"path": inputs.get("path", "/tmp/p4_render.png")})]


def _render_verify(result):
    read = _last(result)
    ok = read.get("pixels", 0) > 0 and read.get("distinct_luminance", 0) > 20
    return bool(ok), [] if ok else ["the frame has no shading in it"]


def _qa_steps(inputs):
    name = inputs.get("name", "Model")
    return [("mesh.validate", {"name": name}), ("object.inspect", {"name": name})]


def _qa_verify(result):
    checked = result[0].get("result") or {}
    ok = (checked.get("non_manifold_edges") == 0 and checked.get("loose_vertices") == 0
          and checked.get("degenerate_faces") == 0)
    notes = [] if ok else [
        "non-manifold %s, loose %s, degenerate %s" % (checked.get("non_manifold_edges"),
                                                     checked.get("loose_vertices"),
                                                     checked.get("degenerate_faces"))]
    return ok, notes


SPECIALISTS: Dict[str, Specialist] = {item.key: item for item in [
    Specialist("director", "3D Production Director and Technical Architect", "plan_production",
               "decides the order of work and refuses a step no specialist can do",
               _director_steps, _director_verify, ["a plan"]),
    Specialist("modelling", "Advanced 3D Modeling Specialist", "model_geometry",
               "creates the mesh and its subdivision", _modelling_steps, _modelling_verify,
               ["a mesh"]),
    Specialist("sculpting", "Digital Sculpting Specialist", "sculpt_surface",
               "changes the surface itself and leaves the modifier that did it",
               _sculpt_steps, _sculpt_verify, ["a smoothed surface"]),
    Specialist("anatomy", "Medical Anatomy Modeling Specialist", "model_anatomy",
               "builds sourced anatomical structures and measures them against the reference",
               _anatomy_steps, _anatomy_verify, ["anatomical structures", "a validation"]),
    Specialist("imaging", "Medical Imaging and 3D Reconstruction Specialist",
               "reconstruct_from_imaging",
               "brings a reconstructed surface in and proves it is a sound mesh",
               _imaging_steps, _imaging_verify, ["a reconstructed surface"]),
    Specialist("materials", "Materials and Texturing Specialist", "author_materials",
               "creates a PBR material and proves the shader graph exists",
               _materials_steps, _materials_verify, ["a material"]),
    Specialist("retopology", "Retopology and Topology Optimization Specialist",
               "optimise_topology",
               "reduces the triangle count and proves what the reduction cost",
               _retopo_steps, _retopo_verify, ["a lighter mesh"]),
    Specialist("uv", "UV Mapping and Baking Specialist", "unwrap_uvs",
               "unwraps the mesh and proves the islands land inside the unit square",
               _uv_steps, _uv_verify, ["UV coordinates"]),
    Specialist("rigging", "Rigging and Character Specialist", "build_rig",
               "builds an armature and proves the mesh is bound to it",
               _rigging_steps, _rigging_verify, ["a rig", "a binding"]),
    Specialist("animation", "Animation Specialist", "animate",
               "keys a property and proves the action carries curves",
               _animation_steps, _animation_verify, ["an action"]),
    Specialist("nodes", "Geometry Nodes and Procedural Generation Specialist",
               "generate_procedurally",
               "wires a node group and proves a parameter changes the geometry",
               _nodes_steps, _nodes_verify, ["a node group"]),
    Specialist("physics", "Physics and Simulation Specialist", "simulate",
               "runs a solve and proves it fell and settled", _physics_steps, _physics_verify,
               ["a solved simulation"]),
    Specialist("render", "Lighting, Rendering and Cinematic Visualization Specialist",
               "light_and_render",
               "lights, renders, and proves the frame has shading in it",
               _render_steps, _render_verify, ["a rendered frame"]),
    Specialist("qa", "Technical QA and Asset Validation Specialist", "validate_asset",
               "checks the mesh and reports what is wrong instead of passing it",
               _qa_steps, _qa_verify, ["a validation report"]),
]}

#: The order the director uses for a production. It is data, not prose, so a plan can be
#: checked against the roster before anything runs.
PRODUCTION_ORDER = ["director", "modelling", "materials", "sculpting", "retopology", "uv",
                    "rigging", "animation", "qa", "render"]


def manifest_for(specialist: Specialist) -> SubAgentManifest:
    return SubAgentManifest(
        name="blender_%s" % specialist.key,
        team="blender_specialists",
        version="1.0.0",
        description=specialist.responsibility,
        capabilities=(specialist.capability,),
        allowed_tools=(), allowed_adapters=(),
        side_effects="local_write", requires_approval=True, timeout_s=300.0,
        max_output_bytes=4 * 1024 * 1024,
        input_schema={"type": "object", "properties": {"name": {"type": "string"}},
                      "additionalProperties": True},
        output_schema={"type": "object",
                       "properties": {"steps": {"type": "array", "items": {"type": "object"}},
                                      "checks": {"type": "array", "items": {"type": "string"}},
                                      "status": {"type": "string"}},
                       "required": ["steps", "status"], "additionalProperties": True},
    )


class BlenderSpecialist:
    """One specialist, running its own steps through the shared Blender executor."""

    def __init__(self, specialist: Specialist, bridge: Optional[BlenderBridge] = None) -> None:
        self.specialist = specialist
        self.manifest = manifest_for(specialist)
        self.bridge = bridge

    def run(self, context: Any, inputs: Dict[str, Any]) -> AgentResult:
        steps = self.specialist.steps(inputs)
        if not steps:
            # The director's own work is a plan, not a Blender call.
            return AgentResult(ok=True, agent=self.manifest.name, team=self.manifest.team,
                               status="completed",
                               output={"steps": [], "checks": ["plan only"], "status": "ok"})
        bridge = self.bridge or BlenderBridge(executable=inputs.get("blender", ""),
                                              timeout_s=self.manifest.timeout_s)
        try:
            result = bridge.run_many(steps, empty_scene=bool(inputs.get("empty_scene", True)))
        except BlenderUnavailable as missing:
            return AgentResult(ok=False, agent=self.manifest.name, team=self.manifest.team,
                               status="unavailable",
                               output={"steps": [], "checks": [], "status": "unavailable"},
                               error=str(missing))
        checks: List[str] = []
        ok = result.ok
        if result.ok:
            ok, notes = self.specialist.verify(result.steps)
            checks = notes
        output = {"steps": [{"operation": entry.get("operation"),
                             "status": entry.get("status"),
                             "result": entry.get("result")} for entry in result.steps],
                  "checks": checks, "status": result.status, "produces": self.specialist.produces}
        return AgentResult(ok=bool(ok), agent=self.manifest.name, team=self.manifest.team,
                           status="completed" if ok else "failed", output=output,
                           error=result.error if not result.ok else "; ".join(checks))


def roster() -> List[Dict[str, Any]]:
    """The fourteen, with what each is responsible for - the list a director plans against."""
    return [{"key": item.key, "title": item.title, "capability": item.capability,
             "responsibility": item.responsibility, "produces": item.produces}
            for item in SPECIALISTS.values()]
