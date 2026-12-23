"""A desktop that exists only in memory, so the host layer has tests on Linux.

No hosted Linux runner has a Windows desktop, and a Windows runner has no
interactive session to click in. Without something deterministic to drive, the
verification logic, the permission rules and the receipts would only ever be
exercised on his laptop, by hand, which is the situation the brief calls out in
section 14B. This backend is the answer: a real implementation of
:class:`~core.host.backend.HostBackend` whose windows, pointer, keyboard focus,
processes and screenshots live in a dictionary.

What it is *not*: evidence that the Windows code works. It shares no code with
:mod:`core.host.win32` beyond the interface, and every receipt, test and report
that mentions it says ``simulated``. The rule in the brief - never label a
simulated test as a real desktop interaction test - is kept by putting the
backend's own name in the receipt's ``host`` field.

It is also useful outside tests: on a Linux machine, or in a demo, it lets the
whole pipeline run end to end and produce real receipts and real PNG files,
which is how the acceptance harness shows what each check would look like before
he runs it on his laptop.
"""

from __future__ import annotations

from core.host import grants

import struct
import zlib
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from core.host.backend import (
    Capture,
    Control,
    HostBackend,
    Monitor,
    ProcessInfo,
    Rect,
    UiNode,
    WindowInfo,
)
from core.host.errors import InvalidArgument, TargetNotFound


# --------------------------------------------------------------------------
# A tiny PNG writer, so the simulated capture is a real image file with no
# dependency. It is a 24-bit RGB, filter-0 PNG: 8 bytes of signature, IHDR,
# one IDAT, IEND. Deterministic, so a test can hash it.
# --------------------------------------------------------------------------
def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    return (struct.pack(">I", len(payload)) + kind + payload
            + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF))


def make_png(width: int, height: int, pixel: Callable[[int, int], Tuple[int, int, int]]) -> bytes:
    """Build a PNG from a pixel function. Deterministic for a given function."""
    width = max(1, int(width))
    height = max(1, int(height))
    raw = bytearray()
    for y in range(height):
        raw.append(0)  # filter: none
        for x in range(width):
            red, green, blue = pixel(x, y)
            raw.extend((red & 0xFF, green & 0xFF, blue & 0xFF))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n"
            + _png_chunk(b"IHDR", header)
            + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 6))
            + _png_chunk(b"IEND", b""))


@dataclass
class _SimWindow:
    handle: int
    title: str
    class_name: str
    process_id: int
    rect: Rect
    visible: bool = True
    minimized: bool = False
    maximized: bool = False
    enabled: bool = True
    typed: List[str] = field(default_factory=list)
    keys: List[Tuple[str, Tuple[str, ...]]] = field(default_factory=list)
    clicks: List[Tuple[int, int, str]] = field(default_factory=list)
    scrolls: List[Tuple[int, int, int]] = field(default_factory=list)
    refuses_to_close: bool = False
    children: List[Control] = field(default_factory=list)
    #: A control tree for the GUI classification: role, name, automation id, rect,
    #: enabled, patterns, children, and whether a node has the focus.
    gui: List[Dict[str, Any]] = field(default_factory=list)
    #: What Enter would activate here, as the platform layer would report it. None
    #: means the simulated desktop cannot say, which is the honest default: a test
    #: that wants a default button declares one.
    enter: Optional[Dict[str, Any]] = None

    def info(self, process_name: str = "") -> WindowInfo:
        return WindowInfo(handle=self.handle, title=self.title, class_name=self.class_name,
                          process_id=self.process_id, process_name=process_name,
                          rect=self.rect, visible=self.visible, minimized=self.minimized,
                          maximized=self.maximized, enabled=self.enabled)


@dataclass
class _SimProcess:
    pid: int
    name: str
    executable: str
    parent_pid: int = 0
    status: str = "running"
    created_at: float = 0.0
    memory_rss: int = 0

    def info(self) -> ProcessInfo:
        return ProcessInfo(pid=self.pid, name=self.name, executable=self.executable,
                           parent_pid=self.parent_pid, status=self.status,
                           created_at=self.created_at, memory_rss=self.memory_rss)


class SimulatedBackend(HostBackend):
    """A desktop in a dictionary: windows, focus, pointer, processes, screens."""

    name = "simulated"
    platform = "nt"
    interactive = False
    limitations = (
        "this is a simulated desktop: it proves the host layer's logic, not that "
        "Windows behaves the same way",
        "no pixels come from a real screen and no input reaches a real window",
    )

    def __init__(self, *, monitors: Optional[Sequence[Tuple[Rect, bool]]] = None,
                 clock: Optional[Callable[[], float]] = None) -> None:
        self._clock = clock or (lambda: 0.0)
        if monitors:
            self._monitors = [Monitor(index=index, rect=rect, primary=primary,
                                      name=f"sim-{index}")
                              for index, (rect, primary) in enumerate(monitors)]
        else:
            self._monitors = [Monitor(index=0, rect=Rect(0, 0, 1920, 1080),
                                      primary=True, name="sim-0")]
        self._windows: Dict[int, _SimWindow] = {}
        self._processes: Dict[int, _SimProcess] = {}
        self._pointer: Tuple[int, int] = (0, 0)
        self._focus: Optional[int] = None
        self._next_handle = 0x1000
        self._next_pid = 4000
        self._desktop_typed: List[str] = []
        self._desktop_keys: List[Tuple[str, Tuple[str, ...]]] = []
        self._closed: List[int] = []
        #: Failure injection: a method name mapped to the exception to raise once.
        self.fail_once: Dict[str, BaseException] = {}
        #: Every call made, in order, for a test that wants to prove what ran.
        self.calls: List[Tuple[str, Dict[str, Any]]] = []
        #: Whether launching an application also creates a window for it.
        self.window_on_launch = True

    # ------------------------------------------------------------- helpers
    def _call(self, name: str, **kwargs: Any) -> None:
        self.calls.append((name, kwargs))
        failure = self.fail_once.pop(name, None)
        if failure is not None:
            raise failure

    def add_window(self, title: str, *, class_name: str = "SimWindow", process_id: int = 0,
                   rect: Optional[Rect] = None, visible: bool = True,
                   refuses_to_close: bool = False,
                   children: Sequence[Control] = ()) -> int:
        """Put a window on the simulated desktop and return its handle."""
        handle = self._next_handle
        self._next_handle += 4
        self._windows[handle] = _SimWindow(
            handle=handle, title=str(title), class_name=str(class_name),
            process_id=int(process_id) or self._next_pid,
            rect=rect or Rect(100, 100, 900, 700), visible=visible,
            refuses_to_close=refuses_to_close, children=list(children))
        if not self._focus:
            self._focus = handle
        return handle

    def add_gui(self, handle: int, nodes: Sequence[Mapping[str, Any]]) -> None:
        """Give a simulated window a control tree, as a real one would have."""
        self.window(handle).gui = [dict(node) for node in nodes]

    def add_gui_control(self, handle: int, *, role: str, name: str, x: int, y: int,
                        width: int, height: int, automation_id: str = "",
                        enabled: bool = True, focused: bool = False,
                        parent: int = -1) -> Dict[str, Any]:
        """One control in a window's tree, at a screen position, and its dict."""
        node = {"role": role, "name": name, "automation_id": automation_id,
                "rect": {"left": x, "top": y, "width": width, "height": height},
                "enabled": enabled, "visible": True, "patterns": [], "focused": focused,
                "children": []}
        window = self.window(handle)
        if 0 <= parent < len(window.gui):
            window.gui[parent].setdefault("children", []).append(node)
        else:
            window.gui.append(node)
        return node

    def gui_tree(self, handle: int) -> Dict[str, Any]:
        window = self.window(handle)
        if not window.gui:
            return {"available": False,
                    "reason": ("this simulated window has no control tree, so nothing "
                               "can say what is under a point"),
                    "nodes": [], "source": "none"}
        return {"available": True, "reason": "", "source": "simulated",
                "nodes": [dict(node) for node in window.gui]}

    def set_enter_target(self, handle: int, *, default: Optional[Mapping[str, Any]] = None,
                         dialog: Optional[bool] = None, available: bool = True,
                         source: str = "dm_getdefid", dialog_source: str = "class",
                         conflict: bool = False, reason: str = "",
                         focused_takes_enter: bool = False,
                         focused_takes_enter_source: str = "") -> None:
        """Declare what Enter would activate in this window, as Windows would report it.

        ``default`` is the control the dialog manager named. A test that wants "the
        dialog has buttons but names no default" passes ``default=None`` with
        ``dialog=True``; a test that wants "nothing could be asked" passes
        ``available=False``.
        """
        self.window(handle).enter = {
            "available": bool(available), "dialog": dialog,
            "dialog_source": dialog_source if dialog is not None else "",
            "default": dict(default) if default else None,
            "default_source": source if default else "",
            "conflict": bool(conflict), "reason": str(reason),
            "focused_takes_enter": bool(focused_takes_enter),
            "focused_takes_enter_source": str(focused_takes_enter_source)}

    def enter_target(self, handle: int, *, buttons_present: bool = False) -> Dict[str, Any]:
        """The declared Enter behaviour, with the buttons the caller counted."""
        self._call("enter_target", handle=handle, buttons_present=bool(buttons_present))
        window = self.window(handle)
        if window.enter is None:
            return {"available": False, "dialog": None, "dialog_source": "",
                    "default": None, "default_source": "",
                    "buttons_present": bool(buttons_present), "conflict": False,
                    "reason": "this simulated window does not declare what Enter activates"}
        declared = dict(window.enter)
        declared["buttons_present"] = bool(buttons_present)
        return declared

    def add_process(self, name: str, *, executable: str = "", parent_pid: int = 0) -> int:
        pid = self._next_pid
        self._next_pid += 4
        self._processes[pid] = _SimProcess(pid=pid, name=str(name),
                                           executable=str(executable or name),
                                           parent_pid=int(parent_pid),
                                           created_at=self._clock())
        return pid

    def window(self, handle: int) -> _SimWindow:
        window = self._windows.get(int(handle))
        if window is None:
            raise TargetNotFound(f"there is no window with handle {handle} on the simulated desktop")
        return window

    def typed_in(self, handle: int) -> str:
        return "".join(self.window(handle).typed)

    def keys_in(self, handle: int) -> List[Tuple[str, Tuple[str, ...]]]:
        return list(self.window(handle).keys)

    def closed_handles(self) -> List[int]:
        return list(self._closed)

    def _point_window(self, x: int, y: int) -> Optional[_SimWindow]:
        """The topmost visible window under a point, last added wins."""
        for handle in sorted(self._windows, reverse=True):
            window = self._windows[handle]
            if window.visible and not window.minimized and window.rect.contains(x, y):
                return window
        return None

    def _require_point(self, x: Any, y: Any) -> Tuple[int, int]:
        try:
            px, py = int(x), int(y)
        except (TypeError, ValueError):
            raise InvalidArgument(f"coordinates have to be integers, not {x!r},{y!r}") from None
        if not any(monitor.rect.contains(px, py) for monitor in self._monitors):
            raise InvalidArgument(f"({px}, {py}) is not on any monitor")
        return px, py

    # ---------------------------------------------------------- perception
    def monitors(self) -> List[Monitor]:
        self._call("monitors")
        return list(self._monitors)

    def capture(self, *, rect: Optional[Rect] = None, monitor: Optional[int] = None,
                window: Optional[int] = None) -> Capture:
        self._call("capture", rect=rect, monitor=monitor, window=window)
        if window is not None:
            target = self.window(window)
            area = target.rect
            source = f"window:{window}"
        elif monitor is not None:
            area = self._monitor(int(monitor)).rect
            source = f"monitor:{monitor}"
        elif rect is not None:
            area = Rect.from_any(rect)
            source = "region"
        else:
            left = min(item.rect.left for item in self._monitors)
            top = min(item.rect.top for item in self._monitors)
            right = max(item.rect.right for item in self._monitors)
            bottom = max(item.rect.bottom for item in self._monitors)
            area = Rect(left, top, right, bottom)
            source = "desktop"
        if area.width <= 0 or area.height <= 0:
            raise InvalidArgument(f"the capture area is empty: {area.as_dict()}")
        # A deterministic pattern: two gradients, so a test can tell one area
        # from another and the bytes are the same on every run.
        png = make_png(area.width, area.height,
                       lambda x, y: ((x * 7 + area.left) % 256, (y * 5 + area.top) % 256, 128))
        return Capture(png=png, width=area.width, height=area.height, source=source, rect=area)

    def _monitor(self, index: int) -> Monitor:
        for monitor in self._monitors:
            if monitor.index == int(index):
                return monitor
        raise TargetNotFound(f"there is no monitor {index}; this desktop has "
                             f"{[m.index for m in self._monitors]}")

    def list_windows(self, *, visible_only: bool = True) -> List[WindowInfo]:
        self._call("list_windows", visible_only=visible_only)
        return [window.info(self._process_name(window.process_id))
                for window in self._windows.values()
                if window.visible or not visible_only]

    def _process_name(self, pid: int) -> str:
        process = self._processes.get(int(pid))
        return process.name if process else ""

    def window_info(self, handle: int) -> WindowInfo:
        self._call("window_info", handle=handle)
        window = self.window(handle)
        return window.info(self._process_name(window.process_id))

    def recycle_window(self, handle: int, title: str, *,
                       class_name: Optional[str] = None,
                       process_id: int = 0) -> int:
        """Close a window and put a different one on the same handle.

        Windows recycles handles: the number a closed window had is handed to a new
        window, often within moments, and a caller holding that number then acts on
        whatever now owns it. A simulated desktop that never reuses a handle cannot show
        that, so this models it - same number, different window, and by default a
        different process, which is the case where the number is all that is left of the
        old identity.
        """
        old = self._windows.get(int(handle))
        self._windows.pop(int(handle), None)
        if self._focus == int(handle):
            self._focus = None
        self._closed.append(int(handle))
        window = _SimWindow(
            handle=int(handle), title=str(title),
            class_name=str(class_name or (old.class_name if old else "SimWindow")),
            process_id=int(process_id) or (old.process_id if old else self._next_pid),
            rect=Rect(100, 100, 900, 700), visible=True, refuses_to_close=False,
            children=[])
        self._windows[int(handle)] = window
        return int(handle)

    def active_window(self) -> Optional[WindowInfo]:
        self._call("active_window")
        if self._focus is None:
            return None
        window = self._windows.get(self._focus)
        if window is None or not window.visible:
            return None
        return window.info(self._process_name(window.process_id))

    def children(self, handle: int) -> List[Control]:
        self._call("children", handle=handle)
        return list(self.window(handle).children)

    def uia_tree(self, handle: int, max_depth: int = 4) -> Dict[str, Any]:
        """A small, well-shaped automation tree built from the window's children."""
        self._call("uia_tree", handle=handle, max_depth=max_depth)
        window = self.window(handle)
        if not window.children:
            return {"available": True, "reason": "the simulated window has no controls",
                    "nodes": [{"role": "window", "name": window.title, "automation_id": "",
                               "rect": window.rect.as_dict(), "enabled": window.enabled,
                               "visible": window.visible, "patterns": [], "children": []}]}
        nodes = []
        for child in window.children:
            nodes.append({
                "role": _role_for(child.class_name),
                "name": child.text,
                "automation_id": f"ctrl{child.control_id}",
                "rect": child.rect.as_dict(),
                "enabled": child.enabled,
                "visible": child.visible,
                "patterns": [],
                "children": [],
            })
        return {"available": True, "reason": "", "nodes": nodes}

    # --------------------------------------------------------------- input
    def pointer_position(self) -> Tuple[int, int]:
        self._call("pointer_position")
        return self._pointer

    def control_text(self, handle: int) -> str:
        try:
            return "".join(self.typed_in(int(handle)))
        except (KeyError, TargetNotFound):
            return ""

    def window_at(self, x: int, y: int) -> Optional[WindowInfo]:
        # Topmost is last added, so the search runs backwards.
        for handle in reversed(list(self._windows)):
            window = self._windows[handle]
            if window.info(self._process_name(window.process_id)).rect.contains(x, y):
                return window.info(self._process_name(window.process_id))
        return None

    def move_mouse(self, x: int, y: int, *, grant: Any = None) -> None:
        grants.require(grant, operation="mouse.move")
        self._call("move_mouse", x=x, y=y)
        self._pointer = self._require_point(x, y)

    def click(self, x: int, y: int, *, button: str = "left", double: bool = False,
              grant: Any = None, digest: str = "") -> None:
        grants.require(grant, operation="mouse.click", digest=str(digest or ""))
        self._call("click", x=x, y=y, button=button, double=double)
        px, py = self._require_point(x, y)
        if button not in ("left", "right", "middle"):
            raise InvalidArgument(f"button has to be left, right or middle, not {button!r}")
        self._pointer = (px, py)
        target = self._point_window(px, py)
        if target is not None:
            target.clicks.append((px, py, "double" if double else button))

    def scroll(self, x: int, y: int, clicks: int, *, grant: Any = None,
               digest: str = "") -> None:
        grants.require(grant, operation="mouse.scroll", digest=str(digest or ""))
        self._call("scroll", x=x, y=y, clicks=clicks)
        px, py = self._require_point(x, y)
        try:
            amount = int(clicks)
        except (TypeError, ValueError):
            raise InvalidArgument("clicks has to be an integer") from None
        self._pointer = (px, py)
        target = self._point_window(px, py)
        if target is not None:
            target.scrolls.append((px, py, amount))

    def drag(self, from_x: int, from_y: int, to_x: int, to_y: int, *,
             grant: Any = None, digest: str = "") -> None:
        grants.require(grant, operation="mouse.drag", digest=str(digest or ""))
        self._call("drag", from_x=from_x, from_y=from_y, to_x=to_x, to_y=to_y)
        start = self._require_point(from_x, from_y)
        end = self._require_point(to_x, to_y)
        self._pointer = end
        target = self._point_window(*start)
        if target is not None:
            target.clicks.append((end[0], end[1], "drag"))

    def press_key(self, key: str, modifiers: Sequence[str] = (), *,
                  grant: Any = None, command_id: int = 0, digest: str = "") -> None:
        grants.require(grant, operation="key.press", command_id=int(command_id or 0),
                       digest=str(digest or ""))
        self._call("press_key", key=key, modifiers=tuple(modifiers))
        if not str(key or "").strip():
            raise InvalidArgument("a key name is required")
        record = (str(key), tuple(str(item) for item in modifiers))
        if self._focus is not None and self._focus in self._windows:
            self._windows[self._focus].keys.append(record)
        else:
            self._desktop_keys.append(record)

    def type_text(self, text: str, *, interval_ms: int = 0,
                  grant: Any = None, digest: str = "") -> int:
        grants.require(grant, operation="text.type", digest=str(digest or ""))
        self._call("type_text", text=text, interval_ms=interval_ms)
        value = "" if text is None else str(text)
        if not value:
            raise InvalidArgument("there is nothing to type")
        if self._focus is not None and self._focus in self._windows:
            self._windows[self._focus].typed.append(value)
        else:
            self._desktop_typed.append(value)
        return len(value)

    # ------------------------------------------------------------- windows
    def focus_window(self, handle: int) -> None:
        self._call("focus_window", handle=handle)
        window = self.window(handle)
        if not window.visible:
            raise TargetNotFound(f"window {handle} is not visible, so it cannot be focused")
        self._focus = window.handle
        if window.minimized:
            window.minimized = False

    def show_window(self, handle: int, state: str) -> None:
        self._call("show_window", handle=handle, state=state)
        window = self.window(handle)
        if state == "minimize":
            window.minimized = True
            window.maximized = False
        elif state == "maximize":
            window.maximized = True
            window.minimized = False
        elif state == "restore":
            window.minimized = False
            window.maximized = False
        else:
            raise InvalidArgument(f"state has to be minimize, maximize or restore, not {state!r}")

    def move_window(self, handle: int, x: int, y: int, width: int, height: int) -> None:
        self._call("move_window", handle=handle, x=x, y=y, width=width, height=height)
        window = self.window(handle)
        if int(width) <= 0 or int(height) <= 0:
            raise InvalidArgument("a window has to have a positive width and height")
        old = window.rect
        window.rect = Rect(int(x), int(y), int(x) + int(width), int(y) + int(height))
        # Controls move with their window, as they do on a real desktop; a tree that
        # stayed behind would put a button where the window used to be.
        dx, dy = window.rect.left - old.left, window.rect.top - old.top

        def shift(nodes: List[Dict[str, Any]]) -> None:
            for node in nodes:
                box = node.get("rect") or {}
                node["rect"] = {"left": int(box.get("left", 0)) + dx,
                                "top": int(box.get("top", 0)) + dy,
                                "width": int(box.get("width", 0)),
                                "height": int(box.get("height", 0))}
                shift(node.get("children") or [])

        shift(window.gui)

    def close_window(self, handle: int, *, force: bool = False, timeout_s: float = 5.0) -> bool:
        self._call("close_window", handle=handle, force=force, timeout_s=timeout_s)
        window = self.window(handle)
        if window.refuses_to_close and not force:
            return False
        del self._windows[window.handle]
        self._closed.append(window.handle)
        if self._focus == window.handle:
            self._focus = next(iter(self._windows), None)
        return True

    # --------------------------------------------------- apps and processes
    def launch(self, executable: str, arguments: Sequence[str] = (), cwd: str = "") -> int:
        self._call("launch", executable=executable, arguments=tuple(arguments), cwd=cwd)
        if not str(executable or "").strip():
            raise InvalidArgument("an executable path is required")
        name = str(executable).replace("\\", "/").rsplit("/", 1)[-1]
        pid = self.add_process(name, executable=str(executable))
        if self.window_on_launch:
            self.add_window(f"{name} - simulated", process_id=pid)
        return pid

    def list_processes(self) -> List[ProcessInfo]:
        self._call("list_processes")
        return [process.info() for process in self._processes.values()
                if process.status == "running"]

    def process_info(self, pid: int) -> ProcessInfo:
        self._call("process_info", pid=pid)
        process = self._processes.get(int(pid))
        if process is None or process.status != "running":
            raise TargetNotFound(f"there is no running process {pid} on the simulated host")
        return process.info()

    def terminate(self, pid: int, *, force: bool = False) -> bool:
        self._call("terminate", pid=pid, force=force)
        process = self._processes.get(int(pid))
        if process is None:
            raise TargetNotFound(f"there is no process {pid} on the simulated host")
        process.status = "terminated"
        for handle, window in list(self._windows.items()):
            if window.process_id == int(pid):
                del self._windows[handle]
                self._closed.append(handle)
        if self._focus is not None and self._focus not in self._windows:
            self._focus = next(iter(self._windows), None)
        return True


def _role_for(class_name: str) -> str:
    """A plausible automation role from a Win32 class name, for the fake tree."""
    lowered = str(class_name or "").casefold()
    if "edit" in lowered:
        return "edit"
    if "button" in lowered:
        return "button"
    if "static" in lowered or "label" in lowered:
        return "text"
    if "list" in lowered:
        return "list"
    if "combo" in lowered:
        return "combobox"
    return "pane"


def simulated_host(*, windows: Sequence[str] = (), monitors: Optional[Sequence[Tuple[Rect, bool]]] = None) -> SimulatedBackend:
    """A simulated host with a couple of windows and processes already on it."""
    backend = SimulatedBackend(monitors=monitors)
    backend.add_process("explorer.exe", executable=r"C:\Windows\explorer.exe")
    for title in windows:
        handle = backend.add_window(title, process_id=backend.add_process("app.exe"))
        # A window on a real desktop has controls inside it, and a click lands on one
        # of them. The default is a document area filling the window, which is what an
        # editor or a browser shows: an ordinary control, so an ordinary click stays
        # ordinary. A test that wants a window nothing can see inside empties this.
        box = backend.window(handle).rect
        backend.add_gui(handle, [{
            "role": "document", "name": "page", "automation_id": "Page",
            "rect": {"left": box.left, "top": box.top, "width": box.width,
                     "height": box.height},
            "enabled": True, "visible": True, "patterns": [], "children": []}])
    return backend
