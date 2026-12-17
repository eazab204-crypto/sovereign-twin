"""Native browser dialogs: decide them without ever blocking the page.

Playwright freezes the page inside its ``dialog`` event until the handler calls
``accept()`` or ``dismiss()``. That makes the handler the one place in the
browser code that must never wait for a person: a handler that awaited an
approval round trip would hold the page's JavaScript hostage for as long as the
round trip took, and a page that is frozen cannot be read, clicked or even
closed cleanly.

So the split is:

* the **default** is always safe and immediate - an alert is accepted (it only
  says something), a confirm and a prompt are dismissed, and a ``beforeunload``
  is dismissed so the page stays put and nothing unsaved is thrown away;
* anything a person should decide is **flagged**, not waited on: the event says
  ``requires_approval`` and the planner can arm a one-shot decision with
  :meth:`DialogController.arm` and retry the action that raised the dialog.

``message`` and ``default_value`` are redacted before they are stored, because a
dialog can quote what a page knows - an email address, a code - back at us.
"""

from __future__ import annotations

import re
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Deque, Dict, List, Optional, Tuple

from core.browser.policy import looks_destructive
from core.secrets import SecretRedactor

#: Words that make a prompt's answer a secret. A prompt asking for one of these
#: is never auto-answered, and an answer typed into one is never stored.
SENSITIVE_WORDS = re.compile(
    r"\b(pass(word|code|phrase)?|otp|one[- ]?time|2fa|mfa|pin|cvv|cvc|secret|token|api[- ]?key)\b",
    re.IGNORECASE,
)

#: What each dialog type does when nothing has been armed for it.
SAFE_DEFAULTS = {
    "alert": "accept",
    "confirm": "dismiss",
    "prompt": "dismiss",
    "beforeunload": "dismiss",
}


def looks_sensitive(text: str) -> bool:
    """Whether a dialog is asking for something that must not be echoed."""
    return bool(SENSITIVE_WORDS.search(str(text or "")))


@dataclass(frozen=True)
class DialogPrompt:
    """What the browser is asking, before anyone has decided."""

    dialog_type: str
    message: str
    default_value: str = ""
    url: str = ""


@dataclass(frozen=True)
class DialogDecision:
    """A one-shot answer armed for the next dialog that matches it."""

    action: str = "dismiss"
    prompt_text: Optional[str] = None
    one_shot: bool = True
    dialog_type: Optional[str] = None
    message_contains: Optional[str] = None
    approved: bool = False


@dataclass(frozen=True)
class DialogEvent:
    """One dialog that was handled, and how."""

    dialog_id: str
    dialog_type: str
    message: str
    default_value: str
    url: str
    domain: str
    at: float
    decision: str
    auto_handled: bool
    destructive_match: Optional[str] = None
    sensitive_match: bool = False
    requires_approval: bool = False
    #: A number that only ever goes up. The ring buffer is bounded, so a length
    #: stops growing once it is full and "everything after N" silently becomes
    #: nothing; a caller that needs "what happened during this action" uses this.
    sequence: int = 0

    def as_dict(self) -> Dict[str, Any]:
        return {
            "dialog_id": self.dialog_id,
            "dialog_type": self.dialog_type,
            "message": self.message,
            "url": self.url,
            "domain": self.domain,
            "decision": self.decision,
            "auto_handled": self.auto_handled,
            "destructive_match": self.destructive_match,
            "sensitive_match": self.sensitive_match,
            "requires_approval": self.requires_approval,
        }

    def alert_line(self) -> str:
        """One line for the observation, in the same shape as a DOM alert."""
        return (
            f"[native-dialog:{self.dialog_type}:{self.decision}] {self.message or '(no message)'}"
        )


class DialogController:
    """Answers native dialogs immediately, and records every one of them."""

    def __init__(
        self,
        redactor: Optional[SecretRedactor] = None,
        *,
        clock: Any = None,
        max_events: int = 25,
    ) -> None:
        self.redactor = redactor
        self.clock = clock or time.time
        self._events: Deque[DialogEvent] = deque(maxlen=int(max_events))
        self._armed: List[DialogDecision] = []
        self._sequence = 0

    # ---------------------------------------------------------------- arming
    def arm(self, decision: DialogDecision) -> None:
        """Queue one decision for the next matching dialog."""
        self._armed.append(decision)

    def pending(self) -> int:
        return len(self._armed)

    # --------------------------------------------------------------- records
    def sequence(self) -> int:
        """The number of dialogs handled so far. It never goes down, even when
        the ring buffer starts dropping the oldest event."""
        return self._sequence

    def since(self, sequence: int) -> List[DialogEvent]:
        """Every event handled after ``sequence``, oldest first."""
        return [event for event in self._events if event.sequence > int(sequence)]

    def recent(self, clear: bool = False) -> List[DialogEvent]:
        events = list(self._events)
        if clear:
            self._events.clear()
        return events

    # -------------------------------------------------------------- handling
    def _take_armed(self, prompt: DialogPrompt) -> Optional[DialogDecision]:
        for index, decision in enumerate(self._armed):
            if decision.dialog_type and decision.dialog_type != prompt.dialog_type:
                continue
            if decision.message_contains and decision.message_contains not in prompt.message:
                continue
            if decision.one_shot:
                del self._armed[index]
            return decision
        return None

    def _redact(self, text: str) -> str:
        value = str(text or "")
        if self.redactor is None or not value:
            return value
        return self.redactor.redact(value)

    async def handle(self, prompt: DialogPrompt) -> Tuple[str, Optional[str]]:
        """Decide one dialog now, record it, and return ``(action, text)``."""
        dialog_type = str(prompt.dialog_type or "alert").lower()
        armed = self._take_armed(prompt)
        destructive = looks_destructive(prompt.message)
        sensitive = looks_sensitive(prompt.message)
        if armed is not None:
            action = str(armed.action or "dismiss").lower()
            text = armed.prompt_text if action == "accept" else None
            auto = False
        else:
            action = SAFE_DEFAULTS.get(dialog_type, "dismiss")
            text = None
            auto = True
        requires_approval = bool(
            dialog_type == "beforeunload"
            or (action == "accept" and (destructive or sensitive or dialog_type in ("confirm", "prompt")))
        )
        if auto:
            # A default dismissal of a destructive confirm, or of a prompt that
            # asked for a secret, is still the safe answer; what matters is that
            # the event says a person may want to see it before it is accepted.
            requires_approval = requires_approval or bool(
                (destructive or sensitive) and dialog_type in ("confirm", "prompt")
            )
        self._sequence += 1
        event = DialogEvent(
            dialog_id=uuid.uuid4().hex,
            dialog_type=dialog_type,
            message=self._redact(prompt.message),
            default_value=self._redact(prompt.default_value) if not sensitive else "",
            url=str(prompt.url or ""),
            domain=_host(prompt.url),
            at=float(self.clock()),
            decision=action,
            auto_handled=auto,
            destructive_match=destructive,
            sensitive_match=sensitive,
            requires_approval=requires_approval,
            sequence=self._sequence,
        )
        self._events.append(event)
        return action, text


def _host(url: str) -> str:
    from urllib.parse import urlsplit

    try:
        return (urlsplit(str(url or "")).hostname or "").lower()
    except ValueError:
        return ""
