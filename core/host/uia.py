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
import threading
from typing import Any, Dict, List, Optional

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


#: One automation object per thread; see :func:`_automation`.
_THREAD_STATE = threading.local()


def available_reason() -> Optional[str]:
    """Why UI Automation is not available here, or None when it is."""
    if os.name != "nt":
        return "UI Automation is a Windows API; this is not Windows"
    try:
        import comtypes  # noqa: F401
    except ImportError:
        return ("comtypes is not installed; `pip install comtypes` enables the UI "
                "Automation tree, and the Win32 control tree is used without it")
    return None


def tree(handle: int, max_depth: int = 4) -> Dict[str, Any]:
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
        element = automation.ElementFromHandle(int(handle))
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


def focused() -> Dict[str, Any]:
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
        element = automation.GetFocusedElement()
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


def _automation() -> Any:
    """A CUIAutomation object for this thread, in an apartment this module owns.

    COM has to be initialised per thread before any automation object is created on
    it, and a client that skips that step gets one of two failure modes: a
    ``CoInitialize has not been called`` error, or - worse - a silent reuse of
    whatever apartment the host thread happens to be in. ``comtypes`` initialises the
    importing thread, but that is an implementation detail of the package and not a
    contract this layer should lean on, so the call is made explicitly here. It is
    idempotent and reference counted: calling it twice on one thread is one
    initialisation.

    One automation object is cached per thread. A CUIAutomation is an apartment-bound
    COM object: sharing one across threads would marshal every call or fail, and
    creating one per call leaks the provider tree for as long as the process lives.
    Per-thread caching gives each thread an object it may legally use, and the object
    goes away with the thread.
    """
    import comtypes
    import comtypes.client

    initialise = getattr(comtypes, "CoInitialize", None)
    if initialise is not None:
        initialise()  # STA on this thread; idempotent and reference counted
    cached = getattr(_THREAD_STATE, "automation", None)
    if cached is not None:
        return cached
    from comtypes.gen import UIAutomationClient as UIA  # type: ignore[import-not-found]

    created = comtypes.client.CreateObject(UIA.CUIAutomation,
                                           interface=UIA.IUIAutomation)
    _THREAD_STATE.automation = created
    return created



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


def dialog_flag(handle: int) -> Dict[str, Any]:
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
        element = automation.ElementFromHandle(int(handle))
        value = element.GetCurrentPropertyValue(IS_DIALOG_PROPERTY_ID)
    except Exception as exc:  # noqa: BLE001 - a provider that refuses is a fact
        return {"available": False, "dialog": None,
                "reason": f"the dialog property could not be read: {exc}"}
    return {"available": True, "dialog": bool(value), "reason": ""}


def legacy_default(handle: int, max_depth: int = 6) -> Dict[str, Any]:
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
        element = automation.ElementFromHandle(int(handle))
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
