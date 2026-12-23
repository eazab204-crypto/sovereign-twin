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

import contextlib
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, Iterator, Optional

from core.host.errors import HostError


class GrantRefused(HostError):
    """The dispatcher was asked to act without a grant it accepts."""


def _refuse(reason: str, *, operation: str, presented: Any) -> None:
    """Record a refusal, then raise it. One place, so none can be missed."""
    with _LOCK:
        _REFUSALS.append({
            "at": time.time(),
            "operation": str(operation),
            "presented": type(presented).__name__ if presented is not None else "nothing",
            "reason": reason,
            "dispatched": False,
        })
        del _REFUSALS[:-_REFUSAL_LIMIT]
    raise GrantRefused(reason)


def refusals() -> "list[Dict[str, Any]]":
    """What the boundary refused, most recent last."""
    with _LOCK:
        return [dict(item) for item in _REFUSALS]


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


#: The last few refusals, in order. A boundary that refuses silently leaves nothing to
#: audit, so every refusal is recorded before it is raised: what was asked for, whether
#: anything was presented, and why it was stopped.
_REFUSALS: "list[Dict[str, Any]]" = []
_REFUSAL_LIMIT = 200

_ISSUED: Dict[str, InputGrant] = {}
#: Grants whose dispatch is running right now. A dispatch can insert many events - a
#: typed string is one ``SendInput`` per character - so the grant is spent once by the
#: call that owns the dispatch and stays open for the events that call sends.
_OPEN: Dict[str, InputGrant] = {}
_LOCK = threading.Lock()

#: Pairs where the decision and the dispatch legitimately carry different names: a
#: shortcut is approved as `key.hotkey` - it is a command - and delivered as a key press
#: with its modifiers held. Anything else has to match exactly.
SAME_ACT = frozenset({("key.hotkey", "key.press"), ("key.press", "key.hotkey")})

#: How long a minted grant stays valid. Long enough to dispatch immediately after the
#: decision, short enough that a grant kept for later is worthless.
TTL_SECONDS = 30.0


def mint(authorization: Any, *, operation: str, digest: str = "",
         command_id: int = 0, ttl: float = TTL_SECONDS) -> InputGrant:
    """Make a grant from a decision the policy made.

    The check is on the type and on the decision, not on the caller's word: an object
    that is not a policy ``Authorization``, one the policy refused, and one made for a
    different operation are all refused. Nothing else in the tree constructs these, so
    holding a backend is not enough to mint one either.
    """
    from core.host import policy   # local: policy is a heavier import

    if not isinstance(authorization, policy.Authorization):
        _refuse(
            f"{operation} cannot be dispatched: a grant is minted from a policy "
            f"decision, and {type(authorization).__name__} is not one",
            operation=operation, presented=authorization)
    record = policy.decision_record(getattr(authorization, "decision_id", ""))
    if record is None:
        _refuse(
            f"{operation} cannot be dispatched: the policy has no record of this "
            "decision, so it is a decision somebody wrote rather than one the policy "
            "made",
            operation=operation, presented=authorization)
    if not record["allowed"]:
        _refuse(
            f"{operation} cannot be dispatched: the policy refused it "
            f"({authorization.reason})",
            operation=operation, presented=authorization)
    # The recorded operation is the authority, not the object's field: an object edited
    # after the decision was made cannot widen what it authorises.
    if (str(record["operation"]) != str(operation)
            and (str(record["operation"]), str(operation)) not in SAME_ACT):
        _refuse(
            f"{operation} cannot be dispatched: the decision was made for "
            f"{record['operation']!r}",
            operation=operation, presented=authorization)
    token = secrets.token_hex(16)
    grant = InputGrant(operation=str(operation), token=token,
                       digest=str(digest or ""), command_id=int(command_id),
                       expires_at=time.monotonic() + float(ttl))
    with _LOCK:
        _ISSUED[token] = grant
    return grant


def require(grant: Optional[InputGrant], *, operation: str,
            digest: str = "", command_id: int = 0) -> InputGrant:
    """Spend a grant, or refuse. This is what the input primitive calls first.

    A missing grant, an expired one, one minted for another operation, one whose target
    does not match, and one that has already been spent are all the same answer: refuse.
    """
    if grant is None:
        _refuse(
            f"{operation} was refused: the dispatcher requires a grant, and none was "
            "presented (holding the backend is not permission to send input)",
            operation=operation, presented=grant)
    if not isinstance(grant, InputGrant):
        _refuse(
            f"{operation} was refused: what was presented is not a grant",
            operation=operation, presented=grant)
    with _LOCK:
        live = _ISSUED.pop(grant.token, None)
    if live is None:
        _refuse(
            f"{operation} was refused: the grant was already spent or never issued",
            operation=operation, presented=grant)
    if live.operation != str(operation):
        _refuse(
            f"{operation} was refused: the grant was issued for {live.operation!r}",
            operation=operation, presented=grant)
    if live.expired():
        _refuse(f"{operation} was refused: the grant expired",
            operation=operation, presented=grant)
    if digest and live.digest and live.digest != str(digest):
        _refuse(
            f"{operation} was refused: the grant was issued for a different target",
            operation=operation, presented=grant)
    if command_id and live.command_id and int(live.command_id) != int(command_id):
        _refuse(
            f"{operation} was refused: the grant was issued for command "
            f"{live.command_id}, not {command_id}",
            operation=operation, presented=grant)
    return live


@contextlib.contextmanager
def dispatch(grant: Optional[InputGrant], *, operation: str, digest: str = "",
             command_id: int = 0) -> Iterator[InputGrant]:
    """Spend a grant for the length of one dispatch, and refuse anything else.

    A refused attempt spends the grant, deliberately: a grant that survives a refusal is
    a grant an attacker can retry against. The cost is that a caller who gets the
    operation or the target wrong has to ask again, which is the safe direction.
    """
    live = require(grant, operation=operation, digest=digest, command_id=command_id)
    with _LOCK:
        _OPEN[live.token] = live
    try:
        yield live
    finally:
        with _LOCK:
            _OPEN.pop(live.token, None)


def require_open(grant: Optional[InputGrant], *, operation: str,
                 command_id: int = 0, digest: str = "") -> InputGrant:
    """The check the event insertion makes: is this grant inside a live dispatch?

    This is the boundary itself. It is called by the one function that inserts events,
    so a path that reaches the input queue by any other route has nothing open and is
    refused, whether or not it holds a fresh grant it never opened. The operation the
    sender is making has to be the operation the lease was opened for, so a lease opened
    for a key press cannot type, click or drag.
    """
    if not isinstance(grant, InputGrant):
        _refuse(
            f"{operation} was refused: the dispatcher requires a grant, and none was "
            "presented (holding the backend is not permission to send input)",
            operation=operation, presented=grant)
    with _LOCK:
        live = _OPEN.get(grant.token)
    if live is None:
        _refuse(
            f"input.send was refused: the grant opened for {grant.operation!r} is not "
            "inside a dispatch (spent, never opened, or already closed)",
            operation=operation, presented=grant)
    if live.operation != str(operation):
        _refuse(
            f"{operation} was refused: the open lease was opened for "
            f"{live.operation!r}",
            operation=operation, presented=grant)
    # The command the lease was opened for is part of the lease. A send that names a
    # different command, or names none while the lease was bound to one, is a different
    # action from the one the owner approved - a dialog's default moving from OK to
    # Delete is exactly that - and it is refused here, at the call that inserts events,
    # not only at the call that opened the lease.
    # The target the lease was opened for is part of the lease, exactly as the command
    # is. A send that names a different target, or names none while the lease was bound
    # to one, is refused here - at the call that inserts the events - so a target that
    # moved between the approval and the dispatch cannot be sent under the old lease.
    if live.digest:
        if not digest:
            _refuse(
                f"{operation} was refused: the lease was opened for a target and this "
                "send names none",
                operation=operation, presented=grant)
        if str(live.digest) != str(digest):
            _refuse(
                f"{operation} was refused: the lease was opened for a different target "
                f"({str(live.digest)[:12]}... is not {str(digest)[:12]}...)",
                operation=operation, presented=grant)
    if live.command_id:
        if not command_id:
            _refuse(
                f"{operation} was refused: the lease was opened for command "
                f"{live.command_id} and this send names none",
                operation=operation, presented=grant)
        if int(live.command_id) != int(command_id):
            _refuse(
                f"{operation} was refused: the lease was opened for command "
                f"{live.command_id}, not {command_id}",
                operation=operation, presented=grant)
    return live


def reset() -> None:
    """Forget every live grant. For tests and for a clean shutdown."""
    with _LOCK:
        _ISSUED.clear()
        _OPEN.clear()
        _REFUSALS.clear()
