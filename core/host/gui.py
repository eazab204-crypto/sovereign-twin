"""What a click or a keystroke would land on, and whether that destroys something.

The host layer already asks which *window* an input is aimed at, and refuses when
that window can run a command. That is not enough. A window can be an ordinary
application and still hold a button that deletes a project, and a keystroke is one
step from the same place: Enter activates whatever has the focus, and a focused
"Delete permanently" button plus Enter is data loss with no dialog in between.

So input is classified by its target, not by its name. The target is a *control*:
its role, its name, its automation id, the dialog it sits in, and the text of that
dialog. This module holds that judgement and nothing else - it reads no window and
sends no input - so it can be tested against a dictionary of controls without a
desktop, and so there is one place to read when asking "why did this click need an
approval?".

The rule the whole design follows: **an unidentified target is dangerous, not
safe.** Where a program draws its own buttons, UI Automation sees a canvas and no
controls, and Win32 sees one window with no children. Nothing can say what is under
the point there, and a layer that assumes "probably harmless" is the layer that
deletes something. The cost of that choice is stated in the document: a click on a
custom-drawn control asks the owner the first time, because the layer cannot tell.

What this module does *not* do: it does not pretend to know semantics. A button
named "Go" that deletes every row is invisible to it. What it knows is the small,
honest set of signals a control carries - its name, its automation id, its role, the
dialog around it - and it says which signal made the decision.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

#: Roles a click only focuses. Activating these is not what a click on them does, so
#: a destructive word in their name - a search box labelled "Delete reason" - does
#: not make them destructive. Every other role is treated as activatable, including
#: an unknown one: a custom-drawn control that says "Delete" is a control that
#: deletes until something says otherwise.
NON_ACTIVATING_ROLES: Tuple[str, ...] = (
    "edit", "document", "text", "pane", "group", "list", "image", "statusbar",
    "toolbar", "progressbar", "scrollbar", "titlebar", "header", "separator",
    "window",
)

#: Words that make a control destructive wherever it appears. Matched against the
#: name and the automation id, after the name is normalised: an ampersand marks the
#: keyboard accelerator and is not part of the word, and a trailing ellipsis only
#: means a dialog follows.
DESTRUCTIVE_WORDS: Tuple[str, ...] = (
    "delete", "remove", "erase", "wipe", "format", "factory reset", "reset",
    "overwrite", "revoke", "disable", "discard", "uninstall", "clear all",
    "empty trash", "shred", "purge", "destroy", "drop table", "drop database",
    "permanently delete", "move to trash", "don't save", "do not save",
)

#: Words that make a *dialog* one where saying yes destroys something. The dialog's
#: own title and its text are what matter, not the word on the button: "OK" is
#: harmless in a settings dialog and destructive in "Delete project?".
DESTRUCTIVE_DIALOG_WORDS: Tuple[str, ...] = (
    "delete", "remove", "erase", "wipe", "format", "reset", "overwrite", "revoke",
    "disable", "discard", "uninstall", "are you sure", "cannot be undone",
    "permanently", "lose your changes", "lose unsaved", "clear all", "empty",
)

#: Names that mean "do it" in a dialog. Destructive only in a destructive dialog.
AFFIRMATIVE_NAMES: Tuple[str, ...] = (
    "ok", "okay", "yes", "confirm", "continue", "apply", "delete", "remove",
    "discard", "don't save", "do not save", "reset", "format", "overwrite",
)

#: Keys that activate whatever has the focus, and so need the same judgement a
#: click needs. Enter and Space are the two that do it in every toolkit.
ACTIVATING_KEYS: Tuple[str, ...] = ("enter", "return", "space", "spacebar", " ")

#: Shortcuts that destroy without a dialog. Kept deliberately small: a list that
#: guesses is a list that misses, and these are the ones that delete on the spot.
DESTRUCTIVE_SHORTCUTS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("delete", ("shift",)),          # Shift+Delete: delete without the recycle bin
    ("delete", ("ctrl", "shift")),   # the same in Explorer's other spelling
    ("delete", ("ctrl",)),           # Ctrl+Delete: delete the next word, or the row
    ("backspace", ("shift",)),       # Shift+Backspace: the same as Shift+Delete
)


def normalise_name(name: Any) -> str:
    """A control's name as the words a person reads, lower-cased."""
    text = str(name or "").replace("&", "").strip()
    if text.endswith("..."):
        text = text[:-3]
    return " ".join(text.split()).strip().casefold()


def _contains_any(text: str, words: Sequence[str]) -> str:
    for word in words:
        if word in text:
            return word
    return ""


def dialog_is_destructive(*texts: Any) -> str:
    """The word that makes this dialog destructive, or "" when none does."""
    for text in texts:
        found = _contains_any(normalise_name(text), DESTRUCTIVE_DIALOG_WORDS)
        if found:
            return found
    return ""


def control_identity(element: Optional[Mapping[str, Any]]) -> str:
    """One string that names this control, for an approval and for a re-read.

    The name is in it because it is what the owner reads in the prompt; the
    automation id and the role are in it because the name can be translated and the
    id cannot; the box is in it because two buttons can share a name. A control
    whose name changed under an approval is a different control, and the digest
    will say so.
    """
    if not element:
        return ""
    box = element.get("rect") or {}
    return "|".join((
        str(element.get("role") or ""),
        normalise_name(element.get("name")),
        str(element.get("automation_id") or ""),
        f"{int(box.get('left', 0) or 0)},{int(box.get('top', 0) or 0)}",
        f"{int(box.get('width', 0) or 0)}x{int(box.get('height', 0) or 0)}",
    ))


@dataclass(frozen=True)
class GuiTarget:
    """What the input would land on, and whether that is dangerous."""

    identified: bool = False
    destructive: bool = False
    reason: str = ""
    source: str = "none"
    role: str = ""
    name: str = ""
    automation_id: str = ""
    dialog: str = ""
    control: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "identified": self.identified,
            "destructive": self.destructive,
            "reason": self.reason,
            "source": self.source,
            "role": self.role,
            "name": self.name,
            "automation_id": self.automation_id,
            "dialog": self.dialog,
            "control": self.control,
        }


def classify(element: Optional[Mapping[str, Any]], *,
             window_title: str = "", dialog_text: str = "",
             source: str = "uia") -> GuiTarget:
    """Judge one control: what it is, and whether activating it destroys something.

    ``element`` is the control under the point (or the one with the focus): role,
    name, automation id, rect, enabled, and the patterns it supports. ``dialog_text``
    is the text of the dialog the control sits in, when there is one.
    """
    if not element:
        return GuiTarget(identified=False, destructive=True,
                         reason=("the control under the point could not be identified, "
                                 "so it is treated as dangerous"),
                         source=source, dialog=str(window_title or ""))
    role = str(element.get("role") or "").strip().casefold()
    name = normalise_name(element.get("name"))
    automation_id = str(element.get("automation_id") or "").strip().casefold()
    enabled = bool(element.get("enabled", True))
    identity = control_identity(element)
    dialog = str(element.get("dialog") or window_title or "")
    texts = [dialog_text, dialog, element.get("dialog_text") or ""]

    common = dict(identified=True, source=source, role=role, name=name,
                  automation_id=automation_id, dialog=dialog, control=identity)

    if not role and not name and not automation_id:
        # Nothing at all: no role, no name, no id. A control that says nothing about
        # itself is unidentified in everything but the word, and unidentified is
        # dangerous. Its box is all that is known, so the identity keeps that.
        return GuiTarget(identified=False, destructive=True,
                         reason=("the control reports no role, no name and no automation "
                                 "id, so nothing identifies what it would do"),
                         source=source, dialog=dialog, control=identity)

    if not enabled:
        return GuiTarget(destructive=False, reason=f"{role or 'control'} {name!r} is "
                                                   "disabled, so activating it does nothing",
                         **common)

    activatable = role not in NON_ACTIVATING_ROLES
    if not activatable:
        return GuiTarget(destructive=False,
                         reason=f"{role} {name!r} is not an activation", **common)
    word = _contains_any(name, DESTRUCTIVE_WORDS) or _contains_any(automation_id,
                                                                   DESTRUCTIVE_WORDS)
    if word:
        return GuiTarget(destructive=True,
                         reason=f"the control is {name or automation_id!r}, which says {word!r}",
                         **common)

    # A button called OK is harmless in a settings dialog and destructive in
    # "Delete project?". What separates them is the dialog, not the button.
    if activatable and name in AFFIRMATIVE_NAMES:
        dialog_word = dialog_is_destructive(*texts)
        if dialog_word:
            return GuiTarget(destructive=True,
                             reason=(f"{name!r} confirms a dialog that says {dialog_word!r}"
                                     + (f" ({dialog!r})" if dialog else "")),
                             **common)

    return GuiTarget(destructive=False,
                     reason=f"{role} {name!r} is an ordinary control", **common)


def classify_click(element: Optional[Mapping[str, Any]], *,
                   window_title: str = "", dialog_text: str = "",
                   source: str = "uia") -> GuiTarget:
    """A click: the control under the point decides."""
    return classify(element, window_title=window_title, dialog_text=dialog_text,
                    source=source)


def classify_key(key: Any, modifiers: Sequence[Any] = (), *,
                 focused: Optional[Mapping[str, Any]] = None,
                 window_title: str = "", dialog_text: str = "",
                 source: str = "uia") -> GuiTarget:
    """A keystroke: a key that activates something takes the focus's judgement.

    Typing letters into an edit is not an activation and is not touched. Enter and
    Space activate whatever has the focus, so they are judged as a click on that
    control would be, and an unidentified focus fails closed. A shortcut that
    deletes without a dialog is destructive on its own.
    """
    pressed = normalise_name(key)
    if not pressed and str(key or "").strip() == "" and str(key or ""):
        pressed = "space"  # the space bar arrives as a space character
    held = tuple(normalise_name(item) for item in modifiers or ())
    for shortcut_key, shortcut_modifiers in DESTRUCTIVE_SHORTCUTS:
        if pressed == shortcut_key and set(held) == set(shortcut_modifiers):
            return GuiTarget(identified=True, destructive=True,
                             reason=(f"{'+'.join(list(held) + [pressed])} deletes without "
                                     "a recycle bin or a dialog"),
                             source=source, dialog=str(window_title or ""),
                             control="|".join(("key", pressed, "+".join(sorted(held)))))
    if pressed not in ACTIVATING_KEYS:
        return GuiTarget(identified=True, destructive=False,
                         reason=f"{pressed or 'the key'} does not activate a control",
                         source=source, dialog=str(window_title or ""),
                         control="|".join(("key", pressed, "+".join(sorted(held)))))
    target = classify(focused, window_title=window_title, dialog_text=dialog_text,
                      source=source)
    if not target.identified:
        return GuiTarget(identified=False, destructive=True,
                         reason=(f"{pressed} activates whatever has the focus, and the "
                                 "focused control could not be identified"),
                         source=source, dialog=str(window_title or ""),
                         control="")
    return GuiTarget(identified=True, destructive=target.destructive,
                     reason=(f"{pressed} would activate {target.name!r}: {target.reason}"
                             if target.name else f"{pressed} would activate the focused control: "
                                                 f"{target.reason}"),
                     source=target.source, role=target.role, name=target.name,
                     automation_id=target.automation_id, dialog=target.dialog,
                     control=target.control)


def chain_under_point(nodes: Sequence[Mapping[str, Any]], x: int, y: int) -> List[Dict[str, Any]]:
    """Every control whose box contains the point, outermost first.

    A dialog contains a button, a button contains a label, a label contains an icon,
    and a click on the icon is a click on the button. So the answer is the chain, not
    one node: :func:`element_under_point` walks it from the inside out until it finds
    something that can be activated.
    """
    chain: List[Dict[str, Any]] = []

    def walk(items: Sequence[Mapping[str, Any]], dialog: str = "") -> None:
        for node in items or ():
            box = node.get("rect") or {}
            left, top = int(box.get("left", 0) or 0), int(box.get("top", 0) or 0)
            width, height = int(box.get("width", 0) or 0), int(box.get("height", 0) or 0)
            if width > 0 and height > 0 and left <= int(x) < left + width \
                    and top <= int(y) < top + height:
                candidate = dict(node)
                label = dialog or str(node.get("dialog") or "")
                if label:
                    candidate["dialog"] = label
                chain.append(candidate)
                walk(node.get("children") or (), label)

    walk(list(nodes or ()))
    return chain


def element_under_point(nodes: Sequence[Mapping[str, Any]], x: int, y: int) -> Optional[Dict[str, Any]]:
    """The control a click at this point would activate, from a flat or tree list.

    The smallest control containing the point is the first answer - a dialog contains
    a button and the button is what the click lands on. But the smallest control is
    often not a control at all: frameworks expose a button's caption as a text child
    and its glyph as an image child, so the smallest box under the point can be the
    word "Delete" rather than the button that deletes. The click still lands on the
    button, so the chain is walked outwards from the smallest box to the nearest
    ancestor that can be activated, and that one is judged.

    Only when no ancestor can be activated does the smallest control stand - a click
    into a document area is a click into a document area.
    """
    chain = chain_under_point(nodes, x, y)
    for node in reversed(chain):
        role = str(node.get("role") or "").strip().casefold()
        if role not in NON_ACTIVATING_ROLES:
            return node
    return chain[-1] if chain else None


def focused_element(nodes: Sequence[Mapping[str, Any]]) -> Optional[Dict[str, Any]]:
    """The node that says it has the focus, from a tree the backend reported."""
    for node in nodes or ():
        if node.get("focused"):
            return dict(node)
        found = focused_element(node.get("children") or ())
        if found:
            return found
    return None


def dialog_text_of(nodes: Sequence[Mapping[str, Any]]) -> str:
    """The text a dialog shows, joined: its own text nodes, not its buttons."""
    parts: List[str] = []

    def walk(items: Sequence[Mapping[str, Any]]) -> None:
        for node in items or ():
            role = str(node.get("role") or "").casefold()
            if role in ("text", "document") and node.get("name"):
                parts.append(str(node.get("name")))
            walk(node.get("children") or ())

    walk(list(nodes or ()))
    return " ".join(part for part in parts if part)
