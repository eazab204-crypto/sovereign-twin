"""Per-site memory: encrypted cookies, and data-only interaction hints.

Two rules shape this module. Cookies are secrets, so they are encrypted with the
vault's envelope and never written in the clear; and a stored hint is data, never
authority, so nothing here can mint an approval, carry a password, or hold code.
"""

from __future__ import annotations

import json
import math
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.secrets import SecretRedactor
from core.vault import decrypt_document, encrypt_document

SCHEMA_VERSION = 1
BUSY_TIMEOUT_MS = 5000

#: What a template may hold. Anything else is refused, so a hint cannot smuggle
#: an approval token, a credential, or code into the next visit.
TEMPLATE_KEYS = frozenset({"pagination_selector", "cookie_hint", "schema_ref"})
MAX_TEMPLATE_BYTES = 4096
MAX_SELECTOR_CHARS = 200
DEMOTE_AFTER = 3


class SiteMemoryError(RuntimeError):
    """Site memory refused: no key, a bad record, or a blocked host."""


class SiteMemory:
    """A small SQLite store, one row per exact host."""

    def __init__(self, path: Any, master_key: Optional[str] = None, *,
                 clock: Any = time.time, ttl_s: Optional[float] = None,
                 redactor: Optional[SecretRedactor] = None) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.master_key = master_key
        self.clock = clock
        if ttl_s is not None:
            if (isinstance(ttl_s, bool) or not isinstance(ttl_s, (int, float))
                    or not math.isfinite(float(ttl_s)) or ttl_s < 0):
                raise SiteMemoryError("ttl_s has to be a number of seconds, not a boolean or a negative")
        self.ttl_s = ttl_s
        self.redactor = redactor
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(self.path), timeout=BUSY_TIMEOUT_MS / 1000.0,
                                   check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS cookies (host TEXT PRIMARY KEY, envelope TEXT NOT NULL,"
            " saved_at REAL NOT NULL)"
        )
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS templates (host TEXT PRIMARY KEY, data TEXT NOT NULL,"
            " successes INTEGER NOT NULL DEFAULT 0, failures INTEGER NOT NULL DEFAULT 0,"
            " quarantined INTEGER NOT NULL DEFAULT 0, updated_at REAL NOT NULL)"
        )
        row = self._db.execute(
            "SELECT value FROM meta WHERE key = 'schema_version'"
        ).fetchone()
        if row is None:
            self._db.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )
            self._db.commit()
        elif str(row[0]) != str(SCHEMA_VERSION):
            # A file written by another version is refused rather than read with
            # the wrong rules: the schema is what says which columns mean what.
            self._db.close()
            raise SiteMemoryError(
                f"site memory at {self.path} is schema {row[0]}, this build is {SCHEMA_VERSION}"
            )

    # ------------------------------------------------------------- helpers
    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _key(self, host: str) -> str:
        """The exact host, normalised. No suffix matching, ever."""
        value = str(host or "").strip().lower().rstrip(".")
        if not value:
            raise SiteMemoryError("a site record needs a host")
        return value

    def _require_key(self) -> str:
        if not self.master_key:
            # There is no plaintext fallback: without a key nothing is stored.
            raise SiteMemoryError("site memory has no encryption key, so cookies are refused")
        return str(self.master_key)

    def _expired(self, saved_at: float) -> bool:
        return bool(self.ttl_s) and (self.clock() - float(saved_at)) > float(self.ttl_s)

    # ------------------------------------------------------------- cookies
    def save_cookies(self, host: str, cookies: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Encrypt the cookies that belong to this exact host."""
        key = self._key(host)
        master = self._require_key()
        now = float(self.clock())
        kept: List[Dict[str, Any]] = []
        for cookie in cookies or []:
            domain = str(cookie.get("domain") or "").lstrip(".").lower()
            if domain and domain != key:
                # A cookie for another host never lands in this host's record.
                continue
            expires = cookie.get("expires")
            if isinstance(expires, bool):
                # A bool is not a timestamp.
                expires = None
            if isinstance(expires, (int, float)) and 0 < float(expires) < now:
                continue
            kept.append({
                "name": str(cookie.get("name") or ""),
                "value": str(cookie.get("value") or ""),
                "domain": domain or key,
                "path": str(cookie.get("path") or "/"),
                "secure": bool(cookie.get("secure")),
                "expires": expires,
            })
        envelope = encrypt_document({"host": key, "saved_at": now, "cookies": kept}, master)
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO cookies (host, envelope, saved_at) VALUES (?, ?, ?)",
                (key, json.dumps(envelope), now),
            )
            self._db.commit()
        if self.redactor is not None:
            for cookie in kept:
                self.redactor.add(cookie["value"], name=f"cookie:{cookie['name']}")
        return {"host": key, "cookies": len(kept), "encrypted": True}

    def load_cookies(self, host: str, *, guardrail: Any = None) -> List[Dict[str, Any]]:
        """Decrypt this host's cookies, dropping anything stale or out of scope."""
        key = self._key(host)
        if guardrail is not None:
            # A host the guard refuses gets nothing back, and that is a refusal
            # rather than an empty list: the caller must not think it is clean.
            guardrail.check(f"https://{key}/", resolve=True)
        master = self._require_key()
        with self._lock:
            row = self._db.execute(
                "SELECT envelope, saved_at FROM cookies WHERE host = ?", (key,)
            ).fetchone()
        if row is None:
            return []
        if self._expired(row[1]):
            self.purge_cookies(key)
            return []
        payload = decrypt_document(
            json.loads(row[0]), master, label="site memory", target=f"the cookies for {key}"
        )
        now = float(self.clock())
        kept = []
        for cookie in payload.get("cookies") or []:
            expires = cookie.get("expires")
            if isinstance(expires, bool):
                expires = None
            if isinstance(expires, (int, float)) and 0 < float(expires) < now:
                continue
            if str(cookie.get("domain") or "").lstrip(".").lower() != key:
                continue
            kept.append(cookie)
            if self.redactor is not None:
                # A value that comes back out is a value that can leak into a log
                # or an error later, so it is registered the moment it is read.
                self.redactor.add(str(cookie.get("value") or ""), name=f"cookie:{cookie.get('name')}")
        return kept

    def purge_cookies(self, host: str) -> bool:
        with self._lock:
            cursor = self._db.execute("DELETE FROM cookies WHERE host = ?", (self._key(host),))
            self._db.commit()
        return cursor.rowcount > 0

    # ----------------------------------------------------------- templates
    def _validate_template(self, data: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(data, dict):
            raise SiteMemoryError("a template has to be an object")
        clean: Dict[str, Any] = {}
        for key, value in data.items():
            if key not in TEMPLATE_KEYS:
                # approval_token, password, script and anything else land here.
                raise SiteMemoryError(f"{key!r} is not a template field")
            if not isinstance(value, str):
                raise SiteMemoryError(f"{key} has to be a string")
            if len(value) > MAX_SELECTOR_CHARS:
                raise SiteMemoryError(f"{key} is capped at {MAX_SELECTOR_CHARS} characters")
            lowered = value.strip().lower()
            if lowered.startswith("javascript:") or "javascript:" in lowered:
                raise SiteMemoryError(f"{key} may not hold a javascript: URL")
            clean[key] = value.strip()
        encoded = json.dumps(clean, ensure_ascii=False)
        if len(encoded.encode("utf-8")) > MAX_TEMPLATE_BYTES:
            raise SiteMemoryError("a template is capped at 4 KB")
        return clean

    def put_template(self, host: str, data: Dict[str, Any], *,
                     reset_quarantine: bool = False) -> Dict[str, Any]:
        """Merge one hint into what this host already has.

        Replacing the whole record lost the other hints and, worse, cleared a
        quarantine: a banner outcome would silently un-quarantine a pagination
        selector that had failed three times. Only ``reset_quarantine`` does that,
        and it has to be asked for.
        """
        key = self._key(host)
        clean = self._validate_template(data)
        with self._lock:
            row = self._db.execute(
                "SELECT data, successes, failures, quarantined FROM templates WHERE host = ?",
                (key,),
            ).fetchone()
            merged = dict(clean)
            successes, failures, quarantined = 0, 0, 0
            if row is not None:
                try:
                    merged = {**json.loads(row[0]), **clean}
                except (TypeError, ValueError):
                    merged = dict(clean)
                successes, failures, quarantined = int(row[1]), int(row[2]), int(row[3])
                if reset_quarantine:
                    successes, failures, quarantined = 0, 0, 0
            self._db.execute(
                "INSERT INTO templates (host, data, successes, failures, quarantined, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(host) DO UPDATE SET data = excluded.data, updated_at = excluded.updated_at,"
                " successes = excluded.successes, failures = excluded.failures,"
                " quarantined = excluded.quarantined",
                (key, json.dumps(merged, ensure_ascii=False), successes, failures, quarantined,
                 float(self.clock())),
            )
            self._db.commit()
        return {"host": key, "fields": sorted(merged)}

    def get_template(self, host: str) -> Optional[Dict[str, Any]]:
        key = self._key(host)
        with self._lock:
            row = self._db.execute(
                "SELECT data, failures, quarantined, updated_at FROM templates WHERE host = ?",
                (key,),
            ).fetchone()
        if row is None:
            return None
        if row[2] or self._expired(row[3]):
            return None
        return json.loads(row[0])

    def record_template_result(self, host: str, *, ok: bool) -> Dict[str, Any]:
        key = self._key(host)
        with self._lock:
            row = self._db.execute(
                "SELECT failures, quarantined FROM templates WHERE host = ?", (key,)
            ).fetchone()
            if row is None:
                return {"host": key, "recorded": False}
            failures = 0 if ok else int(row[0]) + 1
            # A quarantine survives a success. ``put_template``'s own docstring
            # says only ``reset_quarantine=True`` lifts one, but recording a
            # success used to reset the counter and clear the flag, so any caller
            # that still held the hint could revive a selector that had already
            # failed three times. The demotion is now sticky until it is asked
            # for by name.
            quarantined = 1 if (int(row[1]) or failures >= DEMOTE_AFTER) else 0
            self._db.execute(
                "UPDATE templates SET successes = successes + ?, failures = ?, quarantined = ?,"
                " updated_at = ? WHERE host = ?",
                (1 if ok else 0, failures, quarantined, float(self.clock()), key),
            )
            self._db.commit()
        return {"host": key, "failures": failures, "quarantined": bool(quarantined)}

    def purge(self, host: str) -> Dict[str, Any]:
        key = self._key(host)
        with self._lock:
            cookies = self._db.execute("DELETE FROM cookies WHERE host = ?", (key,)).rowcount
            templates = self._db.execute("DELETE FROM templates WHERE host = ?", (key,)).rowcount
            self._db.commit()
        return {"host": key, "cookies": cookies, "templates": templates}
