"""The real Windows host: one class, every call through :mod:`core.host.winapi`.

This is the backend the receipts say ``windows`` for. It is thin on purpose: it
turns Win32 facts into the frozen dataclasses the rest of the layer speaks, and
it does no policy of its own. Whether an action is allowed is decided above it,
by :class:`core.host.policy.HostPolicy`, and whether it worked is decided above
it too, by the facade. A backend that also made decisions would be a second place
to look for a bug.

Two honest limits live here rather than in a document:

* **A hosted runner has no interactive user session.** ``windows-latest`` runs
  the job in a service session with a desktop that no person is sitting at.
  Enumerating windows, capturing the session's screen, creating a window,
  inspecting controls and running processes all work there; *pixels a person can
  see* and *input that lands in the foreground application* do not, and the
  tests that need those are marked local acceptance rather than passed off as
  green.
* **Process start time and owner are not read.** They need a token query per
  process and are not part of any Phase 1 verification; the fields are present
  and empty, which is the honest form of "not collected".
"""

from __future__ import annotations

import io
import os
import subprocess
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.host import grants, uia, winapi
from core.host.backend import (
    Capture,
    Control,
    HostBackend,
    Monitor,
    ProcessInfo,
    Rect,
    WindowInfo,
)
from core.host.errors import HostError, HostUnavailable, InvalidArgument, TargetNotFound

#: How long a window close is given before the caller is told it did not close.
CLOSE_TIMEOUT_S = 5.0


class WindowsBackend(HostBackend):
    """The Win32 implementation of :class:`HostBackend`."""

    name = "windows"
    platform = "nt"
    interactive = True
    limitations = (
        "on a hosted Windows runner there is no interactive user session: window "
        "enumeration, capture, process control and command execution work, while "
        "pixel content and input delivery are local acceptance",
        "process start time and owner are not collected in Phase 1",
    )

    def __init__(self, *, clock: Any = time.time) -> None:
        if os.name != "nt":
            raise HostUnavailable(
                "WindowsBackend can only be built on Windows; this process is on "
                f"{os.name!r}")
        winapi._libs()  # fail now, with a reason, rather than on the first call
        self.clock = clock
        self._process_names: Dict[int, str] = {}

    # ---------------------------------------------------------- perception
    def monitors(self) -> List[Monitor]:
        rects = winapi.monitor_rects()
        if not rects:
            width = int(winapi._libs()["user32"].GetSystemMetrics(0) or 0)
            height = int(winapi._libs()["user32"].GetSystemMetrics(1) or 0)
            rects = [{"left": 0, "top": 0, "right": width, "bottom": height, "primary": True}]
        return [Monitor(index=index, rect=Rect(item["left"], item["top"], item["right"],
                                               item["bottom"]),
                        primary=bool(item["primary"]), name=f"monitor-{index}")
                for index, item in enumerate(rects)]

    def capture(self, *, rect: Optional[Rect] = None, monitor: Optional[int] = None,
                window: Optional[int] = None) -> Capture:
        if window is not None:
            area = Rect.from_any(winapi.window_rect(int(window)))
            source = f"window:{window}"
        elif monitor is not None:
            monitors = self.monitors()
            chosen = next((item for item in monitors if item.index == int(monitor)), None)
            if chosen is None:
                raise TargetNotFound(f"there is no monitor {monitor}; this desktop has "
                                     f"{[item.index for item in monitors]}")
            area = chosen.rect
            source = f"monitor:{monitor}"
        elif rect is not None:
            area = Rect.from_any(rect)
            source = "region"
        else:
            monitors = self.monitors()
            area = Rect(min(item.rect.left for item in monitors),
                        min(item.rect.top for item in monitors),
                        max(item.rect.right for item in monitors),
                        max(item.rect.bottom for item in monitors))
            source = "desktop"
        if area.width <= 0 or area.height <= 0:
            raise InvalidArgument(f"the capture area is empty: {area.as_dict()}")
        raw, width, height = winapi.capture_bgra(area.left, area.top, area.width, area.height,
                                                 window=window)
        return Capture(png=_png_from_bgra(raw, width, height), width=width, height=height,
                       source=source, rect=area)

    def list_windows(self, *, visible_only: bool = True) -> List[WindowInfo]:
        self._refresh_process_names()
        found: List[WindowInfo] = []
        for handle in winapi.enum_windows():
            try:
                info = self._window_info(handle)
            except TargetNotFound:
                continue
            if visible_only and not info.visible:
                continue
            found.append(info)
        return found

    def window_info(self, handle: int) -> WindowInfo:
        if not winapi.is_window(int(handle)):
            raise TargetNotFound(f"there is no window with handle {handle}")
        self._refresh_process_names()
        return self._window_info(int(handle))

    def _window_info(self, handle: int) -> WindowInfo:
        flags = winapi.window_flags(handle)
        rect = winapi.window_rect(handle)
        pid = winapi.window_pid(handle)
        return WindowInfo(
            handle=int(handle), title=winapi.window_text(handle),
            class_name=winapi.class_name(handle), process_id=pid,
            process_name=self._process_names.get(pid, ""),
            rect=Rect(int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)),
            visible=flags["visible"], minimized=flags["minimized"],
            maximized=flags["maximized"], enabled=flags["enabled"])

    def active_window(self) -> Optional[WindowInfo]:
        handle = winapi.foreground_window()
        if not handle:
            return None
        try:
            return self.window_info(handle)
        except TargetNotFound:
            return None

    def children(self, handle: int) -> List[Control]:
        if not winapi.is_window(int(handle)):
            raise TargetNotFound(f"there is no window with handle {handle}")
        controls: List[Control] = []
        for child in winapi.enum_children(int(handle)):
            try:
                flags = winapi.window_flags(child)
                rect = winapi.window_rect(child)
            except TargetNotFound:
                continue
            try:
                identifier = winapi.control_id(child)
            except (OSError, HostUnavailable):
                identifier = 0
            controls.append(Control(
                handle=int(child), class_name=winapi.class_name(child),
                text=winapi.window_text(child),
                rect=Rect(int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)),
                visible=flags["visible"], enabled=flags["enabled"],
                control_id=int(identifier)))
        return controls

    def control_text(self, handle: int) -> str:
        """What the control currently holds, as text.

        This was defined below ``_control_node`` rather than in the class, so the
        class never had it: ``backend.control_text`` fell through to the base
        implementation, and the acceptance script's "did the typing land" check could
        not read anything back on Windows. A test now asks the class what it defines.
        """
        try:
            return winapi.control_text(int(handle))
        except (OSError, HostUnavailable):
            return ""

    def uia_tree(self, handle: int, max_depth: int = 4) -> Dict[str, Any]:
        return uia.tree(int(handle), max_depth=max_depth)

    def gui_tree(self, handle: int) -> Dict[str, Any]:
        """Controls of one window: UI Automation first, the Win32 children second.

        The two answer different questions. UIA names a control's role, its
        automation id and the patterns it supports, and it is the only one that can
        say a button is a button. The Win32 child list is always there and says a
        child window exists with a class name and a caption, which is enough to
        recognise "Button" and "Delete". When UIA answers, its tree is used; when it
        does not, the Win32 children are; when neither sees anything, the answer is
        that nothing can see inside this window, which the caller treats as
        dangerous rather than empty.
        """
        tree = uia.tree(int(handle))
        nodes = list(tree.get("nodes") or ())
        if tree.get("available") and nodes:
            tree["source"] = "uia"
            _mark_focus(tree, int(handle))
            if _has_a_button(nodes):
                return tree
            # UI Automation can see the window and not its controls. `uia.tree` always
            # returns the window itself as a node, so "available and non-empty" is not
            # the same as "the tree was read": a dialog whose buttons the provider does
            # not expose arrives here as one node, and the button list built from it is
            # empty - which is how a dialog with an OK button reached the resolver as a
            # dialog with none, on a machine where Windows then activated that button.
            # Win32 can enumerate those children whatever the provider does, so they are
            # added rather than the tree being thrown away.
            try:
                controls = self.children(int(handle))
            except HostError:
                controls = []
            extra = [_control_node(control) for control in controls]
            if extra:
                # The Win32 children are appended as siblings, so nothing in the tree
                # encloses them and a walk that inherits the enclosing window's title
                # finds none - which graded a destructive dialog's OK as an ordinary OK
                # and sent Enter without a question. They carry the caption of the window
                # they were read from, because that is the dialog they sit in.
                try:
                    caption = winapi.window_text(int(handle))
                except (OSError, HostError):
                    caption = ""
                if caption:
                    for node in extra:
                        node.setdefault("dialog", caption)
                merged = dict(tree)
                merged["nodes"] = nodes + extra
                merged["source"] = "uia+win32"
                return merged
            return tree
        try:
            controls = self.children(int(handle))
        except HostError as exc:
            return {"available": False,
                    "reason": (f"UI Automation: {tree.get('reason') or 'no tree'}; "
                               f"the Win32 children could not be read: {exc}"),
                    "nodes": [], "source": "none"}
        if not controls:
            return {"available": False,
                    "reason": (f"UI Automation: {tree.get('reason') or 'no tree'}; the "
                               "window has no child controls, so it draws its own "
                               "interface and nothing can say what is under a point"),
                    "nodes": [], "source": "none"}
        nodes = [_control_node(control) for control in controls]
        return {"available": True, "reason": "", "nodes": nodes, "source": "win32"}


    def enter_target(self, handle: int, *, buttons_present: bool = False) -> Dict[str, Any]:
        """What Enter would activate in this window, and what that answer rests on.

        Three sources, strongest first, and the receipt records which one answered:

        * **the dialog manager** - ``DM_GETDEFID`` and ``DC_HASDEFID``, authoritative
          for a classic dialog because the same manager is what presses the button
          when Enter arrives;
        * **the window's class** (``#32770``) or ``UIA_IsDialogPropertyId`` (30174) -
          whether this is a dialog at all, which decides whether "no default" means
          "there is nothing for Enter to activate" or "nothing could tell";
        * **the MSAA state** ``STATE_SYSTEM_DEFAULT`` through the legacy pattern -
          supporting evidence, and the only evidence there is for a dialog that is
          not a classic Win32 dialog.

        When the first and the third disagree, the answer is ambiguous rather than a
        choice between them: two sources that each claim to know, disagreeing, is not
        a fact. Nothing here guesses a default from the presence of a button.

        The third source fills a silence, not a refusal - and only for a classic dialog.
        ``DM_GETDEFID`` is authoritative for a ``#32770`` because the same manager is
        what presses the button when Enter arrives, so when it says there is no default,
        a default the accessibility provider names is a button Enter will not press. A
        window that is not a classic dialog does not answer that question at all:
        ``DefWindowProc`` returns zero for any window that does not implement the
        message, which looks exactly like "no default" and means nothing. There the
        provider is the only evidence there is, and it is used.

        One more fact travels with the answer: whether the focused control takes Enter
        itself. A multiline edit inserts a newline, and Windows never gives that Enter
        to a button - so a resolver that treats every non-button focus as "the default
        gets it" would be wrong there. It is read from the focused control's own window
        style (``ES_MULTILINE``), not guessed from its role, because a single-line and
        a multiline edit are the same role and behave differently.
        """
        info = self.window_info(int(handle))
        classic = str(info.class_name or "").casefold() == "#32770"
        reason: List[str] = []
        default: Optional[Dict[str, Any]] = None
        source = ""
        conflict = False
        answered = False

        manager_id: Optional[int] = None
        manager_asked = False
        try:
            manager_id = winapi.dialog_default_id(int(handle))
            manager_asked = True
            answered = True
        except (HostUnavailable, OSError) as exc:
            reason.append(f"the dialog manager did not answer ({exc})")

        # "the manager answered and there is no default" is a fact, and a different one
        # from "the manager did not answer". Only the second leaves room for another
        # provider to supply the default; the first settles it.
        manager_said_none = bool(manager_asked and manager_id is None)

        manager_node: Optional[Dict[str, Any]] = None
        if manager_asked and manager_id is not None:
            item = winapi.dialog_item(int(handle), int(manager_id))
            if item:
                manager_node = _window_node(int(item))
                manager_node["control_id"] = int(manager_id)
                answered = True
            else:
                # An id with no control behind it: the dialog named a default it no
                # longer has, which is a race, not an answer.
                conflict = True
                reason.append(f"the dialog named control {manager_id} as its default, "
                              "and no such control exists now")

        legacy = {"available": False, "default": None, "count": 0, "reason": ""}
        try:
            legacy = uia.legacy_default(int(handle))
        except Exception as exc:  # noqa: BLE001 - supporting evidence, never a crash
            legacy = {"available": False, "default": None, "count": 0,
                      "reason": str(exc)}
        legacy_node = legacy.get("default") if legacy.get("count") == 1 else None
        if int(legacy.get("count") or 0) > 1:
            conflict = True
            reason.append(f"{legacy.get('count')} controls report STATE_SYSTEM_DEFAULT")

        if manager_node is not None and legacy_node is not None:
            if _same_element(manager_node, legacy_node):
                default, source = manager_node, "dm_getdefid"
            else:
                conflict = True
                reason.append("the dialog manager and the accessibility provider name "
                              "different default buttons")
        elif manager_node is not None:
            default, source = manager_node, "dm_getdefid"
        elif legacy_node is not None and not conflict and manager_said_none and classic:
            # The dialog manager was asked and said it has no default button, which is
            # what decides whether Enter presses anything at all. The accessibility
            # provider's STATE_SYSTEM_DEFAULT is supporting evidence, and evidence that
            # contradicts the manager is not a reason to name a button the manager will
            # not press - that is the guess this layer exists to avoid.
            reason.append("the dialog manager reports no default button and the "
                          "accessibility provider names one; the manager decides what "
                          "Enter presses, so no default is named")
        elif legacy_node is not None and not conflict:
            default, source = dict(legacy_node), "uia_legacy_state"

        dialog: Optional[bool] = None
        dialog_source = ""
        if classic:
            dialog, dialog_source = True, "class"
        else:
            flag = {"available": False, "dialog": None, "reason": ""}
            try:
                flag = uia.dialog_flag(int(handle))
            except Exception as exc:  # noqa: BLE001
                flag = {"available": False, "dialog": None, "reason": str(exc)}
            if flag.get("available"):
                dialog = bool(flag.get("dialog"))
                dialog_source = "uia"
            else:
                reason.append(f"whether the window is a dialog is unknown "
                              f"({flag.get('reason') or 'nothing answered'})")

        if default is not None and not conflict:
            reason.insert(0, f"the default button is {default.get('name')!r} ({source})")
        elif conflict:
            pass
        elif dialog is True and not buttons_present:
            reason.append("the dialog has no buttons")
        elif dialog is False:
            reason.append("the window is not a dialog")
        elif dialog is True:
            reason.append("the dialog reports no default button")

        takes_enter, takes_source = False, ""
        try:
            focused_now = uia.focused()
            element = focused_now.get("element") or {}
            if str(element.get("role") or "") in ("edit", "document", "text"):
                control = int(focused_now.get("window_handle") or 0)
                if control and winapi.control_is_multiline(control):
                    takes_enter, takes_source = True, "ES_MULTILINE"
        except Exception as exc:  # noqa: BLE001 - focus is best effort, never a crash
            reason.append(f"whether the focus takes Enter is unknown ({exc})")

        return {"available": answered or dialog is not None,
                "dialog": dialog, "dialog_source": dialog_source,
                "default": default, "default_source": source,
                "buttons_present": bool(buttons_present),
                "conflict": bool(conflict),
                "focused_takes_enter": takes_enter,
                "focused_takes_enter_source": takes_source,
                "reason": "; ".join(part for part in reason if part)}

    def window_at(self, x: int, y: int) -> Optional[WindowInfo]:
        handle = winapi.window_from_point(int(x), int(y))
        if not handle:
            return None
        try:
            return self.window_info(handle)
        except TargetNotFound:
            return None

    def pointer_position(self) -> Tuple[int, int]:
        return winapi.cursor_position()

    def move_mouse(self, x: int, y: int, *, grant: Any = None) -> None:
        grants.require(grant, operation="mouse.move")
        if not winapi.set_cursor_position(int(x), int(y)):
            raise HostUnavailable(f"the pointer could not be moved to ({x}, {y})")

    def click(self, x: int, y: int, *, button: str = "left", double: bool = False,
              grant: Any = None, digest: str = "") -> None:
        if button not in ("left", "right", "middle"):
            raise InvalidArgument(f"button has to be left, right or middle, not {button!r}")
        winapi.click(int(x), int(y), button=button, double=bool(double), grant=grant,
                     digest=str(digest or ""))

    def scroll(self, x: int, y: int, clicks: int, *, grant: Any = None,
               digest: str = "") -> None:
        winapi.scroll(int(x), int(y), int(clicks), grant=grant, digest=str(digest or ""))

    def drag(self, from_x: int, from_y: int, to_x: int, to_y: int, *,
             grant: Any = None, digest: str = "") -> None:
        winapi.drag(int(from_x), int(from_y), int(to_x), int(to_y), grant=grant,
                    digest=str(digest or ""))

    def press_key(self, key: str, modifiers: Sequence[str] = (), *,
                  grant: Any = None, command_id: int = 0, digest: str = "") -> None:
        winapi.press_key(str(key), [str(item) for item in modifiers], grant=grant,
                         command_id=int(command_id or 0), digest=str(digest or ""))

    def type_text(self, text: str, *, interval_ms: int = 0,
                  grant: Any = None, digest: str = "") -> int:
        return int(winapi.type_text(str(text), interval_ms=int(interval_ms), grant=grant,
                                    digest=str(digest or "")))

    # ------------------------------------------------------------- windows
    def focus_window(self, handle: int) -> None:
        if not winapi.is_window(int(handle)):
            raise TargetNotFound(f"there is no window with handle {handle}")
        winapi.focus_window(int(handle))

    def show_window(self, handle: int, state: str) -> None:
        if not winapi.is_window(int(handle)):
            raise TargetNotFound(f"there is no window with handle {handle}")
        command = {"minimize": winapi.SW_SHOWMINIMIZED,
                   "maximize": winapi.SW_SHOWMAXIMIZED,
                   "restore": winapi.SW_RESTORE}.get(str(state))
        if command is None:
            raise InvalidArgument(f"state has to be minimize, maximize or restore, not {state!r}")
        winapi.show_window(int(handle), command)

    def move_window(self, handle: int, x: int, y: int, width: int, height: int) -> None:
        if not winapi.is_window(int(handle)):
            raise TargetNotFound(f"there is no window with handle {handle}")
        if int(width) <= 0 or int(height) <= 0:
            raise InvalidArgument("a window has to have a positive width and height")
        winapi.move_window(int(handle), int(x), int(y), int(width), int(height))

    def close_window(self, handle: int, *, force: bool = False,
                     timeout_s: float = CLOSE_TIMEOUT_S) -> bool:
        if not winapi.is_window(int(handle)):
            raise TargetNotFound(f"there is no window with handle {handle}")
        pid = winapi.window_pid(int(handle))
        winapi.post_close(int(handle))
        deadline = self.clock() + max(0.1, float(timeout_s))
        while self.clock() < deadline:
            if not winapi.is_window(int(handle)):
                return True
            time.sleep(0.05)
        if not force:
            return False
        # A forced close ends the process that owns the window. It is the caller's
        # approval that makes this reachable at all, and the receipt says so.
        if pid:
            winapi.terminate_process(pid)
        deadline = self.clock() + max(0.1, float(timeout_s))
        while self.clock() < deadline:
            if not winapi.is_window(int(handle)):
                return True
            time.sleep(0.05)
        return False

    # --------------------------------------------------- apps and processes
    def launch(self, executable: str, arguments: Sequence[str] = (), cwd: str = "") -> int:
        path = str(executable or "").strip()
        if not path:
            raise InvalidArgument("an executable path is required")
        if not os.path.isabs(path):
            raise InvalidArgument(
                f"{path!r} is not an absolute path; a launch by name is how the wrong "
                "program gets started")
        if not os.path.isfile(path):
            raise TargetNotFound(f"{path} does not exist")
        process = subprocess.Popen([path, *[str(item) for item in arguments]],
                                   cwd=str(cwd) or None, close_fds=True)
        return int(process.pid)

    def list_processes(self) -> List[ProcessInfo]:
        return [ProcessInfo(pid=item["pid"], name=item["name"],
                            parent_pid=item["parent_pid"], status="running")
                for item in winapi.process_snapshot()]

    def process_info(self, pid: int) -> ProcessInfo:
        for item in winapi.process_snapshot():
            if int(item["pid"]) == int(pid):
                return ProcessInfo(pid=int(item["pid"]), name=item["name"],
                                   executable=winapi.process_path(int(pid)),
                                   parent_pid=int(item["parent_pid"]), status="running")
        raise TargetNotFound(f"there is no running process {pid}")

    def terminate(self, pid: int, *, force: bool = False) -> bool:
        return bool(winapi.terminate_process(int(pid)))

    # ---------------------------------------------------------- environment
    def _refresh_process_names(self) -> None:
        try:
            self._process_names = {item["pid"]: item["name"]
                                   for item in winapi.process_snapshot()}
        except HostUnavailable:
            self._process_names = {}

    def session_info(self) -> Dict[str, Any]:
        info = super().session_info()
        foreground = winapi.foreground_window()
        info["foreground_window"] = foreground
        info["monitors"] = len(self.monitors())
        info["session_id"] = _session_id()
        return info


def _session_id() -> int:
    """The Windows session id, which is how a runner's service session is spotted."""
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        pid = kernel32.GetCurrentProcessId()
        session = wintypes.DWORD(0)
        if kernel32.ProcessIdToSessionId(pid, ctypes.byref(session)):
            return int(session.value)
    except Exception:  # noqa: BLE001 - a session id that cannot be read is 0
        return 0
    return 0


def _png_from_bgra(raw: bytes, width: int, height: int) -> bytes:
    """Encode a BGRA buffer as PNG. Pillow is already a dependency of the project."""
    try:
        from PIL import Image
    except ImportError as exc:  # pragma: no cover - Pillow is in requirements
        raise HostUnavailable(f"Pillow is needed to encode a capture: {exc}") from None
    image = Image.frombytes("RGBA", (int(width), int(height)), raw)
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="PNG")
    return buffer.getvalue()


def _mark_focus(tree: Dict[str, Any], handle: int) -> None:
    """Mark the node the keyboard is actually on, from GetFocusedElement.

    The tree does not have to say which node has the focus, and a caller that reads
    "no node is focused" as "nothing is focused" would judge Enter against nothing.
    The focused element is asked for directly, and it is only attached when it belongs
    to this window: an element belonging to another window is not this window's focus,
    and attaching it would judge the wrong control.
    """
    try:
        found = uia.focused()
    except Exception:  # noqa: BLE001 - focus information is best effort, never a crash
        tree["focus"] = {"available": False, "reason": "the focus could not be asked for"}
        return
    if not found.get("available"):
        tree["focus"] = {"available": False, "reason": found.get("reason", "")}
        return
    element = found.get("element")
    if not element:
        tree["focus"] = {"available": True, "reason": "", "element": None}
        return
    own = int(found.get("window_handle") or 0)
    if own and own != int(handle):
        tree["focus"] = {"available": True, "reason": "",
                         "element": None, "elsewhere": True}
        return

    def mark(nodes: Any) -> bool:
        for node in nodes or ():
            if _same_element(node, element):
                node["focused"] = True
                return True
            if mark(node.get("children") or ()):
                return True
        return False

    if not mark(tree.get("nodes") or ()):
        # The focused element is inside this window but not in the tree that was
        # walked: attach it rather than lose it.
        tree.setdefault("nodes", []).append(dict(element))
    tree["focus"] = {"available": True, "reason": "", "element": element}


def _same_element(node: Dict[str, Any], element: Dict[str, Any]) -> bool:
    return (str(node.get("automation_id") or "") == str(element.get("automation_id") or "")
            and str(node.get("name") or "") == str(element.get("name") or "")
            and str(node.get("role") or "") == str(element.get("role") or ""))


def _has_a_button(nodes) -> bool:
    """Whether any node in this tree is a button, at any depth."""
    for node in nodes or ():
        if str(node.get("role") or "").casefold() in ("button", "splitbutton"):
            return True
        if _has_a_button(node.get("children") or ()):
            return True
    return False


def _control_node(control: Any) -> Dict[str, Any]:
    """One Win32 child window, shaped like a UI Automation node.

    The class name is the only role information Win32 gives: a "Button" class is a
    button and a "SysTreeView32" is a tree. Anything else keeps its class name as
    its role, which is honest - the caller compares roles it knows and treats the
    rest as unclassified.
    """
    class_name = str(getattr(control, "class_name", "") or "")
    role = {
        "button": "button", "edit": "edit", "static": "text", "combobox": "combobox",
        "listbox": "list", "systreeview32": "tree", "syslistview32": "list",
        "sysheader32": "text", "systabcontrol32": "tab",
    }.get(class_name.casefold(), class_name.casefold() or "unknown")
    return {"role": role, "name": str(getattr(control, "text", "") or ""),
            "automation_id": "", "control_id": int(getattr(control, "control_id", 0) or 0),
            "rect": getattr(control, "rect", None).as_dict()
            if getattr(control, "rect", None) is not None else {},
            "enabled": bool(getattr(control, "enabled", True)),
            "visible": bool(getattr(control, "visible", True)),
            "patterns": [], "children": []}


def _window_node(handle: int) -> Dict[str, Any]:
    """One window as a control node, for a default button the dialog manager named."""
    try:
        rect = winapi.window_rect(int(handle))
        box = Rect(int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
    except TargetNotFound:
        box = Rect(0, 0, 0, 0)
    control = Control(handle=int(handle), class_name=winapi.class_name(int(handle)),
                      text=winapi.window_text(int(handle)), rect=box,
                      visible=winapi.window_visible(int(handle)),
                      enabled=winapi.window_enabled(int(handle)))
    node = _control_node(control)
    node["handle"] = int(handle)
    return node
