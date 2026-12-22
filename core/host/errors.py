"""The failures the host layer can name, so a caller never has to guess.

Every one of these is a distinct outcome, not a variation of "it broke":

* :class:`HostUnavailable` - there is no host to drive: the platform is not
  Windows, the backend is missing, or a dependency it needs is not installed.
  This is the answer on Linux CI, and it says so instead of pretending.
* :class:`InvalidArgument` - the request is malformed before anything is
  touched: a coordinate outside every monitor, a missing parameter, a timeout
  that is not a number.
* :class:`PolicyDenied` - the request is well formed and refused. It will not
  become allowed by retrying, and no approval token would change it.
* :class:`ApprovalRequired` - the request is well formed, the policy would allow
  it, and it needs the owner's yes. The exception carries the action binding so
  the caller can ask for exactly that action and nothing wider.
* :class:`TargetNotFound` - the window, process or path the action names is not
  there any more. Common and not an error in the system's sense: the answer is
  to look again, not to retry the same call.
* :class:`OperationTimeout` - the action was started and did not finish in its
  budget. It says whether the process was killed, because "timed out" and
  "timed out and still running" are different facts.
* :class:`VerificationFailed` - the action reported success and the world did
  not change the way it promised. This is the one that exists so a caller never
  reports success it did not see.
"""

from __future__ import annotations

from typing import Any, Dict, Optional


class HostError(RuntimeError):
    """Base class for everything the host layer raises."""

    #: Short, stable name used in receipts and logs.
    kind = "host_error"

    def __init__(self, message: str, *, detail: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.message = str(message)
        self.detail: Dict[str, Any] = dict(detail or {})

    def as_dict(self) -> Dict[str, Any]:
        return {"kind": self.kind, "message": self.message, "detail": dict(self.detail)}


class HostUnavailable(HostError):
    """No host to drive: wrong platform, no backend, or a missing dependency."""

    kind = "host_unavailable"


class InvalidArgument(HostError):
    """The request is malformed; nothing was touched."""

    kind = "invalid_argument"


class PolicyDenied(HostError):
    """The request is refused by policy, now and for the same request later."""

    kind = "policy_denied"


class ProtectedPath(PolicyDenied):
    """A path is protected, sensitive, or outside the workspace allowlist."""

    kind = "protected_path"


class ApprovalRequired(HostError):
    """The action needs the owner's yes; the binding says for exactly what."""

    kind = "approval_required"

    def __init__(self, message: str, *, binding: Any = None,
                 detail: Optional[Dict[str, Any]] = None) -> None:
        payload = dict(detail or {})
        if binding is not None:
            payload.setdefault("operation", getattr(binding, "operation", ""))
            payload.setdefault("target", getattr(binding, "target", ""))
            payload.setdefault("path", getattr(binding, "path", ""))
            payload.setdefault("digest", binding.digest())
        super().__init__(message, detail=payload)
        self.binding = binding


class TargetNotFound(HostError):
    """The window, process or path is not there."""

    kind = "target_not_found"


class OperationTimeout(HostError):
    """The action started and did not finish inside its budget."""

    kind = "operation_timeout"


class VerificationFailed(HostError):
    """The action ran and the expected state was not observed."""

    kind = "verification_failed"
