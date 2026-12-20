"""The code map as a tool the planner can call.

The map itself is :mod:`core.code_map`. This is the surface: a read-only tool
that answers structural questions about a Python tree - where a name is defined,
what calls it, what breaks if it changes, what one file contains - without a
model call, without a network, and without executing anything it reads.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

from core.code_map import CodeMap
from tools.base_tool import BaseTool, ToolError


class CodeMapTool(BaseTool):
    name = "code_map"
    description = (
        "Structural questions about a Python tree, from the syntax tree: "
        "summary (what is here), outline (what one file defines), define (where a "
        "name is defined), callers (what calls it), impact (what breaks if it changes)."
    )
    parameters_schema: Dict[str, Any] = {
        "type": "object",
        "properties": {
            "action": {"enum": ["summary", "outline", "define", "callers", "impact"]},
            "root": {"type": "string", "description": "the directory to map"},
            "path": {"type": "string", "description": "file for outline, relative to root"},
            "symbol": {"type": "string", "description": "name for define/callers/impact"},
            "depth": {"type": "integer", "description": "impact levels, default 3"},
        },
        "required": ["action", "root"],
        "additionalProperties": False,
    }

    def __init__(self) -> None:
        super().__init__()
        #: The last map built, keyed by its resolved root. A second question about
        #: the same tree costs a query, not another parse of every file.
        self._cache: Dict[str, CodeMap] = {}

    def _map(self, root: Any) -> CodeMap:
        if not root:
            raise ToolError("code_map needs a root: the directory to map")
        resolved = str(Path(str(root)).expanduser().resolve())
        if resolved not in self._cache:
            try:
                self._cache[resolved] = CodeMap.build(resolved)
            except FileNotFoundError as exc:
                raise ToolError(str(exc)) from exc
        return self._cache[resolved]

    async def execute(self, **kwargs: Any) -> Dict[str, Any]:
        action = str(kwargs.get("action") or "summary")
        code_map = self._map(kwargs.get("root"))
        if action == "summary":
            return {"ok": True, "action": action, **code_map.summary()}
        if action == "outline":
            path = str(kwargs.get("path") or "")
            if not path:
                raise ToolError("outline needs a path, relative to the root")
            symbols = code_map.outline(path)
            return {"ok": True, "action": action, "path": path,
                    "symbols": [symbol.as_dict() for symbol in symbols],
                    "count": len(symbols)}
        symbol = str(kwargs.get("symbol") or "").strip()
        if not symbol:
            raise ToolError(f"{action} needs a symbol")
        if action == "define":
            found = code_map.define(symbol)
            return {"ok": True, "action": action, "symbol": symbol,
                    "definitions": [item.as_dict() for item in found],
                    "count": len(found)}
        if action == "callers":
            found = code_map.callers(symbol)
            return {"ok": True, "action": action, "symbol": symbol,
                    "callers": [item.as_dict() for item in found], "count": len(found)}
        if action == "impact":
            depth = int(kwargs.get("depth") or 3)
            return {"ok": True, "action": action, **code_map.impact(symbol, depth=depth)}
        raise ToolError(f"unknown code_map action {action!r}")
