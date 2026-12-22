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
from typing import Any, Dict, List, Optional

#: A handful of control-type ids, named. The full list is enormous; these are the
#: ones a caller reasons about, and anything else keeps its number.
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
    50012: "pane",
    50013: "progressbar",
    50014: "radiobutton",
    50015: "scrollbar",
    50016: "slider",
    50017: "spinner",
    50018: "statusbar",
    50019: "tab",
    50020: "tabitem",
    50021: "text",
    50022: "toolbar",
    50023: "tooltip",
    50024: "tree",
    50025: "treeitem",
    50026: "custom",
    50027: "group",
    50028: "thumb",
    50029: "datagrid",
    50030: "dataitem",
    50031: "document",
    50032: "splitbutton",
    50033: "window",
    50034: "titlebar",
}

#: Pattern availability properties, by the name the result reports.
PATTERN_PROPERTIES: Dict[str, int] = {
    "invoke": 30031,
    "value": 30045,
    "selection_item": 30036,
    "toggle": 30041,
    "expand_collapse": 30024,
    "text": 30042,
}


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


def _element(element: Any) -> Dict[str, Any]:
    """One element's metadata, in the shape the classification reads."""
    return {
        "role": CONTROL_TYPES.get(_int(getattr(element, "CurrentControlType", 0)), "unknown"),
        "name": str(getattr(element, "CurrentName", "") or ""),
        "automation_id": str(getattr(element, "CurrentAutomationId", "") or ""),
        "rect": _rect(element),
        "enabled": bool(getattr(element, "CurrentIsEnabled", True)),
        "visible": not bool(getattr(element, "CurrentIsOffscreen", False)),
        "focused": True,
        "patterns": _patterns(element),
        # UIA_IsDefaultPropertyId: the control a dialog's Enter would activate. A
        # provider that does not expose it leaves this False, which the classification
        # reads as "no default known" and treats as a question when buttons exist.
        "default": _is_default(element),
        "children": [],
    }


def _is_default(element: Any) -> bool:
    try:
        if bool(getattr(element, "CurrentIsDefault", False)):
            return True
    except Exception:  # noqa: BLE001 - a provider that refuses says nothing
        pass
    try:
        return bool(element.GetCurrentPropertyValue(30016))  # UIA_IsDefaultPropertyId
    except Exception:  # noqa: BLE001
        return False


def _automation() -> Any:
    """A CUIAutomation object, generating the comtypes interface on first use."""
    import comtypes.client
    from comtypes.gen import UIAutomationClient as UIA  # type: ignore[import-not-found]

    return comtypes.client.CreateObject(UIA.CUIAutomation, interface=UIA.IUIAutomation)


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
