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

from core.host import activation as activation_module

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

#: Roles where the Delete key edits text rather than removing something. A caret in a
#: text field is the case that must not ask, or the layer is unusable for the work it
#: exists to do.
TEXT_ROLES: Tuple[str, ...] = ("edit", "document", "text")

#: Roles that hold a selection Delete would act on: a file in Explorer, a row in a
#: management application, a node in a tree.
SELECTION_ROLES: Tuple[str, ...] = (
    "listitem", "dataitem", "treeitem", "row", "cell", "list", "tree", "datagrid",
    "combobox", "tabitem",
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


#: The six answers the classification can give, named so a receipt can say which one
#: it decided. They are not a chain of ifs in disguise: each is a different claim about
#: what is known, and the three that are not "identified" all ask.
IDENTIFIED_SAFE = "identified_safe"                # a control, and it does not destroy
IDENTIFIED_DESTRUCTIVE = "identified_destructive"  # a control, and it does
NON_INTERACTIVE = "non_interactive"                # a place where nothing activates
UNIDENTIFIED = "unidentified"                      # something is there, unreadable
ROOT_ONLY = "root_only"                            # a window with no usable controls
NO_ACCESSIBILITY = "no_accessibility"              # nothing could be inspected at all

#: The kinds that ask before input: everything except the two positive identifications
#: and the positively identified non-interactive area.
ASKING_KINDS: Tuple[str, ...] = (UNIDENTIFIED, ROOT_ONLY, NO_ACCESSIBILITY)


def context_digest(*, window_title: str = "", dialog_text: str = "", control: str = "",
                   kind: str = "", destructive: bool = False, operation: str = "",
                   dialog: str = "", selection: str = "") -> str:
    """A digest of what the approval means, not only of what it points at.

    A button keeps its name, its role, its id and its box while the dialog around it
    changes from "Choose a colour" to "Delete this project?". The control's identity
    is identical and the action is not, so the meaning of the dialog is part of the
    binding. The text itself is hashed rather than stored: a receipt carries the
    digest and the one sentence that decided the grade, never the dialog's contents.

    One more part of the meaning is folded in, because it can change while the control
    does not: the **selection** a destructive key would act on. A Delete approved with
    nothing selected is not a Delete approved after a select-all, and the control's
    own identity is the same in both. What Enter resolved to needs no separate part:
    the target it resolved to *is* the control identity this digest covers.
    """
    import hashlib

    material = "\x1f".join((
        str(operation or ""),
        str(kind or ""),
        "1" if destructive else "0",
        str(selection or ""),
        normalise_name(window_title),
        normalise_name(dialog),
        normalise_name(dialog_text),
        str(control or ""),
    ))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]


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
    kind: str = UNIDENTIFIED

    @property
    def asks(self) -> bool:
        """Does this target need the owner's yes?

        One place, so the receipt's ``kind`` and the decision cannot disagree: a
        destructive control asks, and so does every kind that is not a positive
        identification.
        """
        return bool(self.destructive) or self.kind in ASKING_KINDS

    def as_dict(self) -> Dict[str, Any]:
        return {
            "identified": self.identified,
            "destructive": self.destructive,
            "kind": self.kind,
            "asks": self.asks,
            "reason": self.reason,
            "source": self.source,
            "role": self.role,
            "name": self.name,
            "automation_id": self.automation_id,
            "dialog": self.dialog,
            "control": self.control,
        }


def _finish(target: "GuiTarget", *, operation: str = "", dialog_text: str = "",
            window_title: str = "", selection: str = "") -> "GuiTarget":
    """Attach the context digest to a target, so an approval covers its meaning."""
    context = context_digest(window_title=window_title, dialog_text=dialog_text,
                             control=target.control, kind=target.kind,
                             destructive=target.destructive, operation=operation,
                             dialog=target.dialog, selection=selection)
    control = f"{target.control}|ctx={context}" if target.control else f"ctx={context}"
    return GuiTarget(identified=target.identified, destructive=target.destructive,
                     reason=target.reason, source=target.source, role=target.role,
                     name=target.name, automation_id=target.automation_id,
                     dialog=target.dialog, control=control, kind=target.kind)


def classify(element: Optional[Mapping[str, Any]], *,
             window_title: str = "", dialog_text: str = "",
             source: str = "uia", operation: str = "") -> GuiTarget:
    """Judge one control: what it is, and whether activating it destroys something.

    ``element`` is the control under the point (or the one with the focus): role,
    name, automation id, rect, enabled, and the patterns it supports. ``dialog_text``
    is the text of the dialog the control sits in, when there is one.

    The answer is one of the six kinds. A control that reports nothing is not a
    harmless one: it is unidentified, and unidentified asks.
    """
    def done(target: GuiTarget) -> GuiTarget:
        return _finish(target, operation=operation, dialog_text=dialog_text,
                       window_title=window_title)

    if not element:
        return done(GuiTarget(identified=False, destructive=True, kind=UNIDENTIFIED,
                              reason=("the control under the point could not be "
                                      "identified, so it is treated as dangerous"),
                              source=source, dialog=str(window_title or "")))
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
        return done(GuiTarget(identified=False, destructive=True, kind=UNIDENTIFIED,
                              reason=("the control reports no role, no name and no "
                                      "automation id, so nothing identifies what it "
                                      "would do"),
                              source=source, dialog=dialog, control=identity))

    if not enabled:
        return done(GuiTarget(destructive=False, kind=NON_INTERACTIVE,
                              reason=f"{role or 'control'} {name!r} is disabled, so "
                                     "activating it does nothing", **common))

    if role in NON_ACTIVATING_ROLES:
        return done(GuiTarget(destructive=False, kind=NON_INTERACTIVE,
                              reason=f"{role} {name!r} is not an activation", **common))

    word = _contains_any(name, DESTRUCTIVE_WORDS) or _contains_any(automation_id,
                                                                   DESTRUCTIVE_WORDS)
    if word:
        return done(GuiTarget(destructive=True, kind=IDENTIFIED_DESTRUCTIVE,
                              reason=(f"the control is {name or automation_id!r}, which "
                                      f"says {word!r}"), **common))

    # A button called OK is harmless in a settings dialog and destructive in
    # "Delete project?". What separates them is the dialog, not the button.
    if name in AFFIRMATIVE_NAMES:
        dialog_word = dialog_is_destructive(*texts)
        if dialog_word:
            return done(GuiTarget(destructive=True, kind=IDENTIFIED_DESTRUCTIVE,
                                  reason=(f"{name!r} confirms a dialog that says "
                                          f"{dialog_word!r}"
                                          + (f" ({dialog!r})" if dialog else "")),
                                  **common))

    return done(GuiTarget(destructive=False, kind=IDENTIFIED_SAFE,
                          reason=f"{role} {name!r} is an ordinary control", **common))


def classify_click_at(nodes: Sequence[Mapping[str, Any]], x: int, y: int, *,
                      available: bool = True, reason: str = "",
                      window_title: str = "", source: str = "uia",
                      operation: str = "mouse.click") -> GuiTarget:
    """Judge a click from the control tree, with the six answers kept apart.

    The dangerous case is the one that looks like nothing: a program that draws its
    own interface exposes a root window and no controls, so a click anywhere inside it
    finds the window node. Treating that node as a place where nothing activates would
    make a custom-drawn application the safest place on the desktop. It is not a place
    where nothing activates - it is a place where nothing can be seen, and the two are
    different claims:

    * ``identified_safe`` - a control was read and it does not destroy;
    * ``identified_destructive`` - a control was read and it does;
    * ``non_interactive`` - a positively identified area, like a document or an edit,
      where a click focuses rather than activates;
    * ``unidentified`` - the point is inside something no node accounts for;
    * ``root_only`` - the tree is a window and nothing else, so nothing can say what
      is under the point;
    * ``no_accessibility`` - nothing could be inspected at all.

    The last three ask. That is the whole difference between this and a rule that
    treats a window as harmless because it has no buttons.
    """
    def done(target: GuiTarget) -> GuiTarget:
        return _finish(target, operation=operation, window_title=window_title)

    if not available:
        return done(GuiTarget(identified=False, destructive=True, kind=NO_ACCESSIBILITY,
                              reason=("nothing could inspect this window, so what is "
                                      "under the point is unknown"
                                      + (f" ({reason})" if reason else "")),
                              source="none", dialog=str(window_title or "")))
    if not nodes:
        return done(GuiTarget(identified=False, destructive=True, kind=NO_ACCESSIBILITY,
                              reason=("the control tree is empty, so what is under the "
                                      "point is unknown"),
                              source=source, dialog=str(window_title or "")))
    chain = chain_under_point(nodes, x, y)
    if not chain:
        return done(GuiTarget(identified=False, destructive=True, kind=UNIDENTIFIED,
                              reason=("the point is not inside any control the "
                                      "inspection could read"),
                              source=source, dialog=str(window_title or "")))
    label = _nearest_window(chain)
    for node in reversed(chain):
        role = str(node.get("role") or "").strip().casefold()
        if role not in NON_ACTIVATING_ROLES:
            judged = dict(node)
            if label and not judged.get("dialog"):
                judged["dialog"] = label
            return classify(judged, window_title=window_title, source=source,
                            dialog_text=dialog_text_of(nodes), operation=operation)
    deepest = chain[-1]
    deepest_role = str(deepest.get("role") or "").strip().casefold()
    if deepest_role in ("window", "pane", "group", ""):
        # The only thing under the point is the window (or a container that is the
        # window in all but name): the application exposes no usable controls here.
        return done(GuiTarget(identified=False, destructive=True, kind=ROOT_ONLY,
                              reason=("the window exposes no control at this point, so "
                                      "nothing can say what a click would do"),
                              source=source, role=deepest_role,
                              name=normalise_name(deepest.get("name")),
                              dialog=str(deepest.get("dialog") or _nearest_window(chain)
                                         or window_title or ""),
                              control=control_identity(deepest)))
    return done(GuiTarget(identified=True, destructive=False, kind=NON_INTERACTIVE,
                          reason=(f"{deepest_role} "
                                  f"{normalise_name(deepest.get('name'))!r} is a place a "
                                  "click focuses rather than activates"),
                          source=source, role=deepest_role,
                          name=normalise_name(deepest.get("name")),
                          dialog=str(deepest.get("dialog") or window_title or ""),
                          control=control_identity(deepest)))


def classify_click(element: Optional[Mapping[str, Any]], *,
                   window_title: str = "", dialog_text: str = "",
                   source: str = "uia") -> GuiTarget:
    """A click: the control under the point decides."""
    return classify(element, window_title=window_title, dialog_text=dialog_text,
                    source=source)


def classify_key(key: Any, modifiers: Sequence[Any] = (), *,
                 focused: Optional[Mapping[str, Any]] = None,
                 window_title: str = "", dialog_text: str = "",
                 source: str = "uia", operation: str = "key.press",
                 selection_expanded: bool = False, navigated: bool = False,
                 activation: Optional[activation_module.ActivationTarget] = None
                 ) -> GuiTarget:
    """A keystroke: a key that activates something takes that target's judgement.

    Typing letters into an edit is not an activation and is not touched. Enter and
    Space activate a control, so they are judged as a click on that control would be,
    and an unidentified target fails closed. Enter is judged against the control it
    would *actually* activate - the focused push button, or the dialog's default -
    which is not always the control that has the focus. A shortcut that deletes
    without a dialog is destructive on its own.
    """
    pressed = normalise_name(key)
    if not pressed and str(key or "").strip() == "" and str(key or ""):
        pressed = "space"  # the space bar arrives as a space character
    held = tuple(normalise_name(item) for item in modifiers or ())
    selection = "1" if selection_expanded else "0"

    def done(target: GuiTarget) -> GuiTarget:
        return _finish(target, operation=operation, dialog_text=dialog_text,
                       window_title=window_title, selection=selection)

    if pressed in ("delete", "backspace") and not held:
        return _delete_key(pressed, focused=focused, window_title=window_title,
                           dialog_text=dialog_text, source=source, operation=operation,
                           selection_expanded=selection_expanded, navigated=navigated)
    for shortcut_key, shortcut_modifiers in DESTRUCTIVE_SHORTCUTS:
        if pressed == shortcut_key and set(held) == set(shortcut_modifiers):
            return done(GuiTarget(identified=True, destructive=True,
                                  kind=IDENTIFIED_DESTRUCTIVE,
                                  reason=(f"{'+'.join(list(held) + [pressed])} deletes "
                                          "without a recycle bin or a dialog"),
                                  source=source, dialog=str(window_title or ""),
                                  control="|".join(("key", pressed,
                                                    "+".join(sorted(held))))))
    if pressed not in ACTIVATING_KEYS:
        return done(GuiTarget(identified=True, destructive=False,
                              kind=NON_INTERACTIVE,
                              reason=f"{pressed or 'the key'} does not activate a control",
                              source=source, dialog=str(window_title or ""),
                              control="|".join(("key", pressed, "+".join(sorted(held))))))
    if pressed in activation_module.ENTER_KEYS:
        return done(_enter_key(pressed, focused=focused, activation=activation,
                               window_title=window_title, dialog_text=dialog_text,
                               source=source, operation=operation))
    return done(_judge_focus(pressed, focused, window_title=window_title,
                             dialog_text=dialog_text, source=source,
                             operation=operation))


def _strip_context(identity: str) -> str:
    """The control identity without a context digest already folded into it.

    A target judged on its own carries ``...|ctx=<digest>``. When that target becomes
    the answer to "what would Enter activate", the enclosing judgement adds its own
    digest - which covers the same dialog text, plus the activation and the selection -
    so the inner one is dropped rather than stacked. Two digests in one identity read
    like two different claims and make a receipt harder to check, not easier.
    """
    return identity.split("|ctx=", 1)[0] if "|ctx=" in identity else identity


def _enter_key(pressed: str, *, focused: Optional[Mapping[str, Any]],
               activation: Optional[activation_module.ActivationTarget],
               window_title: str, dialog_text: str, source: str,
               operation: str) -> GuiTarget:
    """Enter, judged by the control it would activate rather than the one focused.

    Three outcomes, and the third is why this function exists:

    * the platform resolved a target - the focused push button or the dialog's
      default - and that control is judged exactly as a click on it would be;
    * the platform says Enter reaches no button at all, so the focused control is
      what it acts on, and that is judged;
    * the platform could not say, which is not "probably fine": it is a question.
    """
    target = activation
    if target is None:
        # No platform answer was supplied. Only a focused push button is knowable
        # without one; anything else is a target nobody identified.
        role = str((focused or {}).get("role") or "").strip().casefold()
        push = role in activation_module.PUSH_BUTTON_ROLES and bool(
            (focused or {}).get("enabled", True))
        target = activation_module.ActivationTarget(
            kind=(activation_module.FROM_FOCUS if push else activation_module.UNKNOWN),
            control=focused if push else None, focused=focused,
            dialog_title=str(window_title or ""), source="focused" if push else "none",
            reason=("the focus is a push button" if push else
                    "nothing said which control Enter would activate"))
    dialog = str(target.dialog_title or window_title or "")
    if target.asks:
        return GuiTarget(identified=False, destructive=True, kind=UNIDENTIFIED,
                         reason=f"{pressed}: {target.reason}",
                         source=source, dialog=dialog, control="")
    if target.kind == activation_module.NO_ACTIVATION:
        return _judge_focus(pressed, focused, window_title=window_title,
                            dialog_text=dialog_text, source=source,
                            operation=operation, note=target.reason)
    judged = classify(target.control, window_title=window_title,
                      dialog_text=dialog_text, source=source, operation=operation)
    what = _target_phrase(target)
    if judged.destructive or not judged.identified:
        return GuiTarget(identified=judged.identified, destructive=True,
                         kind=judged.kind,
                         reason=f"{pressed} would activate {what}: {judged.reason}",
                         source=judged.source, role=judged.role, name=judged.name,
                         automation_id=judged.automation_id, dialog=judged.dialog,
                         control=_strip_context(judged.control))
    return GuiTarget(identified=True, destructive=False, kind=judged.kind,
                     reason=f"{pressed} would activate {what}: {judged.reason}",
                     source=judged.source, role=judged.role, name=judged.name,
                     automation_id=judged.automation_id, dialog=judged.dialog,
                     control=_strip_context(judged.control))


def _target_phrase(target: activation_module.ActivationTarget) -> str:
    """How to say which control Enter would activate, in one clause."""
    name = normalise_name((target.control or {}).get("name"))
    if target.kind == activation_module.FROM_FOCUS:
        return f"the focused push button {name!r}"
    if target.kind == activation_module.FROM_FOCUS_TEXT:
        return f"the focused text control {name!r}"
    if target.kind == activation_module.FROM_DIALOG_DEFAULT:
        return f"the dialog's default button {name!r}"
    return "the control it reaches"


def _judge_focus(pressed: str, focused: Optional[Mapping[str, Any]], *,
                 window_title: str, dialog_text: str, source: str, operation: str,
                 note: str = "") -> GuiTarget:
    """The key acts on the focused control: judge that control."""
    target = classify(focused, window_title=window_title, dialog_text=dialog_text,
                      source=source, operation=operation)
    if not target.identified:
        return GuiTarget(identified=False, destructive=True, kind=target.kind,
                         reason=(f"{pressed} acts on whatever has the focus, and the "
                                 f"focused control could not be identified"
                                 + (f" ({note})" if note else "")),
                         source=source, dialog=str(window_title or ""), control="")
    # The key inherits the focused control's kind, so Enter on a Save button is
    # recorded as the safe control it is rather than as an unclassified key.
    reason = (f"{pressed} would activate {target.name!r}: {target.reason}"
              if target.name else
              f"{pressed} would act on the focused control: {target.reason}")
    if note:
        reason = f"{reason} ({note})"
    return GuiTarget(identified=True, destructive=target.destructive, kind=target.kind,
                     reason=reason, source=target.source, role=target.role,
                     name=target.name, automation_id=target.automation_id,
                     dialog=target.dialog, control=_strip_context(target.control))


#: How long a selection made by Ctrl+A stays relevant. Short on purpose: a selection
#: the owner made two minutes ago is not the selection Delete would remove now, and a
#: stale one is worse than none.
SEQUENCE_TTL_S = 120.0

#: Keys that expand the selection to everything. Ctrl+A is the one every toolkit has.
SELECT_ALL_KEYS: Tuple[str, ...] = ("a",)

#: Keys that move the caret or the highlight. They do not clear the state - a
#: navigation key after a select-all usually collapses the selection, but "usually" is
#: not "always", so the state is kept and marked navigated: Delete still asks, and the
#: reason says the selection is no longer known rather than claiming it is everything.
NAVIGATION_KEYS: Tuple[str, ...] = (
    "up", "down", "left", "right", "home", "end", "pageup", "pagedown", "pgup",
    "pgdn", "tab", "escape", "esc",
)


@dataclass(frozen=True)
class KeyState:
    """What the last keystrokes did, so a sequence can be judged as a sequence.

    Held by the facade, not by this module: the judgement is a function, the memory
    of what happened is the caller's. It is bounded by a window, a process, a window
    class, a control, a context digest and a lifetime, and every one of those is
    checked before it is believed - a state that survives a window or process change
    is worse than no state at all, because it says "everything is selected" about a
    place where nothing was ever selected.
    """

    window: int = 0
    process: str = ""
    window_class: str = ""
    control: str = ""
    context: str = ""
    selection_expanded: bool = False
    navigated: bool = False
    at: float = 0.0
    last_key: str = ""

    def live(self, *, window: int, control: str, context: str, now: float,
             process: str = "", window_class: str = "",
             ttl_s: float = SEQUENCE_TTL_S) -> bool:
        """Is this state about the same window, process, control and context, and recent?"""
        if not self.selection_expanded:
            return False
        if int(window) != int(self.window or 0):
            return False
        if str(process or "").casefold() != str(self.process or "").casefold():
            return False
        if str(window_class or "").casefold() != str(self.window_class or "").casefold():
            return False
        if str(control) != str(self.control or ""):
            return False
        if str(context) != str(self.context or ""):
            return False
        return (float(now) - float(self.at or 0.0)) <= float(ttl_s)

    def as_dict(self) -> Dict[str, Any]:
        return {"window": self.window, "process": self.process,
                "window_class": self.window_class, "control": self.control,
                "context": self.context,
                "selection_expanded": self.selection_expanded,
                "navigated": self.navigated, "at": self.at, "last_key": self.last_key}


def is_select_all(key: Any, modifiers: Sequence[Any] = ()) -> bool:
    """Ctrl+A, in the spellings a caller might send."""
    pressed = normalise_name(key)
    held = {normalise_name(item) for item in modifiers or ()}
    return pressed in SELECT_ALL_KEYS and "ctrl" in held


def next_key_state(previous: Optional[KeyState], key: Any, modifiers: Sequence[Any] = (), *,
                   window: int, control: str, context: str, now: float,
                   process: str = "", window_class: str = "") -> KeyState:
    """The state after one key, or a fresh one when the context has moved on."""
    pressed = normalise_name(key)
    held = tuple(normalise_name(item) for item in modifiers or ())
    base = previous if previous is not None else KeyState()
    same_place = (int(base.window or 0) == int(window) and
                  str(base.control or "") == str(control) and
                  str(base.context or "") == str(context) and
                  str(base.process or "").casefold() == str(process or "").casefold() and
                  str(base.window_class or "").casefold() ==
                  str(window_class or "").casefold())
    expanded = base.selection_expanded if same_place else False
    navigated = base.navigated if same_place else False
    at = base.at if same_place else 0.0
    if is_select_all(key, modifiers):
        expanded, navigated, at = True, False, float(now)
    elif expanded and pressed in NAVIGATION_KEYS:
        navigated = True
    return KeyState(window=int(window), process=str(process or ""),
                    window_class=str(window_class or ""), control=str(control),
                    context=str(context), selection_expanded=bool(expanded),
                    navigated=bool(navigated), at=float(at),
                    last_key="+".join(list(held) + [pressed]) if held else pressed)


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
            role = str(node.get("role") or "").strip().casefold()
            if width > 0 and height > 0 and left <= int(x) < left + width \
                    and top <= int(y) < top + height:
                candidate = dict(node)
                # The nearest window is the context, so a window deeper in the chain
                # replaces the one above it. Keeping the first label made a click in a
                # nested confirmation carry the application's title, and the button that
                # said yes to "Delete project?" was graded an ordinary OK.
                label = _window_label(node, dialog) or str(node.get("dialog") or "")
                if label:
                    candidate["dialog"] = label
                chain.append(candidate)
                walk(node.get("children") or (), label)

    walk(list(nodes or ()))
    return chain


def _delete_key(pressed: str, *, focused: Optional[Mapping[str, Any]],
                window_title: str, dialog_text: str, source: str,
                operation: str, selection_expanded: bool = False,
                navigated: bool = False) -> GuiTarget:
    """The Delete key, judged by what has the focus and what is selected.

    Delete is two different keys. In a text field it removes the character after the
    caret and is ordinary editing; in a list it removes what is selected, and in
    Explorer that is a file. Neither "always destructive" nor "never destructive" is
    right, so the focus decides, and where the focus cannot say, it asks.
    """
    def done(target: GuiTarget) -> GuiTarget:
        return _finish(target, operation=operation, dialog_text=dialog_text,
                       window_title=window_title,
                       selection="1" if selection_expanded else "0")

    if not focused:
        return done(GuiTarget(identified=False, destructive=True, kind=UNIDENTIFIED,
                              reason=(f"the {pressed} key would act on a selection this "
                                      "layer cannot see: the focused control could not "
                                      "be identified"),
                              source=source, dialog=str(window_title or "")))
    role = str(focused.get("role") or "").strip().casefold()
    name = normalise_name(focused.get("name"))
    automation_id = str(focused.get("automation_id") or "").strip().casefold()
    identity = control_identity(focused)
    dialog = str(focused.get("dialog") or window_title or "")
    common = dict(source=source, role=role, name=name, automation_id=automation_id,
                  dialog=dialog, control=identity)

    if role == "edit" or (role in TEXT_ROLES and not selection_expanded):
        # Ctrl+A then Delete in a text field is still text editing: it removes the
        # text, which is what the field is for. This is the case the sequence rule
        # must not break. A document area without a select-all is the same.
        note = ""
        if selection_expanded:
            note = (" (the whole text, after a select-all)"
                    if not navigated else
                    " (after a select-all and a navigation key, so the caret moved)")
        return done(GuiTarget(identified=True, destructive=False, kind=NON_INTERACTIVE,
                              reason=(f"{pressed} in {name or role!r} edits text at the "
                                      f"caret{note}"), **common))
    if role in TEXT_ROLES and selection_expanded:
        # A document area is where a canvas application draws. Without a select-all a
        # Delete there is editing; after one, what it removes is everything the
        # document holds, which may be every object on the canvas.
        after = "a select-all" if not navigated else (
            "a select-all and then a navigation key, so the selection is no longer "
            "known")
        return done(GuiTarget(identified=True, destructive=True,
                              kind=IDENTIFIED_DESTRUCTIVE,
                              reason=(f"{pressed} after {after} in a {role}, which "
                                      "selects everything it holds"), **common))

    patterns = tuple(str(item) for item in (focused.get("patterns") or ()))
    selected = bool(focused.get("selected")) or "selection_item" in patterns
    word = _contains_any(name, DESTRUCTIVE_WORDS) or _contains_any(automation_id,
                                                                   DESTRUCTIVE_WORDS)
    if word:
        return done(GuiTarget(identified=True, destructive=True,
                              kind=IDENTIFIED_DESTRUCTIVE,
                              reason=(f"{pressed} with {name or automation_id!r} focused, "
                                      f"which says {word!r}"), **common))
    if selection_expanded:
        # Something expanded the selection in this control - Ctrl+A - and the control
        # is not a text field, so what Delete removes is the selection, not a
        # character. A list, a grid, a tree: the selection is objects.
        after = "a select-all" if not navigated else (
            "a select-all and then a navigation key, so what is selected is no "
            "longer known")
        return done(GuiTarget(identified=True, destructive=True,
                              kind=IDENTIFIED_DESTRUCTIVE,
                              reason=(f"{pressed} after {after} in "
                                      f"{name or role or 'this control'}, which selects "
                                      "everything the control holds"), **common))
    if role in SELECTION_ROLES or selected:
        return done(GuiTarget(identified=True, destructive=True,
                              kind=IDENTIFIED_DESTRUCTIVE,
                              reason=(f"{pressed} would remove what is selected in "
                                      f"{name or role!r}"), **common))
    # A focused control that is neither a text field nor a selection: nothing here
    # says whether Delete edits or removes, and the honest answer to that is a
    # question rather than a guess in either direction.
    return done(GuiTarget(identified=False, destructive=True, kind=UNIDENTIFIED,
                          reason=(f"{pressed} with {name or role or 'a control'} focused: "
                                  "whether it edits or removes cannot be told from what "
                                  "the control reports"),
                          **common))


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


def _walk_nodes(nodes: Any) -> Any:
    for node in nodes or ():
        yield node
        yield from _walk_nodes(node.get("children") or ())


def _window_label(node: Mapping[str, Any], inherited: str = "") -> str:
    """The title the context comes from: this node's if it is a window, else inherited.

    The nearest enclosing window is the one that says what a control is for. An
    application window called "Project Manager" can hold a dialog called "Delete
    project? This cannot be undone.", and the button inside that dialog means what the
    dialog says, not what the application is called. Keeping the outermost title graded
    a destructive confirmation ordinary, which is the one mistake this module exists to
    prevent.
    """
    if str(node.get("role") or "").strip().casefold() == "window":
        return str(node.get("name") or "").strip() or inherited
    return inherited


def _nearest_window(chain: Sequence[Mapping[str, Any]]) -> str:
    """The nearest window title along a root-to-leaf chain."""
    label = ""
    for node in chain or ():
        label = _window_label(node, label)
    return label


def buttons_with_dialog(nodes: Sequence[Mapping[str, Any]],
                        window_title: str = "") -> list:
    """Every button in the tree, each carrying the title of the dialog it sits in.

    A button called OK is harmless in a settings dialog and destructive in "Delete
    project?". The focused element gets that context from :func:`focused_element`; a
    button the layer names for another reason - the default, or the IDOK fallback - needs
    it too, or the classification judges the caption alone and calls a destructive
    confirmation ordinary.

    ``window_title`` is the title of the window these nodes were read from, and it is the
    answer for a button with no enclosing window in the tree at all. That is not a
    hypothetical: ``win32.gui_tree`` appends the Win32 child list to the UI Automation
    nodes *as siblings* when the provider exposes no buttons, so the tree of a classic
    dialog arrives flat - the dialog's own node plus its buttons beside it - and a walk
    that only inherits from parents finds no dialog for any of them. A destructive dialog
    then graded its OK ordinary and Enter was sent without a question.
    """
    found: list = []
    fallback = str(window_title or "").strip()

    def walk(items: Sequence[Mapping[str, Any]], dialog: str = "") -> None:
        for node in items or ():
            label = _window_label(node, dialog)
            if str(node.get("role") or "").casefold() in ("button", "splitbutton"):
                copy = dict(node)
                if label and not copy.get("dialog"):
                    copy["dialog"] = label
                if not copy.get("dialog") and fallback:
                    copy["dialog"] = fallback
                found.append(copy)
            walk(node.get("children") or (), label)

    walk(list(nodes or ()))
    return found


def focused_element(nodes: Sequence[Mapping[str, Any]]) -> Optional[Dict[str, Any]]:
    """The node that has the focus, carrying the title of the window it sits in.

    The dialog a control sits in is part of what an approval covers, and for a key it
    is the only context there is: Enter activates the focus, and whether that is safe
    depends on the dialog the focused control belongs to.
    """
    def walk(items: Sequence[Mapping[str, Any]], dialog: str = "") -> Optional[Dict[str, Any]]:
        for node in items or ():
            label = _window_label(node, dialog)
            if node.get("focused"):
                found = dict(node)
                if label:
                    found["dialog"] = label
                return found
            deeper = walk(node.get("children") or (), label)
            if deeper:
                return deeper
        return None

    return walk(list(nodes or ()))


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
