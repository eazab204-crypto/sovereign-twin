"""UI Automation, when the automation client is installed, and silence when not.

The brief is explicit that structured interface inspection is better than
screenshots where it exists, and equally explicit that a capability which cannot
be proved must say so. UI Automation needs a COM client, and the only maintained
one for Python is ``comtypes``, which is not in ``requirements.txt``: it is a
Windows-only package with a generated-type-library step, and making it a hard
dependency would break a clean install on every other platform.

So it is optional, and this module's contract is a dictionary with an
``available`` flag and a reason. When comtypes is missing, ``available`` is False
and the reason says how to install it. When it is present but the element tree
cannot be read (a window with no automation provider, a hung application, a
permissions boundary), ``available`` is False with the exception's message. The
Win32 child-window inspection in :mod:`core.host.win32` is always there as the
fallback, and the receipt records which source answered.
"""

from __future__ import annotations

import os
import queue
import threading
import time
from collections import deque
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.host.errors import HostUnavailable
from core.host.resources import DEFAULT_LEDGER_SIZE

#: Control-type ids, named. Verified 2026-12-22 against the Windows SDK's
#: UIAutomationClient.idl (module UIA_ControlTypeIds), which is the definition
#: UIAutomationClient.h is generated from. They are consecutive from 50000, and the
#: earlier version of this table was off by one from 50012 onward - ProgressBar is
#: 50012, not 50013 - which read a progress bar as a radio button and a window as a
#: split button. A wrong id here is not a cosmetic bug: the classification decides
#: whether a control can be activated from its role.
CONTROL_TYPES: Dict[int, str] = {
    50000: "button",
    50001: "calendar",
    50002: "checkbox",
    50003: "combobox",
    50004: "edit",
    50005: "hyperlink",
    50006: "image",
    50007: "listitem",
    50008: "list",
    50009: "menu",
    50010: "menubar",
    50011: "menuitem",
    50012: "progressbar",
    50013: "radiobutton",
    50014: "scrollbar",
    50015: "slider",
    50016: "spinner",
    50017: "statusbar",
    50018: "tab",
    50019: "tabitem",
    50020: "text",
    50021: "toolbar",
    50022: "tooltip",
    50023: "tree",
    50024: "treeitem",
    50025: "custom",
    50026: "group",
    50027: "thumb",
    50028: "datagrid",
    50029: "dataitem",
    50030: "document",
    50031: "splitbutton",
    50032: "window",
    50033: "pane",
    50034: "header",
    50035: "headeritem",
    50036: "table",
    50037: "titlebar",
    50038: "separator",
    50039: "semanticzoom",
    50040: "appbar",
}

#: Pattern availability properties, by the name the result reports. Verified
#: 2026-12-22 against UIAutomationClient.idl (module UIA_PropertyIds). Three of these
#: were wrong before: expand_collapse was 30024 (UIA_FrameworkIdPropertyId, a string,
#: always truthy), text was 30042 (UIA_IsTransformPatternAvailablePropertyId) and
#: value was 30045 (which is not a property at all). A wrong id here does not fail
#: loudly - it answers a different question - so each one is named with its constant.
PATTERN_PROPERTIES: Dict[str, int] = {
    "invoke": 30031,           # UIA_IsInvokePatternAvailablePropertyId
    "value": 30043,            # UIA_IsValuePatternAvailablePropertyId
    "selection_item": 30036,   # UIA_IsSelectionItemPatternAvailablePropertyId
    "toggle": 30041,           # UIA_IsTogglePatternAvailablePropertyId
    "expand_collapse": 30028,  # UIA_IsExpandCollapsePatternAvailablePropertyId
    "text": 30040,             # UIA_IsTextPatternAvailablePropertyId
    "legacy": 30090,           # UIA_IsLegacyIAccessiblePatternAvailablePropertyId
}

#: UIA_IsDialogPropertyId, verified against the automation-element property table
#: (30174). It says whether a window *is* a dialog; it says nothing about which of
#: its buttons is the default, and there is no UIA property that does.
IS_DIALOG_PROPERTY_ID = 30174

#: UIA_LegacyIAccessibleStatePropertyId (30096), the MSAA state word a provider
#: exposes through the LegacyIAccessible pattern. STATE_SYSTEM_DEFAULT (0x100) in it
#: means "the default button in a window" - supporting evidence, not the dialog
#: manager's answer, and never used on its own to call a target identified.
LEGACY_STATE_PROPERTY_ID = 30096
STATE_SYSTEM_DEFAULT = 0x00000100


#: One automation object and one apartment flag per thread; see :func:`_automation`.
_THREAD_STATE = threading.local()

#: COM apartment constants, from combaseapi.h / objbase.h. Named here because the
#: module talks to ole32 directly rather than through comtypes for the one call whose
#: result it has to see.
COINIT_APARTMENTTHREADED = 0x2
S_OK = 0
S_FALSE = 1
RPC_E_CHANGED_MODE = -2147417850   # 0x80010106
CO_E_NOTINITIALIZED = -2147221008  # 0x800401F0
APTTYPE_STA = 0
APTTYPE_MTA = 1
APTTYPE_NA = 2
APTTYPE_MAINSTA = 3


class ApartmentObject:
    """A reference only the thread whose apartment owns it may use or drop.

    A ``CUIAutomation`` and every element it hands out belong to the apartment of the
    thread that created them. Using one from another thread does not raise: COM either
    marshals it or the process dies. It died on 2026-12-23 - the Windows suite aborted
    inside a test that carried an object back to the main thread and released it after
    the worker's apartment was gone, and a process that aborts cannot report which line
    did it.

    So the module hands out this instead. It records the thread that created it, and any
    other thread that reads an attribute or releases it gets ``HostUnavailable`` with both
    thread ids in the message - an exception where the alternative is a dead process.
    """

    __slots__ = ("_object", "_thread", "_what")

    def __init__(self, obj: Any, *, what: str = "the automation object") -> None:
        self._thread = threading.get_ident()
        self._object = obj
        self._what = what

    @property
    def thread(self) -> int:
        """The thread whose apartment owns the object."""
        return self._thread

    def _check(self, action: str) -> None:
        current = threading.get_ident()
        if current != self._thread:
            raise HostUnavailable(
                f"{self._what} belongs to the apartment on thread {self._thread} and "
                f"was {action} from thread {current}: a COM object may only be used "
                "and released on the thread whose apartment owns it")
        if self._object is None and action == "used":
            # Released is not usable. `close` stays idempotent: a second release of
            # something already gone is not an error, but a use afterwards is.
            raise HostUnavailable(
                f"{self._what} was released on thread {self._thread} and cannot be "
                "used afterwards")

    def __getattr__(self, name: str) -> Any:
        self._check("used")
        return getattr(self._object, name)

    def __repr__(self) -> str:
        return f"<ApartmentObject {self._what} thread={self._thread}>"

    def close(self) -> None:
        """Drop the reference, on the owning thread only.

        Refused from another thread *before* the reference is dropped: a refusal that
        released the object anyway would cause the crash it exists to prevent, so the
        check comes first and the object stays where it is.
        """
        self._check("released")
        self._object = None


def _guard(obj: Any, *, what: str = "the automation object") -> Any:
    """Wrap an apartment-bound object, once. None and an existing guard pass through.

    Applied where an object crosses out of this module - the automation object that is
    cached and handed to callers, and the elements the module names - and not to every
    element it reads on the way down a tree. Measured on 2026-12-23: an attribute read
    through the guard costs 0.575 us against 0.051 us direct, and a node costs about
    fifteen reads, so guarding every element of a two-thousand-node tree would add about
    17 ms per inspection to protect objects that never leave the thread that made them.
    The objects that do leave are the ones the abort came from, and they are guarded.
    """
    if obj is None or isinstance(obj, ApartmentObject):
        return obj
    return ApartmentObject(obj, what=what)


class _ThreadApartment:
    """What this module knows about one thread's COM apartment.

    ``owned`` means *this module* made a successful ``CoInitializeEx`` call on this
    thread and therefore owes exactly one ``CoUninitialize``. "Successful" includes
    ``S_FALSE``: Microsoft's rule for ``CoInitializeEx`` is that every call that
    succeeds, **including one that returns ``S_FALSE``**, must be balanced, because
    ``S_FALSE`` still increments the count for that thread. An apartment somebody else
    created and this module never called for - ``comtypes`` at import time, a host
    application, a test harness - is used and not owned, and is never uninitialised
    here.
    """

    def __init__(self) -> None:
        self.owned = False
        self.automation: Any = None
        self.reason = ""

    def __del__(self) -> None:  # pragma: no cover - runs at thread exit
        """Give the apartment back when the thread that owns it goes away.

        CPython clears a thread's ``threading.local`` storage when the thread ends,
        which drops this object and runs this method on that thread - the only thread
        allowed to call ``CoUninitialize`` for it. A thread that dies without Python
        running its cleanup (a C thread, ``os._exit``) leaks one reference count for
        the life of the process; that is stated in the document rather than papered
        over, and ``release_thread()`` is the explicit form for code that wants to be
        certain.
        """
        try:
            self.release()
        except Exception:  # noqa: BLE001 - a cleanup that fails must not raise at exit
            pass

    def release(self) -> None:
        """Drop the automation object and give back an apartment this module owns."""
        if self.automation is not None and isinstance(self.automation, ApartmentObject):
            # Checked before the reference is dropped: a cross-thread release is the
            # crash this guard exists for, and refusing it must not release it anyway.
            self.automation.close()
        self.automation = None
        if not self.owned:
            return
        self.owned = False
        _co_uninitialize()


def _state() -> _ThreadApartment:
    state = getattr(_THREAD_STATE, "apartment", None)
    if state is None:
        state = _ThreadApartment()
        _THREAD_STATE.apartment = state
    return state


def _on_windows() -> bool:
    """Separate so a test can ask the lifecycle questions on any platform."""
    return os.name == "nt"


def _ole32() -> Any:
    import ctypes

    return ctypes.WinDLL("ole32", use_last_error=True)


def _coinitialize_ex(flags: int = COINIT_APARTMENTTHREADED) -> int:
    """``CoInitializeEx(NULL, flags)``, returning the HRESULT rather than hiding it.

    ``comtypes.CoInitialize()`` cannot be used for this: it calls ``CoInitializeEx``
    and discards the result, so a caller cannot tell ``S_OK`` (this call created the
    apartment) from ``S_FALSE`` (it was already there, and this call still took a
    reference) or from ``RPC_E_CHANGED_MODE`` (the thread is in the other apartment
    model, and nothing was taken). The first two both owe an uninitialise and the
    third owes nothing, so the call is made here where its result is visible.
    """
    import ctypes

    result = _ole32().CoInitializeEx(None, int(flags))
    return int(result)


def _co_uninitialize() -> None:
    import ctypes

    _ole32().CoUninitialize()


def _apartment_type() -> Tuple[str, int]:
    """This thread's apartment: ``sta``, ``mta``, ``none`` or ``unknown``.

    ``CoGetApartmentType`` is the API that answers "is this thread initialised, and
    how" without changing anything. Microsoft's page gives Windows 7 as the minimum
    supported client, so every Windows this layer runs on has it. When it cannot be
    called at all the answer is ``unknown`` and the caller fails closed rather than
    assuming either state.
    """
    if not _on_windows():
        return "none", CO_E_NOTINITIALIZED
    try:
        import ctypes

        kind = ctypes.c_int(-1)
        qualifier = ctypes.c_int(-1)
        result = int(_ole32().CoGetApartmentType(ctypes.byref(kind),
                                                 ctypes.byref(qualifier)))
    except Exception:  # noqa: BLE001 - an API that is not there is a fact
        return "unknown", 0
    if result == CO_E_NOTINITIALIZED:
        return "none", result
    if result != S_OK:
        return "unknown", result
    if kind.value in (APTTYPE_STA, APTTYPE_MAINSTA):
        return "sta", result
    if kind.value == APTTYPE_MTA:
        return "mta", result
    if kind.value == APTTYPE_NA:
        return "neutral", result
    return "unknown", result


def ensure_apartment() -> Tuple[bool, str]:
    """Make sure this thread has a single-threaded apartment, and say who owns it.

    The policy, in one place, because getting it wrong unbalances COM's reference
    count or hands an apartment-bound object to a thread that may not use it:

    * **already STA** - use it, own nothing, never uninitialise it. ``comtypes``
      initialises the thread that imports it, so on the common path this is the
      branch that runs and this module makes no COM call at all;
    * **MTA or neutral** - do not use UI Automation here. An STA object created in a
      multi-threaded apartment is a different object with different rules, and the
      honest answer is a reason rather than a quiet downgrade;
    * **not initialised** - ``CoInitializeEx`` once. ``S_OK`` and ``S_FALSE`` both
      succeed and both owe one ``CoUninitialize``: ``S_FALSE`` means the count was
      already above zero for this thread, and the call incremented it anyway, so the
      module owns the reference it just took. ``RPC_E_CHANGED_MODE`` means the thread
      changed apartment between the check and the call, which is a refusal, not a
      success, and nothing is owed.
    """
    if not _on_windows():
        return False, "UI Automation is a Windows API; this is not Windows"
    state = _state()
    if state.automation is not None:
        return True, state.reason or "already initialised on this thread"
    kind, result = _apartment_type()
    if kind == "sta":
        state.reason = "the apartment was already initialised on this thread"
        return True, state.reason
    if kind == "mta":
        # The apartment type alone does not settle this. On at least one real machine
        # CoGetApartmentType answers "mta" for a thread that has no apartment at all, and
        # the proof is that CoInitializeEx(APARTMENTTHREADED) returns S_OK there - a
        # genuine multi-threaded apartment would answer RPC_E_CHANGED_MODE instead of
        # creating one. So the call is made and the HRESULT decides: S_OK or S_FALSE means
        # the thread had no apartment and this module now owns one; RPC_E_CHANGED_MODE
        # means a real MTA and the refusal stands.
        code = _coinitialize_ex()
        if code in (S_OK, S_FALSE):
            state.owned = True
            state.reason = ("CoGetApartmentType reports a multi-threaded apartment, but "
                            f"CoInitializeEx(APARTMENTTHREADED) returned "
                            f"0x{code & 0xFFFFFFFF:08X}, so the thread had no apartment "
                            "and this module owns the one it just created")
            return True, state.reason
        if code == RPC_E_CHANGED_MODE:
            state.reason = ("this thread is in a multi-threaded apartment "
                            "(CoInitializeEx returned RPC_E_CHANGED_MODE), and UI "
                            "Automation is used only from a single-threaded one")
            return False, state.reason
        state.reason = (f"this thread reports a multi-threaded apartment and "
                        f"CoInitializeEx returned 0x{code & 0xFFFFFFFF:08X}")
        return False, state.reason
    if kind == "neutral":
        # Unchanged: the neutral apartment is a real apartment, and the only evidence
        # for treating a reported MTA as "not initialised" is about MTA. Nothing here
        # has observed a neutral thread answering S_OK, so this refusal stands.
        state.reason = ("this thread is in the neutral apartment, and UI Automation is "
                        "used only from a single-threaded one")
        return False, state.reason
    if kind == "unknown":
        state.reason = (f"this thread's COM apartment could not be determined "
                        f"(CoGetApartmentType returned 0x{result & 0xFFFFFFFF:08X})")
        return False, state.reason
    code = _coinitialize_ex()
    if code == S_OK:
        state.owned = True
        state.reason = "the apartment was initialised by this module"
        return True, state.reason
    if code == S_FALSE:
        # A successful call that incremented the count: the apartment was already
        # initialised on this thread, and this call still owes a CoUninitialize.
        state.owned = True
        state.reason = ("the apartment was already initialised on this thread; this "
                        "call returned S_FALSE and still owes an uninitialise")
        return True, state.reason
    if code == RPC_E_CHANGED_MODE:
        state.reason = ("the thread changed to another apartment model between the "
                        "check and CoInitializeEx (RPC_E_CHANGED_MODE)")
        return False, state.reason
    state.reason = f"CoInitializeEx failed with 0x{code & 0xFFFFFFFF:08X}"
    return False, state.reason


class _StaWorker:
    """A thread this module owns, in a single-threaded apartment, for UI Automation.

    UI Automation is COM, and a COM object may only be used from the apartment it was
    created in. A process's main thread is not always the module's to choose: an
    application that initialised it as multi-threaded (a plugin host, an embedded
    runtime, a test runner) leaves no STA to call into, and the honest options are to
    refuse UI Automation forever or to own a thread that is an STA.

    So this thread exists: it is created lazily, it initialises its own apartment, runs
    every request on itself in order, and gives the apartment back when it is told to
    stop. Nothing else initialises or releases it, and it never touches another
    thread's apartment. When the calling thread is already an STA - the common case,
    and the one where ``comtypes`` initialised it at import - nothing is dispatched
    here at all and this thread is never created.
    """

    #: How many requests may wait for the thread. A hung provider holds the thread
    #: forever, so an unbounded queue would turn one hang into unbounded memory; a full
    #: queue is refused instead, and the caller is told rather than queued behind a
    #: request that may never finish.
    MAX_PENDING = 64

    def __init__(self, name: str = "instinct-uia-sta") -> None:
        self.name = name
        self._queue: "queue.Queue" = queue.Queue(maxsize=self.MAX_PENDING)
        self._ready = threading.Event()
        self._closed = False
        self.poisoned = False
        self.apartment = "not started"
        self.code = 0
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)

    def start(self, timeout: float = 10.0) -> bool:
        """Start the thread and say whether UI Automation may be used on it.

        On Windows that means the apartment is single-threaded: anything else is a
        refusal and the caller must be told. Off Windows there is no COM to enter, and
        the thread runs as a plain dispatcher so this mechanism can be tested where UI
        Automation itself cannot run.
        """
        self._thread.start()
        self._ready.wait(timeout)
        if not self._thread.is_alive():
            return False
        return self.apartment == "sta" or (not _on_windows() and self.apartment == "none")

    def _run(self) -> None:
        try:
            if _on_windows():
                self.code = int(_coinitialize_ex())
                if self.code in (S_OK, S_FALSE):
                    self.apartment = "sta"
                else:
                    self.apartment = f"refused (0x{self.code & 0xFFFFFFFF:08X})"
            else:
                # Not Windows: the thread still dispatches, so the mechanism can be
                # tested where UI Automation itself cannot run.
                self.apartment = "none"
        except Exception as exc:  # noqa: BLE001 - a thread that cannot start says why
            self.apartment = f"failed ({type(exc).__name__}: {exc})"
        finally:
            self._ready.set()
        try:
            while True:
                request = self._queue.get()
                if request is None:
                    break
                work, box, done = request
                if box.get("abandoned"):
                    # The caller gave up waiting. Running it now would block the thread
                    # for a request nobody is listening to, and hold up every request
                    # behind it.
                    done.set()
                    continue
                # Recorded before the call, so a caller that gives up can tell a request
                # that never started (skipped, worker still good) from one that is inside
                # a call Python cannot interrupt (worker quarantined).
                box["started"] = True
                try:
                    box["result"] = work()
                except BaseException as exc:  # noqa: BLE001 - handed to the caller
                    box["error"] = exc
                finally:
                    done.set()
        finally:
            if _on_windows() and self.code in (S_OK, S_FALSE):
                try:
                    _co_uninitialize()
                except Exception:  # noqa: BLE001 - cleanup must not raise at exit
                    pass

    def call(self, work: Any, timeout: float = 30.0) -> Any:
        if self.poisoned:
            raise HostUnavailable(
                f"the {self.name} thread was abandoned after a call did not answer and "
                "takes no further requests; a new thread is used instead")
        if self._closed or not self._thread.is_alive():
            raise HostUnavailable(f"the {self.name} thread is not running")
        box: Dict[str, Any] = {}
        done = threading.Event()
        try:
            self._queue.put_nowait((work, box, done))
        except queue.Full:
            raise HostUnavailable(
                f"the {self.name} thread already has {self.MAX_PENDING} requests "
                "waiting; this one was not queued") from None
        if not done.wait(timeout):
            # The work is inside a call Python cannot interrupt. Marking the request
            # abandoned stops it running if it has not started; marking the *worker*
            # poisoned is what stops the next caller queueing behind a call that may
            # never return, which used to turn one hang into a module that timed out for
            # the rest of the process.
            box["abandoned"] = True
            if box.get("started"):
                # Inside a call that cannot be interrupted: this thread is gone for good,
                # and every later request would queue behind it and time out too.
                self.poisoned = True
                global _ABANDONED_DROPPED
                with _ABANDONED_LOCK:
                    if len(_ABANDONED) == _ABANDONED.maxlen:
                        _ABANDONED_DROPPED += 1
                    _ABANDONED.append({"name": self.name,
                                       "thread": int(self._thread.ident or 0),
                                       "timeout_s": float(timeout),
                                       "at": round(time.monotonic(), 3)})
                raise HostUnavailable(
                    f"the {self.name} thread did not answer in {timeout} s; it has been "
                    "abandoned, the call may still be running in the operating system, "
                    "and a new thread is used for later work")
            # Not started yet: the worker skips it, and it is still usable.
            raise HostUnavailable(
                f"the {self.name} thread did not answer in {timeout} s and the request "
                "was dropped before it ran")
        if "error" in box:
            raise box["error"]
        return box.get("result")

    def stop(self, timeout: float = 5.0) -> None:
        if self._closed:
            return
        self._closed = True
        self._queue.put(None)
        self._thread.join(timeout)


_STA_WORKER: Optional[_StaWorker] = None
_STA_LOCK = threading.Lock()

#: Workers that were given up on, with the request that hung them. A thread stuck inside
#: a Win32 call cannot be stopped from Python, so the honest record is that it exists and
#: what it was doing; the registry is what makes the state visible instead of silent.
#: Bounded, because a session that runs for a week must not turn its own history into a
#: leak - and `abandoned_workers_dropped()` is what keeps the bounded list honest.
_ABANDONED: "deque" = deque(maxlen=DEFAULT_LEDGER_SIZE)
_ABANDONED_DROPPED = 0
_ABANDONED_LOCK = threading.Lock()


def abandoned_workers() -> List[Dict[str, Any]]:
    """The workers this module gave up on, oldest first, as a copy."""
    with _ABANDONED_LOCK:
        return [dict(entry) for entry in _ABANDONED]


def abandoned_workers_dropped() -> int:
    """How many entries the bounded ledger has dropped, so a reader knows what it sees."""
    with _ABANDONED_LOCK:
        return int(_ABANDONED_DROPPED)


def _sta_worker() -> _StaWorker:
    """The module's STA thread, created on first use and kept for the process."""
    global _STA_WORKER
    with _STA_LOCK:
        worker = _STA_WORKER
        if worker is None or worker.poisoned or not worker._thread.is_alive():
            worker = _StaWorker()
            if not worker.start():
                # A thread that could not enter a single-threaded apartment is not a
                # thread UI Automation may be used on, and pretending otherwise would
                # move the failure to the first call that matters.
                raise HostUnavailable(
                    f"the UI Automation thread could not start: {worker.apartment}")
            _STA_WORKER = worker
        return worker


def _on_sta_thread(work: Callable[[], Any]) -> Any:
    """Run `work` where UI Automation is safe: here if this thread is an STA, else there.

    "Here" keeps the fast path - an STA thread calls into UI Automation directly, and
    the automation object cached for it is reused. "There" is the module's own STA
    thread, used only when the calling thread is in an apartment that cannot host an
    STA object (multi-threaded or neutral), which is a fact about the process, not a
    reason to stop working.
    """
    kind, _ = _apartment_type()
    if kind in ("mta", "neutral"):
        return _sta_worker().call(work)
    return work()


def stop_sta_thread() -> None:
    """Stop the module's STA thread, if one was ever started."""
    global _STA_WORKER
    with _STA_LOCK:
        worker, _STA_WORKER = _STA_WORKER, None
    if worker is not None:
        worker.stop()


def tree(handle: int, max_depth: int = 4) -> Dict[str, Any]:
    """The automation tree of one window, read in an apartment that can host it.

    A dispatch that cannot happen is an unavailable tree with the reason, not an
    exception: every caller of this function is reading a window it already decided to
    read, and none of them has a better answer for "the automation thread is gone" than
    "the tree could not be read".
    """
    try:
        return _on_sta_thread(lambda: _tree_in_apartment(handle, max_depth))
    except HostUnavailable as exc:
        return {"available": False, "reason": str(exc), "nodes": [], "source": "uia"}


def focused() -> Dict[str, Any]:
    """The element with the keyboard focus, read in an apartment that can host it."""
    try:
        return _on_sta_thread(_focused_in_apartment)
    except HostUnavailable as exc:
        return {"available": False, "reason": str(exc), "element": None,
                "window_handle": 0, "source": "uia"}


def dialog_flag(handle: int) -> Dict[str, Any]:
    """Whether one window is a dialog, read in an apartment that can host it."""
    try:
        return _on_sta_thread(lambda: _dialog_flag_in_apartment(handle))
    except HostUnavailable as exc:
        return {"available": False, "dialog": None, "reason": str(exc)}


def legacy_default(handle: int, max_depth: int = 6) -> Dict[str, Any]:
    """The provider's default-button state, read in an apartment that can host it."""
    try:
        return _on_sta_thread(lambda: _legacy_default_in_apartment(handle, max_depth))
    except HostUnavailable as exc:
        return {"available": False, "default": None, "count": 0, "reason": str(exc)}


def release_thread() -> None:
    """Give back an apartment this module owns, and forget the cached object.

    Called by a thread that is about to end, and by the tests that prove the balance.
    Safe to call more than once, and safe on a thread this module does not own.
    """
    _state().release()


def available_reason() -> Optional[str]:
    """Why UI Automation is not available here, or None when it is."""
    if os.name != "nt":
        return "UI Automation is a Windows API; this is not Windows"
    try:
        import comtypes  # noqa: F401
    except ImportError:
        return ("comtypes is not installed; `pip install comtypes` enables the UI "
                "Automation tree, and the Win32 control tree is used without it")
    try:
        # Importable comtypes is not the same as a usable type library: the generated
        # module has to exist or be generatable. Asking here is what makes the answer
        # to "is UI Automation available" the same answer the automation path gets,
        # instead of a skip that turns into an error three calls later.
        _uiautomation_client()
    except HostUnavailable as exc:
        return str(exc)
    return None


def _tree_in_apartment(handle: int, max_depth: int = 4) -> Dict[str, Any]:
    """The automation tree of one window, or a reason it could not be read."""
    reason = available_reason()
    if reason:
        return {"available": False, "reason": reason, "nodes": [], "source": "uia"}
    try:
        automation = _automation()
    except Exception as exc:  # noqa: BLE001 - a missing type library is a fact
        return {"available": False,
                "reason": f"the automation client could not start: {exc}",
                "nodes": [], "source": "uia"}
    try:
        element = _guard(automation.ElementFromHandle(int(handle)),
                         what="an automation element")
    except Exception as exc:  # noqa: BLE001 - a window with no provider is normal
        return {"available": False,
                "reason": f"the window has no automation provider: {exc}",
                "nodes": [], "source": "uia"}
    try:
        nodes = [_node(element, automation, depth=0, max_depth=max(0, int(max_depth)))]
    except Exception as exc:  # noqa: BLE001 - a hung app must not take the agent down
        return {"available": False, "reason": f"the tree could not be walked: {exc}",
                "nodes": [], "source": "uia"}
    return {"available": True, "reason": "", "nodes": nodes, "source": "uia"}


def _focused_in_apartment() -> Dict[str, Any]:
    """The element with the keyboard focus, from the automation API.

    ``GetFocusedElement`` is the only way to know what Enter would activate. The tree
    is not enough: a window can be walked without any node saying it has the focus,
    and a caller that guesses from the tree is guessing.

    The answer separates three states that look alike from the outside: a real element
    (``available`` True with a node), no element at all (``available`` True with
    ``element`` None - the desktop itself has the focus), and a provider that failed
    or hung (``available`` False with a reason). None of them is the root window
    substituted for an answer.
    """
    reason = available_reason()
    if reason:
        return {"available": False, "reason": reason, "element": None,
                "window_handle": 0, "source": "uia"}
    try:
        automation = _automation()
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": f"the automation client could not start: {exc}",
                "element": None, "window_handle": 0, "source": "uia"}
    try:
        element = _guard(automation.GetFocusedElement(),
                         what="the focused automation element")
    except Exception as exc:  # noqa: BLE001 - a hung or refusing provider is a fact
        return {"available": False, "reason": f"the focused element could not be read: {exc}",
                "element": None, "window_handle": 0, "source": "uia"}
    if element is None:
        return {"available": True, "reason": "", "element": None, "window_handle": 0,
                "source": "uia"}
    try:
        node = _element(element)
        handle = _int(getattr(element, "CurrentNativeWindowHandle", 0))
    except Exception as exc:  # noqa: BLE001 - a stale element is a normal race
        return {"available": False, "reason": f"the focused element is stale: {exc}",
                "element": None, "window_handle": 0, "source": "uia"}
    return {"available": True, "reason": "", "element": node, "window_handle": handle,
            "source": "uia"}


def _element(element: Any, *, focused: bool = True) -> Dict[str, Any]:
    """One element's metadata, in the shape the classification reads."""
    return {
        "role": CONTROL_TYPES.get(_int(getattr(element, "CurrentControlType", 0)), "unknown"),
        "name": str(getattr(element, "CurrentName", "") or ""),
        "automation_id": str(getattr(element, "CurrentAutomationId", "") or ""),
        "rect": _rect(element),
        "enabled": bool(getattr(element, "CurrentIsEnabled", True)),
        "visible": not bool(getattr(element, "CurrentIsOffscreen", False)),
        "focused": bool(focused),
        "patterns": _patterns(element),
        "children": [],
    }


def _type_library_errors() -> Any:
    """The exceptions `comtypes.client.GetModule` raises for a type library it cannot load.

    ``OSError`` when the DLL is missing, ``comtypes.COMError`` when it is there and its
    type library is not - and the second one used to escape as a raw COMError instead of
    the sentence the report promises.
    """
    import comtypes

    errors = [OSError]
    com_error = getattr(comtypes, "COMError", None)
    if isinstance(com_error, type):
        errors.append(com_error)
    return tuple(errors)


def _uiautomation_client():
    """The generated ``comtypes.gen.UIAutomationClient`` module, generated if needed.

    ``comtypes`` writes its type-library wrappers into ``comtypes.gen`` the first time it
    is asked for one, so on a machine where it has never been asked - a fresh Windows
    install with comtypes just installed - the module does not exist yet and a plain
    ``from comtypes.gen import UIAutomationClient`` raises ImportError before any COM
    call is made. That is what the first real Windows run of the native suite hit: 11
    errors and 2 failures, all ImportError.

    ``GetModule`` generates the wrapper from the registered type library and returns it,
    and is a no-op once the file is there. The failure, if it happens, is a sentence
    about the type library rather than a traceback about a missing module.
    """
    import comtypes.client

    try:
        from comtypes.gen import UIAutomationClient as UIA  # type: ignore[import-not-found]
        return UIA
    except ImportError:
        pass
    try:
        comtypes.client.GetModule("UIAutomationCore.dll")
    except _type_library_errors() as exc:
        raise HostUnavailable(
            "the UI Automation type library could not be loaded from "
            f"UIAutomationCore.dll: {exc}") from exc
    try:
        from comtypes.gen import UIAutomationClient as UIA  # type: ignore[import-not-found]
    except ImportError as exc:
        raise HostUnavailable(
            "comtypes could not generate the UI Automation type library; run "
            "`python -c \"import comtypes.client; "
            "comtypes.client.GetModule('UIAutomationCore.dll')\"` once on this machine "
            f"and try again ({exc})") from exc
    return UIA


def _automation() -> Any:
    """A CUIAutomation object for this thread, in an apartment this module can name.

    Two things were wrong with the previous version and both were real. It called
    ``comtypes.CoInitialize()`` on **every** call, including the ones that found a
    cached object - and ``comtypes`` discards the HRESULT, so the call could not tell
    "this thread is now initialised" from "it already was" and the reference count
    drifted. And it never gave an apartment back on a worker thread that this module
    had initialised itself.

    Now: the apartment is established once per thread by :func:`ensure_apartment`,
    which is the only place that calls ``CoInitializeEx`` and which records whether
    this module owes the matching ``CoUninitialize``; the object is created once and
    cached per thread, because a ``CUIAutomation`` is apartment-bound and sharing one
    across threads would marshal every call or fail; and a creation failure caches
    nothing, so a later attempt retries against the same apartment.

    The object belongs to the thread that made it. ``threading.local`` keeps one per
    thread, and nothing here hands one to another thread: a ``CUIAutomation`` is
    apartment-bound, and a reference that outlives its apartment and is released from a
    thread with none is an access violation, not an exception. Three tests used to return
    the object from a worker thread and did exactly that; the Windows suite aborted
    inside one of them on 2026-12-23 until they were changed to compare identities
    instead. Callers must keep the object on its own thread for the same reason.

    Checked against ``comtypes``' own source rather than its documentation: its
    ``__init__`` calls ``CoInitializeEx()`` at import time for the importing thread
    only, ``CoInitialize()`` is that same call with the apartment-threaded flag, and
    both discard the HRESULT. That is why this module does not rely on comtypes for
    the decision.
    """
    ok, reason = ensure_apartment()
    if not ok:
        raise HostUnavailable(reason)
    state = _state()
    if state.automation is not None:
        return state.automation
    UIA = _uiautomation_client()
    import comtypes.client

    created = comtypes.client.CreateObject(UIA.CUIAutomation,
                                           interface=UIA.IUIAutomation)
    # Guarded before it is cached, so no caller can hold the raw object: everything that
    # gets one gets the guard, and the guard refuses another thread.
    state.automation = _guard(created)
    return state.automation


def _node(element: Any, automation: Any, *, depth: int, max_depth: int) -> Dict[str, Any]:
    node = {
        "role": CONTROL_TYPES.get(_int(getattr(element, "CurrentControlType", 0)), "unknown"),
        "name": str(getattr(element, "CurrentName", "") or ""),
        "automation_id": str(getattr(element, "CurrentAutomationId", "") or ""),
        "rect": _rect(element),
        "enabled": bool(getattr(element, "CurrentIsEnabled", True)),
        "visible": not bool(getattr(element, "CurrentIsOffscreen", False)),
        "patterns": _patterns(element),
        "children": [],
    }
    if depth >= max_depth:
        return node
    try:
        found = element.FindAll(1, automation.CreateTrueCondition())  # 1 = children
    except Exception:  # noqa: BLE001 - a node that will not enumerate is a leaf
        return node
    children: List[Dict[str, Any]] = []
    try:
        count = int(found.Length)
    except Exception:  # noqa: BLE001
        count = 0
    for index in range(min(count, 200)):
        try:
            child = found.GetElement(index)
        except Exception:  # noqa: BLE001
            continue
        children.append(_node(child, automation, depth=depth + 1, max_depth=max_depth))
    node["children"] = children
    return node


def _rect(element: Any) -> Dict[str, int]:
    try:
        box = element.CurrentBoundingRectangle
        left, top, right, bottom = int(box.left), int(box.top), int(box.right), int(box.bottom)
    except Exception:  # noqa: BLE001 - an element with no box is a zero box
        left = top = right = bottom = 0
    return {"left": left, "top": top, "right": right, "bottom": bottom,
            "width": max(0, right - left), "height": max(0, bottom - top)}


def _patterns(element: Any) -> List[str]:
    supported: List[str] = []
    for name, property_id in PATTERN_PROPERTIES.items():
        try:
            value = element.GetCurrentPropertyValue(property_id)
        except Exception:  # noqa: BLE001 - a provider that refuses says nothing
            continue
        if bool(value):
            supported.append(name)
    return supported


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _dialog_flag_in_apartment(handle: int) -> Dict[str, Any]:
    """Whether this window is a dialog, from ``UIA_IsDialogPropertyId`` (30174).

    Three answers, kept apart: True, False, and None for "could not be asked". A
    window that is not a dialog has no dialog default for Enter to reach, and a
    window nobody could ask about is a question - so the difference between False and
    None is the difference between "no target" and "unknown".
    """
    reason = available_reason()
    if reason:
        return {"available": False, "dialog": None, "reason": reason}
    try:
        automation = _automation()
        element = _guard(automation.ElementFromHandle(int(handle)),
                         what="an automation element")
        value = element.GetCurrentPropertyValue(IS_DIALOG_PROPERTY_ID)
    except Exception as exc:  # noqa: BLE001 - a provider that refuses is a fact
        return {"available": False, "dialog": None,
                "reason": f"the dialog property could not be read: {exc}"}
    return {"available": True, "dialog": bool(value), "reason": ""}


def _legacy_default_in_apartment(handle: int, max_depth: int = 6) -> Dict[str, Any]:
    """The control a provider reports as the window's default button.

    This is supporting evidence and is labelled as such by the caller: it is the
    provider's MSAA state (``STATE_SYSTEM_DEFAULT``, 0x100) surfacing through the
    LegacyIAccessible pattern, not the dialog manager's ``DM_GETDEFID`` answer. It is
    the only evidence available for a dialog that is not a classic Win32 dialog, and
    it is used there and nowhere it would override the dialog manager.

    Two controls claiming the default is an ambiguity, so the count is returned and
    the caller refuses to pick between them.
    """
    reason = available_reason()
    if reason:
        return {"available": False, "default": None, "count": 0, "reason": reason}
    try:
        automation = _automation()
        element = _guard(automation.ElementFromHandle(int(handle)),
                         what="an automation element")
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "default": None, "count": 0,
                "reason": f"the window has no automation provider: {exc}"}

    found: List[Dict[str, Any]] = []

    def walk(node_element: Any, depth: int) -> None:
        if depth > max_depth or len(found) > 4:
            return
        try:
            supports_legacy = bool(node_element.GetCurrentPropertyValue(
                PATTERN_PROPERTIES["legacy"]))
        except Exception:  # noqa: BLE001 - a node that refuses says nothing
            supports_legacy = False
        if supports_legacy:
            try:
                state = int(node_element.GetCurrentPropertyValue(LEGACY_STATE_PROPERTY_ID))
            except Exception:  # noqa: BLE001
                state = 0
            if state & STATE_SYSTEM_DEFAULT:
                found.append(_element(node_element, focused=False))
        try:
            children = node_element.FindAll(1, automation.CreateTrueCondition())
            count = int(children.Length)
        except Exception:  # noqa: BLE001 - a node that will not enumerate is a leaf
            return
        for index in range(min(count, 200)):
            try:
                walk(children.GetElement(index), depth + 1)
            except Exception:  # noqa: BLE001
                continue

    try:
        walk(element, 0)
    except Exception as exc:  # noqa: BLE001 - a hung app must not take the agent down
        return {"available": False, "default": None, "count": 0,
                "reason": f"the tree could not be walked for the default button: {exc}"}
    return {"available": True, "default": found[0] if found else None,
            "count": len(found), "reason": ""}
