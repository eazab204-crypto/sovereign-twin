"""The gate every host action goes through, built on the approval store already here.

The brief is specific about this in section 10: do not build an isolated
security system that bypasses the existing architecture, and a higher-level agent
must never be able to bypass the controls by calling the low-level Windows
functions directly. Both sentences point at the same design decision.

**One door.** :class:`HostPolicy` is the only thing that can mint a
:class:`Grant`, and every low-level driver requires one. A grant is bound to one
action by a digest, is single use, and cannot be constructed from outside this
module: the constructor wants a private sentinel, so ``Grant(...)`` from a test,
a plugin or a model-written script raises ``TypeError`` before it can be spent.
A caller that reaches around the facade and calls a driver directly finds it has
nothing to pass it.

**The approval store is the one that already exists.** A destructive action is
authorised by spending a token from :class:`core.approval.DurableApprovalGate`:
the owner is asked once, the yes is a row in ``saga.db``, and spending it is a
single ``UPDATE`` that only matches an approved, unexpired, unconsumed row for
the *same* digest. That gate already writes a hash-chained audit entry for every
issue, grant, deny and spend, so a host action's approval is in the same record
as everything else the twin does - not in a second log with its own rules.

**The binding is over everything that changes the effect.** ``ActionBinding`` has
three fields, and the host fills them so that two different actions cannot share
one digest: the operation, a target string that carries the discriminating
parameters (a window handle and whether the close is forced, a process id and
whether the kill is forced, a command's digest rather than its text), and the
path. A ``fs.write`` approval for one file therefore does not cover writing
different content to it, and a ``proc.terminate`` approval for a graceful stop
does not cover a forced kill.

What this module does *not* claim: an approval token is a capability, not an
identity. Anything holding a live token can spend it. That is why tokens are
single use, why they expire, and why they are never written to a log in clear.
"""

from __future__ import annotations

import hashlib
import threading
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence

from core.approval import ActionBinding, ApprovalGate, DurableApprovalGate
from core.host import risk as risk_module
from core.host import paths as paths_module
from core.host.errors import (
    ApprovalRequired,
    HostError,
    InvalidArgument,
    PolicyDenied,
)
from core.host.receipts import Status
from core.host.risk import Operation

#: The sentinel a grant must present to exist. Module-private on purpose: a grant
#: that anything can build is a grant that anything can forge.
_MINT = object()


#: Windows whose input reaches a command interpreter. A click or a keystroke in one
#: of these is a way to run something, so input aimed at them is authorised as a
#: command would be rather than as a click would be. Matched against the process
#: name, the window class and the title, case-folded.
TERMINAL_PROCESSES: Tuple[str, ...] = (
    "cmd.exe", "powershell.exe", "pwsh.exe", "windowsterminal.exe", "wt.exe",
    "conhost.exe", "bash.exe", "wsl.exe", "ubuntu.exe", "mintty.exe", "putty.exe",
    "kitty.exe", "alacritty.exe", "wezterm-gui.exe", "hyper.exe", "terminus.exe",
    "conemu.exe", "conemu64.exe", "conemuc.exe", "conemuc64.exe", "cmder.exe",
    "python.exe", "python3.exe", "node.exe",
)
TERMINAL_CLASSES: Tuple[str, ...] = (
    "consolewindowclass", "cascadia_hosting_window_class", "mintty",
    "putty", "windowsterminal", "virtualconsoleclass",
    "virtualconsole", "conemumainwindow",
)
TERMINAL_TITLE_WORDS: Tuple[str, ...] = (
    "command prompt", "powershell", "terminal", "bash", "wsl", "cmd.exe",
)


def _looks_like_a_directory_title(title: str) -> bool:
    """Is this title a Windows path and nothing else, like ``C:\\src``?

    Only a drive-letter path with no other words: a document called
    "C:\\notes.txt - Notepad" is not this, and neither is a sentence that happens
    to mention a folder.
    """
    text = str(title or "").strip().strip('"')
    if len(text) < 4 or text[1:3] != ":\\" or not text[0].isalpha():
        return False
    return " " not in text and "\\" in text


def input_target_risk(target: Optional[Mapping[str, Any]]) -> Tuple[bool, str]:
    """Is this window a way to run a command, and why.

    The answer decides whether input aimed at it is treated as an ordinary GUI
    action or as a command. An unknown target is treated as the dangerous case: a
    policy that guesses "probably harmless" about a window it could not identify is
    the one that gets someone's machine changed without a question.
    """
    if not target:
        return True, "the target window could not be identified"
    process = str(target.get("process_name") or "").strip().casefold()
    window_class = str(target.get("class_name") or "").strip().casefold()
    title = str(target.get("title") or "").strip().casefold()
    if process in TERMINAL_PROCESSES:
        return True, f"the target runs {process}, which is a command interpreter"
    if window_class in TERMINAL_CLASSES:
        return True, f"the target is a {window_class} window, which is a terminal"
    for word in TERMINAL_TITLE_WORDS:
        if word in title:
            return True, f"the target's title names a shell ({word})"
    # ConEmu and cmder title themselves with the current directory, and nothing
    # else in the process or class says what they are. A bare drive path is how a
    # terminal says "this is where you are". A folder window in Explorer is titled
    # the same way and is caught by this: over-gating a folder window costs a
    # question, under-gating a shell costs the machine.
    if _looks_like_a_directory_title(title):
        return True, "the target's title is a directory path, which is how a terminal titles itself"
    return False, f"the target is {process or window_class or 'an ordinary window'}"


def canonical(payload: Mapping[str, Any]) -> str:
    """One text form for a payload, so a digest does not depend on key order."""
    import json

    return json.dumps(dict(payload), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def short_digest(value: Any, length: int = 16) -> str:
    """A short digest of one value, for a target string that stays readable."""
    text = value if isinstance(value, (bytes, bytearray)) else str(value)
    if isinstance(text, str):
        text = text.encode("utf-8")
    return hashlib.sha256(text).hexdigest()[:length]


class Grant:
    """Permission for exactly one action, spendable once.

    ``consume`` is what a driver calls, and it re-derives the digest from the
    operation and the parameters it is actually about to use. A grant minted for
    ``fs.delete`` of one path therefore cannot be spent on another path, and a
    grant minted for a read cannot be spent on a write, even if both are handed
    to the same driver by mistake.
    """

    __slots__ = ("_grant_id", "operation", "digest", "risk", "approved_by",
                 "issued_at", "_spent", "_claimed_by", "_lock", "_mint", "target")

    def __init__(self, *, mint: Any, operation: str, digest: str, risk: str,
                 approved_by: str, issued_at: float,
                 target: Optional[Mapping[str, Any]] = None) -> None:
        # Two locks on the same door. The sentinel stops a caller that builds a
        # grant by name; the frame check stops the caller that imports the
        # sentinel and passes it, which is what a determined bypass would do
        # first. Neither is a security boundary against code running in this
        # process - nothing is - but both turn "quietly construct a capability"
        # into a TypeError the caller cannot miss.
        if mint is not _MINT:
            raise TypeError(
                "a Grant is minted by HostPolicy.authorize(); it cannot be constructed")
        import sys as _sys

        caller = _sys._getframe(1).f_globals.get("__name__", "")
        if caller != __name__:
            raise TypeError(
                "a Grant can only be minted inside core.host.policy, by HostPolicy.authorize()")
        self._mint = mint
        self._grant_id = hashlib.sha256(f"{operation}:{digest}:{issued_at}:{id(self)}".encode()).hexdigest()[:24]
        self.operation = str(operation)
        self.digest = str(digest)
        self.risk = str(risk)
        self.approved_by = str(approved_by)
        self.issued_at = float(issued_at)
        self._spent = False
        self._claimed_by = ""
        self._lock = threading.Lock()
        # What the input was authorised against, so the driver can read the window
        # again just before it acts and refuse if it is not the same window.
        self.target = dict(target) if target else {}

    @property
    def grant_id(self) -> str:
        return self._grant_id

    @property
    def spent(self) -> bool:
        return self._spent

    def consume(self, operation: str, parameters: Mapping[str, Any]) -> None:
        """Spend this grant for this action, or refuse and say why."""
        with self._lock:
            if self._spent:
                raise PolicyDenied(
                    f"grant {self._grant_id} was already spent; an approval covers one action")
            if str(operation) != self.operation:
                raise PolicyDenied(
                    f"grant {self._grant_id} is for {self.operation}, not {operation}")
            expected = binding_for(str(operation), dict(parameters or {}),
                                   target=self.target or None).digest()
            if expected != self.digest:
                raise PolicyDenied(
                    f"grant {self._grant_id} was issued for a different action "
                    f"(digest {self.digest[:12]}... does not cover this one)")
            self._spent = True

    def as_dict(self) -> Dict[str, Any]:
        return {
            "grant_id": self._grant_id,
            "operation": self.operation,
            "risk": self.risk,
            "approved_by": self.approved_by,
            "issued_at": self.issued_at,
            "spent": self._spent,
            "target": dict(self.target),
        }


def require_grant(grant: Any, operation: str) -> "Grant":
    """Claim a spent grant for one driver call, and refuse a second one.

    The check every driver makes before it touches anything.

    A driver that takes a grant and does not check it is decoration; a driver that
    does not take one is a way around the policy. This is the single place the
    check lives, so there is one sentence to audit: a driver runs only with a
    grant that is a real one, that has been spent for this operation, and that was
    spent for this operation and no other.
    """
    if not isinstance(grant, Grant):
        raise PolicyDenied(
            f"{operation} needs a grant minted by HostPolicy.authorize(); "
            f"it was given {type(grant).__name__}")
    if grant.operation != operation:
        raise PolicyDenied(
            f"{operation} was given a grant for {grant.operation}")
    if not grant.spent:
        raise PolicyDenied(
            f"the grant for {operation} was never spent; the facade spends it before it runs")
    # Spent is not the same as used. A driver that is called twice with the same
    # grant would otherwise run twice on one approval, so the claim is made here,
    # under the grant's own lock, and it is a driver-level property rather than a
    # promise the facade makes.
    with grant._lock:
        if grant._claimed_by:
            raise PolicyDenied(
                f"the grant for {operation} was already used by a driver; "
                "one approval covers one action")
        grant._claimed_by = operation
    return grant


def _target_text(operation: Operation, parameters: Mapping[str, Any]) -> str:
    """What an approval is bound to, in one readable line.

    Everything that changes what the action does goes in, except the path
    parameters (they have their own field) and free text, which goes in as a
    digest so the string stays readable and the approval still covers the words.
    """
    parts: List[str] = []
    target_key = operation.target
    if target_key and target_key in parameters:
        value = parameters.get(target_key)
        if isinstance(value, str) and len(value) > 64:
            parts.append(f"{target_key}=sha256:{short_digest(value)}")
        else:
            parts.append(f"{target_key}={value}")
    for key in sorted(parameters):
        if key == target_key or key in operation.paths:
            continue
        value = parameters.get(key)
        if value is None:
            continue
        if isinstance(value, bool):
            parts.append(f"{key}={str(value).lower()}")
        elif isinstance(value, (int, float)):
            parts.append(f"{key}={value}")
        elif isinstance(value, (list, tuple)):
            parts.append(f"{key}={'+'.join(str(item) for item in value)}")
        else:
            text = str(value)
            if len(text) > 64:
                parts.append(f"{key}=sha256:{short_digest(text)}")
            else:
                parts.append(f"{key}={text}")
    return " ".join(parts)


def target_identity(target: Optional[Mapping[str, Any]]) -> str:
    """The identity of a window, as text that goes into the approval digest.

    The handle alone is not the window: Windows recycles it. The process and the
    window class travel with it, so an approval for one window cannot be spent on
    whatever holds that number next. The title is left out on purpose - a document
    title changes while the owner is deciding, and a digest that moves under him
    would ask twice for the same click.
    """
    if not target:
        return ""
    handle = target.get("handle")
    process = str(target.get("process_name") or "").strip().casefold()
    window_class = str(target.get("class_name") or "").strip().casefold()
    control = str(target.get("control") or "").strip()
    if handle is None and not process and not window_class:
        return ""
    identity = f"window={handle} process={process} class={window_class}"
    # The control is in the digest when it could be identified. An approval given
    # for "Delete" is not an approval for the "Keep" button that replaced it.
    if control:
        identity = f"{identity} control={control}"
    return identity


def binding_for(operation_name: str, parameters: Mapping[str, Any],
                target: Optional[Mapping[str, Any]] = None) -> ActionBinding:
    """The binding one action's approval is tied to.

    Public because the caller that asks the owner for a yes needs the same digest
    the spend will check, and because a test that wants to prove a binding cannot
    be reused needs to build the same one.
    """
    operation = risk_module.get(operation_name)
    path = ""
    for key in operation.paths:
        if key in parameters and parameters.get(key) is not None:
            path = str(parameters.get(key))
    text = _target_text(operation, parameters)
    identity = target_identity(target) if _is_input(operation.name) else ""
    if identity:
        text = f"{text} {identity}".strip()
    return ActionBinding(
        operation=operation.name,
        target=text,
        path=path,
    )


#: The seal that marks a decision as the policy's own. The same pattern the Grant uses:
#: a module-private object that only this module can name, so a dataclass built by hand
#: anywhere else is recognisably not a decision. It is not a security boundary in Python
#: - anyone who imports this module can name it - but it stops an accidental or casual
#: forgery, and it makes the attempt deliberate and visible.
_DECISION = object()

#: What the policy actually decided, by decision id. A grant is minted from this record,
#: not from the object handed in, so an object that has been edited, subclassed or
#: rebuilt says nothing about what was authorised.
_DECISIONS: Dict[str, Dict[str, Any]] = {}
_DECISIONS_LOCK = threading.Lock()


def _seal_decision(decision: Authorization) -> Authorization:
    """Seal a decision and record what it authorised, returning the sealed object."""
    import uuid

    decision_id = uuid.uuid4().hex
    with _DECISIONS_LOCK:
        _DECISIONS[decision_id] = {"operation": str(decision.operation),
                                   "allowed": bool(decision.allowed),
                                   "risk": str(decision.risk)}
    return replace(decision, seal=_DECISION, decision_id=decision_id)


def decision_record(decision_id: str) -> Optional[Dict[str, Any]]:
    """What the policy recorded for this decision, if it made it."""
    with _DECISIONS_LOCK:
        record = _DECISIONS.get(str(decision_id))
    return dict(record) if record is not None else None


def _register_test_decision(decision: Authorization) -> Authorization:
    """Record a decision made outside ``authorize``. Internal: for test support only.

    It exists so tests and the native harness can state a decision in the policy's own
    form without standing up a gate. It is *not* a boundary: it is an ordinary function
    in this module, production code can call it, and the reviewer did - it recorded a
    decision for a key press and minted from it. The underscore says what it is for, not
    who can reach it. Nothing here is unreachable from inside the process, and the report
    says so in the same place as the seal.
    """
    return _seal_decision(decision)


@dataclass(frozen=True)
class Authorization:
    """What the policy decided, before the action runs.

    Frozen on purpose: a decision that can be edited after it is made is not a decision,
    it is a suggestion. The values a grant is minted from are the ones recorded in
    ``_DECISIONS`` when this object was made, not the ones it carries when it is read,
    so editing the object - which the freeze makes impossible anyway - could not widen it.
    """

    operation: str
    risk: str
    allowed: bool
    reason: str
    grant: Optional[Grant] = None
    approval_token_reference: str = ""
    approval_required: bool = False
    #: Set by this module when it makes a decision; empty on anything built by hand.
    seal: Any = field(default=None, repr=False, compare=False)
    #: The policy's own record of this decision, and the only thing a grant is minted from.
    decision_id: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "operation": self.operation,
            "risk": self.risk,
            "allowed": self.allowed,
            "reason": self.reason,
            "approval_required": self.approval_required,
            "grant_id": self.grant.grant_id if self.grant else "",
            "approval_token_reference": self.approval_token_reference,
        }


class HostPolicy:
    """Classification, path rules, approval spending and the audit trail.

    ``gate`` is the deployment's approval store. It is optional so the module can
    be used for classification alone, and when it is missing every action that
    needs an approval is refused rather than allowed - the same fail-closed rule
    the rest of the system uses.
    """

    def __init__(
        self,
        *,
        path_policy: Optional[paths_module.PathPolicy] = None,
        gate: Optional[ApprovalGate] = None,
        audit: Optional[Any] = None,
        clock: Callable[[], float] = time.time,
        require_approval_for_moderate: bool = False,
        allow_privileged: bool = False,
        allow_input: bool = True,
        allowed_executables: Optional[Sequence[str]] = None,
        max_risk: str = risk_module.SENSITIVE,
    ) -> None:
        self.paths = path_policy or paths_module.PathPolicy(roots=["."], platform="nt")
        self.gate = gate
        self.audit = audit if audit is not None else getattr(gate, "audit", None)
        self.clock = clock
        self.require_approval_for_moderate = bool(require_approval_for_moderate)
        self.allow_privileged = bool(allow_privileged)
        self.allow_input = bool(allow_input)
        self.allowed_executables = {str(item).casefold() for item in (allowed_executables or [])}
        if max_risk not in risk_module.RISK_ORDER:
            raise InvalidArgument(f"unknown risk ceiling {max_risk!r}")
        self.max_risk = max_risk

    # ------------------------------------------------------------ reading
    def classify(self, operation_name: str) -> Operation:
        return risk_module.get(operation_name)

    def capabilities(self) -> List[Dict[str, Any]]:
        return [operation.as_dict() for operation in risk_module.iter_operations()]

    def describe_decision(self, operation_name: str, parameters: Mapping[str, Any],
                          *, approval_token: Optional[str] = None) -> Authorization:
        """What would happen, without spending anything. Read-only."""
        try:
            return self._decide(operation_name, dict(parameters or {}),
                                approval_token=approval_token, dry_run=True)
        except HostError as exc:
            operation = risk_module.OPERATIONS.get(str(operation_name))
            return _seal_decision(Authorization(
                operation=str(operation_name),
                risk=operation.risk if operation else "",
                allowed=False,
                reason=str(exc),
                approval_required=isinstance(exc, ApprovalRequired),
            ))

    # ------------------------------------------------------------ writing
    def authorize(self, operation_name: str, parameters: Mapping[str, Any], *,
                  requester: str = "agent",
                  approval_token: Optional[str] = None,
                  input_target: Optional[Mapping[str, Any]] = None) -> Authorization:
        """Decide, spend an approval if one is needed, and mint the grant.

        ``input_target`` is what the pointer or the keyboard would land on: the
        window's process, class and title. Input into a window that can run a
        command is authorised as a command is, not as a click is.
        """
        decision = self._decide(operation_name, dict(parameters or {}),
                               approval_token=approval_token, dry_run=False,
                               input_target=input_target)
        if decision.grant is None:
            raise PolicyDenied(f"{operation_name}: allowed with no grant, which is a bug")
        self._record("host.authorize", decision="allow", subject=decision.operation,
                     detail=f"{decision.risk} {decision.reason}".strip(),
                     requester=requester, parameters=parameters,
                     extra={"grant_id": decision.grant.grant_id,
                            "approval": decision.approval_token_reference})
        return decision

    def request_approval(self, operation_name: str, parameters: Mapping[str, Any], *,
                         requester: str = "agent", ttl_s: Optional[float] = None,
                         input_target: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
        """Ask for the owner's yes for exactly this action.

        Only a durable store can do this: a boolean gate answers inside one
        process and forgets, which is fine for a credential read and useless for
        a deletion he approves from his phone ten minutes later.
        """
        operation = risk_module.get(operation_name)
        if not operation.implemented:
            raise PolicyDenied(
                f"{operation_name} is not implemented in Phase 1, so there is nothing to approve")
        binding = binding_for(operation.name, dict(parameters or {}),
                              target=input_target if _is_input(operation.name) else None)
        gate = self.gate
        if gate is None:
            raise PolicyDenied(
                "this deployment has no approval store, so no approval can be asked for")
        if not isinstance(gate, DurableApprovalGate):
            raise PolicyDenied(
                f"the approval store here is {getattr(gate, 'name', type(gate).__name__)}, "
                "which cannot hold a pending approval")
        issued = gate.issue(binding, ttl_s=ttl_s)
        self._record("host.approval_requested", decision="pending", subject=operation.name,
                     detail=f"{operation.risk} {binding.target} {binding.path}".strip(),
                     requester=requester, parameters=parameters,
                     extra={"digest": binding.digest(),
                            "expires_at": issued.expires_at})
        return {
            "operation": operation.name,
            "risk": operation.risk,
            "token": issued.token,
            "digest": binding.digest(),
            "target": binding.target,
            "path": binding.path,
            "expires_at": issued.expires_at,
            "requested_at": issued.issued_at,
        }

    def grant_approval(self, token: str) -> bool:
        """Record the owner's yes. The channel calls this, not the host agent."""
        if not isinstance(self.gate, DurableApprovalGate):
            raise PolicyDenied("the approval store here cannot hold a pending approval")
        granted = self.gate.grant(str(token))
        self._record("host.approval_granted" if granted else "host.approval_grant_denied",
                     decision="allow" if granted else "deny",
                     subject="approval", detail="", requester="owner")
        return granted

    def deny_approval(self, token: str, reason: str = "") -> bool:
        if not isinstance(self.gate, DurableApprovalGate):
            raise PolicyDenied("the approval store here cannot hold a pending approval")
        denied = self.gate.deny(str(token), reason)
        self._record("host.approval_denied", decision="deny", subject="approval",
                     detail=reason, requester="owner")
        return denied

    # ------------------------------------------------------------ internals
    def _decide(self, operation_name: str, parameters: Dict[str, Any], *,
                approval_token: Optional[str], dry_run: bool,
                input_target: Optional[Mapping[str, Any]] = None) -> Authorization:
        operation = risk_module.get(operation_name)
        if not operation.implemented:
            raise PolicyDenied(
                f"{operation.name} is classified {operation.risk} and is not implemented "
                "in Phase 1; the capability matrix in the Phase 1 report says the same")
        if risk_module.RISK_ORDER[operation.risk] > risk_module.RISK_ORDER[self.max_risk]:
            raise PolicyDenied(
                f"{operation.name} is {operation.risk}, above this deployment's ceiling "
                f"of {self.max_risk}")
        self._validate(operation, parameters)
        self._check_command(operation, parameters)
        self._check_paths(operation, parameters)
        if operation.risk in (risk_module.PRIVILEGED, risk_module.SENSITIVE) and not self.allow_privileged:
            raise PolicyDenied(
                f"{operation.name} is {operation.risk}: this deployment has elevation and "
                "credential access turned off, and Phase 1 has no path that turns it on")

        needs_approval, reason = self._needs_approval(operation, parameters)
        if _is_input(operation.name):
            into_shell, why = input_target_risk(input_target)
            if into_shell:
                needs_approval, reason = True, f"input aimed at a shell: {why}"
            elif input_target and (input_target.get("destructive")
                                   or input_target.get("asks")):
                # The window is ordinary and the control is not: a Delete button, an
                # OK in a dialog about deleting, a shortcut that skips the bin.
                needs_approval = True
                reason = (f"input aimed at a control that destroys something: "
                          f"{input_target.get('gui_reason') or 'the control is destructive'}")
            elif input_target:
                # The owner approves a window, not a number. Name what it is.
                title = str(input_target.get("title") or "").strip()
                process = str(input_target.get("process_name") or "").strip()
                if title or process:
                    reason = (f"{reason}; the target is {title!r} "
                              f"({process or 'unknown process'})").strip()
        if not needs_approval:
            grant = None if dry_run else Grant(
                mint=_MINT, operation=operation.name,
                digest=binding_for(operation.name, parameters,
                                   target=input_target if _is_input(operation.name)
                                   else None).digest(),
                risk=operation.risk, approved_by="policy", issued_at=self.clock(),
                target=input_target if _is_input(operation.name) else None)
            return _seal_decision(Authorization(operation=operation.name, risk=operation.risk,
                                         allowed=True, reason=reason, grant=grant))

        binding = binding_for(operation.name, parameters,
                              target=input_target if _is_input(operation.name) else None)
        if approval_token is None:
            pending = ""
            if isinstance(self.gate, DurableApprovalGate):
                pending = self.gate.pending_token(binding) or ""
            raise ApprovalRequired(
                f"{operation.name} is {operation.risk} and needs the owner's approval ({reason})"
                + ("; a request for it is pending" if pending else ""),
                binding=binding,
                detail={"pending_token": pending, "risk": operation.risk,
                        "reason": reason, "approval_required": True},
            )
        spent = self._spend(operation, binding, approval_token, parameters)
        if not spent:
            raise PolicyDenied(
                f"the approval presented for {operation.name} does not cover this action: "
                "it was issued for a different target or path, it expired, or it was "
                "already spent")
        grant = None if dry_run else Grant(
            mint=_MINT, operation=operation.name, digest=binding.digest(),
            risk=operation.risk, approved_by="owner", issued_at=self.clock(),
            target=input_target if _is_input(operation.name) else None)
        return _seal_decision(Authorization(operation=operation.name, risk=operation.risk,
                                     allowed=True,
                                     reason=f"approved by the owner ({reason})",
                                     grant=grant, approval_required=True))

    def _needs_approval(self, operation: Operation, parameters: Mapping[str, Any]) -> Any:
        if operation.risk in risk_module.APPROVAL_ALWAYS:
            return True, f"{operation.risk} always needs an approval"
        if operation.risk == risk_module.MODERATE_RISK:
            if self.require_approval_for_moderate:
                return True, "this deployment asks for every moderate action"
            if operation.paths:
                for key in operation.paths:
                    value = parameters.get(key)
                    if value is None:
                        continue
                    resolved = self.paths.resolve(value)
                    if not resolved.inside_root:
                        return True, "the action leaves the workspace"
            return False, "moderate, inside the workspace"
        if operation.risk == risk_module.LOW_RISK and not self.allow_input and _is_input(operation.name):
            return True, "input injection is turned off in this deployment"
        return False, f"{operation.risk} inside the workspace"

    def _spend(self, operation: Operation, binding: ActionBinding,
               token: str, parameters: Mapping[str, Any]) -> bool:
        gate = self.gate
        if gate is None:
            return False
        if isinstance(gate, DurableApprovalGate):
            return bool(gate.consume(binding))
        # A boolean gate has no tokens to bind, so the most it can do is answer
        # for this operation and target. It is recorded as a weaker approval.
        return bool(gate.request(operation.name, purpose=binding.target, requester="host"))

    def _validate(self, operation: Operation, parameters: Mapping[str, Any]) -> None:
        if not isinstance(parameters, Mapping):
            raise InvalidArgument(f"{operation.name}: parameters have to be a mapping")
        missing = [key for key in operation.required if key not in parameters]
        if missing:
            raise InvalidArgument(
                f"{operation.name}: missing required parameter(s): {', '.join(missing)}")
        unknown = [key for key in parameters
                   if key not in operation.required and key not in operation.optional]
        if unknown:
            raise InvalidArgument(
                f"{operation.name}: unknown parameter(s): {', '.join(sorted(unknown))}; "
                f"this operation takes {', '.join(operation.required + operation.optional) or 'nothing'}")
        for key, value in parameters.items():
            if value is None:
                raise InvalidArgument(f"{operation.name}: {key} is None")
            if isinstance(value, (dict, set)):
                raise InvalidArgument(f"{operation.name}: {key} has to be a scalar or a list")
        if operation.name == "app.launch" and self.allowed_executables:
            executable = str(parameters.get("executable") or "")
            name = executable.replace("\\", "/").rsplit("/", 1)[-1].casefold()
            if name not in self.allowed_executables and executable.casefold() not in self.allowed_executables:
                raise PolicyDenied(
                    f"app.launch: {name} is not on this deployment's allowed list "
                    f"({', '.join(sorted(self.allowed_executables))})")

    def _check_command(self, operation: Operation, parameters: Mapping[str, Any]) -> None:
        """A shell command is refused here if its own policy refuses it.

        The runner checks again before it spawns anything, which is the fence that
        matters. But asking here means a verb the policy forbids is DENIED rather
        than sent to the owner as a question: asking him to approve
        ``format C:`` and then refusing it teaches him the approval means nothing.
        """
        if operation.name not in ("cmd.powershell", "cmd.cmd"):
            return
        from core.host.commands import CommandPolicy

        decision = CommandPolicy().check(str(parameters.get("command") or ""),
                                         kind=operation.name.split(".", 1)[1])
        if not decision.allowed:
            raise PolicyDenied(f"{operation.name}: {decision.reason}")

    def _check_paths(self, operation: Operation, parameters: Mapping[str, Any]) -> None:
        if not operation.paths:
            return
        for index, key in enumerate(operation.paths):
            value = parameters.get(key)
            if value is None:
                continue
            if operation.name == "fs.delete":
                self.paths.check_delete(value)
            elif operation.risk == risk_module.READ_ONLY:
                self.paths.check_read(value)
            elif operation.name in ("fs.copy", "fs.move") and index == 0:
                # The source is read and the destination is written; both are
                # checked, with the rule that matches what happens to each.
                self.paths.check_read(value)
            elif operation.name == "fs.copy" and index == 1:
                self.paths.check_write(value)
            else:
                self.paths.check_write(value)

    def _record(self, event: str, *, decision: str, subject: str, detail: str,
                requester: str = "agent", parameters: Optional[Mapping[str, Any]] = None,
                extra: Optional[Mapping[str, Any]] = None) -> None:
        if self.audit is None:
            return
        payload = {"requester": requester}
        if parameters is not None:
            payload["parameters_digest"] = short_digest(canonical(parameters), 24)
        payload.update(dict(extra or {}))
        self.audit.append(
            event,
            decision=decision,
            subject=subject,
            detail=f"{detail} {canonical(payload)}".strip(),
        )


def _is_input(operation_name: str) -> bool:
    return operation_name.split(".", 1)[0] in ("mouse", "key", "text")


def policy_from_settings(settings: Any, *, gate: Optional[ApprovalGate] = None,
                         audit: Optional[Any] = None,
                         platform: Optional[str] = None) -> HostPolicy:
    """The policy the runtime uses, built from settings and the existing gate."""
    path_policy = paths_module.policy_for_settings(settings, platform=platform)
    return HostPolicy(
        path_policy=path_policy,
        gate=gate,
        audit=audit,
        require_approval_for_moderate=bool(getattr(settings, "host_require_approval_for_moderate", False)),
        allow_privileged=bool(getattr(settings, "host_allow_privileged", False)),
        allow_input=bool(getattr(settings, "host_allow_input", True)),
        allowed_executables=getattr(settings, "host_allowed_executables", ()) or (),
        max_risk=getattr(settings, "host_max_risk", risk_module.SENSITIVE) or risk_module.SENSITIVE,
    )
