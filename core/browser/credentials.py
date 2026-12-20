"""The bridge between the vault and a page, and it is deliberately narrow.

The model never holds a password. It holds a *name* for one - ``vault://github/password``
- and this module is the only code that turns that name into a value. Three
things make that safe:

* **The value never crosses the model boundary.** :meth:`CredentialBridge.fill_secret`
  takes a vault key, resolves it inside this process, and hands it straight to
  the driver's ``fill`` call, which is the Playwright ``locator.fill`` boundary.
  The function returns a receipt with the vault key and the selector, never the
  value, so there is nothing to put in a prompt or a log.
* **The domain is checked before the value is even read.** An entry declares the
  domains it belongs to. A page on any other host, over ``http``, or inside a
  cross-origin frame is refused before the vault is touched, which is what stops
  a lookalike page from harvesting a password that is already in the vault.
* **Screenshots and observations are masked first.** Every sensitive field, and
  every field this bridge filled, gets a visual overlay and ``-webkit-text-security``
  while a screenshot is taken, and the overlay is removed afterwards.

Session state (cookies, ``localStorage``) is the other half of a login, and it is
just as sensitive as the password. :class:`EncryptedSessionStore` keeps it in the
same AES-GCM envelope as the vault, and registers every restored cookie value
with the :class:`~core.secrets.SecretRedactor` on the way in, so a cookie cannot
leak into a log line or a prompt the way a token can.
"""

from __future__ import annotations

import json
import re
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from core.approval import ApprovalGate
from core.secrets import SecretRedactor
from core.vault import (
    EncryptedCredentialVault,
    KDF_ITERATIONS,
    VaultError,
    atomic_write_private,
    decrypt_document,
    encrypt_document,
)

#: A vault key is a name, not a value: vault://<alias>/<field>.
VAULT_KEY_PATTERN = re.compile(r"^vault://(?P<alias>[A-Za-z0-9][A-Za-z0-9._-]*)/(?P<field>[A-Za-z0-9._-]+)$")

#: Hosts where the registrable domain is three labels, not two. A full public
#: suffix list would be better; this covers the common cases and the conservative
#: direction (treating more of the host as registrable) only ever *narrows* what
#: matches.
#: The public suffix list is a snapshot that ships with the code, not a table
#: this module keeps by hand: a hand-kept list of two-level suffixes knows
#: ``co.uk`` and knows nothing about ``github.io``, which is exactly where a
#: domain check goes wrong.
from core.browser.public_suffixes import (
    EXCEPTION_SUFFIXES,
    EXACT_SUFFIXES,
    WILDCARD_SUFFIXES,
)


class CredentialError(RuntimeError):
    """The bridge refused to hand over a credential."""


class VaultRefError(CredentialError):
    """The vault key is not of the form vault://alias/field."""


class DomainMismatch(CredentialError):
    """The page is not a domain this credential belongs to."""


def host_of(url: str) -> str:
    """The lowercase hostname of a URL, without a port or a trailing dot."""
    text = str(url or "").strip()
    if not text:
        return ""
    if "://" not in text:
        text = "https://" + text
    from urllib.parse import urlsplit

    try:
        host = urlsplit(text).hostname or ""
    except ValueError:
        return ""
    return host.lower().rstrip(".")


def origin_of(url: str) -> str:
    from urllib.parse import urlsplit

    text = str(url or "").strip()
    if "://" not in text:
        return ""
    try:
        parts = urlsplit(text)
    except ValueError:
        return ""
    if not parts.scheme or not parts.hostname:
        return ""
    port = f":{parts.port}" if parts.port else ""
    return f"{parts.scheme.lower()}://{parts.hostname.lower()}{port}"


def public_suffix(host: str) -> str:
    """The public suffix of ``host``, by the list's own algorithm.

    The longest matching rule wins, a ``!`` exception rule beats every plain one
    and its suffix is the rule without its first label, and a ``*.`` rule matches
    one more label than its parent. A host under no rule at all has its last
    label as the suffix, which is the list's own fallback.
    """
    labels = [label for label in str(host or "").lower().strip(".").split(".") if label]
    if not labels:
        return ""
    exact = [".".join(labels[index:]) for index in range(len(labels))
             if ".".join(labels[index:]) in EXACT_SUFFIXES]
    wildcard = [".".join(labels[index:]) for index in range(len(labels) - 1)
                if ".".join(labels[index + 1:]) in WILDCARD_SUFFIXES]
    for index in range(len(labels) - 1):
        if ".".join(labels[index:]) in EXCEPTION_SUFFIXES:
            return ".".join(labels[index + 1:])
    matches = exact + wildcard
    if matches:
        return max(matches, key=lambda rule: rule.count("."))
    return labels[-1]


def registrable_domain(host: str) -> str:
    """The public suffix plus the one label in front of it."""
    labels = [label for label in str(host or "").lower().strip(".").split(".") if label]
    if not labels:
        return ""
    suffix = public_suffix(".".join(labels))
    if not suffix:
        return ".".join(labels[-2:])
    length = suffix.count(".") + 1
    if len(labels) <= length:
        return ".".join(labels)
    return ".".join(labels[-(length + 1):])


def domain_matches(host: str, allowed: str) -> bool:
    """The host is the allowed name, or a subdomain of it. Nothing else.

    ``example.com`` allows ``www.example.com``: a name covers what is under it.
    ``login.example.com`` allows itself and nothing else, so it does not allow
    ``example.com``, ``evil.example.com`` or ``example.com.evil.test``, and a
    prefix that merely looks similar, ``evil-example.com``, is a different
    domain. The direction matters and is the whole point: a declaration widens
    downwards and never sideways, so two names that merely share a registrable
    domain - two tenants of ``github.io``, say - do not cover each other.
    """
    left = str(host or "").lower().strip(".")
    right = str(allowed or "").lower().strip(".")
    if not left or not right:
        return False
    if left == right:
        return True
    return left.endswith("." + right)


@dataclass(frozen=True)
class VaultRef:
    """A parsed ``vault://alias/field`` key."""

    alias: str
    field: str

    @classmethod
    def parse(cls, raw: str) -> "VaultRef":
        match = VAULT_KEY_PATTERN.match(str(raw or "").strip())
        if not match:
            raise VaultRefError(
                f"'{raw}' is not a vault key. A credential is named vault://<alias>/<field>, "
                "for example vault://github/password. A raw secret is never accepted."
            )
        return cls(alias=match.group("alias"), field=match.group("field"))

    @property
    def name(self) -> str:
        """The vault entry name for this key."""
        return f"{self.alias}.{self.field}"


def parse_domains(note: str) -> List[str]:
    """Domains declared in an entry's note, as ``domain=a.com,b.com``.

    The note is free text a person typed, so the domain clause has to be found
    rather than assumed to be the whole note. Semicolons and newlines separate
    clauses; inside a clause, commas both continue a domain list and start the
    next ``key=value``, so a comma run is read until something with an ``=``
    appears. The old code split the whole note on commas first and then kept only
    the first piece, which silently dropped every domain after the first in
    ``domain=a.com,b.com`` - a credential bound to one of its two domains, and no
    error to notice.
    """
    text = str(note or "")
    for clause in re.split(r"[;\n]+", text):
        pieces = [piece.strip() for piece in clause.split(",")]
        for index, piece in enumerate(pieces):
            # The spaces go before the "domain=" test as well, so "domain = a.com"
            # is recognised instead of being skipped as an unknown piece.
            normalised_piece = re.sub(r"\s*=\s*", "=", piece)
            if not normalised_piece.lower().startswith("domain="):
                continue
            # Every piece is read token by token, including the one that carried
            # "domain=": "domain=a.com env=prod" ends at env=prod just as
            # "domain=a.com, b.com env=prod" does. Pipes separate domains, so a
            # "b.com|env=prod" piece is a domain and then a stop, not one token
            # containing an "=".
            values: List[str] = []
            pieces_after = [normalised_piece.split("=", 1)[1]] + pieces[index + 1:]
            stopped = False
            for candidate in pieces_after:
                # "env = prod" is the same key=value as "env=prod": the spaces go
                # before the split, or "env" would be read as a domain.
                normalised = re.sub(r"\s*=\s*", "=", str(candidate or ""))
                for token in re.split(r"[\s|]+", normalised):
                    if not token:
                        continue
                    if "=" in token:
                        stopped = True
                        break
                    values.append(token)
                if stopped:
                    break
            found: List[str] = []
            for value in values:
                for item in re.split(r"[|,\s]+", value):
                    domain = item.strip().lower().rstrip(".")
                    if domain and domain not in found:
                        found.append(domain)
            if found:
                return found
    return []


class CredentialBridge:
    """Resolve a vault key for a page, and fill it without ever showing it."""

    def __init__(
        self,
        vault: EncryptedCredentialVault,
        redactor: Optional[SecretRedactor] = None,
        *,
        gate: Optional[ApprovalGate] = None,
        allow_insecure: bool = False,
    ) -> None:
        self.vault = vault
        self.redactor = redactor
        self.gate = gate
        self.allow_insecure = bool(allow_insecure)

    # ------------------------------------------------------------ lookups
    def domains_for(self, ref: VaultRef) -> List[str]:
        """The domains an entry belongs to: its note first, then its alias.

        The note is public metadata (``list_entries`` never returns a value), so
        a domain check never needs the gate and never reads the secret.
        """
        note = ""
        try:
            for public in self.vault.list_entries():
                if public.get("name") == ref.name:
                    note = str(public.get("note") or "")
                    break
        except VaultError:
            note = ""
        declared = parse_domains(note)
        if declared:
            return declared
        if "." in ref.alias:
            return [ref.alias.lower()]
        return []

    def check_domain(self, ref: VaultRef, page_url: str, frame_url: str = "") -> str:
        """Refuse before the vault is read. Returns the matched domain."""
        scheme = str(page_url or "").split(":", 1)[0].lower()
        if scheme != "https" and not self.allow_insecure:
            raise DomainMismatch(
                f"refusing to fill {ref.alias} on a {scheme or 'unknown'} page: a stored "
                "credential only goes to an https page (set allow_insecure only for a local test)"
            )
        host = host_of(page_url)
        if not host:
            raise DomainMismatch(f"cannot read a host from {page_url!r}")
        # A host that is its own registrable domain is a public suffix, or a bare
        # label: "github.io" and "co.uk" are shared by every tenant under them and
        # "localhost" belongs to whatever is running on this machine. None of them
        # is one site, so a stored credential is not filled on one - the public
        # suffix list is what tells the two apart from "example.com".
        if registrable_domain(host) == public_suffix(host):
            raise DomainMismatch(
                f"refusing to fill {ref.alias} on {host}: it is a public suffix, not a "
                "site, so the name does not identify one owner")
        allowed = self.domains_for(ref)
        if not allowed:
            raise DomainMismatch(
                f"{ref.alias} declares no domain, so it is bound to nothing. Put "
                "domain=<host> in the entry's note when you store it."
            )
        if not any(domain_matches(host, domain) for domain in allowed):
            raise DomainMismatch(
                f"refusing to fill {ref.alias} on {host}: this credential belongs to "
                f"{', '.join(allowed)}"
            )
        if frame_url:
            frame_origin = origin_of(frame_url)
            page_origin = origin_of(page_url)
            if frame_origin and page_origin and frame_origin != page_origin:
                raise DomainMismatch(
                    f"refusing to fill inside a cross-origin frame ({frame_origin} in "
                    f"{page_origin}): a page does not get a credential for a frame it embeds"
                )
        return allowed[0]

    def resolve(self, vault_key: str, page_url: str, frame_url: str = "") -> str:
        """The plaintext value. Only ever held in memory, only ever passed to fill()."""
        ref = VaultRef.parse(vault_key)
        self.check_domain(ref, page_url, frame_url=frame_url)
        try:
            value = self.vault.get(ref.name, gate=self.gate)
        except (VaultError, KeyError, PermissionError) as exc:
            raise CredentialError(f"{ref.name} cannot be read ({exc})") from exc
        if not value:
            raise CredentialError(f"{ref.name} has no value stored")
        if self.redactor is not None:
            self.redactor.add(value, name=ref.name)
        return str(value)

    # ------------------------------------------------------------- frames
    @staticmethod
    async def accessible_frames(page: Any) -> List[str]:
        """The frame ids a page-wide call has to run in: main first, then the rest.

        A login form is very often inside an iframe, and a mask that only reaches
        the top document leaves the password field visible in the screenshot. The
        list comes from the driver, which is the only place a cross-origin frame
        can be reached at all; a page double without ``frames()`` answers with
        just ``main`` and everything behaves as it did before frames existed.
        """
        ids: List[str] = ["main"]
        getter = getattr(page, "frames", None)
        if getter is None:
            return ids
        try:
            frames = list(await getter() or [])
        except Exception:  # noqa: BLE001 - a page mid-navigation has no frame list
            return ids
        for frame in frames:
            frame_id = str(getattr(frame, "frame_id", "") or "")
            if not frame_id or frame_id == "main" or frame_id in ids:
                continue
            if not bool(getattr(frame, "accessible", True)):
                continue
            ids.append(frame_id)
        return ids

    async def _frame_evaluate(self, page: Any, frame_id: Optional[str], expression: str) -> Any:
        """One expression, inside one frame. Main-frame callers keep working."""
        if frame_id in (None, "", "main"):
            return await page.evaluate(expression)
        runner = getattr(page, "frame_evaluate", None)
        if runner is None:
            return await page.evaluate(expression)
        return await runner(str(frame_id), expression)

    # ------------------------------------------------------------- filling
    async def fill_secret(
        self,
        page: Any,
        vault_key: str,
        *,
        selector: str,
        frame_url: str = "",
        frame_id: str = "main",
        shadow_path: Sequence[str] = (),
        submit: bool = False,
    ) -> Dict[str, Any]:
        """Put a stored secret into a field. Returns a receipt, never the value.

        ``frame_url`` is what makes the domain check mean something on a page that
        embeds its login form: the check runs against the frame's own origin, so a
        credential for the site is never handed to a cross-origin frame that the
        site happens to embed. It is checked before the vault is read, so a
        refusal costs no vault access at all.
        """
        from core.browser.som import som_mark_filled_js

        page_url = str(getattr(page, "url", "") or "")
        secret = self.resolve(vault_key, page_url, frame_url=frame_url)
        target_frame = str(frame_id or "main")
        try:
            # The only place the plaintext exists outside the vault: the driver's
            # fill(), which is Playwright's locator.fill() underneath.
            await page.fill(selector, secret, frame_id=target_frame, shadow_path=tuple(shadow_path or ()))
        finally:
            secret = None  # noqa: F841 - drop the reference as soon as it is used
        try:
            # Inside the frame and the shadow root the field actually lives in: a
            # markFilled() in the top document cannot see either.
            await self._frame_evaluate(
                page, target_frame, som_mark_filled_js(selector, tuple(shadow_path or ()))
            )
        except Exception:  # noqa: BLE001 - marking is best effort, filling already happened
            pass
        if submit:
            await page.press(
                selector, "Enter", frame_id=target_frame, shadow_path=tuple(shadow_path or ())
            )
        return {
            "filled": True,
            "vault_key": vault_key,
            "selector": selector,
            "frame_id": target_frame,
            "in_shadow": bool(shadow_path),
            "submitted": bool(submit),
        }

    @asynccontextmanager
    async def masking(self, page: Any):
        """Hide sensitive fields, in every frame, for the duration of a screenshot.

        The unmask runs per frame inside ``finally``: one detached iframe must not
        leave the rest of the page masked for the next action.
        """
        from core.browser.som import SOM_MASK_JS, SOM_UNMASK_JS

        masked: List[str] = []
        for frame_id in await self.accessible_frames(page):
            try:
                await self._frame_evaluate(page, frame_id, SOM_MASK_JS)
                masked.append(frame_id)
            except Exception:  # noqa: BLE001 - a detached frame is skipped, not fatal
                continue
        try:
            yield
        finally:
            for frame_id in masked:
                try:
                    await self._frame_evaluate(page, frame_id, SOM_UNMASK_JS)
                except Exception:  # noqa: BLE001 - one detached frame does not block the rest
                    continue


class EncryptedSessionStore:
    """Cookies and localStorage, encrypted at rest with the vault's envelope."""

    def __init__(
        self,
        path: Any,
        master_key: str,
        iterations: int = KDF_ITERATIONS,
        redactor: Optional[SecretRedactor] = None,
    ) -> None:
        self.path = Path(path)
        self.master_key = master_key
        self.iterations = int(iterations)
        self.redactor = redactor
        self._last_saved: Optional[Dict[str, Any]] = None

    def exists(self) -> bool:
        return self.path.is_file()

    def save(self, storage_state: Dict[str, Any]) -> Dict[str, Any]:
        """Encrypt a Playwright storage_state. Returns counts, never values."""
        state = dict(storage_state or {})
        payload = {
            "kind": "browser-session-state",
            "saved_at": time.time(),
            "cookies": state.get("cookies") or [],
            "origins": state.get("origins") or [],
        }
        envelope = encrypt_document(payload, self.master_key, self.iterations)
        atomic_write_private(self.path, json.dumps(envelope, indent=2).encode("utf-8"))
        self._last_saved = payload
        cookies = payload["cookies"]
        origins = payload["origins"]
        return {
            "path": str(self.path),
            "cookies": len(cookies),
            "origins": len(origins),
            "encrypted": True,
            "cipher": "AES-256-GCM",
            "mode": oct(self.path.stat().st_mode & 0o777),
        }

    def load(self) -> Dict[str, Any]:
        """Decrypt the state and register every restored secret with the redactor."""
        if not self.path.is_file():
            raise CredentialError(f"no session state at {self.path}")
        try:
            envelope = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CredentialError(f"cannot read {self.path} ({exc})") from exc
        payload = decrypt_document(
            envelope, self.master_key, self.iterations, label="browser", target="the session state"
        )
        state = {"cookies": payload.get("cookies") or [], "origins": payload.get("origins") or []}
        if self.redactor is not None:
            for cookie in state["cookies"]:
                self.redactor.add(str(cookie.get("value") or ""), name=f"cookie:{cookie.get('name')}")
            for origin in state["origins"]:
                for item in origin.get("localStorage") or []:
                    self.redactor.add(str(item.get("value") or ""), name=f"localStorage:{item.get('name')}")
        return state

    def clear(self) -> bool:
        if self.path.is_file():
            self.path.unlink()
            return True
        return False
