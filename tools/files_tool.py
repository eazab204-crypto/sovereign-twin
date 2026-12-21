"""Handing a file to him: verified first, then placed where he can take it.

A download that lands in a folder he cannot see is not an outcome. This worker
is the last step: it checks the file is real (a file at all, not empty, and its
bytes agree with its name), copies it into the delivered folder through the
delivery engine, and reports exactly what was delivered - name, size, checksum
and where it now lives.

The brain can then say what it handed him, with numbers, instead of naming a
path in a scratch directory and calling that delivery.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Dict

from tools.base_tool import BaseTool, ToolError


class FilesTool(BaseTool):
    """Deliver a file to the owner, or say what a file is."""

    name = "files"
    description = (
        "Hand a file to the owner. Give it the path of a file that already exists "
        "(a download, a generated document, a script's output); it checks the file "
        "is real, copies it into the delivered folder, and comes back with the name, "
        "the size, the checksum and where it now is. Use it as the last step of any "
        "job that produces a file - a path in a scratch folder is not a delivery."
    )
    parameters_schema: Dict[str, Any] = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["deliver", "inspect"],
                       "description": "deliver the file to him, or just say what it is"},
            "path": {"type": "string", "description": "the file to deliver or inspect"},
            "name": {"type": "string", "description": "an optional folder name for the delivery"},
        },
        "required": ["action", "path"],
    }

    def __init__(self, engine: Any) -> None:
        super().__init__()
        self.engine = engine

    async def execute(self, **kwargs: Any) -> Dict[str, Any]:
        action = str(kwargs.get("action") or "").strip().lower()
        path = str(kwargs.get("path") or "").strip()
        if not path:
            raise ToolError("files: needs a path")
        if action == "deliver":
            return self._deliver(path, kwargs.get("name"))
        if action == "inspect":
            return self._inspect(path)
        raise ToolError(f"files: unknown action {action!r}; use deliver or inspect")

    # ------------------------------------------------------------- actions
    def _inspect(self, path: str) -> Dict[str, Any]:
        try:
            info = self.engine.inspect(path)
        except Exception as exc:  # noqa: BLE001 - a refusal is a result
            raise ToolError(f"files: {exc}") from exc
        return {"ok": True, "action": "inspect", "path": str(info.path),
                "file_name": info.name, "byte_size": info.byte_size,
                "mime_type": info.mime_type, "sha256": info.sha256,
                "text": f"{info.name}: {info.byte_size} bytes, {info.mime_type}, "
                        f"sha256 {info.sha256}"}

    def _deliver(self, path: str, name: Any) -> Dict[str, Any]:
        try:
            result = self.engine.deliver(path, name=str(name) if name else None)
        except Exception as exc:  # noqa: BLE001 - a refusal is a result
            raise ToolError(f"files: {exc}") from exc
        data = result.as_dict() if hasattr(result, "as_dict") else dict(result or {})
        artifacts = data.get("artifacts") or []
        where = [str(item.get("path") or "") for item in artifacts if item.get("path")]
        first = Path(where[0]) if where else None
        sha256 = data.get("original_sha256") or (
            hashlib.sha256(first.read_bytes()).hexdigest() if first and first.is_file() else "")
        size = data.get("delivered_bytes") or data.get("original_bytes") or 0
        name_on_disk = first.name if first else str(path)
        warnings = data.get("warnings") or []
        return {
            "ok": True,
            "action": "deliver",
            "status": data.get("status") or "delivered",
            "file_name": name_on_disk,
            "byte_size": size,
            "sha256": sha256,
            "path": str(first) if first else "",
            "delivered": where,
            "warnings": warnings,
            "text": f"delivered {name_on_disk}, {size} bytes, sha256 {sha256}"
                    + (f" ({'; '.join(warnings)})" if warnings else ""),
        }
