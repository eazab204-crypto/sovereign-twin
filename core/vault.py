"""An encrypted vault for the credentials the agent needs at run time.

One file, encrypted as a whole with AES-256-GCM, keyed from a master key in the
environment through PBKDF2-HMAC-SHA256 with a random per-file salt. AES-GCM is
authenticated: a wrong master key or a single flipped bit is a clean
``InvalidTag`` failure, never a half-decrypted value.

The file is written atomically (temp file in the same directory, fsync, then
``os.replace``) and carries mode ``0600``. There is no plaintext on disk at any
point, including during a write.

Reading a value is gated: :meth:`EncryptedCredentialVault.get` refuses unless an
approval gate approves the request, and the default gate denies everything. The
CLI passes an allow-all gate because the person at the keyboard *is* the
approver; the agent path passes a real gate.
"""

from __future__ import annotations

import base64
import json
import os
import secrets as _secrets
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from core.approval import ApprovalGate, default_gate
from core.secrets import SecretRedactor

VAULT_VERSION = 1
KDF_NAME = "pbkdf2-hmac-sha256"
KDF_ITERATIONS = 600_000
SALT_BYTES = 16
NONCE_BYTES = 12
KEY_BYTES = 32
FILE_MODE = 0o600


class VaultError(RuntimeError):
    """The vault cannot be used: missing key, bad file, wrong password."""


class VaultLocked(VaultError):
    """No master key is available, so the vault cannot be opened."""


class VaultCorrupt(VaultError):
    """The file is not a vault, or it failed authentication."""


@dataclass
class VaultEntry:
    """One stored credential. The value itself never appears in ``repr``."""

    name: str
    value: str = field(repr=False)
    created_at: float = 0.0
    updated_at: float = 0.0
    source: str = "manual"
    note: str = ""

    def public(self) -> Dict[str, Any]:
        """Everything except the value: safe to log, print or hand to a model.

        Not even the length: a length narrows a search space, and it is the kind
        of detail that ends up pasted into a bug report.
        """
        return {
            "name": self.name,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "source": self.source,
            "note": self.note,
            "has_value": bool(self.value),
        }


def generate_master_key() -> str:
    """A fresh 32-byte URL-safe base64 master key."""
    return base64.urlsafe_b64encode(_secrets.token_bytes(KEY_BYTES)).decode("ascii")


def derive_key(master_key: str, salt: bytes, iterations: int = KDF_ITERATIONS) -> bytes:
    """PBKDF2-HMAC-SHA256 over the master key, with the stored salt."""
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(), length=KEY_BYTES, salt=salt, iterations=iterations
    )
    return kdf.derive(str(master_key).encode("utf-8"))


def encrypt_document(
    payload: Dict[str, Any],
    master_key: str,
    iterations: int = KDF_ITERATIONS,
    salt: Optional[bytes] = None,
) -> Dict[str, Any]:
    """Encrypt any JSON document into the vault envelope.

    The vault file, an export and the browser's session state all use this, so
    there is one implementation of the crypto to get right and one place to
    change it.
    """
    if not master_key:
        raise VaultLocked("vault: no master key, so nothing can be encrypted")
    salt = salt or _secrets.token_bytes(SALT_BYTES)
    key = derive_key(master_key, salt, iterations)
    nonce = _secrets.token_bytes(NONCE_BYTES)
    plaintext = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, None)
    return {
        "version": VAULT_VERSION,
        "kdf": KDF_NAME,
        "iterations": int(iterations),
        "salt": base64.b64encode(salt).decode("ascii"),
        "cipher": "AES-256-GCM",
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
    }


def decrypt_document(
    envelope: Dict[str, Any],
    master_key: str,
    iterations: int = KDF_ITERATIONS,
    *,
    label: str = "vault",
    target: str = "the file",
) -> Dict[str, Any]:
    """Decrypt a vault envelope. Every failure is one clean failure."""
    if not master_key:
        raise VaultLocked(f"{label}: no master key, so {target} cannot be opened")
    try:
        salt = base64.b64decode(envelope["salt"])
        nonce = base64.b64decode(envelope["nonce"])
        ciphertext = base64.b64decode(envelope["ciphertext"])
        rounds = int(envelope.get("iterations") or iterations)
    except (KeyError, TypeError, ValueError) as exc:
        raise VaultCorrupt(f"{label}: {target} is not an encrypted document ({exc})") from exc
    if int(envelope.get("version") or 0) != VAULT_VERSION:
        raise VaultCorrupt(f"{label}: unsupported file version {envelope.get('version')!r}")
    key = derive_key(master_key, salt, rounds)
    try:
        plaintext = AESGCM(key).decrypt(nonce, ciphertext, None)
    except InvalidTag as exc:
        if label == "vault":
            # Kept word for word: the delivered Phase 4A report quotes this line.
            message = (
                "vault: cannot decrypt. Either VAULT_MASTER_KEY is wrong or the file "
                "was modified; the vault is authenticated, so it refuses rather than "
                "returning garbage."
            )
        else:
            message = (
                f"{label}: cannot decrypt. Either the key is wrong or {target} was "
                "modified; the envelope is authenticated, so it refuses rather than "
                "returning garbage."
            )
        raise VaultCorrupt(message) from exc
    try:
        return json.loads(plaintext.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise VaultCorrupt(f"{label}: the decrypted payload is not JSON ({exc})") from exc


def atomic_write_private(path: Any, data: bytes) -> Path:
    """Write bytes at mode 0600 through a temp file, fsync and rename."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        dir=str(target.parent), prefix=".vault-", suffix=".tmp", delete=False
    )
    temp_path = Path(handle.name)
    try:
        os.chmod(temp_path, FILE_MODE)
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    finally:
        handle.close()
    os.replace(temp_path, target)
    try:
        os.chmod(target, FILE_MODE)
    except OSError:
        pass
    return target


class EncryptedCredentialVault:
    """Read and write credentials in one authenticated, encrypted file."""

    def __init__(
        self,
        path: Any,
        master_key: Optional[str] = None,
        iterations: int = KDF_ITERATIONS,
        redactor: Optional[SecretRedactor] = None,
    ) -> None:
        self.path = Path(path)
        self.master_key = master_key if master_key is not None else os.getenv("VAULT_MASTER_KEY", "")
        self.iterations = int(iterations)
        self.redactor = redactor
        self._salt: Optional[bytes] = None
        self._entries: Dict[str, VaultEntry] = {}
        self._loaded = False

    # ------------------------------------------------------------- helpers
    @classmethod
    def from_settings(cls, settings: Any, **kwargs: Any) -> "EncryptedCredentialVault":
        """Open the vault the settings point at, using the env master key."""
        path = getattr(settings, "vault_path", None)
        if not path:
            raise VaultError("vault: settings.vault_path is not set")
        key = getattr(settings, "vault_master_key", "") or os.getenv("VAULT_MASTER_KEY", "")
        # Default to a redactor built from the same settings, so a caller that
        # forgets one still gets every decrypted value registered.
        redactor = kwargs.pop("redactor", None)
        if redactor is None:
            redactor = SecretRedactor.from_settings(settings)
        return cls(path, master_key=key, redactor=redactor, **kwargs)

    def require_master_key(self) -> str:
        if not self.master_key:
            raise VaultLocked(
                "vault: VAULT_MASTER_KEY is not set. Generate one with "
                "`python main.py vault init` and keep it in .env (never in git)."
            )
        return self.master_key

    def exists(self) -> bool:
        return self.path.is_file()

    def _new_salt(self) -> bytes:
        return _secrets.token_bytes(SALT_BYTES)

    def _register_with_redactor(self, name: str, value: str) -> None:
        """Teach the redactor a value that is now in memory.

        Called on every path that holds a secret, not only on put(). A vault
        opened in a new process decrypts its entries in load(), and a site
        password has no token prefix for the pattern list to catch, so without
        this the redactor would never learn a stored secret and it would reach a
        log line or a provider payload intact.
        """
        if self.redactor is not None and value:
            self.redactor.add(value, name=name)

    # ---------------------------------------------------------- encryption
    def _encrypt(self, payload: Dict[str, Any], salt: bytes) -> Dict[str, Any]:
        return encrypt_document(payload, self.require_master_key(), self.iterations, salt)

    def _decrypt(self, envelope: Dict[str, Any]) -> Dict[str, Any]:
        payload = decrypt_document(
            envelope, self.require_master_key(), self.iterations, target=str(self.path)
        )
        if not isinstance(payload, dict) or "entries" not in payload:
            raise VaultCorrupt("vault: decrypted payload has no entries")
        return payload

    # -------------------------------------------------------------- storage
    def _atomic_write(self, data: bytes) -> None:
        """Write to a temp file in the same directory, then rename over the vault."""
        atomic_write_private(self.path, data)

    def save(self) -> None:
        """Encrypt the whole vault and write it atomically."""
        self.require_master_key()
        salt = self._salt or self._new_salt()
        payload = {
            "created_at": self._created_at,
            "updated_at": time.time(),
            "entries": {
                name: {
                    "value": entry.value,
                    "created_at": entry.created_at,
                    "updated_at": entry.updated_at,
                    "source": entry.source,
                    "note": entry.note,
                }
                for name, entry in self._entries.items()
            },
        }
        envelope = self._encrypt(payload, salt)
        body = json.dumps(envelope, indent=2).encode("utf-8")
        self._atomic_write(body)
        self._salt = salt
        self._loaded = True

    def load(self, create: bool = False) -> "EncryptedCredentialVault":
        """Decrypt the vault into memory. Creates an empty one when asked."""
        self.require_master_key()
        if not self.path.is_file():
            if not create:
                raise VaultError(
                    f"vault: {self.path} does not exist. Create it with "
                    "`python main.py vault init`."
                )
            self._salt = self._new_salt()
            self._entries = {}
            self._created_at = time.time()
            self.save()
            return self
        mode = self.path.stat().st_mode & 0o777
        if mode & 0o077:
            try:
                os.chmod(self.path, FILE_MODE)
            except OSError:
                pass
        try:
            envelope = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            # A tampered or truncated file is not a Python decoding accident: it
            # is a corrupt vault, and the caller gets the vault's own error so a
            # handler can tell "wrong key" from "wrong file".
            raise VaultCorrupt(f"vault: cannot read {self.path} ({exc})") from exc
        payload = self._decrypt(envelope)
        self._salt = base64.b64decode(envelope["salt"])
        self._created_at = float(payload.get("created_at") or 0.0)
        self._entries = {}
        for name, raw in (payload.get("entries") or {}).items():
            if not isinstance(raw, dict):
                continue
            entry = VaultEntry(
                name=str(name),
                value=str(raw.get("value") or ""),
                created_at=float(raw.get("created_at") or 0.0),
                updated_at=float(raw.get("updated_at") or 0.0),
                source=str(raw.get("source") or "manual"),
                note=str(raw.get("note") or ""),
            )
            self._entries[entry.name] = entry
            self._register_with_redactor(entry.name, entry.value)
        self._loaded = True
        return self

    def ensure_loaded(self) -> None:
        if not self._loaded:
            self.load(create=False)

    # ----------------------------------------------------------------- API
    def put(self, name: str, value: str, source: str = "manual", note: str = "") -> Dict[str, Any]:
        """Store or replace one credential, then save."""
        key = str(name or "").strip()
        if not key:
            raise VaultError("vault: a credential needs a name")
        text = str(value or "")
        if not text:
            raise VaultError(f"vault: refusing to store an empty value for {key}")
        if not self._loaded:
            self.load(create=True)
        now = time.time()
        existing = self._entries.get(key)
        self._entries[key] = VaultEntry(
            name=key,
            value=text,
            created_at=existing.created_at if existing else now,
            updated_at=now,
            source=source,
            note=note,
        )
        self.save()
        self._register_with_redactor(key, text)
        return self._entries[key].public()

    def get(
        self,
        name: str,
        purpose: str = "",
        gate: Optional[ApprovalGate] = None,
        requester: str = "agent",
    ) -> str:
        """Return one value, but only if an approval gate approves it."""
        key = str(name or "").strip()
        self.ensure_loaded()
        if key not in self._entries:
            raise KeyError(f"vault: no credential named {key!r}")
        (gate or default_gate()).require(key, purpose=purpose, requester=requester)
        return self._entries[key].value

    def has(self, name: str) -> bool:
        self.ensure_loaded()
        return str(name) in self._entries

    def list_entries(self) -> List[Dict[str, Any]]:
        """Names and metadata only: never a value."""
        self.ensure_loaded()
        return [entry.public() for entry in sorted(self._entries.values(), key=lambda e: e.name)]

    def names(self) -> List[str]:
        self.ensure_loaded()
        return sorted(self._entries)

    def delete(self, name: str) -> bool:
        self.ensure_loaded()
        key = str(name)
        if key not in self._entries:
            return False
        del self._entries[key]
        self.save()
        return True

    def default_export_path(self) -> Path:
        """Where a backup goes when the caller does not name a file."""
        stamp = time.strftime("%Y%m%d-%H%M%S")
        return self.path.with_name(f"{self.path.name}-export-{stamp}.vault")

    def export(self, path: Optional[Any] = None) -> Dict[str, Any]:
        """Write an encrypted backup that the same master key can restore.

        The backup is the same envelope as the vault itself: AES-256-GCM under a
        key derived from VAULT_MASTER_KEY, with its own random salt and nonce.
        Nothing unencrypted is ever written, and the file is mode 0600.

        Returns metadata only: the path, the entry count and the names.
        """
        self.ensure_loaded()
        self.require_master_key()
        target = Path(path) if path is not None else self.default_export_path()
        # The caller names the path - taking a backup somewhere else is the point
        # of the command - but two targets are refused: the vault file itself, so
        # an export can never overwrite the vault it is exporting, and a path
        # reached through a symlinked directory, so the path that was checked is
        # the path that gets written. The default export sits beside the vault by
        # design, which is why the bound is the vault file and not its directory.
        if target.parent.is_symlink():
            raise VaultError(
                f"refusing to export through the symlinked directory {target.parent}: "
                "the path that was checked would not be the path that is written")
        resolved = target.resolve()
        if resolved == self.path.resolve():
            raise VaultError(
                f"refusing to export over the vault itself ({resolved}): an export "
                "must not overwrite the file it is a copy of")
        target = resolved
        payload = {
            "kind": "sovereign-twin-vault-export",
            "exported_at": time.time(),
            "entries": {
                name: {
                    "value": entry.value,
                    "created_at": entry.created_at,
                    "updated_at": entry.updated_at,
                    "source": entry.source,
                    "note": entry.note,
                }
                for name, entry in sorted(self._entries.items())
            },
        }
        envelope = self._encrypt(payload, self._new_salt())
        body = json.dumps(envelope, indent=2).encode("utf-8")
        target.parent.mkdir(parents=True, exist_ok=True)
        handle = tempfile.NamedTemporaryFile(
            dir=str(target.parent), prefix=".vault-export-", suffix=".tmp", delete=False
        )
        temp_path = Path(handle.name)
        try:
            os.chmod(temp_path, FILE_MODE)
            handle.write(body)
            handle.flush()
            os.fsync(handle.fileno())
        finally:
            handle.close()
        os.replace(temp_path, target)
        try:
            os.chmod(target, FILE_MODE)
        except OSError:
            pass
        return {
            "path": str(target),
            "encrypted": True,
            "cipher": "AES-256-GCM",
            "entries": len(self._entries),
            "names": sorted(self._entries),
        }

    def read_export(self, path: Any) -> Dict[str, Any]:
        """Decrypt an export without touching this vault. Used by :meth:`import_from`."""
        self.require_master_key()
        source = Path(path)
        if not source.is_file():
            raise VaultError(f"vault: export file not found: {source}")
        try:
            envelope = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise VaultCorrupt(f"vault: cannot read the export {source} ({exc})") from exc
        payload = self._decrypt(envelope)
        entries = payload.get("entries")
        if not isinstance(entries, dict):
            raise VaultCorrupt("vault: the export has no entries")
        return payload

    def import_from(self, path: Any, overwrite: bool = False) -> Dict[str, Any]:
        """Restore credentials from an encrypted export made with the same key.

        The export is decrypted in full *before* anything is written, so a wrong
        master key or a tampered file leaves this vault exactly as it was.
        Returns names only: never a value.
        """
        # Decrypt first, create the target second. A refused import (wrong key,
        # tampered file) must leave no vault file behind on a machine that had
        # none: an empty credentials.vault would look like a real, openable vault
        # to the next command that checks for one.
        payload = self.read_export(path)
        self.load(create=True)
        imported: List[str] = []
        skipped: List[str] = []
        for name, raw in payload["entries"].items():
            value = raw.get("value") if isinstance(raw, dict) else raw
            if not isinstance(value, str) or not value:
                skipped.append(str(name))
                continue
            if str(name) in self._entries and not overwrite:
                skipped.append(str(name))
                continue
            now = time.time()
            existing = self._entries.get(str(name))
            self._entries[str(name)] = VaultEntry(
                name=str(name),
                value=value,
                created_at=(existing.created_at if existing else float(
                    (raw or {}).get("created_at") or now
                )),
                updated_at=now,
                source="import",
                note=str((raw or {}).get("note") or "restored from an encrypted export"),
            )
            self._register_with_redactor(str(name), value)
            imported.append(str(name))
        if imported:
            self.save()
        return {"imported": sorted(imported), "skipped": sorted(skipped), "entries": len(self._entries)}

    def migrate_from_env(
        self, environ: Optional[Dict[str, str]] = None, names: Optional[Iterable[str]] = None
    ) -> Dict[str, Any]:
        """Copy secret-looking environment values into the vault.

        Returns a report of names only: ``imported``, ``skipped`` and
        ``missing``, never a value or a length.
        """
        from core.secrets import is_secret_name

        source = dict(os.environ if environ is None else environ)
        wanted = list(names) if names is not None else sorted(
            name for name in source if is_secret_name(name)
        )
        imported: List[str] = []
        skipped: List[str] = []
        missing: List[str] = []
        for name in wanted:
            value = source.get(name, "")
            if not value:
                missing.append(name)
                continue
            if name == "VAULT_MASTER_KEY":
                skipped.append(name)
                continue
            self.put(name, value, source="env", note="imported from the environment")
            imported.append(name)
        return {"imported": imported, "skipped": skipped, "missing": missing}

    def rotate_master_key(self, new_master_key: str) -> Dict[str, Any]:
        """Re-encrypt the vault under a new master key."""
        self.ensure_loaded()
        old = self.master_key
        self.master_key = str(new_master_key)
        try:
            self._salt = self._new_salt()
            self.save()
        except Exception:
            self.master_key = old
            raise
        return {"rotated": True, "entries": len(self._entries)}

    def status(self) -> Dict[str, Any]:
        """A description safe to print: no values, no lengths of values."""
        exists = self.exists()
        info: Dict[str, Any] = {
            "path": str(self.path),
            "exists": exists,
            "master_key": "SET" if self.master_key else "MISSING",
            "cipher": "AES-256-GCM",
            "kdf": KDF_NAME,
            "iterations": self.iterations,
        }
        if exists and self.master_key:
            try:
                self.ensure_loaded()
                info["readable"] = True
                info["entries"] = len(self._entries)
                info["names"] = self.names()
            except VaultError as exc:
                info["readable"] = False
                info["error"] = str(exc)
        if exists:
            try:
                info["mode"] = oct(self.path.stat().st_mode & 0o777)
            except OSError:
                pass
        return info
