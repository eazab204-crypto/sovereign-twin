"""The Windows API surface, bound once, in one place.

Only :mod:`core.host.win32` imports this module, and only on Windows. Nothing
here runs at import time on another platform: the module imports cleanly (the
test suite imports it to prove that), and every function that needs a real
library asks :func:`_libs` for it, which refuses with a :class:`HostUnavailable`
and a reason.

Choices worth naming, because a reviewer will ask:

* **ctypes, not pywin32.** pywin32 is a large wheel with its own release cadence
  and a Python-version coupling; ctypes is in the standard library and these
  calls are stable Win32 entry points. It also keeps the dependency list of a
  project that promises "pure Python, no frameworks" honest.
* **SendInput, not mouse_event.** ``mouse_event`` and ``keybd_event`` are
  deprecated wrappers that cannot express a multi-event sequence atomically.
  ``SendInput`` takes the whole sequence in one call, which is what makes a
  click-and-drag one action rather than three that a user's mouse can interleave
  with.
* **GDI BitBlt, not a screenshot library.** One ``BitBlt`` from the screen DC
  into a DIB section gives the pixels with no extra package, and Pillow (already
  a dependency) encodes the PNG.
* **Toolhelp, not psutil.** A process list is a snapshot walk; psutil adds a
  dependency and a per-call cost for facts this layer does not need. The one
  thing psutil is better at, a full command line, is deliberately not exposed:
  it is where secrets sit.
"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.host import grants
from core.host.errors import HostUnavailable, TargetNotFound

#: Win32 constants, named as the SDK names them.
SW_HIDE = 0
SW_SHOWNORMAL = 1
SW_SHOWMINIMIZED = 2
SW_SHOWMAXIMIZED = 3
SW_RESTORE = 9
GWL_STYLE = -16
ES_MULTILINE = 0x0004
ES_WANTRETURN = 0x00001000
WS_VISIBLE = 0x10000000
WS_DISABLED = 0x08000000
SRCCOPY = 0x00CC0020
DIB_RGB_COLORS = 0
BI_RGB = 0
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_TERMINATE = 0x0001
TH32CS_SNAPPROCESS = 0x00000002
MAX_PATH = 260

#: The dialog manager's message for "which control is the default push button", and
#: the marker its answer carries in the high word. The result packs the control id in
#: the low word and DC_HASDEFID in the high word, and is zero when the dialog has no
#: default push button. Documented at
#: https://learn.microsoft.com/en-us/windows/win32/dlgbox/dm-getdefid, which gives
#: DM_GETDEFID as (WM_USER+0) but does not print DC_HASDEFID's number: that value
#: (0x534B) is from the SDK header, Winuser.h, and is the one constant in this file a
#: published table could not be checked against. If it were wrong the high-word test
#: would never match, every dialog would report no default, and the classification
#: would ask - the failure direction is closed, not open.
WM_USER = 0x0400
DM_GETDEFID = WM_USER + 0
DC_HASDEFID = 0x534B
#: The identifiers the dialog manager itself uses for the two buttons a dialog is
#: required to have. Not a default-button answer - only a way to recognise them.
IDOK = 1
IDCANCEL = 2

#: SendMessageTimeout flags: return instead of blocking when the window is hung.
SMTO_ABORTIFHUNG = 0x0002
SMTO_BLOCK = 0x0001

#: Virtual-key codes for the keys a plan is likely to name. Case-folded lookup.
VK: Dict[str, int] = {
    "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "return": 0x0D, "shift": 0x10,
    "ctrl": 0x11, "control": 0x11, "alt": 0x12, "menu": 0x12, "pause": 0x13,
    "capslock": 0x14, "escape": 0x1B, "esc": 0x1B, "space": 0x20, "pageup": 0x21,
    "pagedown": 0x22, "end": 0x23, "home": 0x24, "left": 0x25, "up": 0x26,
    "right": 0x27, "down": 0x28, "printscreen": 0x2C, "insert": 0x2D, "delete": 0x2E,
    "del": 0x2E, "win": 0x5B, "lwin": 0x5B, "rwin": 0x5C, "apps": 0x5D,
    "numlock": 0x90, "scrolllock": 0x91, "semicolon": 0xBA, "equals": 0xBB,
    "comma": 0xBC, "minus": 0xBD, "period": 0xBE, "slash": 0xBF,
    "grave": 0xC0, "lbracket": 0xDB, "backslash": 0xDC, "rbracket": 0xDD,
    "apostrophe": 0xDE,
}
for _index in range(1, 25):
    VK[f"f{_index}"] = 0x6F + _index
for _letter in "abcdefghijklmnopqrstuvwxyz":
    VK[_letter] = ord(_letter.upper())
for _digit in "0123456789":
    VK[_digit] = ord(_digit)
VK["plus"] = 0xBB
VK["shift+"] = 0x10


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long),
                ("biHeight", ctypes.c_long), ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", ctypes.c_long),
                ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", RECT),
                ("rcWork", RECT), ("dwFlags", wintypes.DWORD)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long),
                ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD),
                ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


class PROCESSENTRY32(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
                ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                ("szExeFile", ctypes.c_char * MAX_PATH)]


_LIBS: Dict[str, Any] = {}


#: Which library exports which function. ctypes resolves a name against the library it
#: is asked for, and the mistake is silent until it runs: ``user32.GetCurrentThreadId``
#: raises ``AttributeError: function 'GetCurrentThreadId' not found`` on Windows and
#: nowhere else, so a wrong pairing turns a native test into an error on the one machine
#: that can run it. This map is checked against the native harness by a test that runs
#: everywhere, and an unknown name there is a failure rather than an assumption.
USER32_FUNCTIONS = frozenset({
    "AttachThreadInput", "CreateDialogIndirectParamW", "CreateWindowExW",
    "DefDlgProcW", "DefWindowProcW", "DestroyWindow", "DispatchMessageW",
    "GetDlgCtrlID", "GetDlgItem", "GetFocus", "GetForegroundWindow", "GetWindowTextW",
    "GetWindowThreadProcessId", "IsDialogMessageW", "IsWindow", "IsWindowVisible",
    "SetWindowLongPtrW", "SetWindowLongW", "CallWindowProcW", "GetKeyState",
    "GetGUIThreadInfo",
    "MessageBoxW",
    "PeekMessageW", "PostMessageW", "RegisterClassW", "SendMessageW", "SendMessageTimeoutW",
    "SetActiveWindow", "SetFocus", "SetForegroundWindow", "SetWindowPos", "ShowWindow",
    "TranslateMessage", "GetWindowRect", "GetClientRect", "GetClassNameW",
})

KERNEL32_FUNCTIONS = frozenset({
    "GetCurrentThreadId", "GetModuleHandleW", "OpenProcess", "CloseHandle",
    "QueryFullProcessImageNameW", "TerminateProcess", "CreateToolhelp32Snapshot",
    "Process32First", "Process32Next",
})


def library_of(name: str) -> str:
    """Which DLL exports `name`: "user32", "kernel32", or "" when this map is silent."""
    if name in USER32_FUNCTIONS:
        return "user32"
    if name in KERNEL32_FUNCTIONS:
        return "kernel32"
    return ""


def _libs() -> Dict[str, Any]:
    """Load and bind the DLLs once. Refuses on anything that is not Windows."""
    if _LIBS:
        return _LIBS
    if os.name != "nt":
        raise HostUnavailable(
            "the Win32 API is only available on Windows; this process is running on "
            f"{os.name!r}, so no window, screen or input call can be made")
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    user32.EnumWindows.argtypes = [ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM), wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.EnumChildWindows.argtypes = [wintypes.HWND, ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM), wintypes.LPARAM]
    user32.EnumChildWindows.restype = wintypes.BOOL
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsZoomed.argtypes = [wintypes.HWND]
    user32.IsWindowEnabled.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
    user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                                           wintypes.LPARAM, wintypes.UINT, wintypes.UINT,
                                           ctypes.POINTER(ctypes.c_size_t)]
    user32.SendMessageTimeoutW.restype = wintypes.LPARAM
    user32.GetDlgItem.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetDlgItem.restype = wintypes.HWND
    user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
    user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.GetWindowDC.argtypes = [wintypes.HWND]
    user32.GetWindowDC.restype = wintypes.HDC
    user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]

    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.BitBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                             ctypes.c_int, wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
    gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
                                ctypes.c_void_p, ctypes.POINTER(BITMAPINFO), wintypes.UINT]
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteDC.argtypes = [wintypes.HDC]

    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                                    wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Process32First.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32)]
    kernel32.Process32Next.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32)]

    _LIBS.update({"user32": user32, "gdi32": gdi32, "kernel32": kernel32})
    return _LIBS


# --------------------------------------------------------------- window reads
def is_window(handle: int) -> bool:
    return bool(_libs()["user32"].IsWindow(wintypes.HWND(int(handle))))


def window_text(handle: int) -> str:
    user32 = _libs()["user32"]
    length = int(user32.GetWindowTextLengthW(wintypes.HWND(int(handle))) or 0)
    buffer = ctypes.create_unicode_buffer(max(1, length + 1))
    user32.GetWindowTextW(wintypes.HWND(int(handle)), buffer, len(buffer))
    return buffer.value or ""


def class_name(handle: int) -> str:
    user32 = _libs()["user32"]
    buffer = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(wintypes.HWND(int(handle)), buffer, 256)
    return buffer.value or ""


def window_rect(handle: int) -> RECT:
    rect = RECT()
    if not _libs()["user32"].GetWindowRect(wintypes.HWND(int(handle)), ctypes.byref(rect)):
        raise TargetNotFound(f"window {handle} has no rectangle: it is probably gone")
    return rect


def window_pid(handle: int) -> int:
    pid = wintypes.DWORD(0)
    _libs()["user32"].GetWindowThreadProcessId(wintypes.HWND(int(handle)), ctypes.byref(pid))
    return int(pid.value)


def window_flags(handle: int) -> Dict[str, bool]:
    user32 = _libs()["user32"]
    hwnd = wintypes.HWND(int(handle))
    style = int(user32.GetWindowLongW(hwnd, GWL_STYLE) or 0)
    return {
        "visible": bool(user32.IsWindowVisible(hwnd)),
        "minimized": bool(user32.IsIconic(hwnd)),
        "maximized": bool(user32.IsZoomed(hwnd)),
        "enabled": bool(user32.IsWindowEnabled(hwnd)) and not bool(style & WS_DISABLED),
    }


def enum_windows() -> List[int]:
    user32 = _libs()["user32"]
    found: List[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd: int, _lparam: int) -> bool:
        found.append(int(hwnd))
        return True

    user32.EnumWindows(callback, 0)
    return found


def enum_children(handle: int) -> List[int]:
    user32 = _libs()["user32"]
    found: List[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd: int, _lparam: int) -> bool:
        found.append(int(hwnd))
        return True

    user32.EnumChildWindows(wintypes.HWND(int(handle)), callback, 0)
    return found


def foreground_window() -> Optional[int]:
    handle = int(_libs()["user32"].GetForegroundWindow() or 0)
    return handle or None


def focus_window(handle: int) -> bool:
    user32 = _libs()["user32"]
    hwnd = wintypes.HWND(int(handle))
    # A process that is not the foreground process cannot always take the
    # foreground; SetForegroundWindow reports that, and the caller verifies.
    user32.BringWindowToTop(hwnd)
    return bool(user32.SetForegroundWindow(hwnd))


def show_window(handle: int, command: int) -> None:
    _libs()["user32"].ShowWindow(wintypes.HWND(int(handle)), int(command))


def move_window(handle: int, x: int, y: int, width: int, height: int) -> None:
    _libs()["user32"].SetWindowPos(wintypes.HWND(int(handle)), None, int(x), int(y),
                                   int(width), int(height), 0x0004 | 0x0010)


def post_close(handle: int) -> None:
    _libs()["user32"].PostMessageW(wintypes.HWND(int(handle)), 0x0010, 0, 0)  # WM_CLOSE


# --------------------------------------------------------------------- input
def cursor_position() -> Tuple[int, int]:
    point = POINT()
    if not _libs()["user32"].GetCursorPos(ctypes.byref(point)):
        raise HostUnavailable("the cursor position could not be read")
    return int(point.x), int(point.y)


def control_text(handle: int, limit: int = 8192) -> str:
    """The text a window or control holds, through WM_GETTEXT.

    Read-only and synchronous: it asks the control what it contains rather than
    trusting anything that was sent to it.
    """
    user32 = _libs()["user32"]
    buffer = ctypes.create_unicode_buffer(int(limit))
    copied = int(user32.SendMessageW(int(handle), 0x000D, int(limit), buffer) or 0)
    if copied <= 0:
        return ""
    return buffer.value[:copied]


def window_from_point(x: int, y: int) -> int:
    """The top-level window under a screen point, or 0.

    ``WindowFromPoint`` answers with the child window under the point, which for a
    terminal is the console's client area rather than the frame; the root ancestor
    is what an input target means.
    """
    user32 = _libs()["user32"]
    point = POINT(int(x), int(y))
    handle = int(user32.WindowFromPoint(point) or 0)
    if not handle:
        return 0
    root = int(user32.GetAncestor(handle, 2) or 0)  # GA_ROOT
    return root or handle


def set_cursor_position(x: int, y: int) -> bool:
    return bool(_libs()["user32"].SetCursorPos(int(x), int(y)))


#: What the last ``SendInput`` call returned, and the error code read immediately
#: after it. Read straight after the call because any other API call in between can
#: overwrite the thread's last error, which would make the recorded code a fact about
#: something else.
last_send: Dict[str, Any] = {"sent": 0, "requested": 0, "error": 0, "thread": 0}


def _send(inputs: Sequence[INPUT], *, grant: Any = None, operation: str = "",
          command_id: int = 0, digest: str = "") -> int:
    """Send one sequence atomically. Returns how many events the OS accepted.

    This is the one function that inserts events, so this is where the boundary is: a
    grant that is not inside a live dispatch is refused here, before the array is even
    built. Keys, typed text, clicks and drags all arrive through this call, so guarding
    it guards all of them.
    """
    grants.require_open(grant, operation=operation, command_id=command_id,
                        digest=str(digest or ""))
    if not inputs:
        last_send.update({"sent": 0, "requested": 0, "error": 0})
        return 0
    array = (INPUT * len(inputs))(*inputs)
    kernel32 = _libs()["kernel32"]
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    thread = int(kernel32.GetCurrentThreadId())
    sent = int(_libs()["user32"].SendInput(len(inputs), array, ctypes.sizeof(INPUT)) or 0)
    last_send.update({"sent": sent, "requested": len(inputs),
                      "error": int(ctypes.get_last_error()), "thread": thread})
    return sent


def _mouse_input(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> INPUT:
    item = INPUT()
    item.type = INPUT_MOUSE
    item.mi = MOUSEINPUT(dx=dx, dy=dy, mouseData=data, dwFlags=flags, time=0, dwExtraInfo=None)
    return item


def _key_input(vk: int, *, up: bool = False, scan: int = 0, unicode: bool = False) -> INPUT:
    item = INPUT()
    item.type = INPUT_KEYBOARD
    flags = KEYEVENTF_KEYUP if up else 0
    if unicode:
        flags |= KEYEVENTF_UNICODE
    item.ki = KEYBDINPUT(wVk=0 if unicode else vk, wScan=scan, dwFlags=flags, time=0,
                         dwExtraInfo=None)
    return item


def click(x: int, y: int, *, button: str = "left", double: bool = False,
          grant: Any = None, digest: str = "") -> None:
    down, up = {
        "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
        "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
        "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
    }[button]
    sequence = [_mouse_input(down), _mouse_input(up)]
    if double:
        sequence = sequence + [_mouse_input(down), _mouse_input(up)]
    # The dispatch opens before the pointer moves, so a caller with no grant is refused
    # before any part of the action has happened.
    with grants.dispatch(grant, operation="mouse.click", digest=str(digest or "")):
        set_cursor_position(x, y)
        _send(sequence, grant=grant, operation="mouse.click", digest=str(digest or ""))


def scroll(x: int, y: int, clicks: int, *, grant: Any = None, digest: str = "") -> None:
    with grants.dispatch(grant, operation="mouse.scroll", digest=str(digest or "")):
        set_cursor_position(x, y)
        _send([_mouse_input(MOUSEEVENTF_WHEEL, data=int(clicks) * 120)], grant=grant,
              operation="mouse.scroll", digest=str(digest or ""))


def drag(from_x: int, from_y: int, to_x: int, to_y: int, *, grant: Any = None,
         digest: str = "") -> None:
    with grants.dispatch(grant, operation="mouse.drag", digest=str(digest or "")):
        set_cursor_position(from_x, from_y)
        _send([_mouse_input(MOUSEEVENTF_LEFTDOWN),
               _mouse_input(MOUSEEVENTF_MOVE, dx=int(to_x - from_x), dy=int(to_y - from_y)),
               _mouse_input(MOUSEEVENTF_LEFTUP)], grant=grant, operation="mouse.drag",
              digest=str(digest or ""))


def vk_for(name: str) -> int:
    key = str(name or "").strip().casefold()
    if key in VK:
        return VK[key]
    if len(key) == 1:
        return ord(key.upper())
    raise HostUnavailable(f"{name!r} is not a key this layer knows")


def press_key(name: str, modifiers: Sequence[str] = (), *, grant: Any = None,
              command_id: int = 0, digest: str = "") -> int:
    """Press and release a key, and say how many events were actually sent.

    The grant check lives here, at the call that inserts the events, so that reaching
    this function by another route does not reach the keyboard without one.

    ``SendInput`` returns the number of events it inserted into the input queue, and
    zero means nothing was sent at all - a blocked queue, a higher-integrity foreground
    window, a session that is not interactive. Discarding that number is how a test ends
    up asserting "the key did not arrive" when the truth is "the key was never sent".
    """
    modifier_vks = [vk_for(item) for item in modifiers]
    key_vk = vk_for(name)
    sequence: List[INPUT] = [_key_input(vk) for vk in modifier_vks]
    sequence.append(_key_input(key_vk))
    sequence.append(_key_input(key_vk, up=True))
    sequence.extend(_key_input(vk, up=True) for vk in reversed(modifier_vks))
    with grants.dispatch(grant, operation="key.press", command_id=int(command_id or 0),
                         digest=str(digest or "")):
        return int(_send(sequence, grant=grant, operation="key.press",
                         command_id=int(command_id or 0), digest=str(digest or "")))


def type_text(text: str, *, interval_ms: int = 0, grant: Any = None,
              digest: str = "") -> int:
    """Type a string with unicode scan codes, so any script reaches the window."""
    sent = 0
    with grants.dispatch(grant, operation="text.type", digest=str(digest or "")):
        return _type_text_locked(text, sent, interval_ms=interval_ms, grant=grant,
                                 digest=str(digest or ""))


def _type_text_locked(text: str, sent: int, *, interval_ms: int = 0,
                      grant: Any = None, digest: str = "") -> int:
    """The typing loop, inside the dispatch the caller opened."""
    for character in str(text):
        code = ord(character)
        # Surrogate pairs (an emoji) are two scan events each.
        if code > 0xFFFF:
            code -= 0x10000
            events = [_key_input(0, scan=0xD800 + (code >> 10), unicode=True),
                      _key_input(0, scan=0xDC00 + (code & 0x3FF), unicode=True)]
            ups = [_key_input(0, scan=0xD800 + (code >> 10), unicode=True, up=True),
                   _key_input(0, scan=0xDC00 + (code & 0x3FF), unicode=True, up=True)]
        else:
            events = [_key_input(0, scan=code, unicode=True)]
            ups = [_key_input(0, scan=code, unicode=True, up=True)]
        if _send(events + ups, grant=grant, operation="text.type",
                 digest=str(digest or "")) == len(events) + len(ups):
            sent += 1
        if interval_ms:
            import time as _time
            _time.sleep(max(0, int(interval_ms)) / 1000.0)
    return sent


# ------------------------------------------------------------------ capture
def capture_bgra(left: int, top: int, width: int, height: int,
                 *, window: Optional[int] = None) -> Tuple[bytes, int, int]:
    """Copy a screen rectangle into a BGRA buffer through a DIB section."""
    libs = _libs()
    user32, gdi32 = libs["user32"], libs["gdi32"]
    width, height = int(width), int(height)
    if width <= 0 or height <= 0:
        raise HostUnavailable("a capture needs a positive width and height")
    source = (user32.GetWindowDC(wintypes.HWND(int(window))) if window
              else user32.GetDC(None))
    if not source:
        raise HostUnavailable("the device context for the screen could not be opened")
    memory = gdi32.CreateCompatibleDC(source)
    bitmap = gdi32.CreateCompatibleBitmap(source, width, height)
    previous = gdi32.SelectObject(memory, bitmap)
    try:
        if not gdi32.BitBlt(memory, 0, 0, width, height, source, int(left), int(top), SRCCOPY):
            raise HostUnavailable("BitBlt failed: the screen area could not be copied")
        info = BITMAPINFO()
        info.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        info.bmiHeader.biWidth = width
        info.bmiHeader.biHeight = -height  # top-down
        info.bmiHeader.biPlanes = 1
        info.bmiHeader.biBitCount = 32
        info.bmiHeader.biCompression = BI_RGB
        size = width * height * 4
        buffer = (ctypes.c_ubyte * size)()
        copied = gdi32.GetDIBits(memory, bitmap, 0, height, buffer, ctypes.byref(info),
                                 DIB_RGB_COLORS)
        if not copied:
            raise HostUnavailable("GetDIBits failed: the pixels could not be read")
        return bytes(buffer), width, height
    finally:
        gdi32.SelectObject(memory, previous)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(memory)
        if window:
            user32.ReleaseDC(wintypes.HWND(int(window)), source)
        else:
            user32.ReleaseDC(None, source)


def monitor_rects() -> List[Dict[str, Any]]:
    """Every monitor through EnumDisplayMonitors, primary first."""
    libs = _libs()
    user32 = libs["user32"]
    found: List[Dict[str, Any]] = []
    MONITORENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                                         ctypes.POINTER(RECT), wintypes.LPARAM)

    def callback(monitor: Any, _dc: Any, _rect: Any, _data: Any) -> bool:
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            found.append({
                "left": int(info.rcMonitor.left), "top": int(info.rcMonitor.top),
                "right": int(info.rcMonitor.right), "bottom": int(info.rcMonitor.bottom),
                "primary": bool(info.dwFlags & 1),
            })
        return True

    user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(callback), 0)
    found.sort(key=lambda item: not item["primary"])
    return found


# ---------------------------------------------------------------- processes
def process_path(pid: int) -> str:
    kernel32 = _libs()["kernel32"]
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(MAX_PATH)
        buffer = ctypes.create_unicode_buffer(MAX_PATH)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return buffer.value or ""
        return ""
    finally:
        kernel32.CloseHandle(handle)


def terminate_process(pid: int) -> bool:
    kernel32 = _libs()["kernel32"]
    handle = kernel32.OpenProcess(PROCESS_TERMINATE, False, int(pid))
    if not handle:
        raise TargetNotFound(f"process {pid} could not be opened for termination")
    try:
        return bool(kernel32.TerminateProcess(handle, 1))
    finally:
        kernel32.CloseHandle(handle)


def process_snapshot() -> List[Dict[str, Any]]:
    """Every process, from one Toolhelp snapshot: pid, parent, name."""
    kernel32 = _libs()["kernel32"]
    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snapshot or int(snapshot) == -1:
        raise HostUnavailable("the process snapshot could not be created")
    entries: List[Dict[str, Any]] = []
    try:
        entry = PROCESSENTRY32()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32)
        if kernel32.Process32First(snapshot, ctypes.byref(entry)):
            while True:
                name = entry.szExeFile.decode("mbcs", errors="replace")
                entries.append({"pid": int(entry.th32ProcessID),
                                "parent_pid": int(entry.th32ParentProcessID),
                                "name": name})
                if not kernel32.Process32Next(snapshot, ctypes.byref(entry)):
                    break
    finally:
        kernel32.CloseHandle(snapshot)
    return entries


def send_message_timeout(handle: int, message: int, wparam: int = 0, lparam: int = 0,
                         *, timeout_ms: int = 250) -> Optional[int]:
    """Send a window message and give up rather than hang.

    ``SendMessage`` blocks until the target's message loop answers, and a hung
    application would hang the agent with it. ``SendMessageTimeout`` returns zero
    after the budget and sets the last error, which is the difference between "the
    window said zero" and "the window never answered" - two answers this layer must
    not confuse, because one of them is a fact about the dialog and the other is
    nothing at all.
    """
    result = ctypes.c_size_t(0)
    answered = _libs()["user32"].SendMessageTimeoutW(
        wintypes.HWND(int(handle)), int(message), int(wparam), int(lparam),
        SMTO_ABORTIFHUNG | SMTO_BLOCK, int(timeout_ms), ctypes.byref(result))
    if not answered:
        return None
    return int(result.value)


def dialog_default_id(handle: int, *, timeout_ms: int = 250) -> Optional[int]:
    """The control id of the dialog's default push button, or None when it said none.

    None means the dialog manager answered and there is no default; a raised
    :class:`HostUnavailable` means it never answered, which is a different thing and
    is reported as such by the caller.
    """
    answer = send_message_timeout(handle, DM_GETDEFID, 0, 0, timeout_ms=timeout_ms)
    if answer is None:
        raise HostUnavailable(
            f"window {handle} did not answer DM_GETDEFID within {timeout_ms} ms")
    if ((answer >> 16) & 0xFFFF) != DC_HASDEFID:
        return None
    return int(answer & 0xFFFF)


def control_id(handle: int) -> int:
    """The dialog control id of a child window, or 0 when it has none.

    ``GetDlgCtrlID`` is what the dialog manager uses to turn a click into a WM_COMMAND
    id, so it is the number a control's identity is made of - the same number the
    resolver names and the same number Windows reports when it activates a button.
    """
    return int(_libs()["user32"].GetDlgCtrlID(wintypes.HWND(int(handle))) or 0)


def dialog_item(handle: int, control_id: int) -> int:
    """The child window with this dialog control id, or 0 when there is none."""
    found = _libs()["user32"].GetDlgItem(wintypes.HWND(int(handle)), int(control_id))
    return int(found or 0)


def window_enabled(handle: int) -> bool:
    return bool(_libs()["user32"].IsWindowEnabled(wintypes.HWND(int(handle))))


def window_visible(handle: int) -> bool:
    return bool(_libs()["user32"].IsWindowVisible(wintypes.HWND(int(handle))))


def control_is_multiline(handle: int) -> bool:
    """Does this control keep Enter for itself, so a newline is inserted?

    Read from the control's own window style rather than guessed from its role: an edit
    box and a multiline edit box are the same role, and they treat Enter differently.

    ``ES_MULTILINE`` alone is not enough. A multiline edit in a dialog hands Enter to
    the default button unless it also carries ``ES_WANTRETURN``, so a rule that stopped
    at ``ES_MULTILINE`` would predict "the edit keeps Enter" for a control that gives it
    away - which is what the native suite recorded before the fixture was corrected.
    Both styles, or the answer is no. Only an edit control can have them, so a handle
    that is not one answers False.
    """
    if not is_window(int(handle)):
        return False
    style = int(_libs()["user32"].GetWindowLongW(wintypes.HWND(int(handle)), GWL_STYLE) or 0)
    return bool(style & ES_MULTILINE) and bool(style & ES_WANTRETURN)
