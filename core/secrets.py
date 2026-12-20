"""One place that knows what a secret looks like, so nothing else leaks one.

Every value that must never reach a log line, a prompt or an observation goes
through :class:`SecretRedactor`. It works on two levels:

* **Known values.** Anything loaded from a secret-looking environment variable
  (``*_KEY``, ``*_TOKEN``, ``*_SECRET``, ``*_PASSWORD``, ``*_CREDENTIALS``,
  ``*_MASTER_KEY``) or added by hand is replaced verbatim, longest first, so a
  token cannot slip through inside a longer string.
* **Known shapes.** Provider tokens have recognisable prefixes (``ghp_``,
  ``sk-``, ``AIza``, ``xoxb-``, a Telegram bot id, a private key block). Those
  are replaced even when the value was never registered, which is what catches a
  credential pasted into a prompt from somewhere else.

The redactor never holds a copy of anything it prints: it returns
``[REDACTED]`` and keeps the original value only in memory, for matching.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any, Dict, Iterable, List, Optional, Pattern, Tuple

REDACTED = "[REDACTED]"

#: Environment variable names that always carry a secret.
SECRET_NAME_MARKERS = (
    "_KEY",
    "_TOKEN",
    "_SECRET",
    "_PASSWORD",
    "_PASSWD",
    "_CREDENTIAL",
    "_MASTER_KEY",
    "API_KEY",
    "AUTHORIZATION",
)

#: Names that match a secret marker but hold a location, not a secret. A URL or
#: a path is not worth redacting, and redacting it corrupts diagnostics.
NON_SECRET_SUFFIXES = (
    "_URL", "_URI", "_PATH", "_MODEL", "_IDS", "_ID", "_TIMEOUT", "_SECONDS",
    "_ITERATIONS", "_MB", "_LIMIT", "_BACKEND", "_NAME", "_DIR",
)

#: Token shapes worth catching even when the value was never registered.
TOKEN_PATTERNS: Tuple[Tuple[str, Pattern], ...] = (
    ("github_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}")),
    ("openai_key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}")),
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}")),
    ("google_oauth", re.compile(r"\bya29\.[0-9A-Za-z_-]{20,}")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("slack_token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}")),
    ("telegram_bot_token", re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{30,}")),
    ("private_key", re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
        re.DOTALL,
    )),
    ("bearer", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._-]{16,}")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
)

#: Values shorter than this are not treated as secrets: replacing "1" or "on"
#: would corrupt every log line without protecting anything.
MIN_SECRET_LENGTH = 6


def is_secret_name(name: str) -> bool:
    """True when a variable name says it holds a secret value.

    A name that matches a secret marker but ends in a location suffix
    (``GMAIL_TOKEN_PATH``, ``GMAIL_TOKEN_URL``) holds a place, not a secret.
    """
    upper = str(name or "").upper()
    if upper.endswith(NON_SECRET_SUFFIXES):
        return False
    return any(marker in upper for marker in SECRET_NAME_MARKERS)


class SecretRedactor:
    """Replace known secret values and recognisable token shapes."""

    def __init__(self, values: Optional[Dict[str, str]] = None, min_length: int = MIN_SECRET_LENGTH) -> None:
        self._values: Dict[str, str] = {}
        self.min_length = int(min_length)
        for name, value in (values or {}).items():
            self.add(value, name=name)

    # ------------------------------------------------------------- building
    @classmethod
    def from_environment(cls, environ: Optional[Dict[str, str]] = None, **kwargs: Any) -> "SecretRedactor":
        """Collect every secret-looking variable from the environment."""
        source = os.environ if environ is None else environ
        values = {
            name: value
            for name, value in source.items()
            if is_secret_name(name) and isinstance(value, str) and value.strip()
        }
        return cls(values, **kwargs)

    @classmethod
    def from_settings(cls, settings: Any, **kwargs: Any) -> "SecretRedactor":
        """Collect the secret fields the Settings object actually holds."""
        values: Dict[str, str] = {}
        for name in dir(settings):
            if name.startswith("_") or not is_secret_name(name):
                continue
            try:
                value = getattr(settings, name)
            except Exception:  # noqa: BLE001 - a property may refuse to load
                continue
            if isinstance(value, str) and value.strip():
                values[name.upper()] = value
        return cls(values, **kwargs)

    def add(self, value: Any, name: str = "secret") -> bool:
        """Register one value. Returns False for empty or too-short values."""
        text = str(value or "")
        if len(text) < self.min_length:
            return False
        self._values[text] = str(name or "secret")
        return True

    def add_many(self, values: Iterable[Any]) -> int:
        return sum(1 for value in values if self.add(value))

    def add_from_environment(self, environ: Optional[Dict[str, str]] = None) -> int:
        """Register every secret-looking variable, including ones Settings does not model.

        ``from_settings`` only sees the fields the settings object knows about,
        and the console also registers a fixed list of variable names. A secret
        added to .env under a name neither of those lists has would otherwise
        never be redacted, which is exactly the case a browser session creates.
        """
        source = os.environ if environ is None else environ
        added = 0
        for name, value in source.items():
            if is_secret_name(name) and isinstance(value, str):
                # The name is kept so a redacted log line still says which
                # variable it was, without saying what it held.
                if self.add(value, name=name):
                    added += 1
        return added

    @property
    def count(self) -> int:
        """How many values are registered. Never the values themselves."""
        return len(self._values)

    def names(self) -> List[str]:
        """The names of the registered values, sorted. Never the values."""
        return sorted(set(self._values.values()))

    # ------------------------------------------------------------- redacting
    def redact(self, text: Any) -> str:
        """Replace every known value and every token shape with ``[REDACTED]``."""
        if text is None:
            return ""
        result = str(text)
        for value in sorted(self._values, key=len, reverse=True):
            if value and value in result:
                result = result.replace(value, REDACTED)
        for _name, pattern in TOKEN_PATTERNS:
            result = pattern.sub(REDACTED, result)
        return result

    def redact_obj(self, value: Any) -> Any:
        """Deep-redact strings inside dicts, lists and tuples."""
        if isinstance(value, str):
            return self.redact(value)
        if isinstance(value, dict):
            return {self.redact(k): self.redact_obj(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            redacted = [self.redact_obj(item) for item in value]
            return type(value)(redacted) if isinstance(value, tuple) else redacted
        return value

    def contains_secret(self, text: Any) -> bool:
        """True when anything in ``text`` would have been redacted."""
        return self.redact(text) != str(text or "")

    # ------------------------------------------------------------- logging
    def install_logging_filter(self, logger: Optional[logging.Logger] = None) -> "RedactingFilter":
        """Attach a filter that redacts every record on this logger's handlers.

        With no argument the root logger is covered, which is what boot uses so
        that a library logging a header cannot print a token.
        """
        target = logger or logging.getLogger()
        filter_ = RedactingFilter(self)
        for handler in target.handlers or []:
            handler.addFilter(filter_)
        # The logger itself, once: a logger with no handler still passes records
        # to its parent, and a filter on the logger covers that path too.
        target.addFilter(filter_)
        # A handler attached after this call is covered by neither of those, and
        # that is the usual shape of the leak: the library that adds its file
        # handler at import time is imported later. Redacting at the record means
        # every handler, present or future, is handed a record with no secret in
        # it, whatever logger it came through.
        global _RECORD_FACTORY_INSTALLED
        if filter_ not in _RECORD_FILTERS:
            # Every redactor that installs a filter is remembered, not only the
            # first: a second vault or a second redactor must redact its own
            # secrets in records that a handler attached later receives.
            _RECORD_FILTERS.append(filter_)
        if not _RECORD_FACTORY_INSTALLED:
            previous = logging.getLogRecordFactory()

            def redacting_factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
                record = previous(*args, **kwargs)
                for installed in _RECORD_FILTERS:
                    installed.filter(record)
                return record

            logging.setLogRecordFactory(redacting_factory)
            _RECORD_FACTORY_INSTALLED = True
        return filter_


#: The filters the record factory applies, in the order they were installed.
_RECORD_FILTERS: list = []

#: Whether the record factory has been wrapped. Wrapping it twice would redact
#: every record twice, which is harmless but says the caller expected otherwise.
_RECORD_FACTORY_INSTALLED = False


class RedactingFilter(logging.Filter):
    """A logging filter that redacts the message and its arguments."""

    def __init__(self, redactor: SecretRedactor) -> None:
        super().__init__()
        self.redactor = redactor

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            if isinstance(record.msg, str):
                record.msg = self.redactor.redact(record.msg)
            if record.args:
                record.args = self.redactor.redact_obj(record.args)
        except Exception:  # noqa: BLE001 - logging must never raise
            record.msg = "[REDACTED: log record could not be inspected]"
            record.args = ()
        return True
