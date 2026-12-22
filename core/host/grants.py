"""A single-use permission to dispatch one input action.

An approval is a decision; a grant is the thing the dispatcher demands before it sends
anything. Keeping them apart is the point: the decision can be recorded, shown to the
owner and audited, while the grant is what the input primitive checks, so holding a
backend object is not the same as holding permission to use it.

A grant is minted only from an authorization the policy produced, it names the operation
it is for, it is spent the first time it is used, and it expires. Anything that cannot
present one is refused by the dispatcher rather than trusted by it.
"""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional

from core.host.errors import HostError


class GrantRefused(HostError):
    """The dispatcher was asked to act without a grant it accepts."""


@dataclass(frozen=True)
class InputGrant:
    """One permission, for one operation, for one dispatch."""

    operation: str
    token: str
    digest: str = ""
    command_id: int = 0
    expires_at: float = 0.0

    def expired(self, now: Optional[float] = None) -> bool:
        return self.expires_at <= (time.monotonic() if now is None else now)


_ISSUED: Dict[str, InputGrant] = {}
_LOCK = threading.Lock()

#: How long a minted grant stays valid. Long enough to dispatch immediately after the
#: decision, short enough that a grant kept for later is worthless.
TTL_SECONDS = 30.0


def mint(authorization: Any, *, operation: str, digest: str = "",
         command_id: int = 0, ttl: float = TTL_SECONDS) -> InputGrant:
    """Make a grant from an authorisation the policy already granted.

    Nothing else mints grants. The authorization carries the decision; this carries the
    permission to act on it, and it is registered here so the dispatcher can spend it.
    """
    if authorization is None:
        raise GrantRefused(
            f"{operation} cannot be dispatched without an authorisation")
    token = secrets.token_hex(16)
    grant = InputGrant(operation=str(operation), token=token,
                       digest=str(digest or getattr(authorization, "digest", "") or ""),
                       command_id=int(command_id),
                       expires_at=time.monotonic() + float(ttl))
    with _LOCK:
        _ISSUED[token] = grant
    return grant


def require(grant: Optional[InputGrant], *, operation: str,
            digest: str = "") -> InputGrant:
    """Spend a grant, or refuse. This is what the input primitive calls first.

    A missing grant, an expired one, one minted for another operation, one whose target
    does not match, and one that has already been spent are all the same answer: refuse.
    """
    if grant is None:
        raise GrantRefused(
            f"{operation} was refused: the dispatcher requires a grant, and none was "
            "presented (holding the backend is not permission to send input)")
    if not isinstance(grant, InputGrant):
        raise GrantRefused(
            f"{operation} was refused: what was presented is not a grant")
    with _LOCK:
        live = _ISSUED.pop(grant.token, None)
    if live is None:
        raise GrantRefused(
            f"{operation} was refused: the grant was already spent or never issued")
    if live.operation != str(operation):
        raise GrantRefused(
            f"{operation} was refused: the grant was issued for {live.operation!r}")
    if live.expired():
        raise GrantRefused(f"{operation} was refused: the grant expired")
    if digest and live.digest and live.digest != str(digest):
        raise GrantRefused(
            f"{operation} was refused: the grant was issued for a different target")
    return live


def reset() -> None:
    """Forget every live grant. For tests and for a clean shutdown."""
    with _LOCK:
        _ISSUED.clear()
