"""The Editor bridge: one contract, a request file in and a response file out.

The host cannot call into a running Unity Editor from Python, and it should not try to
drive the GUI. Unity's own supported entry point is ``-executeMethod``: a static method in
an Editor script runs, the Editor quits, and whatever it wrote is what happened. So the
contract here is two files - a request the host writes and a response the Editor writes -
and one command line that names the method to run it.

Both ends speak :data:`CONTRACT`. Two implementations exist for the far end: the Editor
script in the fixture (``Assets/Editor/SovereignTwinBridge.cs``) and a stand-in in this
tree that answers the same JSON. The stand-in exists so the host side can be exercised
end to end without Unity installed, and it marks every response it writes with
``"implementation": "stand-in"`` and a notice saying so, so a receipt can never be
mistaken for an Editor run by someone reading only the JSON.

A result from a stand-in is :data:`~core.unity.provenance.INFERRED`: it is evidence about
the contract, not about the project. Only a response from a real Editor is
:data:`~core.unity.provenance.VERIFIED`.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from core.host import engines
from core.host.errors import HostUnavailable
from core.unity.provenance import (Fact, failed, inferred, inspected, verified)

#: The contract version both ends must agree on. A response that names another one is
#: refused rather than parsed optimistically: the fields would not mean the same thing.
CONTRACT = "sovereign-twin/unity-bridge/1"

#: The Editor method the host asks Unity to run.
DEFAULT_METHOD = "Mini.Editor.SovereignTwinBridge.Execute"

#: Operations the contract defines. An implementation may answer ``unsupported`` for one
#: it does not have; it may not invent a new one.
OPERATIONS = (
    "project.info",
    "scene.inspect",
    "prefab.inspect",
    "model.import",
    "asset.write",
    "scene.modify",
    "compile.check",
    "test.run",
    "build.run",
    "editor.refresh",
)

#: Where the host writes the request and the Editor writes the response, as the two
#: variables the Editor script reads.
REQUEST_VAR = "SOVEREIGN_TWIN_REQUEST"
RESPONSE_VAR = "SOVEREIGN_TWIN_RESPONSE"

#: A runner has the same shape as :func:`core.host.engines.run`: it starts the process,
#: supervises it, and returns the receipt dict.
Runner = Callable[..., Dict[str, Any]]


@dataclass(frozen=True)
class BridgeRequest:
    """One operation, and what it needs."""

    operation: str
    parameters: Mapping[str, Any] = field(default_factory=dict)
    request_id: str = ""
    project: str = ""

    def __post_init__(self) -> None:
        if self.operation not in OPERATIONS:
            raise ValueError(f"unknown operation {self.operation!r}; one of {', '.join(OPERATIONS)}")

    def as_dict(self) -> Dict[str, Any]:
        return {
            "contract": CONTRACT,
            "request_id": self.request_id or uuid.uuid4().hex,
            "operation": self.operation,
            "project": self.project,
            "parameters": dict(self.parameters),
        }

    def write(self, path: Any) -> Path:
        path = Path(path)
        path.write_text(json.dumps(self.as_dict(), indent=2), encoding="utf-8")
        return path


@dataclass(frozen=True)
class BridgeOperation:
    """One operation's outcome, as the far end reported it."""

    operation: str
    status: str
    result: Mapping[str, Any] = field(default_factory=dict)
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.status == "ok"


@dataclass
class BridgeResult:
    """What came back: the operations, the diagnostics, and what it is worth."""

    status: str
    implementation: str
    operations: Tuple[BridgeOperation, ...] = ()
    diagnostics: Tuple[Mapping[str, Any], ...] = ()
    unity_version: str = ""
    error: str = ""
    #: The supervisor's receipt, unchanged, so the exit code and the output tail travel.
    receipt: Mapping[str, Any] = field(default_factory=dict)
    #: What stands behind this answer, as the rest of Phase 3 labels things.
    provenance: str = failed("")

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    @property
    def from_editor(self) -> bool:
        """True only when a real Unity Editor wrote this response."""
        return self.implementation == "unity-editor"

    @property
    def verified(self) -> bool:
        return self.provenance == verified(True).provenance

    def operation(self, name: str) -> Optional[BridgeOperation]:
        for operation in self.operations:
            if operation.operation == name:
                return operation
        return None

    def as_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "implementation": self.implementation,
            "provenance": self.provenance,
            "unity_version": self.unity_version,
            "error": self.error,
            "operations": [{"operation": op.operation, "status": op.status,
                            "result": dict(op.result), "error": op.error}
                           for op in self.operations],
            "diagnostics": [dict(item) for item in self.diagnostics],
            "receipt": dict(self.receipt),
        }


class BridgeError(ValueError):
    """The response is not the contract. The message says what it is instead."""


def parse_response(payload: Any, *, receipt: Optional[Mapping[str, Any]] = None) -> BridgeResult:
    """Turn a response body into a result, refusing anything off-contract.

    The provenance is decided here and nowhere else: a response whose implementation is
    ``unity-editor`` is verified-through-Unity, and every other response - the stand-in,
    a mock, a future editor proxy that says something else - is inferred.
    """
    if not isinstance(payload, dict):
        raise BridgeError("the response is not a JSON object")
    contract = payload.get("contract")
    if contract != CONTRACT:
        raise BridgeError(f"the response names contract {contract!r}, not {CONTRACT!r}")
    status = str(payload.get("status") or "")
    if status not in ("ok", "failed", "unsupported"):
        raise BridgeError(f"the response status {status!r} is not ok, failed or unsupported")
    implementation = str(payload.get("implementation") or "")
    if not implementation:
        raise BridgeError("the response does not say which implementation wrote it")

    operations: List[BridgeOperation] = []
    for entry in payload.get("operations") or []:
        if not isinstance(entry, dict) or not entry.get("operation"):
            raise BridgeError("an entry in operations has no operation name")
        operations.append(BridgeOperation(
            operation=str(entry.get("operation")),
            status=str(entry.get("status") or ""),
            result=entry.get("result") if isinstance(entry.get("result"), dict) else {},
            error=str(entry.get("error") or ""),
        ))
    diagnostics = tuple(entry for entry in (payload.get("diagnostics") or [])
                        if isinstance(entry, dict))

    if implementation == "unity-editor":
        provenance = verified("a running Unity Editor wrote this response").provenance
    else:
        provenance = inferred(
            "answered by the stand-in, so this is evidence about the contract and not "
            "about the project").provenance
    return BridgeResult(
        status=status,
        implementation=implementation,
        operations=tuple(operations),
        diagnostics=diagnostics,
        unity_version=str(payload.get("unity_version") or ""),
        error=str(payload.get("error") or ""),
        receipt=dict(receipt or {}),
        provenance=provenance,
    )


class UnityBridge:
    """The host side: write the request, run the Editor, read the response.

    Nothing here starts Unity on its own - :mod:`core.host.engines` does that, with its
    own supervision, its own timeout and its own tree stop. This class builds the
    arguments, sets the two variables the Editor script reads, and parses what comes
    back.
    """

    def __init__(self, project: Any, *, profile: Any, method: str = DEFAULT_METHOD,
                 runner: Optional[Runner] = None,
                 stand_in: Optional[Any] = None) -> None:
        self.project = Path(project)
        self.profile = profile
        self.method = method
        self.runner = runner or engines.run
        self.stand_in = Path(stand_in) if stand_in else None

    # ------------------------------------------------------------------ arguments
    def arguments(self) -> List[str]:
        """The documented Unity flags, plus the stand-in's own path when one is used."""
        flags = list(engines.unity_batch_arguments(project=str(self.project), method=self.method))
        if self.stand_in is not None:
            return [str(self.stand_in)] + flags
        return flags

    def command_line(self) -> List[str]:
        """What will actually be started, for a receipt or a log."""
        return [str(self.profile.executable)] + self.arguments()

    # ---------------------------------------------------------------------- calls
    def run(self, operation: str, *, parameters: Optional[Mapping[str, Any]] = None,
            timeout_s: float = 600.0, silence_s: Optional[float] = None) -> BridgeResult:
        """Run one operation against the project and report what came back."""
        request = BridgeRequest(operation=operation, parameters=dict(parameters or {}),
                                project=str(self.project))
        with tempfile.TemporaryDirectory() as workspace:
            request_path = request.write(Path(workspace) / "request.json")
            response_path = Path(workspace) / "response.json"
            env = {REQUEST_VAR: str(request_path), RESPONSE_VAR: str(response_path)}
            kwargs: Dict[str, Any] = {"timeout_s": timeout_s, "env": env}
            if silence_s is not None:
                kwargs["silence_s"] = silence_s
            try:
                receipt = self.runner(self.profile, self.arguments(), **kwargs)
            except HostUnavailable as exc:
                # No Editor on this machine is a state, not a crash: the caller gets the
                # same shape with the reason, and no claim about the project.
                return BridgeResult(status="unavailable", implementation="none",
                                    error=str(exc), provenance=failed(str(exc)).provenance)
            return self._result_from(response_path, receipt, operation)

    def _result_from(self, response_path: Path, receipt: Mapping[str, Any],
                     operation: str) -> BridgeResult:
        status = str(receipt.get("status") or "")
        if status == "unavailable":
            return BridgeResult(status="unavailable", implementation="none",
                                error=str(receipt.get("error") or "the engine is not available"),
                                receipt=receipt, provenance=failed("no Editor was started").provenance)
        if not response_path.is_file():
            detail = (f"the Editor wrote no response file; the run ended as {status!r}"
                      + (f" with exit code {receipt.get('exit_code')}"
                         if receipt.get("exit_code") is not None else ""))
            return BridgeResult(status="failed", implementation="unknown", error=detail,
                                receipt=receipt, provenance=failed(detail).provenance)
        try:
            payload = json.loads(response_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            detail = f"the response file is not JSON: {exc}"
            return BridgeResult(status="failed", implementation="unknown", error=detail,
                                receipt=receipt, provenance=failed(detail).provenance)
        try:
            result = parse_response(payload, receipt=receipt)
        except BridgeError as exc:
            return BridgeResult(status="failed", implementation="unknown", error=str(exc),
                                receipt=receipt, provenance=failed(str(exc)).provenance)
        if status not in ("completed",) and result.ok:
            # The Editor said ok but the process did not finish cleanly: report both
            # rather than letting one hide the other.
            result.error = result.error or f"the run ended as {status!r}"
        if operation not in [op.operation for op in result.operations]:
            result.error = result.error or f"the response does not mention {operation!r}"
        return result


def bridge_for(project: Any, settings: Any = None, *, stand_in: Optional[Any] = None,
               runner: Optional[Runner] = None,
               profile: Optional[Any] = None) -> UnityBridge:
    """A bridge for this project, or one that says why it cannot be built.

    A missing Editor is not an exception here: the bridge is still returned, and its first
    run reports ``unavailable`` with the reason the profile gives. That keeps the caller's
    shape the same whether or not Unity is installed.
    """
    if profile is None:
        profile = engines.unity_profile(settings)
    if stand_in is not None:
        profile = engines.EngineProfile(name="unity-stand-in", executable=sys.executable,
                                        configured_by="the stand-in")
    return UnityBridge(project, profile=profile, runner=runner, stand_in=stand_in)
