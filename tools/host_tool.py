"""The ``host`` tool: how the twin reaches the machine, and what it comes back with.

One tool, one shape. ``action`` is an operation name from
:mod:`core.host.risk` (``window.list``, ``fs.write``, ``cmd.powershell`` ...), or
one of three bookkeeping actions: ``capabilities``, ``session`` and
``request_approval``. Everything goes through
:class:`core.host.agent.WindowsHostAgent`, so a model-driven call has exactly the
same permission, approval, verification and receipt path as a script.

Two things this adapter refuses to do:

* **It never approves anything.** ``request_approval`` asks the owner and returns
  the pending token; granting it is ``HostPolicy.grant_approval``, which only the
  approval channel calls. A tool that could grant its own request would make the
  gate decorative.
* **It never pretends.** On a machine with no Windows backend the answer is a
  result with ``ok: False`` and the reason, not an exception and not a fake
  success. The planner can then say what it could not do.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from core.host.agent import WindowsHostAgent
from core.host.errors import HostError, HostUnavailable, PolicyDenied
from core.host.risk import NAMES
from core.secrets import SecretRedactor
from tools.base_tool import BaseTool, ToolError

#: The bookkeeping actions, alongside every operation name.
EXTRA_ACTIONS = ("capabilities", "session", "request_approval")


class HostTool(BaseTool):
    """Drive the Windows host: perceive, interact, control, verify, record."""

    name = "host"
    description = (
        "Use the Windows machine this agent runs on. Actions are: "
        "screen.capture, screen.monitors, desktop.state, window.list, window.active, "
        "window.inspect, mouse.move, mouse.click, mouse.scroll, mouse.drag, key.press, "
        "key.hotkey, text.type, window.focus, window.minimize, window.maximize, "
        "window.restore, window.move, window.resize, window.close, app.list, app.launch, "
        "app.close, fs.list, fs.stat, fs.exists, fs.read, fs.mkdir, fs.write, fs.append, "
        "fs.copy, fs.move, fs.rename, fs.delete, cmd.powershell, cmd.cmd, proc.list, "
        "proc.inspect, proc.terminate, plus capabilities, session and request_approval. "
        "Give the operation's own parameters in `parameters`. Every call returns a "
        "receipt with a status: VERIFIED_SUCCESS means the result was observed, "
        "EXECUTED_UNVERIFIED means it ran but could not be proved, APPROVAL_REQUIRED "
        "means the owner has to say yes (call request_approval, then pass the token), "
        "DENIED means policy refused it."
    )
    parameters_schema: Dict[str, Any] = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(NAMES) + list(EXTRA_ACTIONS),
                       "description": "the operation to run"},
            "parameters": {"type": "object",
                           "description": "the operation's own parameters, as its "
                                          "capability entry lists them"},
            "approval_token": {"type": "string",
                               "description": "a token the owner approved for exactly "
                                              "this action"},
            "requester": {"type": "string", "description": "who is asking"},
        },
        "required": ["action"],
    }

    def __init__(self, settings: Any, *, agent: Optional[WindowsHostAgent] = None,
                 gate: Any = None, redactor: Optional[SecretRedactor] = None,
                 session_id: str = "") -> None:
        super().__init__()
        self.settings = settings
        # The session the runtime is running in, so a receipt says which one. The
        # orchestrator passes it; a tool built on its own has none.
        self.session_id = str(session_id or getattr(settings, "session_id", "") or "")
        self._agent = agent
        self._gate = gate
        self.redactor = redactor or SecretRedactor.from_settings(settings)

    # ------------------------------------------------------------- wiring
    def set_approval_channel(self, channel: Any = None, *, gate: Any = None) -> None:
        """Take the gate the rest of the runtime already asks the owner through."""
        if gate is not None:
            self._gate = gate
            # A new gate means a new agent: the policy holds the old one.
            self._agent = None

    def agent(self) -> WindowsHostAgent:
        """The agent, built on first use, with the deployment's own gate."""
        if self._agent is None:
            from core.host.agent import agent_from_settings

            self._agent = agent_from_settings(self.settings, gate=self._gate,
                                              redactor=self.redactor,
                                              session_id=self.session_id)
        return self._agent

    # ------------------------------------------------------------ execute
    async def execute(self, **kwargs: Any) -> Dict[str, Any]:
        action = str(kwargs.get("action") or "").strip()
        if not action:
            raise ToolError("host: an action is required")
        parameters = kwargs.get("parameters") or {}
        if not isinstance(parameters, dict):
            raise ToolError("host: parameters has to be an object")
        try:
            agent = self.agent()
        except HostUnavailable as exc:
            return {"ok": False, "tool": self.name, "status": "UNAVAILABLE",
                    "action": action, "reason": str(exc),
                    "text": f"the host is not available here: {exc}"}
        if action == "capabilities":
            data = agent.capabilities()
            return {"ok": True, "tool": self.name, "action": action, **data,
                    "text": f"{len(data['operations'])} operations on {data['host']}, "
                            f"{len(data['unimplemented'])} classified and not implemented"}
        if action == "session":
            data = agent.session()
            return {"ok": True, "tool": self.name, "action": action, **data,
                    "text": f"session on {data.get('backend')}, interactive={data.get('interactive')}"}
        if action == "request_approval":
            operation = str(parameters.get("operation") or "").strip()
            if not operation:
                raise ToolError("host: request_approval needs parameters.operation")
            try:
                asked = agent.request_approval(operation, parameters.get("parameters") or {},
                                               requester=str(kwargs.get("requester") or "agent"))
            except HostError as exc:
                return {"ok": False, "tool": self.name, "status": "DENIED",
                        "action": action, "reason": str(exc)}
            return {"ok": True, "tool": self.name, "action": action, **asked,
                    "text": f"asked the owner to approve {operation}; the token is "
                            f"{asked['token']} and it expires at {asked['expires_at']}"}
        receipt = agent.execute(action, parameters,
                                requester=str(kwargs.get("requester") or "agent"),
                                approval_token=kwargs.get("approval_token") or None)
        return _as_tool_result(receipt, self.name)


def _as_tool_result(receipt: Dict[str, Any], tool_name: str) -> Dict[str, Any]:
    """One receipt, as the planner reads it: the status, the proof, and a sentence."""
    status = str(receipt.get("status") or "")
    checks = (receipt.get("verification") or {}).get("checks") or []
    failed = [check for check in checks if not check.get("ok")]
    ok = status in ("VERIFIED_SUCCESS", "EXECUTED_UNVERIFIED")
    parts = [f"{receipt.get('operation')}: {status}"]
    if failed:
        parts.append("; ".join(f"{check['name']} failed: {check.get('detail', '')}"
                               for check in failed[:3]))
    elif checks:
        parts.append(f"{len(checks)} check(s) passed")
    error = receipt.get("error") or {}
    if error.get("message"):
        parts.append(str(error["message"]))
    approval = receipt.get("approval") or {}
    result = {"ok": ok, "tool": tool_name, "action": receipt.get("operation"),
              "status": status, "receipt": receipt,
              "evidence": receipt.get("evidence") or [],
              "text": " - ".join(part for part in parts if part)}
    if approval.get("required") and not approval.get("granted"):
        result["approval_required"] = True
        result["approval_token"] = approval.get("pending_token", "")
        result["digest"] = approval.get("digest", "")
    if error:
        result["error"] = error.get("message", "")
        result["error_kind"] = error.get("kind", "")
    return result
