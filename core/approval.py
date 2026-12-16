"""The approval gate in front of every sensitive retrieval.

Stage 4 wires a real approval flow to a person. Until then the gate exists as a
small, testable contract: nothing hands out a credential unless a gate says yes,
and the default gate says no.

Three gates ship here:

* :class:`DenyAllGate` - the default. Every request is refused, so a caller that
  forgets to pass a gate cannot leak a secret by accident.
* :class:`AllowlistGate` - approves the named keys, optionally only for a
  purpose, which is what a per-key standing grant looks like.
* :class:`CallbackGate` - asks a callable, which is where a human-in-the-loop
  prompt plugs in later.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, Optional, Sequence


class ApprovalDenied(PermissionError):
    """Raised when a retrieval is not approved."""


@dataclass(frozen=True)
class ApprovalRequest:
    """What the gate is being asked to approve."""

    key_name: str
    purpose: str = ""
    requester: str = "agent"

    def describe(self) -> str:
        purpose = f" for {self.purpose}" if self.purpose else ""
        return f"{self.requester} wants {self.key_name}{purpose}"


@dataclass
class ApprovalRecord:
    """One decision, kept so the caller can audit what was approved."""

    request: ApprovalRequest
    approved: bool
    reason: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "key_name": self.request.key_name,
            "purpose": self.request.purpose,
            "requester": self.request.requester,
            "approved": self.approved,
            "reason": self.reason,
        }


class ApprovalGate:
    """The contract: answer yes or no for one request, and remember why."""

    name = "gate"

    def __init__(self) -> None:
        self.history: list = []

    def approve(self, request: ApprovalRequest) -> bool:  # pragma: no cover - abstract
        raise NotImplementedError

    def request(self, key_name: str, purpose: str = "", requester: str = "agent") -> bool:
        request = ApprovalRequest(key_name=str(key_name), purpose=str(purpose), requester=str(requester))
        approved = bool(self.approve(request))
        self.history.append(ApprovalRecord(request=request, approved=approved))
        return approved

    def require(self, key_name: str, purpose: str = "", requester: str = "agent") -> None:
        """Raise :class:`ApprovalDenied` unless the request is approved."""
        if not self.request(key_name, purpose=purpose, requester=requester):
            raise ApprovalDenied(
                f"approval denied: {ApprovalRequest(key_name, purpose, requester).describe()}"
            )


class DenyAllGate(ApprovalGate):
    """Refuses everything. The safe default."""

    name = "deny_all"

    def approve(self, request: ApprovalRequest) -> bool:
        return False


class AllowAllGate(ApprovalGate):
    """Approves everything. Only for a test or a deliberately unattended run."""

    name = "allow_all"

    def approve(self, request: ApprovalRequest) -> bool:
        return True


class AllowlistGate(ApprovalGate):
    """Approves named keys, optionally only for a named purpose."""

    name = "allowlist"

    def __init__(
        self,
        keys: Iterable[str] = (),
        purposes: Optional[Sequence[str]] = None,
    ) -> None:
        super().__init__()
        self.keys = {str(key) for key in keys}
        self.purposes = {str(purpose) for purpose in (purposes or [])}

    def approve(self, request: ApprovalRequest) -> bool:
        if request.key_name not in self.keys:
            return False
        if self.purposes and request.purpose not in self.purposes:
            return False
        return True


class CallbackGate(ApprovalGate):
    """Asks a callable. This is where a human approval prompt plugs in."""

    name = "callback"

    def __init__(self, callback: Callable[[ApprovalRequest], Any]) -> None:
        super().__init__()
        self.callback = callback

    def approve(self, request: ApprovalRequest) -> bool:
        try:
            return bool(self.callback(request))
        except Exception:  # noqa: BLE001 - a broken approver must deny, not allow
            return False


def default_gate() -> ApprovalGate:
    """The gate a caller gets when it does not pass one: deny."""
    return DenyAllGate()
