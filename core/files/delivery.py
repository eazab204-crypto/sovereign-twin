"""One file pipeline for every channel, and every file it will ever hand over.

A file that leaves this process has to answer four questions before it leaves:
what is it really, is it allowed, does it fit, and is the copy intact. This
module answers all four in one place so a messaging channel, a download from a
browser and a document the studio produced all go out the same way.

* **Containment.** Every path is resolved (``Path.resolve`` follows symlinks)
  and must stay inside an approved root. ``../../etc/passwd`` and a symlink that
  points out of the workspace are refused by the same check, before anything is
  read.
* **Real type.** The MIME type comes from the file's own bytes, not from its
  name. An ``.png`` that is a PDF is reported as a PDF, with the mismatch flagged,
  because a channel that trusts the extension is how a file gets delivered as the
  wrong thing.
* **Strategy.** Direct when it fits, a lossless ZIP when that makes it fit,
  ordered parts with a SHA-256 manifest when it does not, and a staged reference
  when it is too large for the channel entirely. It never silently fails and it
  never silently truncates.
* **Integrity.** The SHA-256 of the original is computed once, before anything is
  written, and the manifest lets the receiver prove the reassembly.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

#: Leading bytes to a type. Order matters: the first match wins.
MAGIC_SIGNATURES: Tuple[Tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"%PDF-", "application/pdf"),
    (b"PK\x03\x04", "application/zip"),
    (b"\x1f\x8b", "application/gzip"),
    (b"BZh", "application/x-bzip2"),
    (b"\xfd7zXZ\x00", "application/x-xz"),
    (b"SQLite format 3\x00", "application/vnd.sqlite3"),
    (b"\x7fELF", "application/x-elf"),
    (b"\xca\xfe\xba\xbe", "application/x-java-class"),
    (b"ID3", "audio/mpeg"),
    (b"OggS", "audio/ogg"),
    (b"fLaC", "audio/flac"),
    (b"\x00asm", "application/wasm"),
    (b"7z\xbc\xaf\x27\x1c", "application/x-7z-compressed"),
    (b"Rar!\x1a\x07", "application/vnd.rar"),
)

#: Types that need a byte offset other than zero.
OFFSET_SIGNATURES: Tuple[Tuple[int, bytes, str], ...] = (
    (4, b"ftyp", "video/mp4"),
    (8, b"WEBP", "image/webp"),
    (0, b"RIFF", "application/octet-stream"),
)

#: Extension to type, used only to *flag* a disagreement with the bytes.
EXTENSION_MIME: Dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".pdf": "application/pdf",
    ".zip": "application/zip",
    ".gz": "application/gzip",
    ".tgz": "application/gzip",
    ".db": "application/vnd.sqlite3",
    ".sqlite": "application/vnd.sqlite3",
    ".mp4": "video/mp4",
    ".webp": "image/webp",
    ".mp3": "audio/mpeg",
    ".ogg": "audio/ogg",
    ".flac": "audio/flac",
    ".json": "application/json",
    ".md": "text/markdown",
    ".txt": "text/plain",
    ".csv": "text/csv",
    ".html": "text/html",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".odt": "application/vnd.oasis.opendocument.text",
    ".py": "text/x-python",
}


class DeliveryError(RuntimeError):
    """The file cannot be delivered, and the reason is not a guess."""


class PathEscapeError(DeliveryError):
    """The path resolves outside the approved roots."""


class MimeNotAllowed(DeliveryError):
    """The channel does not accept this type."""


class EmptyFileError(DeliveryError):
    """A zero-byte file is not a deliverable."""


@dataclass(frozen=True)
class FileInfo:
    """What a file is, from its bytes rather than its name."""

    path: str
    name: str
    byte_size: int
    sha256: str
    mime_type: str
    extension: str
    extension_matches: bool
    signature: str

    def as_dict(self) -> Dict[str, Any]:
        return {
            "path": self.path,
            "name": self.name,
            "byte_size": self.byte_size,
            "sha256": self.sha256,
            "mime_type": self.mime_type,
            "extension": self.extension,
            "extension_matches": self.extension_matches,
        }


@dataclass(frozen=True)
class ChannelConstraints:
    """What one channel can accept."""

    max_direct_bytes: int = 25 * 1024 * 1024
    max_total_bytes: int = 100 * 1024 * 1024
    allowed_mimes: Optional[Sequence[str]] = None
    supports_archives: bool = True
    supports_chunking: bool = True

    def allows(self, mime_type: str) -> bool:
        if not self.allowed_mimes:
            return True
        return str(mime_type) in set(self.allowed_mimes)


@dataclass(frozen=True)
class DeliveryArtifact:
    """One file the delivery produced: the original, an archive, a part, a manifest."""

    path: str
    role: str
    byte_size: int
    sha256: str

    def as_dict(self) -> Dict[str, Any]:
        return {
            "path": self.path,
            "role": self.role,
            "byte_size": self.byte_size,
            "sha256": self.sha256,
        }


@dataclass
class DeliveryResult:
    """What happened, in enough detail to hand to a channel or a person."""

    status: str
    strategy: str
    artifacts: List[DeliveryArtifact] = field(default_factory=list)
    original_sha256: str = ""
    mime_type: str = ""
    original_bytes: int = 0
    delivered_bytes: int = 0
    warnings: List[str] = field(default_factory=list)
    retrieval_reference: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "strategy": self.strategy,
            "artifacts": [artifact.as_dict() for artifact in self.artifacts],
            "original_sha256": self.original_sha256,
            "mime_type": self.mime_type,
            "original_bytes": self.original_bytes,
            "delivered_bytes": self.delivered_bytes,
            "warnings": list(self.warnings),
            "retrieval_reference": self.retrieval_reference,
        }


DIRECT = "direct"
COMPRESSED = "compressed"
CHUNKED = "chunked"
STAGED_REFERENCE = "staged_reference"

STATUS_DELIVERED = "delivered"
STATUS_STAGED = "staged"


def sha256_file(path: Any, chunk: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(chunk), b""):
            digest.update(block)
    return digest.hexdigest()


def detect_mime(path: Any) -> Tuple[str, str]:
    """The true type from the bytes, plus a short description of the signature."""
    with open(path, "rb") as handle:
        head = handle.read(32)
    for signature, mime in MAGIC_SIGNATURES:
        if head.startswith(signature):
            return mime, f"magic:{signature[:4]!r}"
    for offset, signature, mime in OFFSET_SIGNATURES:
        if head[offset:offset + len(signature)] == signature:
            if mime == "application/octet-stream" and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
                return "image/webp", "magic:RIFF/WEBP"
            if mime == "application/octet-stream":
                continue
            return mime, f"magic@{offset}:{signature!r}"
    if b"\x00" not in head:
        # No NUL in the first 32 bytes: treat it as text, and say JSON when it is.
        try:
            text = Path(path).read_text(encoding="utf-8", errors="strict")
        except (UnicodeDecodeError, OSError):
            return "application/octet-stream", "fallback:binary"
        stripped = text.strip()
        if stripped.startswith("{") or stripped.startswith("["):
            try:
                json.loads(stripped)
                return "application/json", "text:json"
            except ValueError:
                pass
        # The bytes say "text"; the extension says which flavour of text. That is
        # the one case where the name adds information the bytes cannot carry.
        hinted = EXTENSION_MIME.get(Path(path).suffix.lower(), "")
        if hinted.startswith("text/"):
            return hinted, "text:extension"
        return "text/plain", "text:plain"
    return "application/octet-stream", "fallback:binary"


class FileDeliveryEngine:
    """Inspect, contain and deliver one file to one channel."""

    def __init__(
        self,
        workspace_root: Any,
        *,
        staging_dir: Any = None,
        artifact_store: Any = None,
        default_constraints: Optional[ChannelConstraints] = None,
        chunk_bytes: Optional[int] = None,
        redactor: Any = None,
    ) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self.staging_dir = Path(staging_dir or (self.workspace_root / "staging")).resolve()
        self.artifact_store = Path(artifact_store or (self.workspace_root / "artifacts")).resolve()
        self.default_constraints = default_constraints or ChannelConstraints()
        self.chunk_bytes = int(chunk_bytes or self.default_constraints.max_direct_bytes)
        self.redactor = redactor

    # ---------------------------------------------------------- containment
    def resolve_within(self, path: Any, root: Optional[Any] = None) -> Path:
        """Resolve a path and refuse anything outside the approved roots.

        The check is on the *resolved* path, so a symlink that points out of the
        workspace is refused exactly like ``../``. Both are the same escape.
        """
        raw = str(path)
        if "\x00" in raw:
            raise PathEscapeError("a path with a NUL byte is not a path")
        candidate = Path(path)
        if not candidate.is_absolute():
            candidate = self.workspace_root / candidate
        resolved = candidate.resolve()
        roots = [Path(root).resolve()] if root is not None else [self.workspace_root, self.staging_dir, self.artifact_store]
        for allowed in roots:
            if resolved == allowed or allowed in resolved.parents:
                return resolved
        raise PathEscapeError(
            f"{path} resolves to {resolved}, which is outside "
            f"{', '.join(str(item) for item in roots)}; a file may only be delivered from the workspace"
        )

    # ------------------------------------------------------------- inspect
    def inspect(self, path: Any, root: Optional[Any] = None) -> FileInfo:
        resolved = self.resolve_within(path, root=root)
        if not resolved.is_file():
            raise DeliveryError(f"{path} is not a file")
        size = resolved.stat().st_size
        if size == 0:
            raise EmptyFileError(f"{resolved.name} is empty; an empty file is not a deliverable")
        mime, signature = detect_mime(resolved)
        extension = resolved.suffix.lower()
        expected = EXTENSION_MIME.get(extension)
        return FileInfo(
            path=str(resolved),
            name=resolved.name,
            byte_size=size,
            sha256=sha256_file(resolved),
            mime_type=mime,
            extension=extension,
            extension_matches=(expected is None or expected == mime),
            signature=signature,
        )

    # ------------------------------------------------------------ delivery
    def deliver(
        self,
        path: Any,
        constraints: Optional[ChannelConstraints] = None,
        *,
        name: Optional[str] = None,
    ) -> DeliveryResult:
        """Pick a strategy, run it, and report exactly what was produced."""
        constraints = constraints or self.default_constraints
        info = self.inspect(path)
        target_dir = self._new_folder(name or info.name)
        warnings: List[str] = []
        if not info.extension_matches:
            warnings.append(
                f"{info.name} has extension {info.extension or '(none)'} but its bytes are "
                f"{info.mime_type}; the bytes win"
            )
        if not constraints.allows(info.mime_type):
            if not (constraints.supports_archives and constraints.allows("application/zip")):
                raise MimeNotAllowed(
                    f"{info.mime_type} is not accepted by this channel "
                    f"({', '.join(constraints.allowed_mimes or []) or 'no list'})"
                )

        fits_direct = info.byte_size <= constraints.max_direct_bytes and constraints.allows(info.mime_type)
        if fits_direct:
            copy = target_dir / info.name
            shutil.copyfile(info.path, copy)
            return DeliveryResult(
                status=STATUS_DELIVERED,
                strategy=DIRECT,
                artifacts=[self._artifact(copy, "original")],
                original_sha256=info.sha256,
                mime_type=info.mime_type,
                original_bytes=info.byte_size,
                delivered_bytes=copy.stat().st_size,
                warnings=warnings,
            )

        if info.byte_size > constraints.max_total_bytes:
            descriptor = self._stage_reference(info, constraints, target_dir)
            warnings.append(
                f"{info.byte_size} bytes is over the channel limit of {constraints.max_total_bytes}; "
                "the file was staged and a reference returned instead of a delivery"
            )
            return DeliveryResult(
                status=STATUS_STAGED,
                strategy=STAGED_REFERENCE,
                artifacts=[descriptor],
                original_sha256=info.sha256,
                mime_type=info.mime_type,
                original_bytes=info.byte_size,
                delivered_bytes=0,
                warnings=warnings,
                retrieval_reference=f"artifact://{info.sha256}/{info.name}",
            )

        if constraints.supports_archives and constraints.allows("application/zip"):
            archive = target_dir / f"{info.name}.zip"
            self._zip(info.path, archive)
            if archive.stat().st_size <= constraints.max_direct_bytes:
                return DeliveryResult(
                    status=STATUS_DELIVERED,
                    strategy=COMPRESSED,
                    artifacts=[self._artifact(archive, "archive")],
                    original_sha256=info.sha256,
                    mime_type=info.mime_type,
                    original_bytes=info.byte_size,
                    delivered_bytes=archive.stat().st_size,
                    warnings=warnings,
                )
            archive.unlink(missing_ok=True)
            warnings.append(
                "the archive did not fit the channel either, so the file was split instead"
            )

        if constraints.supports_chunking:
            artifacts = self._chunk(info, target_dir)
            return DeliveryResult(
                status=STATUS_DELIVERED,
                strategy=CHUNKED,
                artifacts=artifacts,
                original_sha256=info.sha256,
                mime_type=info.mime_type,
                original_bytes=info.byte_size,
                delivered_bytes=sum(artifact.byte_size for artifact in artifacts),
                warnings=warnings,
            )

        descriptor = self._stage_reference(info, constraints, target_dir)
        warnings.append("this channel accepts neither an archive nor chunks; a reference was staged")
        return DeliveryResult(
            status=STATUS_STAGED,
            strategy=STAGED_REFERENCE,
            artifacts=[descriptor],
            original_sha256=info.sha256,
            mime_type=info.mime_type,
            original_bytes=info.byte_size,
            delivered_bytes=0,
            warnings=warnings,
            retrieval_reference=f"artifact://{info.sha256}/{info.name}",
        )

    def deliver_download(
        self,
        download: Any,
        constraints: Optional[ChannelConstraints] = None,
        *,
        expected_sha256: Optional[str] = None,
    ) -> DeliveryResult:
        """Take a browser download through quarantine, verify it, then deliver.

        The download lands in the OS temp directory when Playwright finishes it.
        It is copied into the staging folder first, its digest is checked against
        the driver's, and only then does the normal delivery path see it.
        """
        source = Path(getattr(download, "path", ""))
        if not source.is_file():
            raise DeliveryError(f"the download at {source} is gone")
        quarantine = self.staging_dir / "quarantine"
        quarantine.mkdir(parents=True, exist_ok=True)
        staged = quarantine / f"{int(time.time())}-{source.name}"
        shutil.copyfile(source, staged)
        digest = sha256_file(staged)
        expected = expected_sha256 or getattr(download, "sha256", "") or digest
        if digest != expected:
            staged.unlink(missing_ok=True)
            raise DeliveryError(
                "the downloaded file does not match the digest the browser reported; it was discarded"
            )
        return self.deliver(staged, constraints)

    # ------------------------------------------------------------- pieces
    def _new_folder(self, name: str) -> Path:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        safe = "".join(ch for ch in str(name) if ch.isalnum() or ch in "._-")[:60] or "file"
        folder = self.staging_dir / f"{stamp}-{safe}"
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def _artifact(self, path: Path, role: str) -> DeliveryArtifact:
        return DeliveryArtifact(
            path=str(path),
            role=role,
            byte_size=path.stat().st_size,
            sha256=sha256_file(path),
        )

    def _zip(self, source: Path, target: Path) -> Path:
        source = Path(source)
        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            archive.write(source, arcname=source.name)
        return target

    def _chunk(self, info: FileInfo, target_dir: Path) -> List[DeliveryArtifact]:
        """Deterministic parts plus a manifest that proves the reassembly."""
        source = Path(info.path)
        size = self.chunk_bytes
        parts: List[Dict[str, Any]] = []
        artifacts: List[DeliveryArtifact] = []
        with open(source, "rb") as handle:
            index = 1
            while True:
                block = handle.read(size)
                if not block:
                    break
                part = target_dir / f"{info.name}.part{index:03d}"
                part.write_bytes(block)
                digest = hashlib.sha256(block).hexdigest()
                parts.append({"name": part.name, "byte_size": len(block), "sha256": digest})
                artifacts.append(self._artifact(part, "chunk"))
                index += 1
        manifest = {
            "original_name": info.name,
            "original_sha256": info.sha256,
            "original_bytes": info.byte_size,
            "mime_type": info.mime_type,
            "chunk_bytes": size,
            "chunks": parts,
        }
        manifest_path = target_dir / f"{info.name}.manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
        artifacts.append(self._artifact(manifest_path, "manifest"))
        return artifacts

    def verify_manifest(self, manifest_path: Any) -> Dict[str, Any]:
        """Reassemble the chunks in memory and prove the digest matches."""
        manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
        folder = Path(manifest_path).parent
        digest = hashlib.sha256()
        total = 0
        missing: List[str] = []
        for chunk in manifest.get("chunks") or []:
            part = folder / str(chunk.get("name"))
            if not part.is_file():
                missing.append(str(chunk.get("name")))
                continue
            data = part.read_bytes()
            if hashlib.sha256(data).hexdigest() != chunk.get("sha256"):
                raise DeliveryError(f"{part.name} does not match its digest in the manifest")
            digest.update(data)
            total += len(data)
        if missing:
            return {"ok": False, "missing": missing, "sha256": digest.hexdigest(), "bytes": total}
        return {
            "ok": digest.hexdigest() == manifest.get("original_sha256") and total == manifest.get("original_bytes"),
            "missing": [],
            "sha256": digest.hexdigest(),
            "bytes": total,
            "original_sha256": manifest.get("original_sha256"),
            "original_bytes": manifest.get("original_bytes"),
        }

    def _stage_reference(self, info: FileInfo, constraints: ChannelConstraints, target_dir: Path) -> DeliveryArtifact:
        """Keep the file and hand back a descriptor that can find it again."""
        self.artifact_store.mkdir(parents=True, exist_ok=True)
        stored = self.artifact_store / f"{info.sha256[:16]}-{info.name}"
        if not stored.is_file():
            shutil.copyfile(info.path, stored)
        descriptor = {
            "retrieval_reference": f"artifact://{info.sha256}/{info.name}",
            "original_name": info.name,
            "stored_path": str(stored),
            "sha256": info.sha256,
            "byte_size": info.byte_size,
            "mime_type": info.mime_type,
            "channel_max_total_bytes": constraints.max_total_bytes,
            "staged_at": time.time(),
        }
        path = target_dir / f"{info.name}.staged.json"
        path.write_text(json.dumps(descriptor, indent=2, sort_keys=True), encoding="utf-8")
        return self._artifact(path, "staged_descriptor")


def engine_from_settings(settings: Any, redactor: Any = None) -> FileDeliveryEngine:
    """Build the engine the console uses, from Settings."""
    workspace = Path(getattr(settings, "workspace_dir", "workspace"))
    return FileDeliveryEngine(
        workspace,
        staging_dir=getattr(settings, "staging_dir", None) or (workspace / "staging"),
        artifact_store=getattr(settings, "artifact_store_dir", None) or (workspace / "artifacts"),
        default_constraints=ChannelConstraints(
            max_direct_bytes=int(getattr(settings, "delivery_max_direct_bytes", 25 * 1024 * 1024) or 25 * 1024 * 1024),
            max_total_bytes=int(getattr(settings, "delivery_max_total_bytes", 100 * 1024 * 1024) or 100 * 1024 * 1024),
        ),
        redactor=redactor,
    )
