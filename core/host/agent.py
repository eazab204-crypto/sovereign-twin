"""The facade: one method that runs an action and proves what happened.

Every caller - the ``host`` tool, a script, a test, a future specialised agent -
goes through :meth:`WindowsHostAgent.execute`. That method is the lifecycle the
brief draws in section 11, in order:

    receive -> validate -> classify -> check paths -> check permission ->
    ask for approval if needed -> execute -> observe -> verify -> record -> return

and its return value is an :class:`~core.host.receipts.ActionReceipt`, as a
dictionary, whatever happened. A refusal is a receipt. A timeout is a receipt. An
approval that has not arrived yet is a receipt with the token to wait on. Nothing
in this file raises out to the caller for an ordinary failure, because a caller
that has to catch six exception types to learn what happened will start catching
them all with ``except Exception`` and stop reading.

The single door is enforced here as well as in the policy: the drivers below
take a :class:`~core.host.policy.Grant` and call ``consume`` before touching
anything. There is no public way to run an operation without one, and a forged
object that merely looks like a grant fails the ``isinstance`` check before its
``consume`` is ever called. The security suite tests exactly that, with ``None``
and with a duck-typed impostor.
"""

from __future__ import annotations

import contextvars
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from core.host import activation as activation_module
from core.host import grants
from core.host import gui as gui_module
from core.host import risk as risk_module
from core.host import verify as verify_module
from core.host.backend import HostBackend, Rect
from core.host.commands import CommandRunner, CommandResult
from core.host import resources as resources_module
from core.host.errors import (
    ApprovalRequired,
    HostError,
    HostUnavailable,
    InvalidArgument,
    OperationTimeout,
    PolicyDenied,
    ProtectedPath,
    TargetNotFound,
    VerificationFailed,
)
from core.host.filesystem import FileSystemEngine
from core.host.policy import Grant, HostPolicy, binding_for, input_target_risk
from core.host.processes import ProcessManager
from core.host.receipts import ActionReceipt, ReceiptLog, Status
from core.secrets import SecretRedactor


#: The policy decision for the call in flight. A context variable, so it belongs to the
#: call rather than to the agent: two dispatches running at once cannot see each other's
#: decision, and clearing it cannot strand a second call without one.
_DECISION_FOR_THIS_CALL: "contextvars.ContextVar[Any]" = contextvars.ContextVar(
    "host_decision", default=None)


class WindowsHostAgent:
    """Perception, input, windows, files, commands and processes, with proof."""

    def __init__(
        self,
        backend: HostBackend,
        policy: HostPolicy,
        *,
        filesystem: Optional[FileSystemEngine] = None,
        commands: Optional[CommandRunner] = None,
        processes: Optional[ProcessManager] = None,
        receipts: Optional[ReceiptLog] = None,
        evidence_dir: Any = None,
        redactor: Optional[SecretRedactor] = None,
        clock: Callable[[], float] = time.time,
        retries: int = 1,
        project_id: str = "",
        session_id: str = "",
        agent_id: str = "",
        timezone_name: str = "",
        resources: Optional[Any] = None,
    ) -> None:
        self.backend = backend
        self.policy = policy
        self.fs = filesystem or FileSystemEngine(policy.paths, clock=clock)
        self.commands = commands or CommandRunner(redactor=redactor, clock=clock)
        self.procs = processes or ProcessManager(backend, clock=clock)
        self.redactor = redactor
        self.clock = clock
        # Who and where this run is, stamped on every receipt it writes. Empty
        # values are honest: a caller that did not say has no project.
        self.project_id = str(project_id or "")
        self.session_id = str(session_id or "")
        self.agent_id = str(agent_id or "")
        self.timezone_name = str(timezone_name or "")
        # What this agent may spend on a machine that also does the owner's work:
        # threads it starts and buffers it sizes itself. The default is a budget a 16 GB
        # laptop carries alongside an editor and a browser.
        self.resources = resources if resources is not None else resources_module.ResourceGuard()
        self.retries = max(0, int(retries))
        self.evidence_dir = Path(evidence_dir) if evidence_dir else None
        if self.evidence_dir is None:
            # Never the working directory: a caller that did not say where its
            # receipts go is a caller that would have written them into whatever
            # directory the process happened to be in - which is how a receipt log
            # ended up committed at the root of this repository.
            self.evidence_dir = Path(tempfile.mkdtemp(prefix="sovereign-host-evidence-"))
        self.evidence_dir.mkdir(parents=True, exist_ok=True)
        self.receipts = receipts or ReceiptLog(
            self.evidence_dir / "host-receipts.jsonl", redactor=redactor, clock=clock)

    # ------------------------------------------------------------- reading
    def capabilities(self) -> Dict[str, Any]:
        return {
            "host": self.backend.name,
            "platform": self.backend.platform,
            "interactive": self.backend.interactive,
            "limitations": list(self.backend.limitations),
            "operations": self.policy.capabilities(),
            "unimplemented": risk_module.unimplemented(),
        }

    def session(self) -> Dict[str, Any]:
        return self.backend.session_info()

    def receipts_for(self, limit: int = 20) -> List[Dict[str, Any]]:
        return self.receipts.read(limit=limit)

    def request_approval(self, operation: str, parameters: Optional[Mapping[str, Any]] = None,
                         *, requester: str = "agent", ttl_s: Optional[float] = None) -> Dict[str, Any]:
        params = dict(parameters or {})
        # The window is resolved once and used for two things: it is bound into the
        # approval digest, so a yes for one window cannot be spent on another, and
        # it is named in words, because "window 132456" tells the owner nothing.
        target = self._input_target(operation, params)
        asked = self.policy.request_approval(operation, params, requester=requester,
                                             ttl_s=ttl_s, input_target=target)
        if target:
            title = str(target.get("title") or "").strip()
            process = str(target.get("process_name") or "").strip()
            named = f"{title!r} ({process or 'unknown process'})" if title else \
                f"a window of {process or 'unknown process'}"
            asked["target_window"] = target
            asked["summary"] = (f"{operation} into {named}, window {target.get('handle')}: "
                                f"{asked.get('target', '')}").strip()
        return asked

    # ------------------------------------------------------------ the door
    def execute(self, operation: str, parameters: Optional[Mapping[str, Any]] = None, *,
                requester: str = "agent",
                approval_token: Optional[str] = None) -> Dict[str, Any]:
        params = dict(parameters or {})
        receipt = ActionReceipt(operation=str(operation), parameters=params,
                                requester=requester, host=self.backend.name,
                                started_at=self.clock(),
                                project_id=self.project_id, session_id=self.session_id,
                                agent_id=self.agent_id or requester)
        receipt.stamp(clock=self.clock, timezone_name=self.timezone_name)
        try:
            spec = self.policy.classify(operation)
            receipt.risk = spec.risk
        except HostError as exc:
            return self._finish(receipt, Status.FAILED, error=exc)
        if operation in ("mouse.click", "mouse.drag", "text.type"):
            # A click, a drag or typing changes what is selected, so whatever the keys
            # had built no longer describes the world. Moving the pointer and turning
            # the wheel change nothing about a selection, and "select all, scroll to
            # look at it, delete" is an ordinary thing to do.
            self._forget_sequence()
        input_target = self._input_target(operation, params)
        if input_target:
            # Which application this action belongs to, in the receipt itself: a
            # workflow that acts on one app, switches to another and comes back leaves
            # a trail of these, and a handle number alone does not say which app a
            # keystroke went to.
            receipt.application = {
                "handle": input_target.get("handle"),
                "process_name": str(input_target.get("process_name") or ""),
                "class_name": str(input_target.get("class_name") or ""),
                "title": str(input_target.get("title") or ""),
            }
        if input_target and input_target.get("gui"):
            # What the input would land on, in the receipt: which window, which
            # control, whether the inspection succeeded, and why it was graded as it
            # was. The control's name is kept because the owner has to recognise it;
            # nothing else about the control's content is stored.
            receipt.gui = dict(input_target["gui"])
        try:
            authorization = self.policy.authorize(operation, params, requester=requester,
                                                  approval_token=approval_token,
                                                  input_target=input_target)
        except ApprovalRequired as exc:
            receipt.approval = {"required": True, "granted": False,
                                "pending_token": exc.detail.get("pending_token", ""),
                                "digest": exc.detail.get("digest", ""),
                                "reason": exc.message}
            return self._finish(receipt, Status.APPROVAL_REQUIRED, error=exc)
        except PolicyDenied as exc:
            message = exc.message
            detail = dict(exc.detail or {})
            if detail.get("approval_mismatch") and input_target:
                # A refusal the owner cannot interpret is the difference between "retry"
                # and "stop". The policy says the target changed; this says which window
                # answers to that handle now, next to the identity the approval bound.
                title = str(input_target.get("title") or "").strip()
                if title:
                    message = (f"{message}; the window that answers to handle "
                               f"{input_target.get('handle')} now is {title!r}")
                    exc = PolicyDenied(message, detail=detail)
            receipt.approval = {"required": True, "granted": False, "reason": message}
            return self._finish(receipt, Status.DENIED, error=exc)
        except HostError as exc:
            return self._finish(receipt, Status.FAILED, error=exc)

        grant = authorization.grant
        receipt.approval = {"required": authorization.approval_required, "granted": True,
                            "grant_id": grant.grant_id if grant else "",
                            "approved_by": grant.approved_by if grant else ""}
        attempts = 0
        while True:
            attempts += 1
            try:
                result = self._perform(operation, params, grant,
                                       authorization=authorization)
            except OperationTimeout as exc:
                return self._finish(receipt, Status.TIMED_OUT, error=exc)
            except PolicyDenied as exc:
                return self._finish(receipt, Status.DENIED, error=exc)
            except (TargetNotFound, InvalidArgument, ProtectedPath, HostUnavailable) as exc:
                if self._can_retry(spec, attempts):
                    grant = self._reauthorize(operation, params, requester)
                    continue
                return self._finish(receipt, Status.FAILED, error=exc)
            except HostError as exc:
                if self._can_retry(spec, attempts):
                    grant = self._reauthorize(operation, params, requester)
                    continue
                return self._finish(receipt, Status.FAILED, error=exc)
            except Exception as exc:  # noqa: BLE001 - a driver bug is a failed action
                return self._finish(receipt, Status.FAILED,
                                    error=HostError(f"{type(exc).__name__}: {exc}"))
            break

        receipt.result = result
        receipt.finished_at = self.clock()
        checks = verify_module.verify(operation, params, result, backend=self.backend,
                                      fs=self.fs, procs=self.procs)
        for check in checks:
            receipt.add_check(check.name, check.ok, check.detail)
        self._collect_evidence(operation, params, result, receipt)
        status = Status.VERIFIED_SUCCESS if checks and all(check.ok for check in checks) \
            else Status.EXECUTED_UNVERIFIED
        if not checks:
            receipt.add_warning("no verification is defined for this operation")
        if receipt.duration_ms > int(spec.timeout_s * 1000):
            receipt.add_warning(f"the action took {receipt.duration_ms} ms, over its "
                                f"{int(spec.timeout_s)} s budget")
        return self._finish(receipt, status)

    # ---------------------------------------------------------- internals
    def _reauthorize(self, operation: str, params: Mapping[str, Any], requester: str) -> Grant:
        authorization = self.policy.authorize(operation, dict(params), requester=requester,
                                              input_target=self._input_target(operation, params))
        if authorization.grant is None:
            raise PolicyDenied(f"{operation}: no grant on a retry")
        return authorization.grant

    def _can_retry(self, spec: risk_module.Operation, attempts: int) -> bool:
        """Retry only what cannot make a second change by happening twice."""
        return bool(spec.idempotent) and attempts <= self.retries

    def _finish(self, receipt: ActionReceipt, status: str,
                error: Optional[BaseException] = None) -> Dict[str, Any]:
        receipt.status = status
        if not receipt.finished_at:
            receipt.finished_at = self.clock()
        if error is not None:
            receipt.error = (error.as_dict() if isinstance(error, HostError)
                             else {"kind": "error", "message": f"{type(error).__name__}: {error}",
                                   "detail": {}})
        payload = self.receipts.append(receipt)
        return payload

    def _collect_evidence(self, operation: str, params: Mapping[str, Any],
                          result: Mapping[str, Any], receipt: ActionReceipt) -> None:
        if operation == "screen.capture" and params.get("path"):
            receipt.add_evidence(str(params["path"]))
        if operation.startswith("cmd.") and self.evidence_dir is not None:
            stem = f"{receipt.action_id}-{operation.replace('.', '-')}"
            for stream in ("stdout", "stderr"):
                text = str(result.get(stream) or "")
                if len(text) > 4000:
                    path = self.evidence_dir / f"{stem}.{stream}.txt"
                    path.write_text(text, encoding="utf-8")
                    receipt.add_evidence(str(path))

    def _require_grant(self, grant: Any, operation: str,
                       parameters: Mapping[str, Any]) -> None:
        """Spend the grant, or refuse. The only place a driver is entered."""
        if not isinstance(grant, Grant):
            raise PolicyDenied(
                f"{operation}: this driver runs only with a Grant minted by the policy; "
                f"it was handed {type(grant).__name__}")
        grant.consume(operation, parameters)

    def _require_nothing_abandoned(self, target: Any, operation: str) -> None:
        """Refuse to start a second operation on a target an abandoned one still holds.

        A driver call that does not answer is left running in the operating system, and
        it may still act: an Enter abandoned at the timeout can land after the receipt
        said it did not. Running the next operation on the same window while that one is
        alive is how two actions overlap on one target, and the second one's receipt
        cannot describe what the first is about to do. Nothing here can cancel the first
        call; what it can do is not build on top of it.
        """
        if target is None:
            return
        lock = getattr(self, "_abandoned_lock", None)
        if lock is None:
            return
        with lock:
            alive = {key: thread for key, thread in self._abandoned.items()
                     if thread.is_alive()}
            self._abandoned.clear()
            self._abandoned.update(alive)
        stuck = alive.get(int(target))
        if stuck is not None:
            raise VerificationFailed(
                f"an earlier {operation} on window {target} was abandoned while it was "
                "still running in the operating system, and it may act at any moment; "
                "nothing new was sent to that window")

    def _timeout_call(self, operation: str, timeout_s: float,
                      call: Callable[[], Any], target: Any = None) -> Any:
        """Run one driver call under a wall-clock budget.

        A Win32 call that hangs cannot be cancelled from Python, so the thread is
        abandoned and the receipt says so. That is a real limit, not a detail:
        the alternative is a facade that hangs with it.
        """
        box: Dict[str, Any] = {}
        # A context variable does not follow a call into a new thread, and the driver
        # call runs on its own thread so a hung Win32 call cannot take the facade with
        # it. The decision is captured here, in the caller's context, and set inside the
        # thread, so the dispatch sees the decision that belongs to it.
        inherited = contextvars.copy_context()

        def run() -> None:
            try:
                box["value"] = inherited.run(call)
            except BaseException as exc:  # noqa: BLE001 - re-raised in the caller's thread
                box["error"] = exc
            finally:
                # Released by the thread that took it: a thread stuck in a Win32 call
                # keeps its slot until it ends, which is the honest accounting.
                self.resources.release_thread()

        # An abandoned call keeps its thread and its ledger entry, so the number of
        # them is bounded too: a session that meets many hung calls must stop starting
        # new ones rather than growing a table of threads nobody can stop.
        abandoned = getattr(self, "_abandoned", None) or {}
        if len(abandoned) >= int(self.resources.budget.ledger_size):
            raise HostUnavailable(
                f"{len(abandoned)} driver calls have been abandoned and are still "
                "running in the operating system; no new call is started until they "
                "end")
        self.resources.acquire_thread(what=operation)
        thread = threading.Thread(target=run, name=f"host-{operation}", daemon=True)
        thread.start()
        thread.join(max(0.05, float(timeout_s)))
        if thread.is_alive():
            if target is not None:
                lock = getattr(self, "_abandoned_lock", None)
                if lock is None:
                    lock = threading.Lock()
                    self._abandoned_lock = lock
                    self._abandoned = {}
                with lock:
                    self._abandoned[int(target)] = thread
            raise OperationTimeout(
                f"{operation} did not finish inside {timeout_s} s; the call was abandoned "
                "and may still be running in the operating system",
                detail={"operation": operation, "timeout_s": float(timeout_s),
                        "abandoned_thread": True, "target": target})
        if "error" in box:
            raise box["error"]
        return box.get("value")

    # ------------------------------------------------------- key sequence state
    def _sequence_state(self) -> Dict[str, Any]:
        state = getattr(self, "_key_state", None)
        if state is None:
            state = {"value": None}
            self._key_state = state
        return state

    def _remember_key(self, operation: str, params: Mapping[str, Any], handle: int,
                      control: str, context: str, *, process_name: str = "",
                      class_name: str = "") -> None:
        """Record what this key did, so the next one can be judged as a sequence."""
        now = float(self.clock())
        key, modifiers = self._key_and_modifiers(operation, params)
        state = self._sequence_state()
        state["value"] = gui_module.next_key_state(
            state["value"], key, tuple(modifiers), window=int(handle),
            control=str(control), context=str(context), now=now,
            process=str(process_name or ""), window_class=str(class_name or ""))

    def _note_key(self, operation: str, params: Mapping[str, Any], handle: int) -> None:
        """Record a key **after** it was delivered, against the place it landed in.

        The state has to describe the world, not the intention. Recording at decision
        time would mark a select-all as done when the action was refused or was still
        waiting for an approval, and the next Delete would then be judged against a
        selection that never happened.
        """
        try:
            info = self.backend.window_info(int(handle))
            tree = self.backend.gui_tree(int(handle))
        except (HostError, TypeError, ValueError):
            # The place cannot be read now, so there is nothing honest to remember.
            self._forget_sequence()
            return
        nodes = tree.get("nodes") or []
        element = gui_module.focused_element(nodes)
        dialog = gui_module.dialog_text_of(nodes) if nodes else ""
        context = self._place_digest(info.title, dialog, element)
        self._remember_key(operation, params, int(handle),
                           gui_module.control_identity(element), context,
                           process_name=info.process_name, class_name=info.class_name)

    @staticmethod
    def _place_digest(window_title: str, dialog_text: str,
                      element: Optional[Mapping[str, Any]]) -> str:
        """A digest of *where* the keyboard is, with no operation in it.

        The sequence state is about a place: this window, this control, this dialog.
        Folding the operation in - as the target digest does, where it belongs - made
        a select-all sent as ``key.hotkey`` invisible to the ``key.press`` that
        followed it, so the two never described the same place.
        """
        return gui_module.context_digest(
            window_title=window_title, dialog_text=dialog_text,
            control=gui_module.control_identity(element), kind="", destructive=False,
            operation="place")

    def _selection(self, handle: int, control: str, context: str, *,
                   process_name: str = "", class_name: str = "") -> Dict[str, Any]:
        """Whether a select-all is still in force here, and whether it was navigated.

        Both answers are about the same place: the window, its process and class, the
        control, the dialog context and the clock. Anything that moved makes this
        False, and False means Delete is judged on its own rather than as the end of a
        select-all.
        """
        state = self._sequence_state().get("value")
        if state is None:
            return {"expanded": False, "navigated": False, "last_key": ""}
        live = state.live(window=int(handle), control=str(control), context=str(context),
                          now=float(self.clock()), process=str(process_name or ""),
                          window_class=str(class_name or ""))
        return {"expanded": bool(live), "navigated": bool(live and state.navigated),
                "last_key": state.last_key if live else ""}

    def _forget_sequence(self) -> None:
        """A click, a drag or typing ends whatever the keys had built."""
        self._sequence_state()["value"] = None

    def _enter_observation(self, handle: int, *,
                           buttons_present: bool) -> activation_module.EnterObservation:
        """Ask the backend what Enter would activate, and keep a refusal as a refusal."""
        reader = getattr(self.backend, "enter_target", None)
        if reader is None:
            return activation_module.EnterObservation(
                available=False, buttons_present=bool(buttons_present),
                reason=f"{self.backend.name} cannot say what Enter would activate")
        try:
            reported = reader(int(handle), buttons_present=bool(buttons_present))
        except (HostError, OSError, TypeError, ValueError) as exc:
            return activation_module.EnterObservation(
                available=False, buttons_present=bool(buttons_present),
                reason=f"what Enter would activate could not be asked for: {exc}")
        return activation_module.EnterObservation.from_dict(reported)

    # ------------------------------------------------------------- drivers
    def _input_target(self, operation: str, params: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
        """Which window an input action would land on, as far as it can be told.

        A click or a scroll names a coordinate, not a window, so the window under
        that point is what matters and the backend is asked. A key press or typing
        names a window, or lands on whatever is in front. When the answer is not
        certain the policy is told nothing, which it treats as the dangerous case.
        """
        if not operation.split(".", 1)[0] in ("mouse", "key", "text"):
            return None
        handle = params.get("window")
        try:
            if handle is None and operation.startswith("mouse."):
                x = params.get("from_x", params.get("x", 0))
                y = params.get("from_y", params.get("y", 0))
                point = self.backend.window_at(int(x), int(y))
                handle = point.handle if point is not None else None
            if handle is None:
                current = self.backend.active_window()
                handle = current.handle if current is not None else None
            if handle is None:
                return None
            info = self.backend.window_info(int(handle))
        except (TargetNotFound, HostError, TypeError, ValueError):
            return None
        payload: Dict[str, Any] = {"handle": int(handle), "process_name": info.process_name,
                                   "class_name": info.class_name, "title": info.title}
        target = self._gui_target(operation, params, int(handle), window_title=info.title,
                                  process_name=info.process_name,
                                  class_name=info.class_name)
        if target is not None:
            payload["gui"] = target
            payload["control"] = target.get("control", "")
            payload["destructive"] = bool(target.get("destructive"))
            payload["identified"] = bool(target.get("identified"))
            payload["gui_reason"] = target.get("reason", "")
            payload["gui_source"] = target.get("source", "")
        return payload

    def _gui_target(self, operation: str, params: Mapping[str, Any], handle: int,
                    *, window_title: str = "", process_name: str = "",
                    class_name: str = "") -> Optional[Dict[str, Any]]:
        """What inside that window the input would land on, and whether that destroys.

        A click lands on the control under the point; Enter and Space land on the
        control that would actually activate - the focused push button, or the
        dialog's default button, which are not always the same control. When the
        control tree cannot be read - a window that draws its own interface, a program
        with no automation provider - the answer is "not identified", and the policy
        treats that as dangerous rather than safe. Typing text is not an activation,
        so it is not classified here.
        """
        if not operation.split(".", 1)[0] in ("mouse", "key", "text"):
            return None
        if operation in ("text.type", "mouse.move"):
            # Typing is not an activation, and moving the pointer is not a click.
            return None
        try:
            tree = self.backend.gui_tree(int(handle))
        except (HostError, TypeError, ValueError) as exc:
            tree = {"available": False, "reason": str(exc), "nodes": [], "source": "none"}
        nodes = tree.get("nodes") or []
        source = str(tree.get("source") or "none")
        if operation.startswith("mouse."):
            x = params.get("from_x", params.get("x", 0))
            y = params.get("from_y", params.get("y", 0))
            judged = gui_module.classify_click_at(
                nodes, int(x), int(y), available=bool(tree.get("available")),
                reason=str(tree.get("reason") or ""), window_title=window_title,
                source=source, operation=operation)
            return judged.as_dict()
        dialog = gui_module.dialog_text_of(nodes) if nodes else ""
        element = gui_module.focused_element(nodes)
        context = self._place_digest(window_title, dialog, element)
        selection = self._selection(int(handle), gui_module.control_identity(element),
                                    context, process_name=process_name,
                                    class_name=class_name)
        buttons_present = any(str(node.get("role") or "").casefold() in
                              ("button", "splitbutton")
                              for node in gui_module._walk_nodes(nodes))
        key, modifiers = self._key_and_modifiers(operation, params)
        activation: Optional[activation_module.ActivationTarget] = None
        if str(key or "").strip().casefold() in activation_module.ENTER_KEYS:
            activation = activation_module.resolve(
                key, modifiers, focused=element,
                observation=self._enter_observation(int(handle),
                                                    buttons_present=buttons_present),
                window_title=window_title,
                # The buttons, so the fallback Enter uses with no default - IDOK - can
                # be named instead of guessed at from the focused control.
                buttons=gui_module.buttons_with_dialog(nodes, window_title=window_title))
        if element is None and not tree.get("available"):
            judged = gui_module.classify_key(
                key, modifiers,
                focused=None, window_title=window_title, dialog_text=dialog,
                source="none", operation=operation,
                selection_expanded=selection["expanded"],
                navigated=selection["navigated"], activation=activation)
            payload = judged.as_dict()
            reason = str(tree.get("reason") or "the control tree could not be read")
            payload["reason"] = f"{payload['reason']} ({reason})"
        else:
            judged = gui_module.classify_key(
                key, modifiers,
                focused=element, window_title=window_title, dialog_text=dialog,
                source=source, operation=operation,
                selection_expanded=selection["expanded"],
                navigated=selection["navigated"], activation=activation)
            payload = judged.as_dict()
        # What Enter would have activated is part of what the approval covers, so it
        # is in the receipt next to the classification it produced. It carries
        # identities, never the dialog's text.
        payload["enter"] = activation.as_dict() if activation else {}
        payload["sequence"] = selection
        return payload

    @staticmethod
    def _key_of(operation: str, params: Mapping[str, Any]) -> str:
        return WindowsHostAgent._key_and_modifiers(operation, params)[0]

    @staticmethod
    def _key_and_modifiers(operation: str,
                           params: Mapping[str, Any]) -> Tuple[str, Tuple[str, ...]]:
        """The key this action presses and the modifiers it holds, in one place.

        A hotkey names its keys as a list and a key press names one key plus its
        modifiers; both end up as "the last key, with the rest held". Reading them in
        two different places is how a hotkey came to be authorised as a bare ``a``
        and revalidated as ``ctrl+a``: the two identities could never match, so every
        hotkey into a named window failed verification after it was approved.
        """
        if operation == "key.hotkey":
            keys = [str(item) for item in (params.get("keys") or [])]
            return (keys[-1] if keys else ""), tuple(keys[:-1])
        return (str(params.get("key") or ""),
                tuple(str(item) for item in (params.get("modifiers") or ())))

    def _perform(self, operation: str, params: Mapping[str, Any], grant: Any,
                 authorization: Any = None) -> Dict[str, Any]:
        """Run one operation. Every branch begins by spending the grant."""
        self._require_grant(grant, operation, params)
        # The decision travels with the call, not on the agent: two executes running at
        # once must not be able to mint from each other's decision or clear it mid-flight.
        token = _DECISION_FOR_THIS_CALL.set(authorization)
        handler = self._HANDLERS.get(operation)
        if handler is None:
            raise PolicyDenied(f"{operation} is classified but has no implementation")
        spec = risk_module.OPERATIONS[operation]
        target = params.get("window") if isinstance(params, Mapping) else None
        self._require_nothing_abandoned(target, operation)
        try:
            return self._timeout_call(operation, spec.timeout_s,
                                      lambda: handler(self, params, grant),
                                      target=target)
        finally:
            _DECISION_FOR_THIS_CALL.reset(token)

    def _write_artifact(self, path: Path, data: bytes) -> None:
        """Write an artifact the way the filesystem engine writes a file.

        The capture is its own operation, so it cannot borrow the ``fs.write``
        grant; what it can do is write the same way that engine does - into a
        temporary file in the destination directory, then one rename - so a reader
        never sees half a PNG and a crash never leaves one.
        """
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = tempfile.NamedTemporaryFile(dir=str(path.parent), delete=False,
                                            prefix=path.name + ".", suffix=".part")
        try:
            with handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(handle.name, path)
        except BaseException:
            try:
                os.unlink(handle.name)
            except OSError:
                pass
            raise

    # -- perception
    def _screen_capture(self, params: Mapping[str, Any], grant: Any = None) -> Dict[str, Any]:
        window = params.get("window")
        monitor = params.get("monitor")
        region = params.get("region")
        capture = self.backend.capture(
            rect=Rect.from_any(region) if region is not None else None,
            monitor=int(monitor) if monitor is not None else None,
            window=int(window) if window is not None else None)
        path = Path(self.policy.paths.check_write(params["path"]).path)
        self._write_artifact(path, capture.png)
        return {"path": str(path), "width": capture.width, "height": capture.height,
                "bytes": len(capture.png), "source": capture.source,
                "rect": capture.rect.as_dict() if capture.rect else None}

    def _screen_monitors(self, params: Mapping[str, Any], grant: Any = None) -> Dict[str, Any]:
        monitors = self.backend.monitors()
        return {"monitors": [item.as_dict() for item in monitors], "count": len(monitors)}

    def _desktop_state(self, params: Mapping[str, Any], grant: Any = None) -> Dict[str, Any]:
        windows = self.backend.list_windows(visible_only=True)
        active = self.backend.active_window()
        return {"monitors": [item.as_dict() for item in self.backend.monitors()],
                "windows": [item.as_dict() for item in windows],
                "window_count": len(windows),
                "active": active.as_dict() if active else None,
                "session": self.backend.session_info()}

    def _window_list(self, params: Mapping[str, Any], grant: Any = None) -> Dict[str, Any]:
        windows = self.backend.list_windows(visible_only=bool(params.get("visible_only", True)))
        if params.get("process_id") is not None:
            windows = [item for item in windows if item.process_id == int(params["process_id"])]
        if params.get("title_contains"):
            needle = str(params["title_contains"]).casefold()
            windows = [item for item in windows if needle in item.title.casefold()]
        return {"windows": [item.as_dict() for item in windows], "count": len(windows)}

    def _window_active(self, params: Mapping[str, Any], grant: Any = None) -> Dict[str, Any]:
        active = self.backend.active_window()
        return {"window": active.as_dict() if active else None}

    def _window_inspect(self, params: Mapping[str, Any], grant: Any = None) -> Dict[str, Any]:
        handle = int(params["window"])
        source = str(params.get("source") or "auto")
        info = self.backend.window_info(handle)
        tree = {"available": False, "reason": "not requested", "nodes": []}
        if source in ("auto", "uia"):
            tree = self.backend.uia_tree(handle, int(params.get("max_depth", 4) or 4))
        controls = [item.as_dict() for item in self.backend.children(handle)] \
            if source in ("auto", "win32") else []
        if source == "win32":
            tree = {"available": True, "reason": "", "nodes": [], "source": "win32"}
        return {"window": info.as_dict(), "source": tree.get("source") or source,
                "available": bool(tree.get("available")), "reason": tree.get("reason", ""),
                "nodes": tree.get("nodes") or [], "controls": controls,
                "control_count": len(controls)}

    # -- input
    def _focus_for_input(self, handle: int, grant: Any = None, *,
                         operation: str = "", params: Optional[Mapping[str, Any]] = None
                         ) -> None:
        """Make the named window the foreground one, and refuse if it did not work.

        Input is authorised against a window, so it has to be delivered to that
        window. The keyboard goes wherever the foreground is, so an action that
        names a window and does not put it in front types into something the owner
        never approved - which is exactly the defect this closes. Nothing is
        delivered until the window has been read back as the foreground one.
        """
        try:
            self.backend.focus_window(int(handle))
        except HostError as exc:
            raise VerificationFailed(
                f"the window {handle} could not be focused, so nothing was sent to it: {exc}")
        current = self.backend.active_window()
        if current is None or int(current.handle) != int(handle):
            seen = None if current is None else int(current.handle)
            raise VerificationFailed(
                f"the window {handle} did not become the foreground window "
                f"(the foreground is {seen}), so nothing was sent")
        # A handle is a number Windows recycles. Equality proves the foreground has
        # the right number, not that it is the right window: the target can close
        # between the decision and the focus, and a terminal can be given that
        # number, so the keys would land in a shell while the receipt says success.
        # The window is read again and judged as the policy judges it.
        try:
            now = self.backend.window_info(int(handle))
        except HostError as exc:
            raise VerificationFailed(
                f"the window {handle} could not be read back after focusing ({exc}), "
                "so nothing was sent")
        current = {"handle": int(handle), "process_name": now.process_name,
                   "class_name": now.class_name, "title": now.title}
        authorised = getattr(grant, "target", None) or {}
        if authorised.get("control"):
            # The same operation and the same parameters the authorisation used, so
            # the two identities are computed from one description of the action.
            # Rebuilding them here - as "key.press with this key" - is how a hotkey
            # came to be revalidated as something the owner never approved.
            focused_now = self._gui_target(operation or "key.press",
                                           dict(params or {}), int(handle),
                                           window_title=now.title,
                                           process_name=now.process_name,
                                           class_name=now.class_name) or {}
            if str(focused_now.get("control") or "") != str(authorised.get("control") or ""):
                raise VerificationFailed(
                    "the control with the focus changed since the action was "
                    f"authorised (window {handle}, {now.process_name}: "
                    f"{authorised.get('control')} became "
                    f"{focused_now.get('control') or 'unidentified'}); nothing was sent")
            # The action, not just the control: a dialog whose default moved between the
            # decision and the key press sends a different WM_COMMAND, and the owner
            # approved the one that was analysed. This is the check that makes the
            # approval enforcement rather than advice.
            was = (authorised.get("enter") or {}).get("command_id")
            is_now = (focused_now.get("enter") or {}).get("command_id")
            if was is not None and is_now is not None and int(was) != int(is_now):
                raise VerificationFailed(
                    "the command Enter would send changed since the action was "
                    f"authorised (window {handle}: WM_COMMAND {was} became {is_now}); "
                    "nothing was sent")
        if authorised and int(authorised.get("handle") or -1) == int(handle) and (
                str(authorised.get("process_name") or "").casefold(),
                str(authorised.get("class_name") or "").casefold()) != (
                now.process_name.casefold(), now.class_name.casefold()):
            raise VerificationFailed(
                f"the window {handle} is a different window now ({now.process_name}, "
                f"{now.class_name}), not the one the action was authorised against; "
                "nothing was sent")
        into_shell, why = input_target_risk(current)
        if into_shell:
            raise VerificationFailed(
                f"the window {handle} is a shell now ({why}), not the window the "
                "action was authorised against; nothing was sent")

    def _require_foreground(self, handle: int, operation: str) -> Dict[str, Any]:
        """Read the foreground back at the moment of dispatch, and refuse if it moved.

        `_focus_for_input` puts the window in front and reads it back, and that check
        happens before the classification, the authorisation and the revalidation - which
        is a long way from the injection. The keyboard goes wherever the foreground is at
        the instant SendInput runs, so a window that takes the foreground in between gets
        the key: the action is dispatched and not executed, or executed somewhere the
        owner never approved. Inside a full test process this was not hypothetical - the
        native dialog received no WM_COMMAND at all while the same check passed standalone.

        This is the second read, taken as late as the layer can take it, and the answer
        goes into the receipt so a reader can tell "sent" from "sent while the target was
        in front".
        """
        current = self.backend.active_window()
        seen = None if current is None else int(current.handle)
        if seen != int(handle):
            raise VerificationFailed(
                f"the window {handle} was not the foreground window at the moment of "
                f"dispatch (the foreground is {seen}), so the {operation} was not sent: "
                "a key goes wherever the foreground is, and that is not the window the "
                "action was authorised against")
        return {"target": int(handle), "foreground": seen, "was_foreground": True}

    def _target_now(self, x: Any, y: Any, *, operation: str = "mouse.click") -> Optional[Dict[str, Any]]:
        """The window under a point right now, or None when it cannot be told."""
        try:
            window = self.backend.window_at(int(x), int(y))
        except (HostError, TypeError, ValueError):
            window = None
        if window is None:
            # The same fallback the authorisation used: a point with no window
            # under it is aimed at whatever is in front.
            try:
                window = self.backend.active_window()
            except (HostError, TypeError, ValueError):
                window = None
        if window is None:
            return None
        payload: Dict[str, Any] = {"handle": int(window.handle),
                                   "process_name": window.process_name,
                                   "class_name": window.class_name,
                                   "title": window.title}
        try:
            tree = self.backend.gui_tree(int(window.handle))
        except (HostError, TypeError, ValueError):
            tree = {"available": False, "nodes": [], "source": "none"}
        nodes = tree.get("nodes") or []
        judged = gui_module.classify_click_at(
            nodes, int(x), int(y), available=bool(tree.get("available")),
            reason=str(tree.get("reason") or ""), window_title=window.title,
            source=str(tree.get("source") or "none"), operation=operation)
        payload["control"] = judged.control
        payload["destructive"] = judged.destructive
        payload["identified"] = judged.identified
        payload["gui_reason"] = judged.reason
        return payload

    def _revalidate_target(self, operation: str, grant: Any,
                           now: Optional[Mapping[str, Any]]) -> None:
        """Refuse unless the window under the point is the one authorised.

        Authorisation decides about a window. A click is delivered to a point, and
        what is under that point can change between the decision and the click: the
        window closes, another takes its place, a terminal is given its handle. So
        the window is read again here, immediately before the input, and any
        difference refuses. The alternative is a click the owner never approved,
        described afterwards as success.
        """
        authorised = getattr(grant, "target", None) or {}
        if not authorised:
            raise VerificationFailed(
                f"{operation}: the action carries no authorised window, so nothing was sent")
        if not now:
            raise VerificationFailed(
                f"{operation}: the window under the point cannot be identified now, "
                "so nothing was sent")
        if int(now.get("handle") or -1) != int(authorised.get("handle") or -2):
            raise VerificationFailed(
                f"{operation}: the window under the point changed from "
                f"{authorised.get('handle')} to {now.get('handle')}; nothing was sent")
        if (str(now.get("process_name") or "").casefold(),
                str(now.get("class_name") or "").casefold()) != (
                str(authorised.get("process_name") or "").casefold(),
                str(authorised.get("class_name") or "").casefold()):
            raise VerificationFailed(
                f"{operation}: window {now.get('handle')} is a different window now "
                f"({now.get('process_name')}, {now.get('class_name')}); nothing was sent")
        if str(authorised.get("control") or "") != str(now.get("control") or ""):
            raise VerificationFailed(
                f"{operation}: the control under the point changed "
                f"({authorised.get('control') or 'unidentified'} became "
                f"{now.get('control') or 'unidentified'}); nothing was sent")
        was_shell, _ = input_target_risk(authorised)
        now_shell, why = input_target_risk(dict(now))
        if now_shell and not was_shell:
            raise VerificationFailed(
                f"{operation}: the window under the point became a shell ({why}), "
                "which is not what was authorised; nothing was sent")

    def _mouse_move(self, params: Mapping[str, Any], grant: Any = None) -> Dict[str, Any]:
        self.backend.move_mouse(int(params["x"]), int(params["y"]),
                                grant=grants.mint(_DECISION_FOR_THIS_CALL.get(), operation="mouse.move"))
        return {"x": int(params["x"]), "y": int(params["y"])}

    def _mouse_click(self, params: Mapping[str, Any], grant: Any = None) -> Dict[str, Any]:
        self._revalidate_target("mouse.click", grant,
                                self._target_now(params["x"], params["y"], operation="mouse.click"))
        digest = self._decision_digest()
        self.backend.click(int(params["x"]), int(params["y"]),
                           button=str(params.get("button") or "left"),
                           double=bool(params.get("double", False)),
                           grant=grants.mint(_DECISION_FOR_THIS_CALL.get(),
                                             operation="mouse.click", digest=digest),
                           digest=digest)
        after = self._target_now(params["x"], params["y"])
        return {"x": int(params["x"]), "y": int(params["y"]),
                "button": str(params.get("button") or "left"),
                "double": bool(params.get("double", False)),
                "window": (getattr(grant, "target", None) or {}).get("handle"),
                "window_after": (after or {}).get("handle")}

    def _mouse_scroll(self, params: Mapping[str, Any], grant: Any = None) -> Dict[str, Any]:
        self._revalidate_target("mouse.scroll", grant,
                                self._target_now(params["x"], params["y"], operation="mouse.scroll"))
        digest = self._decision_digest()
        self.backend.scroll(int(params["x"]), int(params["y"]), int(params["clicks"]),
                            grant=grants.mint(_DECISION_FOR_THIS_CALL.get(),
                                              operation="mouse.scroll", digest=digest),
                            digest=digest)
        return {"x": int(params["x"]), "y": int(params["y"]), "clicks": int(params["clicks"])}

    def _mouse_drag(self, params: Mapping[str, Any], grant: Any = None) -> Dict[str, Any]:
        self._revalidate_target("mouse.drag", grant,
                                self._target_now(params["from_x"], params["from_y"], operation="mouse.drag"))
        # The release is where a drag has its effect, and a drop into a console
        # pastes what was dragged, newlines and all. The end point is read and
        # judged too: the drop has to land in the window the drag was authorised
        # against, and that window cannot be a shell.
        self._revalidate_target("mouse.drag", grant,
                                self._target_now(params["to_x"], params["to_y"], operation="mouse.drag"))
        digest = self._decision_digest()
        self.backend.drag(int(params["from_x"]), int(params["from_y"]),
                          int(params["to_x"]), int(params["to_y"]),
                          grant=grants.mint(_DECISION_FOR_THIS_CALL.get(),
                                            operation="mouse.drag", digest=digest),
                          digest=digest)
        return {"from_x": int(params["from_x"]), "from_y": int(params["from_y"]),
                "to_x": int(params["to_x"]), "to_y": int(params["to_y"])}

    @staticmethod
    def _decision_digest() -> str:
        """The digest the policy bound this action to, or "" when it bound none.

        The approval covers one action against one target, and the policy's digest is
        how it says which. The grant carries it and the send presents it, so a target
        that changed between the approval and the dispatch is refused at the call that
        inserts the events rather than only where it was re-read.
        """
        decision = _DECISION_FOR_THIS_CALL.get()
        # The digest is on the decision's grant: the policy binds an approval to one
        # action against one target there, and the authorization object carries it.
        grant = getattr(decision, "grant", None)
        return str(getattr(grant, "digest", "") or "")

    def _command_id_for(self, handle: int, params: Mapping[str, Any],
                        operation: str) -> int:
        """The ``WM_COMMAND`` this press was decided about, or 0 when there is none.

        Enter's target comes from the dialog manager or from the focused control, and
        the number that decides which button Windows presses is that control's command
        id. It is what the owner's approval was about, so it travels with the grant and
        with the send: a lease bound to command 1 cannot send command 2, and a dialog
        whose default moved between the decision and the press is refused at the call
        that inserts the events rather than only at the call that opened the lease.

        Asked only for the keys that activate something. For any other key the question
        has no answer, and paying for a second inspection to learn that would be waste.
        """
        from core.host import gui as gui_module

        pressed = str(params.get("key") or "").strip().casefold()
        if pressed not in gui_module.ACTIVATING_KEYS:
            return 0
        try:
            info = self.backend.window_info(int(handle))
        except (HostError, TypeError, ValueError):
            return 0
        target = self._gui_target(operation, params, int(handle),
                                  window_title=info.title,
                                  process_name=info.process_name,
                                  class_name=info.class_name) or {}
        try:
            return int((target.get("enter") or {}).get("command_id") or 0)
        except (TypeError, ValueError):
            return 0

    def _key_press(self, params: Mapping[str, Any], grant: Any = None) -> Dict[str, Any]:
        modifiers = [str(item) for item in (params.get("modifiers") or [])]
        key = str(params["key"])
        handle = int(params["window"]) if params.get("window") is not None else None
        command_id = 0
        if handle is not None:
            self._focus_for_input(handle, grant, operation="key.press", params=params)
            command_id = self._command_id_for(handle, params, "key.press")
        # The dispatch demands a grant, and the only thing that mints one is the
        # authorisation this call already holds. A caller that reaches the backend
        # without passing through here has nothing to present.
        digest = self._decision_digest()
        foreground = self._require_foreground(handle, "key.press") if handle is not None else {}
        self.backend.press_key(str(params["key"]), modifiers,
                               grant=grants.mint(_DECISION_FOR_THIS_CALL.get(),
                                                 operation="key.press",
                                                 command_id=command_id, digest=digest),
                               command_id=command_id, digest=digest)
        if handle is not None:
            self._note_key("key.press", params, handle)
        return {"key": str(params["key"]), "modifiers": modifiers, "keys_sent": 1,
                "foreground": foreground}

    def _key_hotkey(self, params: Mapping[str, Any], grant: Any = None) -> Dict[str, Any]:
        keys = [str(item) for item in (params.get("keys") or [])]
        handle = int(params["window"]) if params.get("window") is not None else None
        command_id = 0
        if handle is not None:
            self._focus_for_input(handle, grant, operation="key.hotkey", params=params)
            command_id = self._command_id_for(handle, params, "key.hotkey")
        if not keys:
            raise InvalidArgument("a hotkey needs at least one key")
        digest = self._decision_digest()
        foreground = self._require_foreground(handle, "key.hotkey") if handle is not None else {}
        self.backend.press_key(keys[-1], keys[:-1],
                               grant=grants.mint(_DECISION_FOR_THIS_CALL.get(),
                                                 operation="key.press",
                                                 command_id=command_id, digest=digest),
                               command_id=command_id, digest=digest)
        if handle is not None:
            self._note_key("key.hotkey", params, handle)
        return {"keys": keys, "keys_sent": 1, "foreground": foreground}

    def _text_type(self, params: Mapping[str, Any], grant: Any = None) -> Dict[str, Any]:
        text = str(params["text"])
        if params.get("window") is not None:
            self._focus_for_input(int(params["window"]), grant,
                                  operation="text.type", params=params)
        digest = self._decision_digest()
        sent = int(self.backend.type_text(
            text, interval_ms=int(params.get("interval_ms", 0) or 0),
            grant=grants.mint(_DECISION_FOR_THIS_CALL.get(), operation="text.type",
                              digest=digest),
            digest=digest))
        return {"text": text, "characters_sent": sent, "characters": len(text)}

    # -- windows and applications
    def _window_focus(self, params: Mapping[str, Any], grant: Any = None) -> Dict[str, Any]:
        self.backend.focus_window(int(params["window"]))
        return {"window": int(params["window"])}

    def _window_show(self, params: Mapping[str, Any], state: str) -> Dict[str, Any]:
        self.backend.show_window(int(params["window"]), state)
        return {"window": int(params["window"]), "state": state}

    def _window_minimize(self, params: Mapping[str, Any], grant: Any = None) -> Dict[str, Any]:
        return self._window_show(params, "minimize")

    def _window_maximize(self, params: Mapping[str, Any], grant: Any = None) -> Dict[str, Any]:
        return self._window_show(params, "maximize")

    def _window_restore(self, params: Mapping[str, Any], grant: Any = None) -> Dict[str, Any]:
        return self._window_show(params, "restore")

    def _window_move(self, params: Mapping[str, Any], grant: Any = None) -> Dict[str, Any]:
        info = self.backend.window_info(int(params["window"]))
        self.backend.move_window(int(params["window"]), int(params["x"]), int(params["y"]),
                                 info.rect.width, info.rect.height)
        return {"window": int(params["window"]), "x": int(params["x"]), "y": int(params["y"])}

    def _window_resize(self, params: Mapping[str, Any], grant: Any = None) -> Dict[str, Any]:
        info = self.backend.window_info(int(params["window"]))
        self.backend.move_window(int(params["window"]), info.rect.left, info.rect.top,
                                 int(params["width"]), int(params["height"]))
        return {"window": int(params["window"]), "width": int(params["width"]),
                "height": int(params["height"])}

    def _window_close(self, params: Mapping[str, Any], grant: Any = None) -> Dict[str, Any]:
        closed = self.backend.close_window(
            int(params["window"]), force=bool(params.get("force", False)),
            timeout_s=float(params.get("timeout_s", 5.0) or 5.0))
        return {"window": int(params["window"]), "closed": bool(closed),
                "forced": bool(params.get("force", False))}

    def _app_list(self, params: Mapping[str, Any], grant: Any = None) -> Dict[str, Any]:
        windows = self.backend.list_windows(visible_only=bool(params.get("visible_only", True)))
        by_pid: Dict[int, List[Dict[str, Any]]] = {}
        for item in windows:
            by_pid.setdefault(item.process_id, []).append(item.as_dict())
        apps = [{"process_id": pid, "process_name": items[0].get("process_name", ""),
                 "windows": items} for pid, items in sorted(by_pid.items())]
        return {"apps": apps, "count": len(apps),
                "processes": [{"pid": item["process_id"]} for item in apps]}

    def _app_launch(self, params: Mapping[str, Any], grant: Any = None) -> Dict[str, Any]:
        arguments = params.get("arguments") or []
        if isinstance(arguments, str):
            arguments = [arguments]
        pid = int(self.backend.launch(str(params["executable"]),
                                      [str(item) for item in arguments],
                                      str(params.get("cwd") or "")))
        return {"pid": pid, "executable": str(params["executable"]),
                "arguments": [str(item) for item in arguments]}

    def _app_close(self, params: Mapping[str, Any], grant: Any = None) -> Dict[str, Any]:
        result = self.procs.terminate(int(params["process_id"]),
                                      force=bool(params.get("force", False)),
                                      timeout_s=float(params.get("timeout_s", 5.0) or 5.0))
        return dict(result)

    # -- filesystem
    def _fs_list(self, params: Mapping[str, Any], grant: Any) -> Dict[str, Any]:
        return self.fs.list_dir(grant, params["path"], limit=params.get("limit"))

    def _fs_stat(self, params: Mapping[str, Any], grant: Any) -> Dict[str, Any]:
        return self.fs.stat(grant, params["path"])

    def _fs_exists(self, params: Mapping[str, Any], grant: Any) -> Dict[str, Any]:
        return self.fs.exists(grant, params["path"])

    def _fs_read(self, params: Mapping[str, Any], grant: Any) -> Dict[str, Any]:
        return self.fs.read_text(grant, params["path"], max_bytes=params.get("max_bytes"))

    def _fs_mkdir(self, params: Mapping[str, Any], grant: Any) -> Dict[str, Any]:
        return self.fs.mkdir(grant, params["path"], parents=bool(params.get("parents", False)))

    def _fs_write(self, params: Mapping[str, Any], grant: Any) -> Dict[str, Any]:
        return self.fs.write_text(grant, params["path"], params["content"],
                                  create_parents=bool(params.get("create_parents", False)),
                                  encoding=str(params.get("encoding") or "utf-8"))

    def _fs_append(self, params: Mapping[str, Any], grant: Any) -> Dict[str, Any]:
        return self.fs.append_text(grant, params["path"], params["content"])

    def _fs_copy(self, params: Mapping[str, Any], grant: Any) -> Dict[str, Any]:
        return self.fs.copy(grant, params["source"], params["destination"],
                            overwrite=bool(params.get("overwrite", False)))

    def _fs_move(self, params: Mapping[str, Any], grant: Any) -> Dict[str, Any]:
        return self.fs.move(grant, params["source"], params["destination"],
                            overwrite=bool(params.get("overwrite", False)))

    def _fs_rename(self, params: Mapping[str, Any], grant: Any) -> Dict[str, Any]:
        return self.fs.rename(grant, params["path"], params["name"])

    def _fs_delete(self, params: Mapping[str, Any], grant: Any) -> Dict[str, Any]:
        return self.fs.delete(grant, params["path"], recursive=bool(params.get("recursive", False)))

    # -- commands and processes
    def _cmd_powershell(self, params: Mapping[str, Any], grant: Any) -> Dict[str, Any]:
        result = self.commands.run_powershell(grant, str(params["command"]),
                                              timeout_s=float(params.get("timeout_s", 120) or 120),
                                              cwd=str(params.get("cwd") or ""))
        return result.as_dict()

    def _cmd_cmd(self, params: Mapping[str, Any], grant: Any) -> Dict[str, Any]:
        result = self.commands.run_cmd(grant, str(params["command"]),
                                       timeout_s=float(params.get("timeout_s", 120) or 120),
                                       cwd=str(params.get("cwd") or ""))
        return result.as_dict()

    def _proc_list(self, params: Mapping[str, Any], grant: Any = None) -> Dict[str, Any]:
        return self.procs.list(name_contains=params.get("name_contains"))

    def _proc_inspect(self, params: Mapping[str, Any], grant: Any = None) -> Dict[str, Any]:
        return self.procs.inspect(params["process_id"])

    def _proc_terminate(self, params: Mapping[str, Any], grant: Any = None) -> Dict[str, Any]:
        return self.procs.terminate(int(params["process_id"]),
                                    force=bool(params.get("force", False)),
                                    timeout_s=float(params.get("timeout_s", 5.0) or 5.0))

    _HANDLERS: Dict[str, Callable[["WindowsHostAgent", Mapping[str, Any]], Dict[str, Any]]] = {
        "screen.capture": _screen_capture,
        "screen.monitors": _screen_monitors,
        "desktop.state": _desktop_state,
        "window.list": _window_list,
        "window.active": _window_active,
        "window.inspect": _window_inspect,
        "mouse.move": _mouse_move,
        "mouse.click": _mouse_click,
        "mouse.scroll": _mouse_scroll,
        "mouse.drag": _mouse_drag,
        "key.press": _key_press,
        "key.hotkey": _key_hotkey,
        "text.type": _text_type,
        "window.focus": _window_focus,
        "window.minimize": _window_minimize,
        "window.maximize": _window_maximize,
        "window.restore": _window_restore,
        "window.move": _window_move,
        "window.resize": _window_resize,
        "window.close": _window_close,
        "app.list": _app_list,
        "app.launch": _app_launch,
        "app.close": _app_close,
        "fs.list": _fs_list,
        "fs.stat": _fs_stat,
        "fs.exists": _fs_exists,
        "fs.read": _fs_read,
        "fs.mkdir": _fs_mkdir,
        "fs.write": _fs_write,
        "fs.append": _fs_append,
        "fs.copy": _fs_copy,
        "fs.move": _fs_move,
        "fs.rename": _fs_rename,
        "fs.delete": _fs_delete,
        "cmd.powershell": _cmd_powershell,
        "cmd.cmd": _cmd_cmd,
        "proc.list": _proc_list,
        "proc.inspect": _proc_inspect,
        "proc.terminate": _proc_terminate,
    }


def _backend_from_settings(settings: Any) -> HostBackend:
    """The backend ``HOST_BACKEND`` asks for.

    ``auto`` is the real machine and refuses on anything that is not Windows,
    which is the honest default: a caller that asked for the host on Linux should
    be told there is none, not handed a desktop that does not exist. ``simulated``
    is for tests and for a demo on a machine with no desktop session.
    """
    from core.host.backend import default_backend

    choice = str(getattr(settings, "host_backend", "auto") or "auto").strip().lower()
    if choice in ("simulated", "simulate", "sim"):
        from core.host.simulated import SimulatedBackend

        return SimulatedBackend()
    if choice not in ("auto", "windows", "win32", "real"):
        raise InvalidArgument(
            f"HOST_BACKEND={choice!r} is not a backend; use auto or simulated")
    return default_backend()


def agent_from_settings(settings: Any, *, backend: Optional[HostBackend] = None,
                        gate: Any = None, audit: Any = None,
                        redactor: Optional[SecretRedactor] = None,
                        session_id: str = "",
                        project_id: str = "") -> WindowsHostAgent:
    """Build the host agent the runtime uses, from settings and the existing gate."""
    from core.host.backend import default_backend
    from core.host.commands import runner_from_settings
    from core.host.policy import policy_from_settings

    chosen = backend or _backend_from_settings(settings)
    # The path rules follow the machine the files are on, not the machine the
    # backend imitates: a simulated Windows desktop on Linux still writes to Linux
    # paths, and a policy that normalised them to C:\... could not write at all.
    policy = policy_from_settings(settings, gate=gate, audit=audit)
    evidence = Path(str(getattr(settings, "host_evidence_dir", "")
                        or (Path(str(getattr(settings, "outputs_dir", "."))) / "host-evidence")))
    return WindowsHostAgent(
        chosen, policy,
        commands=runner_from_settings(settings, redactor=redactor),
        evidence_dir=evidence,
        redactor=redactor,
        retries=int(getattr(settings, "host_retries", 1) or 0),
        project_id=str(project_id or getattr(settings, "project_id", "") or ""),
        session_id=str(session_id or getattr(settings, "session_id", "") or ""),
        timezone_name=str(getattr(settings, "host_timezone", "")
                          or getattr(settings, "timezone", "") or ""),
    )
