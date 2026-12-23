"""Which control Enter would activate, and how that answer was reached.

Five things that look alike from the outside are kept apart here, because a layer
that confuses them presses the wrong button:

* the **focused control** - what the keyboard is on;
* the **effective Enter activation target** - what the Enter key would actually
  press;
* the **default push button** - the dialog's declared default, which is what Enter
  presses: a focused push button does not take Enter from it, because Space is what
  presses the focused button, and a dialog can have buttons and no default at all;
* the **dialog context** - which dialog, if any, both of them live in;
* **unknown or ambiguous** - the state where the platform would not say, which is a
  question and never a pass.

The answer is decided here from an observation the platform layer supplies
(:class:`EnterObservation`) plus the control that has the focus. Nothing in this
module reads a window or sends input, so the decision can be tested without a
desktop, and the platform layer is left with one job: report what it could see.

Where the observation comes from, and why it is not a UIA property
---------------------------------------------------------------
There is no ``UIA_IsDefaultPropertyId``. The automation-element property table in
the Windows SDK lists no "default" property at all; the nearest is
``UIA_IsDialogPropertyId`` (30174), which says whether a window *is* a dialog, not
which of its buttons is the default. ``UIA_IsControlElementPropertyId`` is 30016,
which is what a constant of 30016 was previously being read as - so that code was
asking "is this a control-view element" and treating the answer as "is this the
default button".

Verified 2026-12-22 against:
  * https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-automation-element-propids
    (the full constant/value table: no IsDefault entry; IsControlElement = 30016,
    IsDialog = 30174)
  * UIAutomationClient.idl from the Windows SDK 10.0.16299.0, the definitions the
    header is generated from (UIA_IsControlElementPropertyId = 30016)
  * https://learn.microsoft.com/en-us/windows/win32/dlgbox/dm-getdefid
    (DM_GETDEFID = WM_USER+0; DC_HASDEFID in the high word of the result)
  * https://learn.microsoft.com/en-us/windows/win32/winauto/object-state-constants
    (STATE_SYSTEM_DEFAULT = 0x100, "the default button in a window")

So the default button is identified from the dialog manager first
(``DM_GETDEFID`` / ``DC_HASDEFID``, authoritative for a classic dialog), and from
the MSAA state ``STATE_SYSTEM_DEFAULT`` exposed through the UI Automation
LegacyIAccessible pattern as *supporting evidence only* - that is a provider's
report, not the dialog manager's answer. When the two disagree, the answer is
ambiguous and asks.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

#: Where the answer came from. Recorded in the receipt, because "Enter pressed the
#: focused button" and "Enter pressed the dialog's default" are different claims.
FROM_FOCUS = "focused_push_button"
FROM_FOCUS_TEXT = "focused_text_control"
FROM_DIALOG_DEFAULT = "dialog_default"
NO_ACTIVATION = "no_activation_target"
UNKNOWN = "unknown"

#: The roles that take Enter themselves. A focused push button is pressed by Enter;
#: this is also the case the dialog manager covers when it moves the default to the
#: button the user just tabbed to.
PUSH_BUTTON_ROLES: Tuple[str, ...] = ("button", "splitbutton")

#: Roles where Enter edits text - a newline, or accepting an autocomplete - instead
#: of pressing a button. With no default button to reach, these are ordinary typing.
TEXT_ENTRY_ROLES: Tuple[str, ...] = ("edit", "document", "text")

#: The keys this module answers for. Space activates the focused control only, and
#: never a dialog default, so it is judged from the focus and does not come here.
ENTER_KEYS: Tuple[str, ...] = ("enter", "return")


def _int(value: Any) -> int:
    """An integer from a node, or 0 when it is not one."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _text(value: Any) -> str:
    return str(value or "").strip().casefold()


def _role(element: Optional[Mapping[str, Any]]) -> str:
    return _text((element or {}).get("role"))


def _name(element: Optional[Mapping[str, Any]]) -> str:
    return str((element or {}).get("name") or "").strip()


def _enabled(element: Optional[Mapping[str, Any]]) -> bool:
    return bool((element or {}).get("enabled", True))


def _identity(element: Optional[Mapping[str, Any]]) -> str:
    """A short, stable name for a control, for a reason line - not for a binding."""
    if not element:
        return ""
    return "|".join((_role(element), _text(_name(element)),
                     _text(element.get("automation_id"))))


@dataclass(frozen=True)
class EnterObservation:
    """What the platform could say about this window's Enter behaviour.

    ``available`` is False when nothing could be asked at all (no window, a hung
    provider, a platform without the API). ``dialog`` is None when it is unknown
    whether the window is a dialog, which is different from "it is not one".
    ``default`` is the control the dialog manager named, when it named one.
    ``conflict`` marks the case where the dialog manager and the provider disagree,
    which is an ambiguity rather than a fact to pick from.
    """

    available: bool = False
    dialog: Optional[bool] = None
    dialog_source: str = ""
    default: Optional[Mapping[str, Any]] = None
    default_source: str = ""
    buttons_present: bool = False
    conflict: bool = False
    #: Whether the focused control takes Enter itself instead of passing it on. A
    #: multiline edit inserts a newline; Windows never gives that Enter to a button.
    focused_takes_enter: bool = False
    focused_takes_enter_source: str = ""
    reason: str = ""

    @classmethod
    def from_dict(cls, value: Optional[Mapping[str, Any]]) -> "EnterObservation":
        """Parse what a backend reports, without trusting its shape."""
        if not isinstance(value, Mapping):
            return cls(available=False, reason="the window's Enter behaviour was not reported")
        dialog = value.get("dialog")
        return cls(
            available=bool(value.get("available")),
            dialog=None if dialog is None else bool(dialog),
            dialog_source=str(value.get("dialog_source") or ""),
            default=(dict(value["default"]) if isinstance(value.get("default"), Mapping)
                     else None),
            default_source=str(value.get("default_source") or ""),
            buttons_present=bool(value.get("buttons_present")),
            conflict=bool(value.get("conflict")),
            focused_takes_enter=bool(value.get("focused_takes_enter")),
            focused_takes_enter_source=str(value.get("focused_takes_enter_source") or ""),
            reason=str(value.get("reason") or ""),
        )

    def as_dict(self) -> Dict[str, Any]:
        return {"available": self.available, "dialog": self.dialog,
                "dialog_source": self.dialog_source,
                "default": dict(self.default) if self.default else None,
                "default_source": self.default_source,
                "buttons_present": self.buttons_present,
                "conflict": self.conflict,
                "focused_takes_enter": self.focused_takes_enter,
                "focused_takes_enter_source": self.focused_takes_enter_source,
                "reason": self.reason}


@dataclass(frozen=True)
class ActivationTarget:
    """The control Enter would activate, and the evidence behind that claim."""

    kind: str = UNKNOWN
    control: Optional[Mapping[str, Any]] = None
    focused: Optional[Mapping[str, Any]] = None
    default: Optional[Mapping[str, Any]] = None
    dialog: Optional[bool] = None
    dialog_title: str = ""
    source: str = ""
    reason: str = ""

    @property
    def reliable(self) -> bool:
        """Was the target established, or is the answer a shrug?"""
        return self.kind in (FROM_FOCUS, FROM_FOCUS_TEXT, FROM_DIALOG_DEFAULT,
                             NO_ACTIVATION)

    @property
    def command_id(self) -> int:
        """The WM_COMMAND identifier Enter would send, as far as the evidence says.

        This is the second link in the chain the layer has to keep apart: a button's
        label, the command identifier Windows sends, the handler behind that identifier,
        and the action the handler performs. The first two are observable here; the third
        and fourth are the application's, and where they cannot be established the answer
        is unknown rather than inferred from the caption.
        """
        if self.kind == NO_ACTIVATION:
            return 0
        if self.kind == FROM_DIALOG_DEFAULT and self.source == "idok":
            return IDOK
        if self.control is not None:
            identifier = _int(self.control.get("control_id"))
            if identifier:
                return identifier
        return 0

    @property
    def asks(self) -> bool:
        """Too weak to act on without the owner's yes.

        An unknown target is a question. This is the one place that decides it, so
        the classification and the receipt cannot disagree about whether Enter was
        understood.
        """
        return not self.reliable

    def as_dict(self) -> Dict[str, Any]:
        """The receipt's view: identities, never the dialog's contents."""
        return {"kind": self.kind, "source": self.source, "reliable": self.reliable,
                "asks": self.asks, "command_id": self.command_id, "dialog": self.dialog,
                "dialog_title": self.dialog_title,
                "focused": _identity(self.focused),
                "default": _identity(self.default),
                "effective": _identity(self.control),
                "reason": self.reason}


def _unknown(focused: Optional[Mapping[str, Any]],
             observation: EnterObservation, *, reason: str) -> ActivationTarget:
    return ActivationTarget(kind=UNKNOWN, control=None, focused=focused,
                            default=observation.default, dialog=observation.dialog,
                            source=observation.default_source or observation.dialog_source,
                            reason=reason)


#: The control id Windows gives the OK button, and the fallback Enter uses when the
#: dialog has no default: Microsoft's dialog default-processing table says Enter sends
#: WM_COMMAND with IDOK or the identifier of the default push button.
IDOK = 1
IDOK_NAMES = ("ok", "&ok", "o&k")


def _idok_button(buttons: Optional[Sequence[Mapping[str, Any]]]) -> Optional[Dict[str, Any]]:
    """The dialog's OK button, when it has one.

    ``IDOK`` is what Enter sends when there is no default button, so a dialog with an OK
    button has a real Enter target even when nothing calls it the default. Identified by
    its control id first - the number Windows uses - and by its caption only when no node
    carries an id.

    More than one match is not decided here: this returns the first, and
    :func:`_one_handler` refuses the target because the command id no longer names one
    button. A second copy of OK is exactly that ambiguity, so the refusal names it
    instead of reporting that the dialog has no OK button, which would be untrue.
    """
    found: List[Dict[str, Any]] = []
    for node in buttons or ():
        if not isinstance(node, Mapping):
            continue
        if str(node.get("role") or "").casefold() not in PUSH_BUTTON_ROLES:
            continue
        if not node.get("enabled", True):
            continue
        identifier = _int(node.get("control_id"))
        name = str(node.get("name") or "").strip().casefold()
        if identifier == IDOK or (identifier == 0 and name in IDOK_NAMES):
            found.append(dict(node))
    return found[0] if found else None


def resolve(key: Any, modifiers: Tuple[str, ...] = (), *,
            focused: Optional[Mapping[str, Any]] = None,
            observation: Optional[EnterObservation] = None,
            window_title: str = "",
            buttons: Optional[Sequence[Mapping[str, Any]]] = None
            ) -> Optional[ActivationTarget]:
    """Which control this keystroke would activate, or None when it activates none.

    The answer is only usable when one control would receive the command, so a target
    whose command id is claimed by more than one button in the dialog is refused here
    rather than returned: :func:`_resolve` names what Enter would send, and
    :func:`_one_handler` decides whether that names one control or a crowd.
    """
    target = _resolve(key, modifiers, focused=focused, observation=observation,
                      window_title=window_title, buttons=buttons)
    if target is None:
        return None
    return _one_handler(target, buttons)


def _command_id_of(node: Mapping[str, Any]) -> int:
    """The WM_COMMAND identifier this button answers to, or 0 when it has none.

    A button with no control id but the caption OK answers to IDOK: that is the
    fallback Windows uses, and it is how :func:`_idok_button` names such a button.
    """
    identifier = _int(node.get("control_id"))
    if identifier:
        return identifier
    if str(node.get("name") or "").strip().casefold() in IDOK_NAMES:
        return IDOK
    return 0


def _one_handler(target: ActivationTarget,
                 buttons: Optional[Sequence[Mapping[str, Any]]]) -> ActivationTarget:
    """Refuse a target whose command id is claimed by more than one button.

    The layer can read a caption, a control id and the command id Windows sends; the
    handler behind that id is the application's, and nothing here can see it. So when
    two buttons in the dialog answer to the same command id, the id no longer names one
    control: an approval that analysed Enter as pressing this button would be spent on
    whichever handler the application wired to the id, which may be the other one.
    Not knowing which is not permission, so the answer becomes a question.
    """
    if target.kind == NO_ACTIVATION or not target.reliable:
        return target
    wanted = target.command_id
    if not wanted:
        # No identifier is known, so there is nothing for a second button to share.
        return target
    claimants = [node for node in buttons or ()
                 if isinstance(node, Mapping)
                 and str(node.get("role") or "").casefold() in PUSH_BUTTON_ROLES
                 and node.get("enabled", True)
                 and _command_id_of(node) == wanted]
    if len(claimants) <= 1:
        return target
    names = sorted({str(node.get("name") or "").strip() or "unnamed"
                    for node in claimants})
    return ActivationTarget(
        kind=UNKNOWN, control=None, focused=target.focused, default=target.default,
        dialog=target.dialog, dialog_title=target.dialog_title, source=target.source,
        reason=(f"{len(claimants)} buttons in the dialog answer to command id {wanted} "
                f"({', '.join(names)}), so which handler Enter reaches cannot be told "
                "from the control tree"))


def _resolve(key: Any, modifiers: Tuple[str, ...] = (), *,
             focused: Optional[Mapping[str, Any]] = None,
             observation: Optional[EnterObservation] = None,
             window_title: str = "",
             buttons: Optional[Sequence[Mapping[str, Any]]] = None
             ) -> Optional[ActivationTarget]:
    """Which control this keystroke would activate, or None when it activates none.

    Only Enter is answered here; every other key is judged by the caller. The order
    is the platform's order, and it matters:

    1. a focused multiline text control that wants Enter inserts a newline, so no
       button is pressed;
    2. otherwise the dialog's default push button is what Enter presses, when the
       dialog manager (or, failing that, the provider's MSAA state) named one - a push
       button with the focus does **not** change that, because Space is what presses a
       focused button;
    3. otherwise Microsoft's default-processing table applies: Enter sends WM_COMMAND
       with IDOK, so a dialog with an OK button has a real target even though nothing
       calls it the default;
    4. otherwise nothing can be named - a window that is not a dialog has no default, a
       dialog with no buttons has nothing to press, and a dialog whose buttons include
       no OK is a question rather than a guess;
    5. when nothing could be asked at all, buttons in the window make it a question,
       and a window with no buttons makes it nothing.
    """
    pressed = _text(key)
    if pressed not in ENTER_KEYS:
        return None
    # No observation at all is not "no buttons": it is nothing known, and nothing
    # known is a question whenever the window might have a button in it.
    seen = observation or EnterObservation(
        available=False, buttons_present=True,
        reason="nothing was asked about this window's Enter behaviour")
    role = _role(focused)
    dialog_title = str(window_title or "")

    if seen.conflict:
        # Two sources that each claim to know, disagreeing, is not a fact. This is
        # checked before any target is named, so an ambiguous default cannot be turned
        # into a confident answer by which branch happens to run first.
        return _unknown(focused, seen, reason=(
            "the dialog manager and the accessibility provider disagree about which "
            "button is the default, so the control Enter would activate is ambiguous"))

    if focused is not None and role in PUSH_BUTTON_ROLES and _enabled(focused):
        # A push button with the focus does not take Enter. In a dialog Enter presses the
        # default button and Space presses the focused one; that is the platform's
        # keyboard interface, and the native suite recorded it: with Cancel focused and
        # OK the default, a real Enter activated OK. Naming the focused button here would
        # be a confident answer to a question Enter does not ask.
        if seen.default is not None and not seen.conflict:
            return ActivationTarget(
                kind=FROM_DIALOG_DEFAULT, control=seen.default, focused=focused,
                default=seen.default, dialog=seen.dialog, dialog_title=dialog_title,
                source=seen.default_source or "dialog",
                reason=(f"the focus is the push button {_name(focused)!r}, and Enter "
                        f"presses the dialog's default button "
                        f"{_name(seen.default)!r}; Space is what presses the focused one"))
        ok_button = _idok_button(buttons)
        if ok_button is not None:
            return ActivationTarget(
                kind=FROM_DIALOG_DEFAULT, control=ok_button, focused=focused,
                default=ok_button, dialog=seen.dialog, dialog_title=dialog_title,
                source="idok",
                reason=(f"the focus is the push button {_name(focused)!r}, the dialog "
                        "reports no default button, and Enter sends WM_COMMAND IDOK - "
                        f"so it presses {_name(ok_button)!r}, not the focused button"))
        return _unknown(focused, seen, reason=(
            f"the focus is the push button {_name(focused)!r}, the dialog reports no "
            "default button, and it has no OK button for Enter to fall back to"))

    if seen.focused_takes_enter and role in TEXT_ENTRY_ROLES:
        # A multiline edit inserts a newline: Windows does not give that Enter to a
        # button, so the focused control is the target and no button is pressed.
        return ActivationTarget(
            kind=FROM_FOCUS_TEXT, control=focused, focused=focused,
            default=seen.default, dialog=seen.dialog, dialog_title=dialog_title,
            source=seen.focused_takes_enter_source or "style",
            reason=(f"the focused {role} takes Enter itself "
                    f"({seen.focused_takes_enter_source or 'its window style'}), so no "
                    "button is pressed"))

    if seen.conflict:
        return _unknown(focused, seen, reason=(
            "the dialog manager and the accessibility provider disagree about which "
            "button is the default, so the control Enter would activate is ambiguous"))

    if seen.default is not None and seen.dialog is False:
        # A window that is not a dialog cannot have a dialog default. Two observations
        # that contradict each other are not a fact to pick from.
        return _unknown(focused, seen, reason=(
            "the window reports that it is not a dialog and also reports a default "
            "button, so neither answer can be relied on"))

    if seen.default is not None:
        return ActivationTarget(
            kind=FROM_DIALOG_DEFAULT, control=seen.default, focused=focused,
            default=seen.default, dialog=seen.dialog, dialog_title=dialog_title,
            source=seen.default_source or "dialog_default",
            reason=(f"the focus is {_identity(focused) or 'not a push button'}, so Enter "
                    f"activates the default button {_name(seen.default)!r} "
                    f"({seen.default_source or 'source unknown'})"))

    if seen.available:
        if seen.dialog is False:
            return ActivationTarget(
                kind=NO_ACTIVATION, control=None, focused=focused, dialog=False,
                dialog_title=dialog_title, source=seen.dialog_source or "window",
                reason=("the window is not a dialog and names no default button, so "
                        "Enter reaches the focused control and no other"))
        if seen.dialog is True and not seen.buttons_present:
            return ActivationTarget(
                kind=NO_ACTIVATION, control=None, focused=focused, dialog=True,
                dialog_title=dialog_title, source=seen.dialog_source or "dialog",
                reason="the dialog has no buttons, so Enter has no button to activate")
        if seen.dialog is True:
            ok_button = _idok_button(buttons)
            if ok_button is not None:
                return ActivationTarget(
                    kind=FROM_DIALOG_DEFAULT, control=ok_button, focused=focused,
                    default=ok_button, dialog=True, dialog_title=dialog_title,
                    source="idok",
                    reason=("the dialog reports no default button, and Enter sends "
                            f"WM_COMMAND IDOK, so it presses {_name(ok_button)!r}"))
            return _unknown(focused, seen, reason=(
                "the window is a dialog with buttons, reports no default button, and "
                "has no OK button for Enter to fall back to"))
        return _unknown(focused, seen, reason=(
            "the window could not be classified as a dialog, so which control Enter "
            "would activate cannot be told"))

    if seen.buttons_present:
        return _unknown(focused, seen, reason=(
            "nothing could say which button Enter would activate"
            + (f" ({seen.reason})" if seen.reason else "")))
    return ActivationTarget(
        kind=NO_ACTIVATION, control=None, focused=focused, dialog=seen.dialog,
        dialog_title=dialog_title, source="none",
        reason="the window reports no buttons, so Enter reaches no button")
