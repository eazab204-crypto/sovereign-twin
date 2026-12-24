"""Unity's serialized files, read for what they actually are.

A ``.unity`` scene and a ``.prefab`` are YAML 1.1 with a tag per document, one document
per object, and two identifiers that matter: the class id in the tag (``!u!114``) and the
local file id after the ampersand (``&11400001``). References between objects are written
as ``{fileID: 11400001}`` within a file and ``{fileID: 11500000, guid: ..., type: 3}``
across files, where the guid is the one in the target's ``.meta`` file.

This module parses that shape and nothing more: it does not know what a Rigidbody is, and
it does not decide whether a reference resolves. It hands back documents, values and
references; :mod:`core.unity.project` and :mod:`core.unity.scene` decide what they mean.

A file that does not parse is not repaired or guessed at: the caller gets the reason and
records it as a failed fact.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

#: The class ids that carry meaning for the roles in this phase. A document whose id is
#: not here still parses; it is reported by its number rather than by a name.
CLASS_NAMES: Dict[int, str] = {
    1: "GameObject",
    4: "Transform",
    20: "Camera",
    21: "Material",
    23: "MeshRenderer",
    33: "MeshFilter",
    54: "Rigidbody",
    64: "MeshCollider",
    65: "BoxCollider",
    95: "Animator",
    104: "RenderSettings",
    108: "Light",
    114: "MonoBehaviour",
    135: "SphereCollider",
    136: "CapsuleCollider",
    137: "SkinnedMeshRenderer",
    143: "CharacterController",
    157: "LightmapSettings",
    196: "NavMeshSettings",
    210: "Terrain",
    222: "CanvasRenderer",
    223: "Canvas",
    224: "RectTransform",
    225: "CanvasGroup",
    1001: "PrefabInstance",
    1660057539: "SceneRoots",
}

#: The document header: ``--- !u!114 &11400001`` and, on some documents, ``stripped``.
_HEADER = re.compile(r"^--- !u!(?P<class_id>\d+) &(?P<file_id>-?\d+)(?P<stripped>\s+stripped)?\s*$")
#: A cross-file reference, and the same-file one. Kept separate because only the first
#: one carries a guid that can fail to resolve.
_REF = re.compile(r"\{fileID:\s*(?P<file_id>-?\d+)(?:,\s*guid:\s*(?P<guid>[0-9a-fA-F]{32}))?"
                  r"(?:,\s*type:\s*(?P<type>\d+))?\}")


class SerializedError(ValueError):
    """The file is not the shape Unity writes. The message says which line."""


@dataclass(frozen=True)
class Reference:
    """A ``{fileID: ..., guid: ...}`` pointing at another object or another file."""

    file_id: int
    guid: Optional[str] = None
    type: Optional[int] = None

    @property
    def is_null(self) -> bool:
        return self.file_id == 0 and not self.guid

    @property
    def is_foreign(self) -> bool:
        """True when the target lives in another file, named by its guid."""
        return bool(self.guid)

    def as_dict(self) -> dict:
        out: Dict[str, Any] = {"fileID": self.file_id}
        if self.guid:
            out["guid"] = self.guid
        if self.type is not None:
            out["type"] = self.type
        return out


@dataclass
class Document:
    """One object in a serialized file."""

    class_id: int
    file_id: int
    type_name: str
    body: Dict[str, Any]
    stripped: bool = False
    #: Which ``m_*`` key the body was under, for the objects that use one.
    extra: Dict[str, Any] = field(default_factory=dict)

    def get(self, key: str, default: Any = None) -> Any:
        return self.body.get(key, default)

    def reference(self, key: str) -> Optional[Reference]:
        """The value at ``key`` if it is a reference, else None."""
        return as_reference(self.body.get(key))

    def references(self, key: str) -> Tuple[Reference, ...]:
        """The value at ``key`` as a tuple of references, for the list-shaped ones."""
        value = self.body.get(key)
        if isinstance(value, list):
            return tuple(r for r in (as_reference(item) for item in value) if r is not None)
        one = as_reference(value)
        return (one,) if one is not None else ()


@dataclass
class SerializedFile:
    """Every document in one file, in file order, plus the parse failure if any."""

    path: Path
    documents: List[Document] = field(default_factory=list)
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error

    def of_class(self, class_id: int) -> List[Document]:
        return [doc for doc in self.documents if doc.class_id == class_id]

    def by_file_id(self, file_id: int) -> Optional[Document]:
        for doc in self.documents:
            if doc.file_id == file_id:
                return doc
        return None

    @property
    def type_names(self) -> Tuple[str, ...]:
        seen: List[str] = []
        for doc in self.documents:
            if doc.type_name not in seen:
                seen.append(doc.type_name)
        return tuple(seen)


def parse_reference(text: str) -> Optional[Reference]:
    """Parse ``{fileID: 1, guid: ab.., type: 3}``; None when the text is not one."""
    if not isinstance(text, str):
        return None
    match = _REF.fullmatch(text.strip())
    if not match:
        return None
    guid = match.group("guid")
    kind = match.group("type")
    return Reference(file_id=int(match.group("file_id")),
                     guid=guid.lower() if guid else None,
                     type=int(kind) if kind else None)


def as_reference(value: Any) -> Optional[Reference]:
    """A Reference from a value the parser produced: a string, or already a Reference.

    Two shapes are unwrapped rather than rejected, because Unity writes both: a list
    entry of the form ``- component: {fileID: 4}`` (a map whose single key names what
    the reference is) and a plain ``{fileID: 4}``.
    """
    if isinstance(value, Reference):
        return value
    if isinstance(value, dict):
        if "fileID" in value:
            guid = value.get("guid")
            return Reference(file_id=int(value["fileID"]),
                             guid=str(guid).lower() if guid else None,
                             type=value.get("type"))
        if len(value) == 1:
            only = next(iter(value.values()))
            if isinstance(only, (Reference, dict, str)):
                unwrapped = as_reference(only)
                if unwrapped is not None:
                    return unwrapped
    if isinstance(value, str):
        return parse_reference(value)
    return None


# --------------------------------------------------------------------------- parsing
def parse_file(path: Path) -> SerializedFile:
    """Read one serialized file. A failure is recorded, never raised."""
    result = SerializedFile(path=Path(path))
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        result.error = f"{path} could not be read: {exc}"
        return result
    try:
        result.documents = list(parse_text(text))
    except SerializedError as exc:
        result.documents = []
        result.error = f"{path}: {exc}"
    return result


def parse_text(text: str) -> Iterator[Document]:
    """Every document in a serialized file's text."""
    lines = text.splitlines()
    if not lines or not lines[0].startswith("%YAML"):
        raise SerializedError("the file does not start with a %YAML header")
    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            index += 1
            continue
        if line.startswith("%"):
            index += 1
            continue
        match = _HEADER.match(line.rstrip())
        if not match:
            raise SerializedError(f"line {index + 1} is not a document header: {line[:60]!r}")
        header = (int(match.group("class_id")), int(match.group("file_id")),
                  bool(match.group("stripped")))
        index += 1
        block: List[str] = []
        while index < len(lines) and not _HEADER.match(lines[index].rstrip()):
            block.append(lines[index])
            index += 1
        class_id, file_id, stripped = header
        body, type_name = _parse_document_body(block, class_id, index)
        yield Document(class_id=class_id, file_id=file_id, type_name=type_name,
                       body=body, stripped=stripped)


def _parse_document_body(lines: List[str], class_id: int,
                         line_number: int) -> Tuple[Dict[str, Any], str]:
    meaningful = [line for line in lines if line.strip()]
    if not meaningful:
        raise SerializedError(f"the document ending near line {line_number} is empty")
    first = meaningful[0]
    if first.startswith(" ") or not first.rstrip().endswith(":"):
        raise SerializedError(f"line {line_number}: the first key of the document is not a map")
    type_name = first.split(":", 1)[0].strip() or CLASS_NAMES.get(class_id, f"Class{class_id}")
    tokens = _tokenise(meaningful)
    value, _ = _parse_block(tokens, 0, 0)
    if not isinstance(value, dict):
        raise SerializedError(f"the document ending near line {line_number} is not a map")
    body = value.get(type_name, value)
    if not isinstance(body, dict):
        body = {"value": body}
    return body, type_name


@dataclass(frozen=True)
class _Token:
    """One line, with what the indentation and the dash actually said."""

    indent: int
    item: bool
    text: str


def _tokenise(lines: List[str]) -> List[_Token]:
    tokens: List[_Token] = []
    for line in lines:
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        body = line.strip()
        item = body.startswith("- ")
        if item:
            body = body[2:].strip()
        tokens.append(_Token(indent=indent, item=item, text=body))
    return tokens


def _parse_block(tokens: List[_Token], index: int, indent: int) -> Tuple[Any, int]:
    """Parse one block. A block whose first line is a dash is a list, else a map."""
    if index >= len(tokens):
        return {}, index
    if tokens[index].item and tokens[index].indent == indent:
        return _parse_list(tokens, index, indent)
    return _parse_map(tokens, index, indent)


def _parse_list(tokens: List[_Token], index: int, indent: int) -> Tuple[List[Any], int]:
    items: List[Any] = []
    while index < len(tokens):
        token = tokens[index]
        if not (token.item and token.indent == indent):
            break
        if ":" in token.text and not token.text.startswith("{"):
            # A map item. Its keys sit one level in from the dash, and everything
            # deeper than the dash belongs to it.
            inner = [_Token(indent=indent + 2, item=False, text=token.text)]
            index += 1
            while index < len(tokens) and tokens[index].indent > indent:
                inner.append(tokens[index])
                index += 1
            value, _ = _parse_map(inner, 0, indent + 2)
            items.append(value)
            continue
        items.append(_scalar(token.text))
        index += 1
    return items, index


def _parse_map(tokens: List[_Token], index: int, indent: int) -> Tuple[Dict[str, Any], int]:
    out: Dict[str, Any] = {}
    while index < len(tokens):
        token = tokens[index]
        if token.item or token.indent != indent:
            break
        if ":" not in token.text:
            raise SerializedError(f"a line has no key: {token.text[:60]!r}")
        key, _, rest = token.text.partition(":")
        key, rest = key.strip(), rest.strip()
        index += 1
        if rest:
            out[key] = _scalar(rest)
            continue
        if index < len(tokens):
            following = tokens[index]
            if following.item and following.indent == indent:
                # Unity writes a sequence at the same indentation as its key.
                child, index = _parse_list(tokens, index, indent)
                out[key] = child
                continue
            if following.indent > indent:
                child, index = _parse_block(tokens, index, following.indent)
                out[key] = child
                continue
        out[key] = {}
    return out, index


def _scalar(text: str) -> Any:
    text = text.strip()
    if text.startswith("{") and text.endswith("}"):
        reference = parse_reference(text)
        if reference is not None:
            return reference
        inner = text[1:-1].strip()
        if not inner:
            return {}
        out: Dict[str, Any] = {}
        for part in _split_top_level(inner):
            key, _, value = part.partition(":")
            out[key.strip()] = _scalar(value)
        return out
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        return [_scalar(part) for part in _split_top_level(inner)] if inner else []
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        return text[1:-1]
    return text


def _split_top_level(text: str) -> List[str]:
    parts: List[str] = []
    depth = 0
    current = ""
    for char in text:
        if char in "{[":
            depth += 1
        elif char in "}]":
            depth -= 1
        if char == "," and depth == 0:
            parts.append(current)
            current = ""
            continue
        current += char
    if current.strip():
        parts.append(current)
    return [part.strip() for part in parts]


# ------------------------------------------------------------------------ meta files
_META_GUID = re.compile(r"^guid:\s*([0-9a-fA-F]{32})\s*$", re.MULTILINE)


def guid_from_meta(meta_path: Path) -> Optional[str]:
    """The guid in a ``.meta`` file, lower-cased; None when it is not there."""
    try:
        text = Path(meta_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    match = _META_GUID.search(text)
    return match.group(1).lower() if match else None
