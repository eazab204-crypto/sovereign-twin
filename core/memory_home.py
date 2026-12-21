"""Memory the owner can open: one markdown file per thing worth remembering.

The SQLite engine next door is the machine's own notebook - runs, errors, the
conversation log. This is the other half: what a person would hold about him,
written where he can read it, edit it, or carry it to another machine.

One file per fact, under ``memory/<kind>/<key>.md``, with a small front matter
header and the fact itself as the body. Three rules decide the whole design:

* **His.** Plain markdown in a folder, not a blob inside a database. Deleting a
  file is forgetting, and a text editor is enough to correct it.
* **No junk.** A fact is keyed, so saying the same thing again rewrites the same
  file instead of adding a second copy, and a fact that changes replaces the old
  one rather than sitting beside it contradicting it.
* **Used.** :meth:`MemoryHome.format_for_prompt` renders what is relevant to a
  turn *with the path it came from*, so the brain can say where it learned
  something instead of asserting it from nowhere.
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

#: The kinds of thing worth remembering. A kind is a folder, so the tree reads
#: like a person's own notes: who he is, what he studies, how he wants work done,
#: what he is building, what was decided, what is still open.
KINDS = ("identity", "study", "preferences", "projects", "decisions", "open")

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _slug(text: str, *, limit: int = 60) -> str:
    """A file name from a key: lower case, dashes, nothing that escapes the folder."""
    cleaned = _SLUG_RE.sub("-", str(text or "").strip().lower()).strip("-")
    return (cleaned or "untitled")[:limit].strip("-") or "untitled"


def _tokens(text: str) -> List[str]:
    return [word for word in re.split(r"[^a-z0-9]+", str(text or "").lower())
            if len(word) > 2]


@dataclass
class MemoryItem:
    """One thing remembered, and where it lives."""

    kind: str
    key: str
    text: str
    path: Path
    updated: str = ""
    source: str = ""
    #: True only when the words came from him. A fact a page or a tool produced is
    #: stored marked unconfirmed and never read into a turn as his own.
    confirmed: bool = True
    root: Optional[Path] = None

    def line(self) -> str:
        """The one line the prompt sees, with the file it came from."""
        return f"- [{self.relative}] {self.key}: {self.text.strip()}"

    @property
    def relative(self) -> str:
        """The path as he would say it: ``memory/study/what-he-studies.md``."""
        if self.root is not None:
            try:
                return f"memory/{self.path.relative_to(self.root).as_posix()}"
            except ValueError:
                pass
        return f"memory/{self.path.name}"


class MemoryHome:
    """A folder of markdown files holding what is known about the owner."""

    def __init__(self, root: Any) -> None:
        self.root = Path(root)

    # ------------------------------------------------------------- writing
    def remember(self, kind: str, key: str, text: str, *, source: str = "",
                 confirmed: bool = True) -> MemoryItem:
        """Store one fact, replacing what the same key said before.

        Saying the same thing twice is not a second file: the text is compared
        and an identical fact is left exactly as it was, date included, because
        rewriting it would make old knowledge look freshly learned.
        """
        kind = str(kind or "").strip().lower()
        if kind not in KINDS:
            raise ValueError(f"remember: kind must be one of {', '.join(KINDS)}")
        key = str(key or "").strip()
        if not key:
            raise ValueError("remember: key must be a non-empty string")
        text = str(text or "").strip()
        if not text:
            raise ValueError("remember: text must be a non-empty string")

        existing = self.get(kind, key)
        upgrade_to = None
        if existing is not None and existing.text.strip() == text:
            if not (confirmed and not existing.confirmed):
                return existing
            # The same fact, now in his own words: the file has to say so, or a
            # fact he confirmed stays unconfirmed and is never read back.
            upgrade_to = existing.path

        folder = self.root / kind
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{_slug(key)}.md"
        # Two keys that slug the same ("who he is" and "who-he-is") are two facts,
        # not one: a different key never overwrites a file that holds another.
        if path.exists():
            holder = self._parse(path, self.root)
            if holder is not None and holder.key.strip().lower() != key.lower():
                digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:8]
                path = folder / f"{_slug(key)}-{digest}.md"
        if upgrade_to is not None:
            path = upgrade_to
        stamp = _utc_now()
        body = (
            "---\n"
            f"kind: {kind}\n"
            f"key: {key}\n"
            f"updated: {stamp}\n"
            f"source: {source.strip()}\n"
            f"confirmed: {'yes' if confirmed else 'no'}\n"
            "---\n\n"
            f"{text}\n"
        )
        # Written beside the file and moved into place: a reader never sees a
        # half-written file, and a crash never leaves a zero-byte fact behind.
        handle, temporary = tempfile.mkstemp(dir=str(folder), prefix=".writing-", suffix=".tmp")
        try:
            # newline="\n": a memory file is read back and compared, and on
            # Windows text mode would write CRLF, so the same fact would have a
            # different length and hash there than here.
            with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(body)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return MemoryItem(kind=kind, key=key, text=text, path=path,
                          updated=stamp, source=source.strip(),
                          confirmed=confirmed, root=self.root)

    def forget(self, kind: str, key: str) -> bool:
        """Remove one fact. The file goes, because the file is the memory."""
        item = self.get(kind, key)
        if item is None:
            return False
        item.path.unlink(missing_ok=True)
        return True

    # ------------------------------------------------------------- reading
    @classmethod
    def _parse(cls, path: Path, root: Optional[Path] = None) -> Optional[MemoryItem]:
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError:
            return None
        header: Dict[str, str] = {}
        body = raw
        if raw.startswith("---"):
            parts = raw.split("---", 2)
            if len(parts) >= 3:
                for line in parts[1].splitlines():
                    if ":" in line:
                        name, _, value = line.partition(":")
                        header[name.strip()] = value.strip()
                body = parts[2]
        text = body.strip()
        if not text:
            return None
        return MemoryItem(
            kind=header.get("kind") or path.parent.name,
            key=header.get("key") or path.stem.replace("-", " "),
            text=text,
            path=path,
            updated=header.get("updated", ""),
            source=header.get("source", ""),
            confirmed=str(header.get("confirmed", "yes")).strip().lower() != "no",
            root=root,
        )

    def all(self, kind: Optional[str] = None, *, confirmed_only: bool = False) -> List[MemoryItem]:
        """Every fact, newest first, optionally from one kind."""
        folders = [self.root / kind] if kind else [self.root / name for name in KINDS]
        items: List[MemoryItem] = []
        for folder in folders:
            if not folder.is_dir():
                continue
            for path in sorted(folder.glob("*.md")):
                item = self._parse(path, self.root)
                if item is None:
                    continue
                if confirmed_only and not item.confirmed:
                    continue
                items.append(item)
        return sorted(items, key=lambda item: item.updated, reverse=True)

    def get(self, kind: str, key: str) -> Optional[MemoryItem]:
        """The fact stored under this key, or None."""
        folder = self.root / str(kind or "").strip().lower()
        if not folder.is_dir():
            return None
        wanted = str(key or "").strip().lower()
        for path in folder.glob("*.md"):
            item = self._parse(path, self.root)
            if item is not None and item.key.strip().lower() == wanted:
                return item
        return None

    # ------------------------------------------------------------- recall
    def recall(self, query: str, *, limit: int = 6, kind: Optional[str] = None) -> List[MemoryItem]:
        """The facts that bear on this query, best first.

        A key match counts for more than a mention in the text, because the key
        is what the fact is *about*. Ties go to the newer fact.
        """
        words = _tokens(query)
        # A fact that came from a page, not from him, is never handed to the brain
        # as something he said.
        items = self.all(kind, confirmed_only=True)
        if not words:
            return items[:limit]
        scored = []
        for item in items:
            key_text = item.key.lower()
            body = item.text.lower()
            score = sum(3 for word in words if word in key_text)
            score += sum(1 for word in words if word in body)
            if score:
                scored.append((score, item))
        scored.sort(key=lambda pair: (pair[0], pair[1].updated), reverse=True)
        return [item for _, item in scored[:limit]]

    def format_for_prompt(self, query: str, *, limit: int = 6) -> str:
        """What memory says about this query, each line naming its own file.

        Empty string when memory holds nothing that bears on the query: the brain
        must not be handed an empty heading it could fill from imagination.
        """
        items = self.recall(query, limit=limit)
        if not items:
            return ""
        lines = ["What I already know (each line names the file it came from):"]
        lines.extend(item.line() for item in items)
        return "\n".join(lines)

    def open_items(self) -> List[MemoryItem]:
        """What is still open - the thread he expects to be picked up again."""
        return self.all("open")

    def stats(self) -> Dict[str, int]:
        return {kind: len(self.all(kind)) for kind in KINDS}
