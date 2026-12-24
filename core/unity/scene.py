"""What a scene or a prefab is made of, with the difference between read and worked out.

A scene file holds GameObjects (class 1), one Transform or RectTransform each (4 or 224),
and the components each GameObject lists. The hierarchy is not stored as a tree: every
Transform names its parent and its children by file id, so the tree in this module is
assembled from those references and is therefore reported as :data:`~core.unity.provenance.INFERRED`
when it is built by walking them, and :data:`~core.unity.provenance.INSPECTED` for the
references themselves.

A prefab instance in a scene (class 1001) holds no objects of its own: it names a source
prefab by guid and lists the properties it overrides. So the objects behind an instance
come from another file, and this module says so rather than pretending the instance's
GameObject is in the scene.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from core.unity.provenance import (Fact, failed, inferred, inspected)
from core.unity.serialized import Document, Reference, SerializedFile

#: How a guid is turned into a project-relative path, or None when nothing has it.
Resolver = Callable[[str], Optional[str]]

TRANSFORM_CLASSES = (4, 224)
GAMEOBJECT_CLASS = 1
PREFAB_INSTANCE_CLASS = 1001


@dataclass(frozen=True)
class Component:
    """One component on a GameObject, as the file describes it."""

    class_id: int
    type_name: str
    file_id: int
    #: For a MonoBehaviour, the script it runs, resolved through its guid.
    script: Optional[Fact] = None
    #: The serialized fields, as read. Strings, because that is what the file holds.
    properties: Mapping[str, Any] = field(default_factory=dict)

    @property
    def name(self) -> str:
        """The type, or the script's file name when the type is MonoBehaviour."""
        if self.type_name == "MonoBehaviour" and self.script is not None:
            if self.script.known and self.script.value:
                return str(self.script.value).rsplit("/", 1)[-1].rsplit(".", 1)[0]
            return "MonoBehaviour (unresolved script)"
        return self.type_name

    def as_dict(self) -> dict:
        out: Dict[str, Any] = {"type": self.type_name, "class_id": self.class_id,
                               "file_id": self.file_id}
        if self.script is not None:
            out["script"] = self.script.as_dict()
        return out


@dataclass
class GameObject:
    """One object, its components, and where it sits."""

    file_id: int
    name: Fact
    tag: Fact
    active: Fact
    #: Which file this object came from, and whether it is a scene object or a prefab's.
    origin: Fact
    components: List[Component] = field(default_factory=list)
    transform: Optional[Component] = None
    position: Optional[Fact] = None
    parent: Optional["GameObject"] = None
    children: List["GameObject"] = field(default_factory=list)

    @property
    def is_root(self) -> bool:
        return self.parent is None

    def component_types(self) -> Tuple[str, ...]:
        return tuple(component.type_name for component in self.components)

    def find(self, name: str) -> Optional["GameObject"]:
        """Depth-first by name, because a name is what a person has to hand."""
        if self.name.known and self.name.value == name:
            return self
        for child in self.children:
            found = child.find(name)
            if found is not None:
                return found
        return None

    def walk(self) -> List["GameObject"]:
        out = [self]
        for child in self.children:
            out.extend(child.walk())
        return out

    def as_dict(self) -> dict:
        return {
            "file_id": self.file_id,
            "name": self.name.as_dict(),
            "tag": self.tag.as_dict(),
            "active": self.active.as_dict(),
            "origin": self.origin.as_dict(),
            "components": [component.as_dict() for component in self.components],
            "position": self.position.as_dict() if self.position else None,
            "children": [child.as_dict() for child in self.children],
        }


@dataclass(frozen=True)
class Override:
    """One property a prefab instance changes on the thing it points at."""

    target_file_id: int
    target_guid: Optional[str]
    property_path: str
    value: Any

    def as_dict(self) -> dict:
        return {"target_file_id": self.target_file_id, "target_guid": self.target_guid,
                "property_path": self.property_path, "value": self.value}


@dataclass
class PrefabInstance:
    """A scene's (or a variant's) use of a prefab: a source, a parent and overrides."""

    file_id: int
    source: Fact
    parent_file_id: Optional[int]
    overrides: Tuple[Override, ...] = ()

    def overridden(self, property_path: str) -> Optional[Any]:
        for override in self.overrides:
            if override.property_path == property_path:
                return override.value
        return None

    def as_dict(self) -> dict:
        return {"file_id": self.file_id, "source": self.source.as_dict(),
                "parent_file_id": self.parent_file_id,
                "overrides": [override.as_dict() for override in self.overrides]}


@dataclass
class SceneModel:
    """One scene: its objects, its prefab instances, and what could not be read."""

    path: str
    objects: List[GameObject] = field(default_factory=list)
    prefab_instances: List[PrefabInstance] = field(default_factory=list)
    problems: List[Fact] = field(default_factory=list)
    #: Every class in the file, so a reader can see what was there and not modelled.
    classes: Tuple[str, ...] = ()

    @property
    def roots(self) -> List[GameObject]:
        return [obj for obj in self.objects if obj.is_root]

    def find(self, name: str) -> Optional[GameObject]:
        for root in self.roots:
            found = root.find(name)
            if found is not None:
                return found
        return None

    def hierarchy(self) -> List[str]:
        """The tree as indented lines: name, then the components it carries."""
        lines: List[str] = []

        def walk(obj: GameObject, depth: int) -> None:
            types = ", ".join(component.name for component in obj.components
                              if component.type_name not in ("Transform", "RectTransform"))
            lines.append(f"{'  ' * depth}{obj.name.value}" + (f" [{types}]" if types else ""))
            for child in obj.children:
                walk(child, depth + 1)

        for root in self.roots:
            walk(root, 0)
        for instance in self.prefab_instances:
            source = instance.source.value if instance.source.known else "<unresolved>"
            lines.append(f"{source} (prefab instance, {len(instance.overrides)} override(s))")
        return lines

    def as_dict(self) -> dict:
        return {"path": self.path, "classes": list(self.classes),
                "objects": [obj.as_dict() for obj in self.objects],
                "prefab_instances": [item.as_dict() for item in self.prefab_instances],
                "problems": [problem.as_dict() for problem in self.problems]}


@dataclass
class PrefabModel:
    """One prefab: its root, its objects, and the base it modifies when it is a variant."""

    path: str
    root: Optional[GameObject] = None
    objects: List[GameObject] = field(default_factory=list)
    variant_of: Optional[Fact] = None
    overrides: Tuple[Override, ...] = ()
    problems: List[Fact] = field(default_factory=list)
    classes: Tuple[str, ...] = ()

    @property
    def is_variant(self) -> bool:
        return self.variant_of is not None

    def hierarchy(self) -> List[str]:
        lines: List[str] = []
        if self.root is not None:
            def walk(obj: GameObject, depth: int) -> None:
                types = ", ".join(component.name for component in obj.components
                                  if component.type_name not in ("Transform", "RectTransform"))
                lines.append(f"{'  ' * depth}{obj.name.value}" + (f" [{types}]" if types else ""))
                for child in obj.children:
                    walk(child, depth + 1)
            walk(self.root, 0)
        if self.is_variant:
            base = self.variant_of.value if self.variant_of and self.variant_of.known else "<unresolved>"
            lines.append(f"variant of {base} ({len(self.overrides)} override(s))")
        return lines

    def as_dict(self) -> dict:
        return {"path": self.path, "classes": list(self.classes),
                "root": self.root.as_dict() if self.root else None,
                "variant_of": self.variant_of.as_dict() if self.variant_of else None,
                "overrides": [override.as_dict() for override in self.overrides],
                "problems": [problem.as_dict() for problem in self.problems]}


# ------------------------------------------------------------------------ building
def _component_from(document: Document, resolve: Resolver) -> Component:
    script: Optional[Fact] = None
    if document.type_name == "MonoBehaviour":
        reference = document.reference("m_Script")
        if reference is None or reference.is_null:
            script = failed("this MonoBehaviour names no script")
        elif reference.guid:
            path = resolve(reference.guid)
            script = (inspected(path, detail=f"resolved through guid {reference.guid}")
                      if path else failed(f"no asset in the project has guid {reference.guid}"))
        else:
            script = failed("the script reference carries no guid, so it cannot be resolved")
    properties = {key: value for key, value in document.body.items()
                  if not key.startswith("m_") and key not in ("speed",) or True}
    return Component(class_id=document.class_id, type_name=document.type_name,
                     file_id=document.file_id, script=script, properties=properties)


def _game_objects(serialized: SerializedFile, origin: str,
                  resolve: Resolver) -> Tuple[List[GameObject], List[Fact]]:
    problems: List[Fact] = []
    by_file_id: Dict[int, GameObject] = {}
    for document in serialized.of_class(GAMEOBJECT_CLASS):
        name = document.get("m_Name")
        obj = GameObject(
            file_id=document.file_id,
            name=(inspected(str(name)) if isinstance(name, str) and name
                  else failed("the GameObject has no m_Name")),
            tag=inspected(str(document.get("m_TagString", "Untagged"))),
            active=inspected(str(document.get("m_IsActive", "1")) == "1"),
            origin=inspected(origin),
        )
        for reference in document.references("m_Component"):
            target = serialized.by_file_id(reference.file_id)
            if target is None:
                problems.append(failed(f"GameObject {obj.file_id} lists component "
                                       f"{reference.file_id}, which is not in the file"))
                continue
            component = _component_from(target, resolve)
            obj.components.append(component)
            if component.class_id in TRANSFORM_CLASSES:
                obj.transform = component
                position = target.body.get("m_LocalPosition")
                if isinstance(position, dict):
                    obj.position = inspected(position)
        by_file_id[document.file_id] = obj

    # The tree: a Transform's m_Father names its parent, and m_Children names the rest.
    for file_id, obj in by_file_id.items():
        if obj.transform is None:
            problems.append(failed(f"GameObject {file_id} ({obj.name.value}) has no Transform, "
                                   "so it cannot be placed in the hierarchy"))
            continue
        transform = serialized.by_file_id(obj.transform.file_id)
        if transform is None:
            continue
        for reference in transform.references("m_Children"):
            child_transform = serialized.by_file_id(reference.file_id)
            if child_transform is None:
                problems.append(failed(f"Transform {transform.file_id} lists child "
                                       f"{reference.file_id}, which is not in the file"))
                continue
            owner = child_transform.reference("m_GameObject")
            child = by_file_id.get(owner.file_id) if owner else None
            if child is None:
                problems.append(failed(f"Transform {child_transform.file_id} names a "
                                       "GameObject that is not in the file"))
                continue
            if child.parent is not None:
                problems.append(failed(f"GameObject {child.file_id} is a child of two parents"))
                continue
            child.parent = obj
            obj.children.append(child)

    # A Transform names its parent as well as its children. When the two disagree the
    # file is inconsistent, and the tree built from m_Children is then a guess about
    # which side is right - so it is reported rather than silently preferred.
    for file_id, obj in by_file_id.items():
        transform = serialized.by_file_id(obj.transform.file_id) if obj.transform else None
        if transform is None:
            continue
        father = transform.reference("m_Father")
        if father is None or father.is_null:
            continue
        father_transform = serialized.by_file_id(father.file_id)
        if father_transform is None:
            problems.append(failed(f"Transform {transform.file_id} names parent "
                                   f"{father.file_id}, which is not in the file"))
            continue
        owner = father_transform.reference("m_GameObject")
        parent_obj = by_file_id.get(owner.file_id) if owner else None
        if parent_obj is None:
            continue
        if obj not in parent_obj.children:
            problems.append(failed(
                f"Transform {transform.file_id} names {parent_obj.name.value!r} as its parent, "
                f"but that Transform does not list it as a child"))
    return list(by_file_id.values()), problems


def _prefab_instances(serialized: SerializedFile, resolve: Resolver) -> List[PrefabInstance]:
    instances: List[PrefabInstance] = []
    for document in serialized.of_class(PREFAB_INSTANCE_CLASS):
        source = document.reference("m_SourcePrefab")
        if source is None or source.is_null or not source.guid:
            fact = failed("the prefab instance names no source prefab")
        else:
            path = resolve(source.guid)
            fact = (inspected(path, detail=f"resolved through guid {source.guid}")
                    if path else failed(f"no prefab in the project has guid {source.guid}"))
        modification = document.get("m_Modification") or {}
        parent_ref = modification.get("m_TransformParent") if isinstance(modification, dict) else None
        parent_file_id = parent_ref.file_id if isinstance(parent_ref, Reference) else None
        overrides: List[Override] = []
        for entry in (modification.get("m_Modifications") or []) if isinstance(modification, dict) else []:
            if not isinstance(entry, dict):
                continue
            target = entry.get("target")
            overrides.append(Override(
                target_file_id=target.file_id if isinstance(target, Reference) else 0,
                target_guid=target.guid if isinstance(target, Reference) else None,
                property_path=str(entry.get("propertyPath", "")),
                value=entry.get("value"),
            ))
        instances.append(PrefabInstance(file_id=document.file_id, source=fact,
                                        parent_file_id=parent_file_id,
                                        overrides=tuple(overrides)))
    return instances


def build_scene(serialized: SerializedFile, *, path: str,
                resolve: Resolver) -> SceneModel:
    """One scene file, read into objects, instances and problems."""
    model = SceneModel(path=path, classes=serialized.type_names)
    if not serialized.ok:
        model.problems.append(failed(serialized.error))
        return model
    objects, problems = _game_objects(serialized, f"scene:{path}", resolve)
    model.objects = objects
    model.problems.extend(problems)
    model.prefab_instances = _prefab_instances(serialized, resolve)
    for instance in model.prefab_instances:
        if instance.source.failed:
            model.problems.append(instance.source)
    return model


def build_prefab(serialized: SerializedFile, *, path: str,
                 resolve: Resolver) -> PrefabModel:
    """One prefab file: an ordinary prefab, or a variant that only lists overrides."""
    model = PrefabModel(path=path, classes=serialized.type_names)
    if not serialized.ok:
        model.problems.append(failed(serialized.error))
        return model
    objects, problems = _game_objects(serialized, f"prefab:{path}", resolve)
    model.objects = objects
    model.problems.extend(problems)
    roots = [obj for obj in objects if obj.is_root]
    model.root = roots[0] if len(roots) == 1 else None
    if len(roots) > 1:
        model.problems.append(failed(f"the prefab has {len(roots)} root objects"))
    instances = _prefab_instances(serialized, resolve)
    if instances:
        # A variant holds one PrefabInstance and no objects of its own.
        instance = instances[0]
        model.variant_of = instance.source
        model.overrides = instance.overrides
        if instance.source.failed:
            model.problems.append(instance.source)
        model.root = None
    return model
