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

#: Every operation this plugin performs: the adapter, whether it only reads, the
#: attribute the adapter must have, and the call itself. The Phase 4 adapters do
#: not share a signature - GitHub is ``request(method, path, payload)``, Gmail is
#: ``create_draft(raw)`` / ``send_draft(raw, thread_id)`` / ``delete_draft(id)``,
#: Telegram is ``send_message(chat_id, text)`` - so each operation names its own
#: call rather than a method name that may not exist on the object it is given.
#: An operation that is not in this table is refused: the previous version guessed
#: the adapter from the operation's spelling and fell back to Telegram, which sent
#: ``send_email`` to the wrong service.
def _github(default_method: str, *, allowed_methods: Any) -> Any:
    """A GitHub call: ``request(method, path, payload)``, the adapter's own shape.

    The method is not the caller's to choose freely: a read that could be sent as
    DELETE is a write with a read's label on it. Each operation allows the methods
    it is, and nothing else.
    """

    def call(adapter: Any, target: str, payload: Dict[str, Any]) -> Any:
        allowed = tuple(str(method).upper() for method in allowed_methods)
        method = str(payload.get("method") or default_method).upper()
        if method not in allowed:
            raise ValueError(
                f"method {method!r} is not allowed for this operation; allowed: {list(allowed)}")
        raw_path = payload.get("path")
        path = str(raw_path or "").strip()
        # One guard, not two: an absent path and a padded one are the same refusal,
        # and two checks for it meant a mutation on either one survived.
        if not path or path != raw_path:
            raise ValueError(f"payload['path'] is {raw_path!r}; a github operation needs a path "
                             "with no leading or trailing whitespace, because the adapter is "
                             "called request(method, path, payload)")
        return adapter.request(method, path, payload=payload.get("payload"))

    return call


def _gmail_send(adapter: Any, target: str, payload: Dict[str, Any]) -> Any:
    raw = str(payload.get("raw") or "")
    if not raw:
        raise ValueError("send_email needs payload['raw']: the RFC 822 message to send")
    return adapter.send_draft(raw, thread_id=str(payload.get("thread_id") or ""))


def _gmail_create(adapter: Any, target: str, payload: Dict[str, Any]) -> Any:
    raw = str(payload.get("raw") or "")
    if not raw:
        raise ValueError("create_draft needs payload['raw']")
    return adapter.create_draft(raw)


def _gmail_delete(adapter: Any, target: str, payload: Dict[str, Any]) -> Any:
    draft_id = str(payload.get("draft_id") or target)
    if not draft_id:
        raise ValueError("delete_draft needs payload['draft_id']")
    return adapter.delete_draft(draft_id)


def _telegram(adapter: Any, target: str, payload: Dict[str, Any]) -> Any:
    text = str(payload.get("text") or "")
    if not text:
        raise ValueError("send_telegram needs payload['text']")
    return adapter.send_message(target, text)


#: Which capability each operation belongs to. The CLI, the bridge and the plugin
#: all read this one table, so a write cannot be audited, bound or approved under
#: a read's name by naming the wrong one.
OPERATION_CAPABILITIES: Dict[str, str] = {
    "send_email": "send_email",
    "create_draft": "send_email",
    "delete_draft": "send_email",
    "post_github": "post_github",
    "list_issues": "comms_read",
    "send_telegram": "send_telegram",
}


def resolve_comms_capability(operation: Any, requested: Any = None, *,
                             allowed: Any = None) -> str:
    """The capability this operation belongs to, refusing every disagreement.

    ``requested`` is what a caller says it is doing; it has to be the truth.
    ``allowed`` is the manifest's own list, so a runtime that only has some of the
    connectors refuses an operation whose capability it cannot offer.
    """
    from core.agents.contract import ContractError

    name = str(operation or "")
    if not name:
        raise ContractError("no operation was named")
    if name not in OPERATION_CAPABILITIES:
        raise ContractError(
            f"{name!r} is not an operation this agent performs; it performs "
            f"{sorted(OPERATION_CAPABILITIES)}")
    required = OPERATION_CAPABILITIES[name]
    if allowed is not None and required not in tuple(allowed):
        raise ContractError(
            f"{name!r} belongs to {required!r}, which this runtime does not offer; it offers "
            f"{sorted(allowed)}")
    if requested is not None and str(requested) != required:
        raise ContractError(
            f"{name!r} belongs to the capability {required!r}, not {str(requested)!r}")
    return required


OPERATIONS: Dict[str, Any] = {
    "send_email": ("gmail", False, "send_draft", _gmail_send),
    "create_draft": ("gmail", False, "create_draft", _gmail_create),
    "delete_draft": ("gmail", False, "delete_draft", _gmail_delete),
    "post_github": ("github", False, "request", _github("POST", allowed_methods=("POST",))),
    "list_issues": ("github", True, "request", _github("GET", allowed_methods=("GET",))),
    "send_telegram": ("telegram", False, "send_message", _telegram),
}


class CommsAgent:
    manifest = MANIFEST

    def run(self, context: Any, inputs: Dict[str, Any]) -> AgentResult:
        operation = str(inputs.get("operation") or "")
        if not operation:
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed", output={"operation": "", "read_only": False},
                               error="no operation was named")
        try:
            # One refusal path, and one table. resolve_comms_capability refuses an
            # operation it does not know, so there is no second lookup here that
            # could disagree with it; it also checks the capability this dispatch
            # was routed under, which the CLI and the bridge check too.
            resolve_comms_capability(operation,
                                     requested=getattr(context, "capability", "") or None,
                                     allowed=context.manifest.capabilities)
        except Exception as exc:  # noqa: BLE001 - a refusal is a result
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed",
                               output={"operation": operation, "read_only": False},
                               error=str(exc))
        adapter_name, read_only, attribute, call = OPERATIONS[operation]
        target = str(inputs.get("target") or "")
        payload = dict(inputs.get("payload") or {})
        try:
            adapter = context.adapter(adapter_name)
        except Exception as exc:  # noqa: BLE001 - a missing adapter is reported, not raised
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="unavailable",
                               output={"operation": operation, "read_only": read_only},
                               error=f"no {adapter_name} adapter here: {exc}")
        if not callable(getattr(adapter, attribute, None)):
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="unavailable",
                               output={"operation": operation, "read_only": read_only},
                               error=f"{adapter_name} has no {attribute!r}, which "
                                     f"{operation!r} is performed with")
        try:
            answer = call(adapter, target, payload)
        except ValueError as exc:
            # The operation was named and its payload is missing what the adapter
            # needs. That is a refusal, and it says what was missing.
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed",
                               output={"operation": operation, "read_only": read_only},
                               error=str(exc))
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
