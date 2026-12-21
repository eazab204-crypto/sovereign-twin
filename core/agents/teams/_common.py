"""The shared machinery the Wave-2 teams all need, written once.

Nothing here decides anything about a domain: it reads a file without lying about
how much of it was read, writes one inside a root without following a symlink,
parses a date and a decimal strictly enough that an approval binding cannot drift,
and turns a table of operations into a resolver. Every one of these has a test
that fails when the guard is removed, because each is a place where a quiet
fallback would be worse than a refusal.
"""
from __future__ import annotations

import codecs
import csv
import hashlib
import io
import os
import re
import tempfile
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple

from core.agents.contract import ContractError, PermissionDenied

#: What a digest is read in, and what a capped read stops at.
CHUNK = 65536
CAP_BYTES = 200_000
CAP_CHARS = CAP_BYTES

_DECIMAL = re.compile(r"^-?\d+(\.\d+)?$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_CSV_DANGER = ("=", "+", "-", "@", "\t", "\r")
_EXECUTABLE = (".exe", ".bat", ".cmd", ".com", ".scr", ".msi", ".sh", ".ps1", ".py", ".js")


def stream_sha256(path: Any, chunk_size: int = CHUNK) -> str:
    """The digest of a file, read in blocks so a large file is never held whole."""
    hasher = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(chunk_size), b""):
            hasher.update(block)
    return hasher.hexdigest()


def read_capped_utf8(path: Any, max_bytes: int = CAP_BYTES,
                     max_chars: int = CAP_CHARS) -> Tuple[str, bool]:
    """A UTF-8 text file up to a byte cap, decoded without splitting a character.

    Returns the text and whether anything was left out. The incremental decoder
    buffers a partial sequence at the cap instead of raising, and ``final`` is only
    true when the read ended before the cap, so a character cut in half becomes one
    replacement character rather than an error.
    """
    # One byte past the cap: a file of exactly max_bytes is whole, and reading
    # only max_bytes could not tell it apart from one that was cut.
    with Path(path).open("rb") as handle:
        chunk = handle.read(max_bytes + 1)
    whole = len(chunk) <= max_bytes
    chunk = chunk[:max_bytes]
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    text = decoder.decode(chunk, final=whole)
    truncated = not whole or len(text) > max_chars
    return text[:max_chars], truncated


def write_contained_file(context: Any, relative_path: Any, data: bytes, *,
                         root_label: str, allowed_extensions: Tuple[str, ...],
                         overwrite: bool = False) -> Dict[str, Any]:
    """Write one file inside a root the context owns, and say what was written.

    Every refusal here is a rule: the path is resolved through the context so ``..``
    and an absolute path are refused, the extension is checked against the list the
    caller declared (and never against anything executable), an existing file is
    kept unless the caller said otherwise, a symlink destination is refused rather
    than followed, and the write is atomic so a reader never sees half a file.
    """
    # An absolute path and a ".." are refused before anything on disk is looked at,
    # through the context so the refusal is audited like every other contained
    # path. Then the symlink check, which has to come before resolution: resolving
    # a link is exactly what following it means, and the point is not to write
    # through it. Every component beneath the root is checked, not just the leaf.
    relative = Path(str(relative_path))
    if relative.is_absolute() or ".." in relative.parts:
        # context.path refuses these and writes the subagent_path_denied record.
        context.path(relative_path, root=root_label)
        raise PermissionDenied(
            f"{relative_path!r} is absolute or climbs out of {root_label}; this writer "
            "stays inside its root")
    lexical = context.root(root_label)
    for part in relative.parts:
        lexical = lexical / part
        if lexical.is_symlink():
            raise ContractError(f"{relative_path!r} is a symlink; refusing to write through it")
    target = context.path(relative_path, root=root_label)
    suffix = target.suffix.lower()
    if suffix in _EXECUTABLE:
        raise ContractError(f"{relative_path!r} is an executable extension; this writer never "
                            "produces one")
    allowed = tuple(str(extension).lower() for extension in allowed_extensions)
    if suffix not in allowed:
        raise ContractError(
            f"{relative_path!r} ends with {suffix!r}; this action writes {list(allowed)}")
    if target.exists() and not overwrite:
        raise ContractError(f"{relative_path!r} already exists; pass overwrite to replace it")
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=str(target.parent), prefix=".write-", suffix=suffix)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
        os.replace(temporary, target)
    except BaseException:
        if os.path.exists(temporary):
            os.unlink(temporary)
        raise
    # as_posix: the path is reported to another step that compares it, so it
    # reads the same on Windows as on Linux.
    return {"path": Path(relative_path).as_posix(), "sha256": stream_sha256(target),
            "byte_size": len(data), "untrusted": True}


def read_table(text: str, label: str, *,
               delimiter: str = ",") -> Tuple[List[str], List[Dict[str, str]]]:
    """A delimited table read as written: the raw header line first, rows built from it.

    csv.DictReader collapses two columns with the same name before any duplicate
    check can see them, and it drops a row's extra fields under the key ``None``.
    Reading with csv.reader and checking the header line itself keeps both rules
    alive: a duplicate header is refused, a row longer than the header is refused
    rather than trimmed, and a short row is filled with empty strings.
    """
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    raw_headers = next(reader, None)
    headers = [str(header).strip() for header in raw_headers or []]
    if len(set(headers)) != len(headers):
        raise ContractError(f"{label} has duplicate headers: {headers}")
    rows: List[Dict[str, str]] = []
    for line_number, values in enumerate(reader, start=2):
        if not values or all(not str(value).strip() for value in values):
            continue
        if len(values) > len(headers):
            raise ContractError(
                f"{label} line {line_number} has {len(values)} fields and the header has "
                f"{len(headers)}; the extra ones have no column name")
        rows.append({header: str(values[index]) if index < len(values) else ""
                     for index, header in enumerate(headers)})
    return headers, rows


def parse_iso_date(value: Any, field_name: str) -> date:
    """A strict YYYY-MM-DD date. A timestamp, a bool or an empty string is not one."""
    if not isinstance(value, str) or not _DATE.match(value.strip()) or value != value.strip():
        raise ContractError(f"{field_name} must be a YYYY-MM-DD date, not {value!r}")
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ContractError(f"{field_name} is not a real date: {value!r} ({exc})") from exc


def parse_decimal(value: Any, field_name: str, *, allow_negative: bool = False,
                  allow_zero: bool = True) -> Decimal:
    """A decimal written as a string, so nothing is lost on the way in or out.

    A float is refused rather than converted: 0.1 + 0.2 is not 0.3 in binary, and an
    approval binding is a digest of the payload, so the number has to be the number.
    """
    if isinstance(value, bool) or not isinstance(value, str):
        raise ContractError(f"{field_name} must be a decimal string, not "
                            f"{type(value).__name__}")
    text = value
    if text != text.strip():
        raise ContractError(f"{field_name} has whitespace around it: {value!r}")
    if not _DECIMAL.match(text):
        raise ContractError(f"{field_name} is not a plain decimal: {value!r}")
    try:
        number = Decimal(text)
    except InvalidOperation as exc:
        raise ContractError(f"{field_name} is not a decimal: {value!r}") from exc
    if not number.is_finite():
        raise ContractError(f"{field_name} is not finite: {value!r}")
    if number < 0 and not allow_negative:
        raise ContractError(f"{field_name} cannot be negative: {value!r}")
    if number == 0 and not allow_zero:
        raise ContractError(f"{field_name} has to be greater than zero")
    return number


def money_str(value: Any) -> str:
    """Two places, half up, as a string: money never becomes a float."""
    return str(Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def ratio_str(value: Any) -> str:
    """Four places, half up, as a string."""
    return str(Decimal(value).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))


def escape_csv_cell(value: Any) -> str:
    """A cell a spreadsheet cannot read as a formula."""
    text = "" if value is None else str(value)
    if text[:1] in _CSV_DANGER:
        return "'" + text
    return text


def make_operation_resolver(operation_capabilities: Mapping[str, str], *,
                            field_label: str = "action") -> Any:
    """A resolver for one team's table, with the same rules comms uses.

    Unknown operation, a capability this runtime does not offer, and a requested
    capability that is not the operation's own are all refusals.
    """
    table = dict(operation_capabilities)

    def resolve(operation: Any, requested: Any = None, *, allowed: Any = None) -> str:
        name = str(operation or "")
        if not name:
            raise ContractError(f"no {field_label} was named")
        if name not in table:
            raise ContractError(
                f"{name!r} is not a {field_label} this agent performs; it performs "
                f"{sorted(table)}")
        required = table[name]
        if allowed is not None and required not in tuple(allowed):
            raise ContractError(
                f"{name!r} belongs to {required!r}, which this runtime does not offer; it "
                f"offers {sorted(allowed)}")
        if requested is not None and str(requested) != required:
            raise ContractError(
                f"{name!r} belongs to the capability {required!r}, not {str(requested)!r}")
        return required

    return resolve
