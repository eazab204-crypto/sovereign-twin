"""Files, inside the allowlist, with the facts a verification needs.

The engine does the work; the agent proves it happened. That split is deliberate:
every method here returns what the filesystem says *after* the operation
(existence, size, digest, timestamps), so the facade can compare what it asked
for with what it found without either module trusting the other. A write that
returns "ok" and a read-back that returns different bytes is exactly the bug the
brief's section 11 exists to catch, and it cannot be caught if the writer is also
the only witness.

Three habits in here:

**Atomic writes.** A file is written to a sibling temp file, flushed, fsynced and
then replaced. A crash mid-write leaves the old file, not half a new one.

**Symlinks are resolved before the decision.** ``PathPolicy`` does it, and this
engine always asks it first. A link inside the workspace pointing at
``C:\\Windows`` is a link this engine refuses to follow.

**Bytes, then text.** Text is decoded after the size cap and after a NUL check,
so a binary file is refused by name rather than decoded into replacement
characters and stored as if it were prose.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import stat as stat_module
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

from core.host.errors import InvalidArgument, ProtectedPath, TargetNotFound
from core.host.paths import PathPolicy, Resolved
from core.host.policy import require_grant

#: How much of a file a read returns by default.
DEFAULT_READ_BYTES = 1024 * 1024
#: How much a write accepts by default. Larger than a read: a report is bigger
#: than the snippet an agent reads back.
DEFAULT_WRITE_BYTES = 8 * 1024 * 1024
#: How many entries a listing returns before it says it truncated.
DEFAULT_LIST_LIMIT = 500


@dataclass(frozen=True)
class FileInfo:
    """What one path is, as the filesystem reports it."""

    path: str
    name: str
    is_dir: bool
    is_file: bool
    is_symlink: bool
    size: int
    modified_at: float
    created_at: float
    sha256: str = ""
    mode: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "path": self.path, "name": self.name, "is_dir": self.is_dir,
            "is_file": self.is_file, "is_symlink": self.is_symlink, "size": self.size,
            "modified_at": self.modified_at, "created_at": self.created_at,
            "sha256": self.sha256, "mode": self.mode,
        }


def digest_file(path: Path, *, chunk: int = 1024 * 1024, limit: Optional[int] = None) -> str:
    """SHA-256 of a file's bytes, without loading it into memory."""
    hasher = hashlib.sha256()
    remaining = limit
    with path.open("rb") as handle:
        while True:
            size = chunk if remaining is None else min(chunk, remaining)
            if size <= 0:
                break
            block = handle.read(size)
            if not block:
                break
            hasher.update(block)
            if remaining is not None:
                remaining -= len(block)
    return hasher.hexdigest()


def digest_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class FileSystemEngine:
    """Directory, file and metadata operations, every one of them allowlisted."""

    def __init__(self, policy: PathPolicy, *, max_read_bytes: int = DEFAULT_READ_BYTES,
                 max_write_bytes: int = DEFAULT_WRITE_BYTES,
                 list_limit: int = DEFAULT_LIST_LIMIT,
                 clock: Callable[[], float] = time.time) -> None:
        self.policy = policy
        self.max_read_bytes = int(max_read_bytes)
        self.max_write_bytes = int(max_write_bytes)
        self.list_limit = int(list_limit)
        self.clock = clock

    # --------------------------------------------------------- observation
    # Verification reads the world back, and it is not an action: it cannot create,
    # change or remove anything, and it runs inside the action whose grant has
    # already been spent. Making it demand a second grant would be a formality
    # that teaches the next reader to wave grants through, so it is named
    # separately and it only answers questions.
    def observe(self, path: Any, *, with_digest: bool = True) -> Dict[str, Any]:
        """What one path is right now, for a verifier, in the shape ``stat`` returns."""
        try:
            data = self._info(self.policy.check_read(path), with_digest=with_digest).as_dict()
        except TargetNotFound:
            return {"path": str(path), "exists": False}
        data["exists"] = True
        return data

    def observe_exists(self, path: Any) -> bool:
        """Whether one path is there right now, for a verifier."""
        try:
            resolved = self.policy.check_read(path)
        except (ProtectedPath, InvalidArgument):
            return False
        return Path(resolved.path).exists()

    def observe_dir(self, path: Any, *, limit: int = 200) -> List[str]:
        """The names in one directory right now, for a verifier."""
        resolved = self.policy.check_read(path)
        try:
            return sorted(item.name for item in Path(resolved.path).iterdir())[:limit]
        except OSError:
            return []

    # ------------------------------------------------------------ internals
    def _info(self, resolved: Resolved, *, with_digest: bool = False) -> FileInfo:
        path = Path(resolved.path)
        try:
            details = path.stat()
        except FileNotFoundError:
            raise TargetNotFound(f"{resolved.path} does not exist") from None
        except OSError as exc:
            raise TargetNotFound(f"{resolved.path} cannot be read: {exc}") from None
        is_link = path.is_symlink()
        sha = ""
        if with_digest and path.is_file() and details.st_size <= self.max_write_bytes:
            try:
                sha = digest_file(path)
            except OSError:
                sha = ""
        mode = ""
        try:
            mode = stat_module.filemode(details.st_mode)
        except (AttributeError, ValueError):
            mode = ""
        return FileInfo(
            path=resolved.path, name=path.name, is_dir=path.is_dir(),
            is_file=path.is_file(), is_symlink=is_link, size=int(details.st_size),
            modified_at=float(details.st_mtime), created_at=float(getattr(details, "st_ctime", details.st_mtime)),
            sha256=sha, mode=mode)

    def _require_file(self, resolved: Resolved) -> Path:
        path = Path(resolved.path)
        if not path.exists():
            raise TargetNotFound(f"{resolved.path} does not exist")
        if not path.is_file():
            raise InvalidArgument(f"{resolved.path} is not a file")
        return path

    def _require_dir(self, resolved: Resolved) -> Path:
        path = Path(resolved.path)
        if not path.exists():
            raise TargetNotFound(f"{resolved.path} does not exist")
        if not path.is_dir():
            raise InvalidArgument(f"{resolved.path} is not a directory")
        return path

    # --------------------------------------------------------------- reads
    def list_dir(self, grant: Any, path: Any, *, limit: Optional[int] = None) -> Dict[str, Any]:
        require_grant(grant, "fs.list")
        resolved = self.policy.check_read(path)
        directory = self._require_dir(resolved)
        cap = self.list_limit if limit is None else max(0, int(limit))
        entries: List[Dict[str, Any]] = []
        truncated = False
        try:
            with os.scandir(directory) as scan:
                for item in scan:
                    if len(entries) >= cap:
                        truncated = True
                        break
                    try:
                        details = item.stat(follow_symlinks=False)
                        size = int(details.st_size)
                        modified = float(details.st_mtime)
                    except OSError:
                        size = 0
                        modified = 0.0
                    entries.append({
                        "name": item.name,
                        "is_dir": item.is_dir(follow_symlinks=False),
                        "is_file": item.is_file(follow_symlinks=False),
                        "is_symlink": item.is_symlink(),
                        "size": size,
                        "modified_at": modified,
                    })
        except PermissionError as exc:
            raise ProtectedPath(f"{resolved.path} cannot be listed: {exc}") from None
        entries.sort(key=lambda entry: (not entry["is_dir"], entry["name"].casefold()))
        return {"path": resolved.path, "count": len(entries), "entries": entries,
                "truncated": truncated, "limit": cap}

    def stat(self, grant: Any, path: Any) -> Dict[str, Any]:
        require_grant(grant, "fs.stat")
        resolved = self.policy.check_read(path)
        return self._info(resolved, with_digest=True).as_dict()

    def exists(self, grant: Any, path: Any) -> Dict[str, Any]:
        require_grant(grant, "fs.exists")
        try:
            resolved = self.policy.resolve(path)
        except InvalidArgument:
            return {"path": str(path), "exists": False, "reason": "the path is not valid"}
        if resolved.protected or resolved.sensitive:
            # Existence is not a read, but answering for a credential file is how
            # an attacker maps a machine. The refusal is the answer.
            raise ProtectedPath(f"{resolved.path} is not a path this agent answers for")
        target = Path(resolved.path)
        return {"path": resolved.path, "exists": target.exists(),
                "is_dir": target.is_dir() if target.exists() else False,
                "is_file": target.is_file() if target.exists() else False}

    def read_text(self, grant: Any, path: Any, *, max_bytes: Optional[int] = None) -> Dict[str, Any]:
        require_grant(grant, "fs.read")
        resolved = self.policy.check_read(path)
        target = self._require_file(resolved)
        cap = self.max_read_bytes if max_bytes is None else max(0, int(max_bytes))
        size = target.stat().st_size
        with target.open("rb") as handle:
            data = handle.read(cap + 1)
        truncated = len(data) > cap
        if truncated:
            data = data[:cap]
        if b"\x00" in data:
            raise InvalidArgument(
                f"{resolved.path} looks like a binary file; this engine reads text only")
        try:
            text = data.decode("utf-8")
            encoding = "utf-8"
        except UnicodeDecodeError:
            text = data.decode("utf-8", errors="replace")
            encoding = "utf-8/replace"
        return {"path": resolved.path, "content": text, "bytes": len(data),
                "file_bytes": int(size), "truncated": truncated, "encoding": encoding,
                "sha256": digest_bytes(data), "modified_at": float(target.stat().st_mtime)}

    # -------------------------------------------------------------- writes
    def _write_bytes(self, resolved: Resolved, data: bytes, *, create_parents: bool) -> Dict[str, Any]:
        target = Path(resolved.path)
        if target.exists() and target.is_dir():
            raise InvalidArgument(f"{resolved.path} is a directory")
        if not target.parent.exists():
            if not create_parents:
                raise TargetNotFound(
                    f"the folder {target.parent} does not exist; pass create_parents to make it")
            target.parent.mkdir(parents=True, exist_ok=True)
        existed = target.exists()
        temporary = target.with_name(f".{target.name}.{os.getpid()}.{int(self.clock() * 1000)}.tmp")
        try:
            with temporary.open("wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
        except OSError as exc:
            try:
                if temporary.exists():
                    temporary.unlink()
            except OSError:
                pass
            raise InvalidArgument(f"{resolved.path} could not be written: {exc}") from None
        return {"path": resolved.path, "bytes": len(data), "sha256": digest_bytes(data),
                "created": not existed, "replaced": existed}

    def write_text(self, grant: Any, path: Any, content: Any, *, create_parents: bool = False,
                   encoding: str = "utf-8") -> Dict[str, Any]:
        require_grant(grant, "fs.write")
        resolved = self.policy.check_write(path)
        text = "" if content is None else str(content)
        try:
            data = text.encode(encoding)
        except (LookupError, UnicodeEncodeError) as exc:
            raise InvalidArgument(f"the text cannot be encoded as {encoding}: {exc}") from None
        if len(data) > self.max_write_bytes:
            raise InvalidArgument(
                f"the content is {len(data)} bytes and the write cap is {self.max_write_bytes}")
        return self._write_bytes(resolved, data, create_parents=create_parents)

    def append_text(self, grant: Any, path: Any, content: Any, *, encoding: str = "utf-8") -> Dict[str, Any]:
        require_grant(grant, "fs.append")
        resolved = self.policy.check_write(path)
        text = "" if content is None else str(content)
        data = text.encode(encoding)
        target = Path(resolved.path)
        before = target.stat().st_size if target.exists() else 0
        if before + len(data) > self.max_write_bytes:
            raise InvalidArgument(
                f"appending would take the file past the write cap of {self.max_write_bytes} bytes")
        with target.open("ab") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        after = target.stat().st_size
        return {"path": resolved.path, "bytes_before": int(before), "bytes_after": int(after),
                "appended": len(data), "sha256": digest_file(target)}

    def mkdir(self, grant: Any, path: Any, *, parents: bool = False) -> Dict[str, Any]:
        require_grant(grant, "fs.mkdir")
        resolved = self.policy.check_write(path)
        target = Path(resolved.path)
        if target.exists():
            if target.is_dir():
                return {"path": resolved.path, "created": False, "existed": True}
            raise InvalidArgument(f"{resolved.path} exists and is not a directory")
        if parents:
            target.mkdir(parents=True, exist_ok=True)
        else:
            if not target.parent.exists():
                raise TargetNotFound(f"the folder {target.parent} does not exist; pass parents")
            target.mkdir()
        return {"path": resolved.path, "created": True, "existed": False}

    def copy(self, grant: Any, source: Any, destination: Any, *, overwrite: bool = False) -> Dict[str, Any]:
        require_grant(grant, "fs.copy")
        source_resolved = self.policy.check_read(source)
        destination_resolved = self.policy.check_write(destination)
        src = Path(source_resolved.path)
        dst = Path(destination_resolved.path)
        if not src.exists():
            raise TargetNotFound(f"{source_resolved.path} does not exist")
        if dst.exists() and not overwrite:
            raise InvalidArgument(f"{destination_resolved.path} exists; pass overwrite to replace it")
        if src.is_dir():
            if dst.exists() and not overwrite:
                raise InvalidArgument(f"{destination_resolved.path} exists")
            shutil.copytree(src, dst, dirs_exist_ok=bool(overwrite))
            return {"source": source_resolved.path, "destination": destination_resolved.path,
                    "kind": "directory", "sha256": ""}
        if not dst.parent.exists():
            raise TargetNotFound(f"the folder {dst.parent} does not exist")
        shutil.copy2(src, dst)
        return {"source": source_resolved.path, "destination": destination_resolved.path,
                "kind": "file", "bytes": int(dst.stat().st_size), "sha256": digest_file(dst)}

    def move(self, grant: Any, source: Any, destination: Any, *, overwrite: bool = False) -> Dict[str, Any]:
        require_grant(grant, "fs.move")
        source_resolved = self.policy.check_read(source)
        destination_resolved = self.policy.check_write(destination)
        src = Path(source_resolved.path)
        dst = Path(destination_resolved.path)
        if not src.exists():
            raise TargetNotFound(f"{source_resolved.path} does not exist")
        if dst.exists() and not overwrite:
            raise InvalidArgument(f"{destination_resolved.path} exists; pass overwrite to replace it")
        if not dst.parent.exists():
            raise TargetNotFound(f"the folder {dst.parent} does not exist")
        digest = digest_file(src) if src.is_file() else ""
        shutil.move(str(src), str(dst))
        return {"source": source_resolved.path, "destination": destination_resolved.path,
                "sha256": digest, "source_exists": src.exists(), "kind": "directory" if src.is_dir() else "file"}

    def rename(self, grant: Any, path: Any, name: Any) -> Dict[str, Any]:
        require_grant(grant, "fs.rename")
        resolved = self.policy.check_read(path)
        new_name = str(name or "").strip()
        if not new_name or new_name in (".", ".."):
            raise InvalidArgument("a new name is required")
        if any(char in new_name for char in "\\/:*?\"<>|" if os.name == "nt") or "/" in new_name:
            raise InvalidArgument(f"{new_name!r} is not a file name")
        source = Path(resolved.path)
        if not source.exists():
            raise TargetNotFound(f"{resolved.path} does not exist")
        destination = source.with_name(new_name)
        self.policy.check_write(str(destination))
        if destination.exists():
            raise InvalidArgument(f"{destination} already exists")
        digest = digest_file(source) if source.is_file() else ""
        source.rename(destination)
        return {"from": resolved.path, "to": str(destination), "sha256": digest}

    def delete(self, grant: Any, path: Any, *, recursive: bool = False) -> Dict[str, Any]:
        require_grant(grant, "fs.delete")
        resolved = self.policy.check_delete(path)
        target = Path(resolved.path)
        if not target.exists() and not target.is_symlink():
            raise TargetNotFound(f"{resolved.path} does not exist")
        if target.is_dir():
            if not recursive:
                raise InvalidArgument(
                    f"{resolved.path} is a directory; pass recursive to delete it and its contents")
            shutil.rmtree(target)
        else:
            target.unlink()
        return {"path": resolved.path, "deleted": not target.exists(),
                "recursive": bool(recursive)}
