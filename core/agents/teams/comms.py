"""The comms team: the three service connectors, split by what they can change.

Every operation here is either a read or a write, and the split is explicit: a
read runs, a write is gated by the durable approval gate for that exact
``ActionBinding`` and never retried when the answer is ambiguous. The plugin never
sees a token: it asks the connector object it was given, and the gate holds the
approval.
"""
from __future__ import annotations

from typing import Any, Dict, List

from core.agents.contract import AgentResult, SubAgentManifest

MANIFEST = SubAgentManifest(
    name="comms",
    team="comms",
    version="1.0.0",
    description="reads and writes the GitHub, Gmail and Telegram connectors",
    capabilities=("comms_read", "send_email", "post_github", "send_telegram"),
    allowed_tools=(),
    allowed_adapters=("github", "gmail", "telegram"),
    side_effects="external_write",
    requires_approval=True,
    timeout_s=120.0,
    max_output_bytes=256 * 1024,
    input_schema={
        "type": "object",
        "properties": {
            "operation": {"type": "string"},
            "target": {"type": "string"},
            "payload": {"type": "object"},
        },
        "required": ["operation"],
        "additionalProperties": False,
    },
    output_schema={
        "type": "object",
        "properties": {
            "operation": {"type": "string"},
            "read_only": {"type": "boolean"},
            "result": {"type": "object"},
        },
        "required": ["operation", "read_only"],
        "additionalProperties": False,
    },
)

#: Operations that only read. Everything else is a write and is gated.
READ_ONLY = ("list_issues", "get_issue", "list_messages", "get_message", "get_me")


class CommsAgent:
    manifest = MANIFEST

    def run(self, context: Any, inputs: Dict[str, Any]) -> AgentResult:
        operation = str(inputs.get("operation") or "")
        if not operation:
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed", output={"operation": "", "read_only": False},
                               error="no operation was named")
        read_only = operation in READ_ONLY
        target = str(inputs.get("target") or "")
        payload = dict(inputs.get("payload") or {})
        adapter_name = ""
        for candidate in ("github", "gmail", "telegram"):
            if operation.endswith(candidate) or candidate in operation:
                adapter_name = candidate
                break
        if not adapter_name:
            adapter_name = "github" if operation.startswith(("list_issues", "get_issue")) else (
                "gmail" if "message" in operation else "telegram")
        try:
            adapter = context.adapter(adapter_name)
        except Exception as exc:  # noqa: BLE001 - a missing adapter is reported, not raised
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="unavailable",
                               output={"operation": operation, "read_only": read_only},
                               error=f"no {adapter_name} adapter here: {exc}")
        call = getattr(adapter, operation, None)
        if not callable(call):
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="unavailable",
                               output={"operation": operation, "read_only": read_only},
                               error=f"{adapter_name} has no {operation!r}")
        try:
            answer = call(target, **payload) if target else call(**payload)
        except Exception as exc:  # noqa: BLE001 - a connector failure is a result
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed",
                               output={"operation": operation, "read_only": read_only},
                               error=f"{type(exc).__name__}: {exc}")
        return AgentResult(ok=True, agent=MANIFEST.name, team=MANIFEST.team, status="completed",
                           output={"operation": operation, "read_only": read_only,
                                   "result": dict(answer or {}) if isinstance(answer, dict) else {}},
                           untrusted=False,
                           warnings=[] if read_only else ["this operation wrote outside the machine"])
