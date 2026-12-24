"""A Unity project, inspected once and reported with what each fact is worth.

The entry point is :func:`inspect_project`: it reads ``ProjectSettings/ProjectVersion.txt``,
``Packages/manifest.json``, the ``.meta`` files that hold every guid, the C# scripts and
assembly definitions, and every scene and prefab, and it returns one model. Nothing in
this module runs Unity. A fact that a running Editor would settle is left unverified, and
the model says which ones those are rather than filling them in.

A project that is not a Unity project is refused as a caller error, not reported as a
project full of failures: :class:`NotAUnityProject` names what is missing.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from core.unity.provenance import Fact, failed, inspected
from core.unity.scene import PrefabModel, SceneModel, build_prefab, build_scene
from core.unity.serialized import guid_from_meta, parse_file

#: Files a Unity project always has, and the one that says which Editor made it.
ASSETS = "Assets"
PROJECT_SETTINGS = "ProjectSettings"
PROJECT_VERSION = "ProjectSettings/ProjectVersion.txt"
PACKAGES_MANIFEST = "Packages/manifest.json"

#: Directories never worth walking: Unity's own caches, and ours.
SKIP_DIRS = {".git", "Library", "Temp", "Obj", "obj", "Logs", "Build", "Builds",
             "__pycache__", "node_modules", ".vs", ".idea"}


class NotAUnityProject(ValueError):
    """The root is not a Unity project. The message says which marker is missing."""


@dataclass
class UnityProject:
    """One project, as far as it can be read without an Editor."""

    root: Path
    editor_version: Fact
    packages: Fact
    scripts: Tuple[Fact, ...] = ()
    assemblies: Tuple[Fact, ...] = ()
    scenes: Tuple[SceneModel, ...] = ()
    prefabs: Tuple[PrefabModel, ...] = ()
    #: guid -> project-relative asset path, from every ``.meta`` in the tree.
    guids: Mapping[str, str] = field(default_factory=dict)
    problems: Tuple[Fact, ...] = ()

    def resolve(self, guid: str) -> Optional[str]:
        """The asset a guid names, or None when nothing in the project has it."""
        return self.guids.get(str(guid).lower())

    def scene(self, name: str) -> Optional[SceneModel]:
        for scene in self.scenes:
            if scene.path.endswith(name) or Path(scene.path).stem == name:
                return scene
        return None

    def prefab(self, name: str) -> Optional[PrefabModel]:
        for prefab in self.prefabs:
            if prefab.path.endswith(name) or Path(prefab.path).stem == name:
                return prefab
        return None

    def script(self, name: str) -> Optional[Fact]:
        for fact in self.scripts:
            path = fact.value.get("path") if isinstance(fact.value, dict) else fact.value
            if path and Path(str(path)).name == name:
                return fact
        return None

    def references_to(self, asset_path: str) -> Tuple[Fact, ...]:
        """Every component whose script resolves to ``asset_path``, and where it sits.

        This is the question a reviewer actually asks - who uses this script - and it is
        answered from the files: each component's script reference was resolved through
        its guid, so a match is a reference the project really holds.
        """
        found: List[Fact] = []
        for scene in self.scenes:
            for obj in scene.objects:
                for component in obj.components:
                    if component.script is not None and component.script.known \
                            and component.script.value == asset_path:
                        found.append(inspected(
                            {"scene": scene.path, "object": obj.name.value,
                             "component": component.name},
                            detail=f"the script reference on {obj.name.value} resolves here"))
        for prefab in self.prefabs:
            for obj in prefab.objects:
                for component in obj.components:
                    if component.script is not None and component.script.known \
                            and component.script.value == asset_path:
                        found.append(inspected(
                            {"prefab": prefab.path, "object": obj.name.value,
                             "component": component.name},
                            detail=f"the script reference on {obj.name.value} resolves here"))
        return tuple(found)

    def all_problems(self) -> Tuple[Fact, ...]:
        problems: List[Fact] = list(self.problems)
        for scene in self.scenes:
            problems.extend(scene.problems)
        for prefab in self.prefabs:
            problems.extend(prefab.problems)
        return tuple(problems)

    def summary(self) -> Dict[str, Any]:
        """The numbers a report quotes, and the provenance of the two that matter."""
        return {
            "root": str(self.root),
            "editor_version": self.editor_version.as_dict(),
            "packages": (self.packages.value if self.packages.known else None),
            "packages_provenance": self.packages.provenance,
            "scenes": [{"path": scene.path, "objects": len(scene.objects),
                        "prefab_instances": len(scene.prefab_instances),
                        "problems": len(scene.problems)} for scene in self.scenes],
            "prefabs": [{"path": prefab.path, "objects": len(prefab.objects),
                         "variant_of": (prefab.variant_of.value if prefab.variant_of
                                        and prefab.variant_of.known else None),
                         "problems": len(prefab.problems)} for prefab in self.prefabs],
            "scripts": len(self.scripts),
            "assemblies": len(self.assemblies),
            "guids": len(self.guids),
            "problems": [problem.as_dict() for problem in self.all_problems()],
        }

    def as_dict(self) -> Dict[str, Any]:
        return {
            "summary": self.summary(),
            "scripts": [fact.as_dict() for fact in self.scripts],
            "assemblies": [fact.as_dict() for fact in self.assemblies],
            "scenes": [scene.as_dict() for scene in self.scenes],
            "prefabs": [prefab.as_dict() for prefab in self.prefabs],
        }


def _walk(root: Path) -> Iterable[Path]:
    """Every file under ``root``, never descending into the directories Unity caches in.

    The skip list is matched against the path *inside* the project. Matching it against
    the whole absolute path looks equivalent and is not: a project that happens to sit
    under a directory called ``Temp`` - which is exactly where a test puts a temporary
    copy on Windows - would then be skipped entirely and reported as empty.
    """
    root = Path(root)
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            entries = sorted(current.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.name in SKIP_DIRS:
                continue
            if entry.is_dir():
                stack.append(entry)
            elif entry.is_file():
                yield entry


def read_editor_version(root: Path) -> Fact:
    """The Editor version from ProjectVersion.txt, or a failure naming the file."""
    path = root / PROJECT_VERSION
    if not path.is_file():
        return failed(f"{PROJECT_VERSION} is missing, so the Editor version is unknown")
    text = path.read_text(encoding="utf-8", errors="replace")
    for line in text.splitlines():
        if line.strip().startswith("m_EditorVersion:"):
            version = line.split(":", 1)[1].strip()
            if version:
                return inspected(version, detail=f"read from {PROJECT_VERSION}")
    return failed(f"{PROJECT_VERSION} holds no m_EditorVersion line")


def read_packages(root: Path) -> Fact:
    """The declared packages, as a mapping name -> version."""
    path = root / PACKAGES_MANIFEST
    if not path.is_file():
        return failed(f"{PACKAGES_MANIFEST} is missing, so the packages are unknown")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return failed(f"{PACKAGES_MANIFEST} could not be read: {exc}")
    dependencies = data.get("dependencies")
    if not isinstance(dependencies, dict):
        return failed(f"{PACKAGES_MANIFEST} holds no dependencies map")
    return inspected({str(name): str(version) for name, version in dependencies.items()},
                     detail=f"read from {PACKAGES_MANIFEST}")


def read_guids(root: Path) -> Tuple[Dict[str, str], List[Fact]]:
    """Every guid in the project, and the meta files that hold none."""
    guids: Dict[str, str] = {}
    problems: List[Fact] = []
    for path in _walk(root):
        if path.suffix != ".meta":
            continue
        asset = path.with_suffix("")
        try:
            relative = asset.relative_to(root).as_posix()
        except ValueError:
            continue
        guid = guid_from_meta(path)
        if guid is None:
            problems.append(failed(f"{relative}.meta holds no guid"))
            continue
        guids[guid] = relative
    return guids, problems


def _read_assembly(path: Path, root: Path) -> Fact:
    relative = path.relative_to(root).as_posix()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return failed(f"{relative} could not be read: {exc}")
    name = data.get("name")
    if not isinstance(name, str) or not name:
        return failed(f"{relative} names no assembly")
    return inspected({
        "path": relative,
        "name": name,
        "references": tuple(str(item) for item in data.get("references") or ()),
        "include_platforms": tuple(str(item) for item in data.get("includePlatforms") or ()),
        "define_constraints": tuple(str(item) for item in data.get("defineConstraints") or ()),
    }, detail=f"read from {relative}")


def inspect_project(root: Any) -> UnityProject:
    """Read one Unity project. Static: no Editor is started and nothing is written."""
    root = Path(root)
    if not (root / ASSETS).is_dir():
        raise NotAUnityProject(f"{root} has no {ASSETS}/ directory")
    if not (root / PROJECT_SETTINGS).is_dir():
        raise NotAUnityProject(f"{root} has no {PROJECT_SETTINGS}/ directory")

    guids, guid_problems = read_guids(root)

    def resolve(guid: str) -> Optional[str]:
        return guids.get(str(guid).lower())

    scripts: List[Fact] = []
    assemblies: List[Fact] = []
    scenes: List[SceneModel] = []
    prefabs: List[PrefabModel] = []
    for path in _walk(root / ASSETS):
        relative = path.relative_to(root).as_posix()
        if path.suffix == ".cs":
            guid = guid_from_meta(path.with_suffix(path.suffix + ".meta"))
            scripts.append(inspected({
                "path": relative,
                "guid": guid,
                "editor_script": "/Editor/" in f"/{relative}",
                "lines": len(path.read_text(encoding="utf-8", errors="replace").splitlines()),
            }, detail=f"read from {relative}"))
        elif path.suffix == ".asmdef":
            assemblies.append(_read_assembly(path, root))
        elif path.suffix == ".unity":
            scenes.append(build_scene(parse_file(path), path=relative, resolve=resolve))
        elif path.suffix == ".prefab":
            prefabs.append(build_prefab(parse_file(path), path=relative, resolve=resolve))

    project = UnityProject(
        root=root,
        editor_version=read_editor_version(root),
        packages=read_packages(root),
        scripts=tuple(scripts),
        assemblies=tuple(assemblies),
        scenes=tuple(scenes),
        prefabs=tuple(prefabs),
        guids=guids,
        problems=tuple(guid_problems),
    )
    return project
