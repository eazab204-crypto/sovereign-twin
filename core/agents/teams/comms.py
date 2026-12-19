"""The comms team: the three service connectors, split by what they can change.

Every operation here is either a read or a write, and the split is explicit: a
read runs, a write is gated by the durable approval gate for that exact
``ActionBinding`` and never retried when the answer is ambiguous. The plugin never
sees a token: it asks the connector object it was given, and the gate holds the
approval.
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping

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

#: Every operation this plugin will perform, and exactly what it maps to:
#: the adapter, the method called on it, and whether it only reads. An operation
#: that is not in this table is refused - the previous version guessed the adapter
#: from the operation's spelling and fell back to Telegram, which sent
#: ``send_email`` to the wrong service and would have called any method the
#: adapter happened to have.
OPERATIONS = {
    "send_email": ("gmail", "send_email", False),
    "list_messages": ("gmail", "list_messages", True),
    "get_message": ("gmail", "get_message", True),
    "post_github": ("github", "post_github", False),
    "list_issues": ("github", "list_issues", True),
    "get_issue": ("github", "get_issue", True),
    "send_telegram": ("telegram", "send_message", False),
    "get_me": ("telegram", "get_me", True),
}


class CommsAgent:
    manifest = MANIFEST

    def run(self, context: Any, inputs: Dict[str, Any]) -> AgentResult:
        operation = str(inputs.get("operation") or "")
        if not operation:
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed", output={"operation": "", "read_only": False},
                               error="no operation was named")
        chosen = OPERATIONS.get(operation)
        if chosen is None:
            return AgentResult(
                ok=False, agent=MANIFEST.name, team=MANIFEST.team, status="failed",
                output={"operation": operation, "read_only": False},
                error=f"{operation!r} is not an operation this agent performs; it performs "
                      f"{sorted(OPERATIONS)}")
        adapter_name, method_name, read_only = chosen
        target = str(inputs.get("target") or "")
        payload = dict(inputs.get("payload") or {})
        try:
            adapter = context.adapter(adapter_name)
        except Exception as exc:  # noqa: BLE001 - a missing adapter is reported, not raised
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="unavailable",
                               output={"operation": operation, "read_only": read_only},
                               error=f"no {adapter_name} adapter here: {exc}")
        call = getattr(adapter, method_name, None)
        if not callable(call):
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="unavailable",
                               output={"operation": operation, "read_only": read_only},
                               error=f"{adapter_name} has no {method_name!r}")
        try:
            answer = call(target, **payload) if target else call(**payload)
        except Exception as exc:  # noqa: BLE001 - a connector failure is a result
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed",
                               output={"operation": operation, "read_only": read_only},
                               error=f"{type(exc).__name__}: {exc}")
        # A connector that answers with a list is answering; the old code turned
        # anything that was not a dict into {}, which reported an empty result as
        # if the service had said nothing.
        if isinstance(answer, Mapping):
            shaped = dict(answer)
        elif isinstance(answer, (list, tuple)):
            shaped = {"items": list(answer)}
        else:
            shaped = {"value": answer}
        return AgentResult(
            ok=True, agent=MANIFEST.name, team=MANIFEST.team, status="completed",
            output={"operation": operation, "read_only": read_only, "result": shaped},
            # A read from somebody else's service is somebody else's text: it is
            # untrusted, which is what stops it choosing the next tool. A write
            # answer is this plugin's own record of what it did, and is not.
            untrusted=bool(read_only),
            warnings=[] if read_only else ["this operation wrote outside the machine"])
