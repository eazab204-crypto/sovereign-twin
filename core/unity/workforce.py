"""The eight Unity specialist roles, each doing work rather than holding a name.

The brief names eight roles and says, in as many words, not to build empty agent classes
or decorative registries. So a role here is a function over the project: it reads what the
tree holds, and where the question needs a running Editor it asks the bridge, which means
the answer comes back with the provenance the rest of this package uses - inspected,
failed-to-inspect, inferred, or verified through Unity. A role that cannot settle a
question says so and names what is missing instead of filling the gap in.

Nothing here decides whether an action is allowed, and nothing here writes to a project.
The host owns permission, the bridge owns the Editor, and this module owns the judgement a
specialist adds on top of both.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from core.unity.provenance import (FAILED, INFERRED, VERIFIED, Fact, failed, inferred,
                                   inspected, verified)

#: How a role asks the Editor something. The demo passes the container's operation
#: runner; a test passes a fake. Absent means no Editor, which every role handles.
EditorCall = Callable[[str, Mapping[str, Any]], Any]


@dataclass(frozen=True)
class Role:
    """One specialist: what it is for, what it may ask for, and what it actually does."""

    role_id: str
    letter: str
    name: str
    mandate: str
    operations: Tuple[str, ...]
    examine: Callable[..., "RoleReport"]


@dataclass
class RoleReport:
    """What one role found, and what each finding is worth."""

    role_id: str
    name: str
    findings: List[Fact] = field(default_factory=list)
    #: The Editor operations this role asked for, in order, with their status.
    operations: List[Dict[str, Any]] = field(default_factory=list)

    def add(self, fact: Fact) -> None:
        self.findings.append(fact)

    @property
    def blocked(self) -> bool:
        """True when the role could not do its job at all, as opposed to finding nothing."""
        return bool(self.findings) and all(f.provenance == FAILED for f in self.findings)

    def verified(self) -> Tuple[Fact, ...]:
        return tuple(f for f in self.findings if f.provenance == VERIFIED)

    def as_dict(self) -> Dict[str, Any]:
        return {"role": self.role_id, "name": self.name,
                "blocked": self.blocked,
                "operations": self.operations,
                "findings": [f.as_dict() for f in self.findings]}


def _ask(report: RoleReport, editor: Optional[EditorCall], operation: str,
         parameters: Mapping[str, Any]) -> Optional[Mapping[str, Any]]:
    """Ask the Editor, and record that it was asked. None means no Editor to ask."""
    if editor is None:
        return None
    result = editor(operation, parameters)
    status = getattr(result, "status", None) or (result.get("status") if isinstance(result, dict)
                                                 else None)
    payload: Any = None
    operations = getattr(result, "operations", None)
    if operations:
        first = operations[0]
        payload = getattr(first, "result", None)
        if payload is None and isinstance(first, dict):
            payload = first.get("result")
    report.operations.append({"operation": operation, "status": status,
                              "parameters": dict(parameters)})
    return payload if status == "ok" else None


def _objects(project: Any, kind: str) -> Iterable[Tuple[str, Any]]:
    """Every object in every scene or prefab, with the file it came from."""
    models = project.scenes if kind == "scene" else project.prefabs
    for model in models:
        for obj in model.objects:
            yield model.path, obj


def _types(obj: Any) -> Tuple[str, ...]:
    return tuple(component.name for component in obj.components)


def _name(obj: Any) -> str:
    return str(obj.name.value) if getattr(obj.name, "known", False) else "(unnamed)"


# --- A. Unity Architect -------------------------------------------------------------

def unity_architect(project: Any, editor: Optional[EditorCall] = None) -> RoleReport:
    """The shape of the project: assemblies, what they reference, and who uses what."""
    report = RoleReport("unity.architect", "Unity Architect")
    assemblies = project.assemblies
    report.add(inspected([fact.value for fact in assemblies],
                         detail=f"{len(assemblies)} assembly definition(s) read from disk"))
    references: List[str] = []
    for fact in assemblies:
        value = fact.value if isinstance(fact.value, dict) else {}
        references.extend(value.get("references", []) or [])
    missing = [name for name in references
               if not any(name in str(fact.value) for fact in assemblies)
               and not name.startswith(("Unity.", "UnityEngine", "System"))]
    report.add(inspected(sorted(set(missing)),
                         detail="assembly references with no definition in this project"
                                if missing else "every project-local assembly reference resolves"))
    scenes = [model.path for model in project.scenes]
    report.add(inspected(scenes, detail="scenes the project holds"))
    used = {component.name for _, obj in _objects(project, "scene")
            for component in obj.components}
    report.add(inspected(sorted(used), detail="component types that scenes actually use"))
    return report


# --- B. Unity Developer -------------------------------------------------------------

def unity_developer(project: Any, editor: Optional[EditorCall] = None) -> RoleReport:
    """The scripts, and whether anything in the project runs them."""
    report = RoleReport("unity.developer", "Unity Developer")
    scripts = [fact.value for fact in project.scripts]
    paths = [value.get("path") if isinstance(value, dict) else str(value) for value in scripts]
    report.add(inspected(paths, detail=f"{len(paths)} C# script(s)"))
    classes = [value.get("classes", []) for value in scripts if isinstance(value, dict)]
    behaviours = sorted({name for group in classes for name in (group or [])})
    report.add(inspected(behaviours, detail="classes the scripts declare"))
    unused = []
    tests = []
    for path in paths:
        if not path:
            continue
        if "/Tests/" in str(path) or str(path).endswith("Tests.cs"):
            # A test class is run by the test framework, not placed on an object, so
            # "nothing references it" is what a correct test file looks like.
            tests.append(str(path))
            continue
        if not project.references_to(str(path)):
            unused.append(str(path))
    report.add(inspected(unused, detail="runtime scripts nothing in a scene or prefab "
                                        "references" if unused else
                                        "every runtime script is referenced somewhere"))
    report.add(inspected(tests, detail="test scripts, which the test framework runs instead "
                                       "of a scene referencing them"))
    return report


# --- C. Scene & Prefab Specialist ---------------------------------------------------

def scene_prefab_specialist(project: Any, editor: Optional[EditorCall] = None) -> RoleReport:
    """Hierarchies and prefab overrides, from the Editor when there is one."""
    report = RoleReport("unity.scene_prefab", "Scene & Prefab Specialist")
    for scene in project.scenes:
        payload = _ask(report, editor, "scene.inspect", {"scene": scene.path})
        if payload is not None:
            objects = payload.get("objects", [])
            report.add(verified([{"path": item.get("path"), "components":
                                  [c.get("type") for c in item.get("components", [])]}
                                 for item in objects],
                                detail=f"scene.inspect answered for {scene.path}"))
        else:
            report.add(inspected([{"name": _name(obj), "components": list(_types(obj))}
                                  for obj in scene.objects],
                                 detail=f"{scene.path} read from the serialized file; no "
                                        "Editor answered, so nothing here is Unity's own view"))
    for prefab in project.prefabs:
        payload = _ask(report, editor, "prefab.inspect", {"prefab": prefab.path})
        if payload is not None:
            report.add(verified(payload.get("objects", []),
                                detail=f"prefab.inspect answered for {prefab.path}"))
        else:
            overrides = [{"object": _name(obj), "components": list(_types(obj))}
                         for obj in prefab.objects]
            report.add(inspected(overrides,
                                 detail=f"{prefab.path} read from the serialized file; prefab "
                                        "overrides need the Editor to be sure of"))
    return report


# --- D. Physics & Simulation --------------------------------------------------------

def physics_specialist(project: Any, editor: Optional[EditorCall] = None) -> RoleReport:
    """Rigidbodies, colliders, and the combinations that cannot work."""
    report = RoleReport("unity.physics", "Physics & Simulation Specialist")
    bodies: List[Dict[str, Any]] = []
    problems: List[str] = []
    for kind in ("scene", "prefab"):
        for path, obj in _objects(project, kind):
            types = _types(obj)
            has_body = "Rigidbody" in types or "Rigidbody2D" in types
            colliders = [t for t in types if t.endswith("Collider") or t.endswith("Collider2D")]
            if not has_body and not colliders:
                continue
            bodies.append({"where": path, "object": _name(obj), "rigidbody": has_body,
                           "colliders": colliders})
            if has_body and not colliders:
                problems.append(f"{_name(obj)} in {path} has a Rigidbody and no Collider")
    report.add(inspected(bodies, detail=f"{len(bodies)} physics object(s) in the project"))
    report.add(inspected(problems, detail="physics configurations that cannot collide"
                                          if problems else "every Rigidbody has a Collider"))
    return report


# --- E. Animation -------------------------------------------------------------------

def animation_specialist(project: Any, editor: Optional[EditorCall] = None) -> RoleReport:
    """Animators, controllers, and controllers a component points at that are missing."""
    report = RoleReport("unity.animation", "Animation Specialist")
    animators: List[Dict[str, Any]] = []
    for kind in ("scene", "prefab"):
        for path, obj in _objects(project, kind):
            if "Animator" not in _types(obj):
                continue
            animators.append({"where": path, "object": _name(obj)})
    report.add(inspected(animators, detail=f"{len(animators)} Animator component(s)"))
    controllers = [path for path in project.guids.values() if path.endswith(".controller")]
    report.add(inspected(sorted(controllers), detail="animation controllers in the project"))
    unresolved = []
    for kind in ("scene", "prefab"):
        for path, obj in _objects(project, kind):
            for component in obj.components:
                for key, value in (component.properties or {}).items():
                    if "controller" not in str(key).lower():
                        continue
                    if isinstance(value, dict) and value.get("guid"):
                        if project.resolve(value["guid"]) is None:
                            unresolved.append(f"{_name(obj)} in {path} points at a controller "
                                              f"guid {value['guid']} that is not in the project")
    report.add(inspected(unresolved, detail="controllers referenced but not present"
                                            if unresolved else "no dangling controller reference"))
    return report


# --- F. UI & Interaction ------------------------------------------------------------

#: The types that make a scene interactive, and the API a script uses to read input.
UI_TYPES = ("Canvas", "CanvasScaler", "GraphicRaycaster", "EventSystem",
            "StandaloneInputModule", "InputSystemUIInputModule")
INPUT_CALLS = ("Input.GetAxis", "Input.GetKey", "Input.GetMouseButton", "Input.GetButton",
               "Input.GetTouch", "InputSystem", "InputAction")


def ui_specialist(project: Any, editor: Optional[EditorCall] = None) -> RoleReport:
    """Whether the project can show anything, and whether it listens for input."""
    report = RoleReport("unity.ui", "UI & Interaction Specialist")
    present: Dict[str, List[str]] = {}
    for kind in ("scene", "prefab"):
        for path, obj in _objects(project, kind):
            for component in _types(obj):
                if component in UI_TYPES:
                    present.setdefault(component, []).append(f"{path}:{_name(obj)}")
    report.add(inspected(present, detail="UI components and where they are"))
    missing = [name for name in ("Canvas", "EventSystem") if name not in present]
    report.add(inspected(missing, detail="a scene without these cannot take input"
                                         if missing else "the scene has a Canvas and an EventSystem"))
    calls = []
    for fact in project.scripts:
        value = fact.value if isinstance(fact.value, dict) else {}
        source = value.get("source") or ""
        for call in INPUT_CALLS:
            if call in source:
                calls.append({"script": value.get("path"), "call": call})
    report.add(inspected(calls, detail="input APIs the scripts call"))
    return report


# --- G. QA & Debugging --------------------------------------------------------------

def qa_specialist(project: Any, editor: Optional[EditorCall] = None) -> RoleReport:
    """The tests, run - or the reason they were not."""
    report = RoleReport("unity.qa", "Unity QA & Debugging Specialist")
    problems = project.all_problems()
    report.add(inspected([problem.as_dict() for problem in problems],
                         detail=f"{len(problems)} problem(s) the static read found"))
    test_scripts = [path for path in project.guids.values() if path.endswith("Tests.cs")]
    report.add(inspected(sorted(test_scripts), detail="test files the project holds"))
    payload = _ask(report, editor, "test.run", {})
    if payload is not None:
        report.add(verified(payload, detail="test.run answered by the Editor"))
    else:
        report.add(inferred({"ran": False},
                            detail="no Editor answered, so no Unity test has been run here; "
                                   "the missing dependency is a licensed Editor"))
    return report


# --- H. Technical Reviewer ----------------------------------------------------------

def technical_reviewer(project: Any, editor: Optional[EditorCall] = None) -> RoleReport:
    """References, conventions, and the things that break a project quietly."""
    report = RoleReport("unity.reviewer", "Unity Technical Reviewer")
    unresolved = []
    for kind in ("scene", "prefab"):
        for path, obj in _objects(project, kind):
            for component in obj.components:
                script = component.script
                if component.type_name == "MonoBehaviour" and (script is None or not script.known):
                    unresolved.append(f"{_name(obj)} in {path} has a MonoBehaviour whose script "
                                      "does not resolve")
    report.add(inspected(unresolved, detail="components pointing at a script the project lost"
                                            if unresolved else "every MonoBehaviour resolves"))
    conventions = []
    for fact in project.scripts:
        value = fact.value if isinstance(fact.value, dict) else {}
        path = str(value.get("path", ""))
        if path and not path.startswith("Assets/"):
            conventions.append(f"{path} is a script outside Assets/, which Unity does not import")
        if value.get("classes") and "MonoBehaviour" in str(value.get("base_types", "")):
            if Path(path).stem not in str(value.get("classes")):
                conventions.append(f"{path} declares {value.get('classes')} but is named "
                                   f"{Path(path).stem}, which Unity will not bind to a component")
    report.add(inspected(conventions, detail="Unity conventions this project breaks"
                                             if conventions else "no convention broken"))
    return report


#: The roster, in the order the brief lists it.
ROLES: Tuple[Role, ...] = (
    Role("unity.architect", "A", "Unity Architect",
         "reads the structure: assemblies, references, scenes, component vocabulary",
         ("project.info",), unity_architect),
    Role("unity.developer", "B", "Unity Developer",
         "reads the scripts and says which of them anything actually runs",
         ("project.info",), unity_developer),
    Role("unity.scene_prefab", "C", "Scene & Prefab Specialist",
         "reads hierarchies and prefab overrides, through the Editor when it is there",
         ("scene.inspect", "prefab.inspect"), scene_prefab_specialist),
    Role("unity.physics", "D", "Physics & Simulation Specialist",
         "finds the physics objects and the configurations that cannot work",
         ("scene.inspect",), physics_specialist),
    Role("unity.animation", "E", "Animation Specialist",
         "finds animators and controllers, including references to controllers that are gone",
         ("scene.inspect",), animation_specialist),
    Role("unity.ui", "F", "UI & Interaction Specialist",
         "says whether the project can show and receive input, and which APIs it uses",
         ("scene.inspect",), ui_specialist),
    Role("unity.qa", "G", "Unity QA & Debugging Specialist",
         "runs the tests, or names the dependency that stopped them",
         ("test.run",), qa_specialist),
    Role("unity.reviewer", "H", "Unity Technical Reviewer",
         "checks references and conventions before anything is called finished",
         ("scene.inspect", "prefab.inspect"), technical_reviewer),
)


def roster() -> Dict[str, Role]:
    return {role.role_id: role for role in ROLES}


def examine(role_id: str, project: Any, editor: Optional[EditorCall] = None) -> RoleReport:
    role = roster().get(role_id)
    if role is None:
        raise KeyError(f"no such role: {role_id}. The roster is {sorted(roster())}")
    return role.examine(project, editor)


def examine_all(project: Any, editor: Optional[EditorCall] = None) -> Dict[str, RoleReport]:
    return {role.role_id: role.examine(project, editor) for role in ROLES}
