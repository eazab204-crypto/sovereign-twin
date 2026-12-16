"""The single contract every sovereign-twin capability implements.

Stage 2, 3 and 4 tools (file factory, Unity/Blender studio, GitHub connectors,
the browser operator) plug in by subclassing :class:`BaseTool` and registering
the instance. Nothing in the core changes when they arrive.
"""

from __future__ import annotations

import abc
import asyncio
import inspect
from typing import Any, Dict


class ToolError(RuntimeError):
    """Raised when a tool cannot run at all (bad arguments, missing input)."""


class BaseTool(abc.ABC):
    """Uniform shape: name, description, JSON schema, async execute."""

    name: str = ""
    description: str = ""
    parameters_schema: Dict[str, Any] = {
        "type": "object",
        "properties": {},
        "required": [],
    }

    def __init__(self) -> None:
        if not self.name:
            raise ValueError(f"{type(self).__name__} must define a non-empty name")

    # ------------------------------------------------------------- schema
    def schema(self) -> Dict[str, Any]:
        """JSON-schema view of this tool, ready to hand to a model."""
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters_schema,
        }

    def validate_arguments(self, arguments: Dict[str, Any]) -> None:
        """Cheap structural check: every required key must be present."""
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise ToolError(f"{self.name}: arguments must be an object")
        required = self.parameters_schema.get("required") or []
        missing = [key for key in required if key not in arguments]
        if missing:
            raise ToolError(
                f"{self.name}: missing required argument(s): {', '.join(missing)}"
            )

    # ------------------------------------------------------------ execute
    @abc.abstractmethod
    async def execute(self, **kwargs: Any) -> Dict[str, Any]:
        """Run the tool and always return a dict (never None)."""

    async def safe_execute(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Validate, execute, and convert any failure into a result dict."""
        arguments = dict(arguments or {})
        try:
            self.validate_arguments(arguments)
        except ToolError as exc:
            return {"ok": False, "error": str(exc), "tool": self.name}
        try:
            result = await self.execute(**arguments)
        except Exception as exc:  # noqa: BLE001 - a tool never crashes the loop
            return {
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "tool": self.name,
            }
        if not isinstance(result, dict):
            return {"ok": True, "tool": self.name, "result": result}
        result.setdefault("tool", self.name)
        return result

    def execute_sync(self, **kwargs: Any) -> Dict[str, Any]:
        """Blocking convenience wrapper for scripts and the CLI."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self.safe_execute(kwargs))
        raise ToolError(
            f"{self.name}: execute_sync() cannot run inside a live event loop; "
            "await safe_execute() instead"
        )

    def __call__(self, **kwargs: Any) -> Dict[str, Any]:
        return self.execute_sync(**kwargs)

    def __repr__(self) -> str:
        return f"<{type(self).__name__} name={self.name!r}>"
