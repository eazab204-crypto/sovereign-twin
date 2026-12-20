"""The office team: inspect, draft, transform and convert documents, honestly.

Nothing here renders a PDF or runs an office binary. It reads what it can parse,
writes Markdown, text or JSON inside its own root, transforms a table
deterministically, and reports a conversion as unavailable while naming the
binaries it looked for. A document it cannot read is a refusal, not a summary.
"""
from __future__ import annotations

import csv
import io
import json
import shutil
from typing import Any, Dict, List, Mapping

from core.agents.contract import AgentResult, ContractError, SubAgentManifest, credential_keys
from core.agents.teams._common import (
    escape_csv_cell,
    make_operation_resolver,
    read_capped_utf8,
    stream_sha256,
    write_contained_file,
)

READABLE = (".md", ".txt", ".csv", ".tsv", ".json")
WRITABLE = (".md", ".txt", ".json")
TABLE_EXTENSIONS = (".csv", ".tsv")
CONVERT_TARGETS = ("pdf", "docx", "pptx", "xlsx")
CONVERT_BINARIES = ("libreoffice", "soffice", "pandoc")

MANIFEST = SubAgentManifest(
    name="office",
    team="office",
    version="1.0.0",
    description="inspects, drafts, transforms and reports on documents without a word processor",
    capabilities=("doc_inspect", "doc_draft", "table_transform", "doc_convert"),
    allowed_tools=(),
    allowed_adapters=(),
    side_effects="local_write",
    requires_approval=True,
    timeout_s=120.0,
    max_output_bytes=512 * 1024,
    input_schema={
        "type": "object",
        "properties": {
            "action": {"type": "string"},
            "source_path": {"type": "string"},
            "output_path": {"type": "string"},
            "overwrite": {"type": "boolean"},
            "title": {"type": "string"},
            "sections": {"type": "array", "items": {"type": "object"}},
            "values": {"type": "object"},
            "max_rows": {"type": "integer"},
            "select_columns": {"type": "array", "items": {"type": "string"}},
            "filter_eq": {"type": "object"},
            "sort_by": {"type": "string"},
            "reverse": {"type": "boolean"},
            "escape_formulas": {"type": "boolean"},
            "target_format": {"type": "string"},
        },
        "required": ["action"],
        "additionalProperties": False,
    },
    output_schema={
        "type": "object",
        "properties": {
            "action": {"type": "string"},
            "byte_size": {"type": "integer"},
            "sha256": {"type": "string"},
            "truncated": {"type": "boolean"},
            "line_count": {"type": "integer"},
            "word_count": {"type": "integer"},
            "summary": {"type": "object"},
            "text": {"type": "string"},
            "rows": {"type": "array", "items": {"type": "object"}},
            "row_count": {"type": "integer"},
            "headers": {"type": "array", "items": {"type": "string"}},
            "artifact": {"type": "object"},
            "checked_binaries": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["action"],
        "additionalProperties": False,
    },
)

OPERATION_CAPABILITIES: Dict[str, str] = {
    "doc_inspect": "doc_inspect",
    "doc_draft": "doc_draft",
    "table_transform": "table_transform",
    "doc_convert": "doc_convert",
}

resolve_office_capability = make_operation_resolver(OPERATION_CAPABILITIES,
                                                    field_label="action")


def _source(context: Any, inputs: Mapping[str, Any]) -> Any:
    path = str(inputs.get("source_path") or "").strip()
    if not path:
        raise ContractError("this action needs a source_path")
    source = context.path(path, root="office")
    if not source.is_file():
        raise ContractError(f"{path} is not a file in office_root")
    return source


def _inspect(context: Any, inputs: Mapping[str, Any]) -> Dict[str, Any]:
    source = _source(context, inputs)
    suffix = source.suffix.lower()
    if suffix not in READABLE:
        raise ContractError(f"{source.name} is {suffix or 'extensionless'}; doc_inspect reads "
                            f"{list(READABLE)} and never a binary")
    text, truncated = read_capped_utf8(source)
    lines = text.splitlines()
    summary: Dict[str, Any] = {"format": suffix.lstrip(".")}
    if suffix == ".md":
        summary["headings"] = [line.lstrip("#").strip() for line in lines
                               if line.startswith("#")]
    elif suffix in TABLE_EXTENSIONS:
        rows = list(csv.reader(io.StringIO(text),
                               delimiter="\t" if suffix == ".tsv" else ","))
        summary["headers"] = rows[0] if rows else []
        summary["row_count"] = max(0, len(rows) - 1)
    elif suffix == ".json":
        try:
            loaded = json.loads(text)
        except ValueError as exc:
            raise ContractError(f"{source.name} is not JSON: {exc}") from exc
        summary["top_level"] = type(loaded).__name__
        if isinstance(loaded, Mapping):
            summary["keys"] = sorted(str(key) for key in loaded)
    return {"action": "doc_inspect", "byte_size": source.stat().st_size,
            "sha256": stream_sha256(source), "truncated": truncated,
            "line_count": len(lines),
            "word_count": len(text.split()), "summary": summary,
            "untrusted": True}


def _draft(context: Any, inputs: Mapping[str, Any]) -> Dict[str, Any]:
    title = str(inputs.get("title") or "").strip()
    if not title:
        raise ContractError("doc_draft needs a title")
    sections = inputs.get("sections") or []
    if not isinstance(sections, list) or not sections:
        raise ContractError("doc_draft needs at least one section")
    values = inputs.get("values") or {}
    if not isinstance(values, Mapping):
        raise ContractError("values has to be an object")
    offending = credential_keys(values)
    if offending:
        raise ContractError(f"values carries credential-shaped keys {sorted(set(offending))}; "
                            "a template is not a place for a secret")
    rendered = [f"# {title}", ""]
    for index, section in enumerate(sections):
        if not isinstance(section, Mapping):
            raise ContractError(f"section {index} is not an object")
        heading = str(section.get("heading") or "").strip()
        body = str(section.get("body") or "")
        if not heading:
            raise ContractError(f"section {index} has no heading")
        for key, value in values.items():
            body = body.replace("{{" + str(key) + "}}", str(value))
        rendered.append(f"## {heading}")
        rendered.append("")
        rendered.append(body)
        rendered.append("")
    text = "\n".join(rendered)
    if "{{" in text or "}}" in text:
        raise ContractError("a {{placeholder}} was left unresolved; doc_draft fails closed "
                            "rather than shipping a template")
    if "[TODO]" in text:
        raise ContractError("[TODO] is still in the draft; doc_draft fails closed")
    result: Dict[str, Any] = {"action": "doc_draft", "text": text}
    output_path = str(inputs.get("output_path") or "")
    if output_path:
        result["artifact"] = write_contained_file(
            context, output_path, text.encode("utf-8"), root_label="office",
            allowed_extensions=WRITABLE, overwrite=bool(inputs.get("overwrite", False)))
    return result


def _table(context: Any, inputs: Mapping[str, Any]) -> Dict[str, Any]:
    source = _source(context, inputs)
    suffix = source.suffix.lower()
    if suffix not in TABLE_EXTENSIONS:
        raise ContractError(f"{source.name} is {suffix or 'extensionless'}; table_transform "
                            f"reads {list(TABLE_EXTENSIONS)}")
    text, truncated = read_capped_utf8(source)
    if truncated:
        raise ContractError(f"{source.name} exceeds the read cap; a table transform over "
                            "half a file would filter and export a table that is not there")
    # csv.reader, not DictReader: DictReader collapses two columns with the same
    # name into the last one before any duplicate check can see it, which left the
    # guard below dead. The raw header line is checked first, and the rows are
    # built from it so a header-only file still reports its columns.
    reader = csv.reader(io.StringIO(text), delimiter="\t" if suffix == ".tsv" else ",")
    raw_headers = next(reader, None)
    headers = [str(header) for header in raw_headers or []]
    if len(set(headers)) != len(headers):
        raise ContractError("the table has duplicate headers")
    rows: List[Dict[str, Any]] = []
    for line_number, values in enumerate(reader, start=2):
        if not values or all(not str(value).strip() for value in values):
            continue
        if len(values) > len(headers):
            raise ContractError(
                f"{source.name} line {line_number} has {len(values)} fields and the header "
                f"has {len(headers)}; the extra ones have no column name")
        rows.append({header: str(values[index]) if index < len(values) else ""
                     for index, header in enumerate(headers)})
    columns = inputs.get("select_columns")
    if columns is not None:
        if not isinstance(columns, list) or not columns:
            raise ContractError("select_columns has to be a non-empty list")
        for column in columns:
            if str(column) not in headers:
                raise ContractError(f"{column!r} is not a column of this table {headers}")
    max_rows = inputs.get("max_rows")
    if max_rows is not None:
        if isinstance(max_rows, bool) or not isinstance(max_rows, int) or max_rows < 0:
            raise ContractError(f"max_rows has to be an integer >= 0, not {max_rows!r}")
    filters = inputs.get("filter_eq")
    if filters is not None:
        if not isinstance(filters, Mapping):
            raise ContractError("filter_eq has to be an object")
        for column, wanted in filters.items():
            if str(column) not in headers:
                raise ContractError(f"{column!r} is not a column of this table {headers}")
        rows = [row for row in rows
                if all(str(row.get(str(column), "")) == str(wanted)
                       for column, wanted in filters.items())]
    sort_by = str(inputs.get("sort_by") or "")
    if sort_by:
        if sort_by not in headers:
            raise ContractError(f"{sort_by!r} is not a column of this table {headers}")
        rows.sort(key=lambda row: str(row.get(sort_by, "")),
                  reverse=bool(inputs.get("reverse", False)))
    # The cap comes after filtering and sorting: a limit applied first would cut
    # rows the caller asked for and then filter the survivors, which is not what
    # "the top ten matching rows" means.
    if max_rows is not None:
        rows = rows[:max_rows]
    # Projection comes last: a caller can filter and sort by a column it does not
    # keep, which is the whole point of asking for a subset.
    if columns is not None:
        rows = [{str(column): row.get(str(column), "") for column in columns} for row in rows]
        headers = [str(column) for column in columns]
    result: Dict[str, Any] = {"action": "table_transform", "rows": rows,
                              "row_count": len(rows), "headers": headers,
                              "untrusted": True}
    output_path = str(inputs.get("output_path") or "")
    if output_path:
        suffix_out = "." + output_path.rsplit(".", 1)[-1].lower() if "." in output_path else ""
        escape = bool(inputs.get("escape_formulas", True))
        if suffix_out == ".json":
            data = json.dumps(rows, indent=2, sort_keys=True).encode("utf-8")
        elif suffix_out in TABLE_EXTENSIONS:
            separator = "\t" if suffix_out == ".tsv" else ","
            buffer = io.StringIO()
            writer = csv.writer(buffer, delimiter=separator, lineterminator="\n")
            writer.writerow([escape_csv_cell(header) if escape else header for header in headers])
            for row in rows:
                writer.writerow([escape_csv_cell(row.get(header, "")) if escape
                                 else row.get(header, "") for header in headers])
            data = buffer.getvalue().encode("utf-8")
        else:
            raise ContractError(f"{output_path!r} has to end with .csv, .tsv or .json")
        result["artifact"] = write_contained_file(
            context, output_path, data, root_label="office",
            allowed_extensions=(".csv", ".tsv", ".json"),
            overwrite=bool(inputs.get("overwrite", False)))
    return result


def _convert(context: Any, inputs: Mapping[str, Any]) -> Dict[str, Any]:
    source = _source(context, inputs)
    target = str(inputs.get("target_format") or "").lower()
    if target not in CONVERT_TARGETS:
        raise ContractError(f"{target!r} is not one of {list(CONVERT_TARGETS)}")
    found = [name for name in CONVERT_BINARIES if shutil.which(name)]
    # Looked for, never run: this plugin has no subprocess and says so.
    raise _Unavailable(
        f"converting {source.name} to {target} needs an office binary; checked "
        f"{list(CONVERT_BINARIES)} and found {found or 'none'}, and this plugin never runs one")


class _Unavailable(Exception):
    """An action whose dependency is not here, as opposed to a refusal."""


class OfficeAgent:
    manifest = MANIFEST

    def run(self, context: Any, inputs: Dict[str, Any]) -> AgentResult:
        action = str(inputs.get("action") or "")
        try:
            resolve_office_capability(
                action, requested=getattr(context, "capability", "") or None,
                allowed=context.manifest.capabilities)
            if action == "doc_inspect":
                output = _inspect(context, inputs)
            elif action == "doc_draft":
                output = _draft(context, inputs)
            elif action == "table_transform":
                output = _table(context, inputs)
            else:
                output = _convert(context, inputs)
        except _Unavailable as exc:
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="unavailable", output={"action": action},
                               error=str(exc))
        except ContractError as exc:
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed", output={"action": action}, error=str(exc))
        except Exception as exc:  # noqa: BLE001 - a missing root is a result
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="unavailable", output={"action": action},
                               error=f"{type(exc).__name__}: {exc}")
        output.setdefault("action", action)
        return AgentResult(ok=True, agent=MANIFEST.name, team=MANIFEST.team,
                           status="completed", output=output,
                           untrusted=bool(output.pop("untrusted", False)))
