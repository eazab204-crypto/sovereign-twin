"""The seam between the host layer and the machine, and why it exists.

Everything above this module - the facade, the filesystem engine, the command
runner, every test - talks to :class:`HostBackend` and never to ``ctypes``,
``win32gui`` or ``uiautomation`` directly. That is what makes three things
possible at once:

* **A real Windows backend** (:mod:`core.host.win32`) that is the only place a
  Windows API is called.
* **A simulated backend** (:mod:`core.host.simulated`) that is a deterministic
  desktop, so the layer's logic, its permission rules, its verification and its
  receipts have real tests on a Linux runner where no desktop exists.
* **An honest report.** A test can say which backend it ran against, so a green
  tick from the simulated desktop can never be presented as proof of a real
  interaction. Section 14B of the brief asks for exactly this separation.

The data types here are frozen and plain: they cross the seam in both
directions, they go into receipts, and they must not depend on a live API
handle. A window is a number and five facts, not an object that dies when the
window closes.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from core.host.errors import HostUnavailable, InvalidArgument


@dataclass(frozen=True)
class Rect:
    """A rectangle in screen coordinates, top-left origin."""

    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return max(0, int(self.right) - int(self.left))

    @property
    def height(self) -> int:
        return max(0, int(self.bottom) - int(self.top))

    @property
    def area(self) -> int:
        return self.width * self.height

    def contains(self, x: int, y: int) -> bool:
        return self.left <= int(x) < self.right and self.top <= int(y) < self.bottom

    def as_dict(self) -> Dict[str, int]:
        return {"left": self.left, "top": self.top, "right": self.right,
                "bottom": self.bottom, "width": self.width, "height": self.height}

    @classmethod
    def from_any(cls, value: Any) -> "Rect":
        if isinstance(value, Rect):
            return value
        if isinstance(value, dict):
            return cls(int(value["left"]), int(value["top"]),
                       int(value["right"]), int(value["bottom"]))
        if isinstance(value, (list, tuple)) and len(value) == 4:
            return cls(*(int(part) for part in value))
        raise InvalidArgument(f"a rectangle needs left/top/right/bottom, not {value!r}")


@dataclass(frozen=True)
class Monitor:
    """One display: where it is, how big, and whether it is the primary one."""

    index: int
    rect: Rect
    primary: bool = False
    name: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {"index": self.index, "rect": self.rect.as_dict(),
                "primary": self.primary, "name": self.name}


@dataclass(frozen=True)
class WindowInfo:
    """One top-level window, as a fact rather than a handle to hold."""

    handle: int
    title: str = ""
    class_name: str = ""
    process_id: int = 0
    process_name: str = ""
    rect: Rect = field(default_factory=lambda: Rect(0, 0, 0, 0))
    visible: bool = True
    minimized: bool = False
    maximized: bool = False
    enabled: bool = True

    def as_dict(self) -> Dict[str, Any]:
        return {
            "handle": self.handle,
            "title": self.title,
            "class_name": self.class_name,
            "process_id": self.process_id,
            "process_name": self.process_name,
            "rect": self.rect.as_dict(),
            "visible": self.visible,
            "minimized": self.minimized,
            "maximized": self.maximized,
            "enabled": self.enabled,
        }


@dataclass(frozen=True)
class Control:
    """One child control of a window, from the Win32 child-window tree."""

    handle: int
    class_name: str = ""
    text: str = ""
    rect: Rect = field(default_factory=lambda: Rect(0, 0, 0, 0))
    visible: bool = True
    enabled: bool = True
    control_id: int = 0

    def as_dict(self) -> Dict[str, Any]:
        return {"handle": self.handle, "class_name": self.class_name, "text": self.text,
                "rect": self.rect.as_dict(), "visible": self.visible,
                "enabled": self.enabled, "control_id": self.control_id}


@dataclass(frozen=True)
class UiNode:
    """One node of a UI Automation tree, when the automation client is there."""

    role: str = ""
    name: str = ""
    automation_id: str = ""
    rect: Rect = field(default_factory=lambda: Rect(0, 0, 0, 0))
    enabled: bool = True
    visible: bool = True
    patterns: Tuple[str, ...] = ()
    children: Tuple["UiNode", ...] = ()

    def as_dict(self) -> Dict[str, Any]:
        return {
            "role": self.role,
            "name": self.name,
            "automation_id": self.automation_id,
            "rect": self.rect.as_dict(),
            "enabled": self.enabled,
            "visible": self.visible,
            "patterns": list(self.patterns),
            "children": [child.as_dict() for child in self.children],
        }

    def count(self) -> int:
        return 1 + sum(child.count() for child in self.children)


@dataclass(frozen=True)
class ProcessInfo:
    """One process, as a fact."""

    pid: int
    name: str = ""
    executable: str = ""
    parent_pid: int = 0
    status: str = ""
    created_at: float = 0.0
    memory_rss: int = 0
    username: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {"pid": self.pid, "name": self.name, "executable": self.executable,
                "parent_pid": self.parent_pid, "status": self.status,
                "created_at": self.created_at, "memory_rss": self.memory_rss,
                "username": self.username}


@dataclass(frozen=True)
class Capture:
    """A captured image: the PNG bytes, where they came from, and how big."""

    png: bytes
    width: int
    height: int
    source: str = "screen"
    rect: Optional[Rect] = None

    def as_dict(self) -> Dict[str, Any]:
        return {"source": self.source, "width": self.width, "height": self.height,
                "bytes": len(self.png), "rect": self.rect.as_dict() if self.rect else None}


class HostBackend(abc.ABC):
    """What a host has to be able to answer, whatever platform it is on."""

    #: A short name for receipts: ``windows``, ``simulated``.
    name: str = "host"
    #: ``nt`` or ``posix``, for path semantics and the report.
    platform: str = "nt"
    #: True when this backend is a real interactive desktop. The simulated one is
    #: False, and every receipt and test that mentions it says so.
    interactive: bool = False
    #: Why a capability is missing, when it is. Empty when nothing is missing.
    limitations: Tuple[str, ...] = ()

    # ---------------------------------------------------------- perception
    @abc.abstractmethod
    def monitors(self) -> List[Monitor]:
        """Every display, in the platform's order."""

    @abc.abstractmethod
    def capture(self, *, rect: Optional[Rect] = None, monitor: Optional[int] = None,
                window: Optional[int] = None) -> Capture:
        """Capture a rectangle, a monitor, or one window, as PNG bytes."""

    @abc.abstractmethod
    def list_windows(self, *, visible_only: bool = True) -> List[WindowInfo]:
        """Every top-level window this session can see."""

    @abc.abstractmethod
    def window_info(self, handle: int) -> WindowInfo:
        """One window, or :class:`TargetNotFound`."""

    @abc.abstractmethod
    def active_window(self) -> Optional[WindowInfo]:
        """The foreground window, or None when there is none."""

    @abc.abstractmethod
    def children(self, handle: int) -> List[Control]:
        """The Win32 child controls of one window."""

    def gui_tree(self, handle: int) -> Dict[str, Any]:
        """The control tree of one window, and which source answered.

        UI Automation where an automation client exists, the Win32 child windows
        otherwise, and an honest "not available" when neither can see inside. A
        caller that needs to know what a click would land on must be able to tell
        "there are no controls here" from "nothing can see them", because the first
        is an empty window and the second is a custom-drawn interface where every
        point is a guess.
        """
        return {"available": False, "reason": f"{self.name} cannot inspect controls",
                "nodes": [], "source": "none"}

    def enter_target(self, handle: int, *, buttons_present: bool = False) -> Dict[str, Any]:
        """What Enter would activate in this window, when the backend can say.

        The default answer is "nothing could be asked", and the classification treats
        that as a question when the window has buttons and as no target when it has
        none. A backend that can tell overrides this; none of them may answer with a
        guess, and none may report a default button it did not read from the dialog
        manager or from the control's own state.
        """
        return {"available": False, "dialog": None, "dialog_source": "",
                "default": None, "default_source": "",
                "buttons_present": bool(buttons_present), "conflict": False,
                "reason": f"{self.name} cannot say what Enter would activate"}

    def uia_tree(self, handle: int, max_depth: int = 4) -> Dict[str, Any]:
        """The UI Automation tree of one window, when an automation client exists.

        The default implementation reports that it is not available rather than
        pretending: a backend without an automation client is a backend whose
        structured inspection is Win32 only, and the receipt says which one it
        used.
        """
        return {"available": False,
                "reason": f"{self.name} has no UI Automation client",
                "nodes": []}

    # --------------------------------------------------------------- input
    @abc.abstractmethod
    def pointer_position(self) -> Tuple[int, int]:
        """Where the pointer is, for verifying a move."""

    def control_text(self, handle: int) -> str:
        """What a control holds right now, or "" when it cannot be read.

        Used to prove that typing arrived: the API reporting that it sent
        characters is not evidence that the application received them.
        """
        return ""

    @abc.abstractmethod
    def window_at(self, x: int, y: int) -> Optional["WindowInfo"]:
        """The top-level window under a screen point, or None when there is none.

        Input aimed at a coordinate is input aimed at whatever is there, so the
        policy needs to know what that is before it decides.
        """

    @abc.abstractmethod
    def move_mouse(self, x: int, y: int, *, grant: Any = None) -> None:
        """Move the pointer."""

    @abc.abstractmethod
    def click(self, x: int, y: int, *, button: str = "left", double: bool = False,
              grant: Any = None) -> None:
        """Click at a coordinate."""

    @abc.abstractmethod
    def scroll(self, x: int, y: int, clicks: int, *, grant: Any = None) -> None:
        """Turn the wheel at a coordinate."""

    @abc.abstractmethod
    def drag(self, from_x: int, from_y: int, to_x: int, to_y: int, *,
             grant: Any = None) -> None:
        """Press at the start, move to the end, release."""

    @abc.abstractmethod
    def press_key(self, key: str, modifiers: Sequence[str] = (), *,
                  grant: Any = None, command_id: int = 0, digest: str = "") -> None:
        """Send one key press, and say which command it is meant to send.

        ``grant`` is not advisory: an implementation must refuse without one it accepts.
        Holding this backend is not permission to send input, and the only thing that
        mints a grant is the approval path in :mod:`core.host.grants`.

        ``command_id`` is the ``WM_COMMAND`` the decision was made about - what Enter
        would send. A grant bound to one command is refused for another, so a dialog
        whose default moved between the decision and the press cannot be pressed anyway.
        """

    @abc.abstractmethod
    def type_text(self, text: str, *, interval_ms: int = 0,
                  grant: Any = None) -> int:
        """Type a string; returns how many characters were sent."""

    # ------------------------------------------------------------- windows
    @abc.abstractmethod
    def focus_window(self, handle: int) -> None:
        """Make a window the foreground window."""

    @abc.abstractmethod
    def show_window(self, handle: int, state: str) -> None:
        """``minimize``, ``maximize`` or ``restore``."""

    @abc.abstractmethod
    def move_window(self, handle: int, x: int, y: int, width: int, height: int) -> None:
        """Move and resize one window in a single call."""

    @abc.abstractmethod
    def close_window(self, handle: int, *, force: bool = False, timeout_s: float = 5.0) -> bool:
        """Ask a window to close; returns whether it is gone."""

    # --------------------------------------------------- apps and processes
    @abc.abstractmethod
    def launch(self, executable: str, arguments: Sequence[str] = (),
               cwd: str = "") -> int:
        """Start a process and return its pid."""

    @abc.abstractmethod
    def list_processes(self) -> List[ProcessInfo]:
        """Every process the session can see."""

    @abc.abstractmethod
    def process_info(self, pid: int) -> ProcessInfo:
        """One process, or :class:`TargetNotFound`."""

    @abc.abstractmethod
    def terminate(self, pid: int, *, force: bool = False) -> bool:
        """Terminate a process; returns whether it is gone."""

    # ---------------------------------------------------------- environment
    def session_info(self) -> Dict[str, Any]:
        """What kind of session this is, which decides what can be proved."""
        return {
            "backend": self.name,
            "platform": self.platform,
            "interactive": self.interactive,
            "limitations": list(self.limitations),
        }


def default_backend(**kwargs: Any) -> HostBackend:
    """The backend for this machine: the real one on Windows, nothing elsewhere.

    It refuses rather than returning a simulated desktop, because a caller that
    silently got a fake host would produce receipts that describe a machine that
    does not exist. A caller that wants the simulated one asks for it by name.
    """
    import os

    if os.name != "nt":
        raise HostUnavailable(
            "there is no Windows host on this machine; the host agent runs on Windows, "
            "and on other platforms the simulated backend is the only one available "
            "(core.host.simulated.SimulatedBackend)")
    from core.host.win32 import WindowsBackend

    return WindowsBackend(**kwargs)
