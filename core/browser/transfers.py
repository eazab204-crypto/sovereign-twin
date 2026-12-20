"""Guards for the two directions a file can travel.

A download is a file the far side chose the name and the bytes of; an upload is a
file from the user's disk that a page will read. Both are checked before they
land anywhere: the bytes decide what the file really is, the name decides where it
may go, and a path is only trusted after ``realpath`` has agreed with it.
"""

from __future__ import annotations

import os
import re
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, Iterable, Optional, Sequence

#: Executables and scripts, by their first bytes.
MAGIC = (
    (b"MZ", "application/x-msdownload"),
    (b"\x7fELF", "application/x-executable"),
    (b"\xcf\xfa\xed\xfe", "application/x-mach-binary"),
    (b"\xce\xfa\xed\xfe", "application/x-mach-binary"),
    (b"\xca\xfe\xba\xbe", "application/x-mach-binary"),
    (b"#!", "text/x-shellscript"),
    (b"%PDF", "application/pdf"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF8", "image/gif"),
    (b"PK\x03\x04", "application/zip"),
    (b"RIFF", "application/riff"),
)

#: Extensions that are never a download and never an upload.
DANGEROUS_EXTENSIONS = frozenset({
    ".exe", ".dll", ".so", ".bat", ".cmd", ".com", ".scr", ".msi", ".ps1", ".sh",
    ".py", ".jar", ".apk", ".app", ".dmg", ".vbs", ".js", ".hta", ".lnk",
})
#: Files a person's own project keeps secrets in. Refused even inside an allowed
#: root, because "inside the workspace" is not the same as "safe to hand over".
SENSITIVE_NAMES = frozenset({
    ".env", ".netrc", ".npmrc", ".pypirc", "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519",
    "credentials", "secrets.json", "site.db", "site.db-wal", "site.db-shm",
})
SENSITIVE_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".keystore", ".db-wal", ".db-shm",
                      ".sqlite", ".sqlite3", ".kdbx")
#: Names that are a secret by their prefix: .env.local and .env.production are the
#: same file family, and an id_rsa.pub sits beside the private key it belongs to,
#: so the whole family is refused rather than guessing which member is harmless.
SENSITIVE_PREFIXES = (".env", "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "vault.db",
                      "site.db", "credentials")

RESERVED_NAMES = frozenset({
    "con", "prn", "aux", "nul",
    *{f"com{i}" for i in range(1, 10)},
    *{f"lpt{i}" for i in range(1, 10)},
})

MAX_FILENAME = 120
MAX_ZIP_ENTRIES = 200
MAX_ZIP_UNCOMPRESSED = 200 * 1024 * 1024
MAX_ZIP_RATIO = 100.0

_CONTROL = re.compile(r"[\x00-\x1f\x7f\u200e\u200f\u202a-\u202e\u2066-\u2069]")


class TransferRefused(RuntimeError):
    """A file was refused before it could land, or before it could leave."""


def sniff(head: bytes) -> str:
    """What the bytes say the file is, which is not what its name says."""
    for magic, kind in MAGIC:
        if head.startswith(magic):
            # RIFF is a container: WebP is the one a browser may keep.
            if kind == "application/riff":
                if len(head) >= 12 and head[8:12] == b"WEBP":
                    return "image/webp"
                return "application/riff"
            return kind
    # The whole sample, not its first 512 bytes: a comment longer than that in
    # front of <svg> or <html> hid the tag from the check.
    lowered = head.lower()
    if b"<svg" in lowered:
        return "image/svg+xml"
    if b"<html" in lowered or b"<!doctype html" in lowered:
        return "text/html"
    return "application/octet-stream"


#: The characters Windows refuses in a file name, plus the colon that would make
#: ``name:stream`` an alternate data stream there. This build deploys to Windows,
#: so a name that is legal here and illegal there is not a name that works.
_WINDOWS_ILLEGAL = re.compile(r'[<>"|?*:]')


def sanitize_filename(suggested: str, *, fallback: str = "download.bin") -> str:
    """A name that cannot climb out of its directory or lie about itself."""
    raw = str(suggested or "")
    raw = _CONTROL.sub("", raw).replace("\\", "/")
    name = raw.split("/")[-1].strip()
    name = name.replace("\x00", "")
    name = _WINDOWS_ILLEGAL.sub("_", name)
    # Windows also drops a trailing dot or space, so "evil.txt." and "evil.txt"
    # would be one file there and two here.
    name = name.rstrip(" .")
    name = name.strip().strip(".")
    if not name or name in (".", ".."):
        return fallback
    # A reserved name can carry more than one dot: CON.tar.gz is still CON.
    for part in name.split("."):
        if part.lower() in RESERVED_NAMES:
            name = "_" + name
            break
    stem, dot, extension = name.rpartition(".")
    if not dot:
        stem, extension = name, ""
    stem = stem.strip().strip(".")
    if not stem:
        return fallback
    if stem.lower() in RESERVED_NAMES:
        stem = f"_{stem}"
    extension = f".{extension.strip()}" if extension else ""
    if len(extension) > 12:
        extension = extension[:12]
    room = max(8, MAX_FILENAME - len(extension))
    return f"{stem[:room]}{extension}"


def _extension(name: str) -> str:
    return ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""


#: The types sniff() can name from the bytes themselves. A server claiming one of
#: these while the magic bytes say nothing is a contradiction, not a gap.
SNIFFABLE_TYPES = frozenset({
    "application/pdf",
    "image/png",
    "image/jpeg",
    "image/gif",
    "application/zip",
    "text/html",
    "image/svg+xml",
    "image/webp",
    # A server that names an executable type is telling the truth about something
    # this build refuses outright, so a claim of one over unknown bytes is a
    # contradiction rather than a gap.
    "application/x-msdownload",
    "application/x-executable",
    "application/x-mach-binary",
    "text/x-shellscript",
})

#: The three Office Open XML types. All three are zip containers, so zip magic is
#: their correct and only shape.
OPENXML_TYPES = frozenset({
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
})

#: A server saying one of these is saying nothing: they mean "bytes I will not
#: name", not a type.
SILENT_TYPES = frozenset({"", "application/octet-stream", "binary/octet-stream"})


def _declared_conflict(declared: str, kind: str) -> Optional[str]:
    """The refusal message for a server type that contradicts the bytes, or None.

    WebP has its own signature, so a WebP claim is checked against the bytes like
    any other. ``sniff()`` answers ``application/octet-stream`` when it cannot
    name the bytes, which covers text, csv, json and markdown; in that case only a
    claim of a type sniff *can* name is a contradiction, and a plain text file
    declared ``text/plain`` is honest, not suspicious.
    """
    if declared in SILENT_TYPES:
        return None
    if declared in OPENXML_TYPES:
        if kind == "application/zip":
            return None
        return f"the server declared {declared} and the bytes are {kind}"
    if kind == "application/octet-stream":
        if declared in SNIFFABLE_TYPES:
            return f"the server declared {declared} and the bytes are not recognisable as one"
        return None
    if declared != kind:
        return f"the server declared {declared} and the bytes are {kind}"
    return None


def check_download(
    path: Path,
    *,
    max_bytes: int,
    declared_mime: Optional[str] = None,
    allowed_extensions: Optional[Iterable[str]] = None,
    name: Optional[str] = None,
) -> Dict[str, Any]:
    """Refuse a downloaded file that is not what its name claims.

    ``name`` is the name the far side suggested, which is the name the file will
    carry; the temp file's own name is meaningless.
    """
    path = Path(path)
    size = path.stat().st_size
    if size > int(max_bytes):
        raise TransferRefused(f"the download is {size} bytes, over the {int(max_bytes)} byte limit")
    name = sanitize_filename(name or path.name)
    extension = _extension(name)
    if extension in DANGEROUS_EXTENSIONS:
        raise TransferRefused(f"{extension} is never a download")
    if allowed_extensions is not None:
        # A caller that names its types gets exactly those; the default is the
        # denylist plus the magic check, because a browser cannot know every
        # harmless extension a site will serve.
        allowed = {
            (str(item).lower() if str(item).startswith(".") else "." + str(item).lower())
            for item in allowed_extensions
        }
        if extension not in allowed:
            raise TransferRefused(f"{extension or 'no extension'} is not an allowed download type")
    with path.open("rb") as handle:
        # A script tag can sit past the first 512 bytes of an SVG or an HTML file.
        head = handle.read(8192)
    kind = sniff(head)
    if kind in ("application/x-msdownload", "application/x-executable",
                "application/x-mach-binary", "text/x-shellscript"):
        raise TransferRefused(f"the bytes are {kind}, whatever the name says")
    if kind == "text/html" and extension not in (".html", ".htm", ".txt"):
        raise TransferRefused("the bytes are a web page, not the file the name claims")
    if kind == "image/svg+xml":
        # SVG is executable content: an onload handler needs no <script> tag, so
        # the type itself is refused rather than pattern-matched for one.
        raise TransferRefused("the bytes are an SVG, which is executable content")
    if declared_mime:
        declared = str(declared_mime).split(";")[0].strip().lower()
        conflict = _declared_conflict(declared, kind)
        if conflict:
            raise TransferRefused(conflict)
    if extension == ".pdf" and kind != "application/pdf":
        raise TransferRefused("a .pdf whose bytes are not a PDF")
    if extension in (".png", ".jpg", ".jpeg", ".gif", ".webp") and not kind.startswith("image/"):
        raise TransferRefused(f"a {extension} whose bytes are not an image")
    if extension == ".zip" and kind != "application/zip":
        raise TransferRefused("a .zip whose bytes are not a zip")
    if kind == "application/zip":
        # .docx, .xlsx, .pptx and anything else carrying zip magic is a zip, and a
        # zip bomb does not care what it is called.
        inspect_zip(path)
    return {"name": name, "size": size, "mime": kind, "extension": extension}


def inspect_zip(path: Path, *, max_entries: int = MAX_ZIP_ENTRIES,
                max_uncompressed: int = MAX_ZIP_UNCOMPRESSED,
                max_ratio: float = MAX_ZIP_RATIO) -> Dict[str, Any]:
    """Refuse a zip that would fill the disk, or that writes outside itself."""
    path = Path(path)
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            if len(infos) > max_entries:
                raise TransferRefused(f"the zip has {len(infos)} entries, over {max_entries}")
            total = sum(info.file_size for info in infos)
            compressed = sum(info.compress_size for info in infos) or 1
            if total > max_uncompressed:
                raise TransferRefused("the zip expands past the size limit")
            if total / compressed > max_ratio:
                raise TransferRefused("the zip expands far past its compressed size")
            for info in infos:
                name = info.filename.replace("\\", "/")
                if name.startswith("/") or ".." in name.split("/") or ":" in name.split("/")[0]:
                    raise TransferRefused(f"the zip holds an unsafe path: {name[:80]}")
            return {"entries": len(infos), "uncompressed": total, "ratio": total / compressed}
    except zipfile.BadZipFile as exc:
        raise TransferRefused("the zip cannot be read") from exc


def install(source: Path, target_dir: Path, name: str) -> Path:
    """Copy a checked file into its directory atomically, refusing symlinks."""
    source = Path(source)
    directory = Path(target_dir)
    # The symlink check comes before the directory is created, and it uses lstat:
    # exists() answers False for a broken symlink, which is exactly the one an
    # attacker leaves behind.
    if directory.is_symlink() or (directory.exists() and os.path.islink(directory)):
        raise TransferRefused("the download directory is a symlink")
    directory.mkdir(parents=True, exist_ok=True)
    root = Path(os.path.realpath(directory))
    target = root / sanitize_filename(name)
    if os.path.islink(target):
        raise TransferRefused("the download target is a symlink")
    if Path(os.path.realpath(target)).parent != root:
        raise TransferRefused("the download target escapes its directory")
    handle, temporary_name = tempfile.mkstemp(dir=str(root), prefix=".sov-download-", suffix=".part")
    temporary = Path(temporary_name)
    try:
        with source.open("rb") as reader, os.fdopen(handle, "wb") as writer:
            while True:
                chunk = reader.read(1024 * 1024)
                if not chunk:
                    break
                writer.write(chunk)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def check_upload(
    path: Any,
    *,
    allowed_roots: Sequence[Any],
    max_bytes: int,
    allowed_extensions: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Refuse an upload that is a symlink, a device, or somebody's secret."""
    candidate = Path(str(path))
    if candidate.is_symlink():
        raise TransferRefused("the upload source is a symlink")
    resolved = Path(os.path.realpath(candidate))
    roots = [Path(os.path.realpath(str(root))) for root in allowed_roots]
    if not any(resolved == root or root in resolved.parents for root in roots):
        raise TransferRefused("the upload source is outside every allowed root")
    if not resolved.is_file():
        raise TransferRefused("the upload source is not a regular file")
    size = resolved.stat().st_size
    if size > int(max_bytes):
        raise TransferRefused(f"the upload is {size} bytes, over the {int(max_bytes)} byte limit")
    name = resolved.name
    lowered = name.lower()
    if lowered in SENSITIVE_NAMES or lowered.endswith(SENSITIVE_SUFFIXES):
        raise TransferRefused(f"{name} is a secret this operator will not hand over")
    if any(lowered.startswith(prefix) for prefix in SENSITIVE_PREFIXES):
        raise TransferRefused(f"{name} is a secret this operator will not hand over")
    parts = {part.lower() for part in resolved.parts}
    if ".git" in parts:
        raise TransferRefused("a file inside .git is not an upload")

    extension = _extension(name)
    if extension in DANGEROUS_EXTENSIONS:
        raise TransferRefused(f"{extension} is never an upload")
    with resolved.open("rb") as handle:
        head = handle.read(8192)
    kind = sniff(head)
    if kind in ("application/x-msdownload", "application/x-executable",
                "application/x-mach-binary", "text/x-shellscript", "image/svg+xml"):
        raise TransferRefused(f"the upload's bytes are {kind}, whatever the name says")
    if allowed_extensions is not None:
        allowed = {
            (str(item).lower() if str(item).startswith(".") else "." + str(item).lower())
            for item in allowed_extensions
        }
        if extension not in allowed:
            raise TransferRefused(f"{extension or 'no extension'} is not an allowed upload type")
    return {"path": str(resolved), "name": name, "size": size}
