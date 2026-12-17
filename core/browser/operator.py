"""The browser operator: one class that every browser action goes through.

The shape of a call is always the same three steps, in this order, and the order
is the safety property:

1. **Refuse before touching anything.** The URL guardrail rejects internal
   addresses and dangerous schemes; the policy classifies the risk and checks the
   domain; a critical action needs a token whose SHA-256 digest covers exactly
   this action. Nothing reaches the page until all of that has passed.
2. **Act.** One driver call, through the seam in :mod:`core.browser.driver`.
3. **Record.** The page state after the action goes into the stuck-loop window,
   and the Set-of-Mark map is invalidated, because the numbers on the page just
   changed.

The model's inputs are mark ids, selectors and vault keys. It never sees a
password, a cookie or a raw DOM; :meth:`BrowserOperator.observe` returns a
character-budgeted table, redacted, with badges removed and secrets masked.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import re
import socket
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

from core.browser.credentials import CredentialBridge, DomainMismatch, EncryptedSessionStore, host_of
from core.browser.driver import (
    BrowserSession,
    DownloadResult,
    DriverError,
    PageDriver,
    PlaywrightBrowserDriver,
    RequestCheck,
    sha256_file,
)
from core.browser.policy import (
    ActionContext,
    ApprovalChallenge,
    BrowserPolicy,
    BrowserPolicyError,
    CRITICAL,
    GUARDED,
    SAFE,
    looks_destructive,
    policy_from_settings,
)
from core.browser.som import (
    ElementDescriptor,
    PageObservation,
    SoMError,
    SoMGrounder,
    SoMMap,
    StaleSoMMap,
    fingerprint_selector,
)
from core.secrets import SecretRedactor


#: Schemes whose content travels with the URL: no host, no file on this disk.
#: Refused as a navigation, allowed as a subresource.
NO_DESTINATION_SCHEMES = frozenset({"data", "blob"})


class UrlBlocked(BrowserPolicyError):
    """The URL points somewhere the operator refuses to go."""


class StuckLoopDetected(RuntimeError):
    """The same action produced the same page three times in a row."""

    def __init__(self, diagnostic: Dict[str, Any]) -> None:
        self.diagnostic = diagnostic
        super().__init__(
            "the operator is stuck: "
            f"{diagnostic.get('repeats')} identical {diagnostic.get('action')} actions on "
            f"{diagnostic.get('target') or diagnostic.get('url')} changed nothing. "
            "Stop the loop and try a different approach, or ask the user."
        )


@dataclass
class BrowserConfig:
    """Everything the operator needs to know about the browser it drives."""

    headless: bool = True
    viewport: Tuple[int, int] = (1280, 800)
    locale: str = "en-US"
    timezone: str = "UTC"
    proxy: str = ""
    user_agent: str = ""
    action_timeout_ms: int = 15000
    navigation_timeout_ms: int = 30000
    allow_local_test_urls: bool = False
    observation_budget: int = 6000
    max_download_bytes: int = 100 * 1024 * 1024
    download_dir: str = ""
    session_state_path: str = ""

    @classmethod
    def from_settings(cls, settings: Any) -> "BrowserConfig":
        viewport = str(getattr(settings, "browser_viewport", "1280x800") or "1280x800")
        try:
            width, height = (int(part) for part in viewport.lower().split("x", 1))
        except ValueError:
            width, height = 1280, 800
        return cls(
            headless=bool(getattr(settings, "browser_headless", True)),
            viewport=(width, height),
            locale=str(getattr(settings, "browser_locale", "en-US") or "en-US"),
            timezone=str(getattr(settings, "browser_timezone", "UTC") or "UTC"),
            proxy=str(getattr(settings, "browser_proxy", "") or ""),
            user_agent=str(getattr(settings, "browser_user_agent", "") or ""),
            action_timeout_ms=int(getattr(settings, "browser_action_timeout_ms", 15000) or 15000),
            navigation_timeout_ms=int(getattr(settings, "browser_navigation_timeout_ms", 30000) or 30000),
            allow_local_test_urls=bool(getattr(settings, "browser_allow_local_test_urls", False)),
            observation_budget=int(getattr(settings, "browser_observation_budget", 6000) or 6000),
            max_download_bytes=int(getattr(settings, "browser_max_download_bytes", 104857600) or 104857600),
            download_dir=str(getattr(settings, "browser_download_dir", "") or ""),
            session_state_path=str(getattr(settings, "browser_session_state_path", "") or ""),
        )


def system_resolver(host: str) -> List[str]:
    """The resolver a real navigation uses: the platform's own DNS lookup.

    Only ever called from a navigation that is about to happen, and never from a
    test: the suite injects a resolver that returns chosen answers, so nothing in
    it depends on a name server being reachable.
    """
    infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    return [str(info[4][0]) for info in infos]


class UrlGuardrail:
    """Refuse the places a browser agent should never be sent by a model.

    The default list is the classic SSRF set: loopback, the private ranges, the
    cloud metadata address, and the schemes that read local files or execute
    script. ``allow_local_test_urls`` exists for one purpose, a fixture served on
    127.0.0.1, and even then the metadata address stays blocked.

    A literal address can be judged from the string. A host name cannot: an A or
    AAAA record pointing at 127.0.0.1 or 169.254.169.254 walks straight past a
    string check, which is the whole of DNS rebinding. So :meth:`check` takes
    ``resolve=True`` on the paths that actually navigate, resolves the name
    through ``resolver`` and refuses if *any* answer is internal. ``resolver`` is
    injectable and defaults to :func:`system_resolver`, which is only reached when
    a caller asks for resolution, which only a real navigation does.
    """

    BLOCKED_SCHEMES = frozenset({
        "file", "javascript", "data", "blob", "about", "ftp", "ws", "wss",
        "chrome", "view-source", "vbscript",
    })
    BLOCKED_HOSTS = frozenset({
        "localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback",
        "metadata", "metadata.google.internal", "instance-data", "0.0.0.0",
    })
    #: The cloud metadata address is blocked whatever the local flag says.
    ALWAYS_BLOCKED = frozenset({"169.254.169.254", "169.254.170.2", "100.100.100.200"})

    def __init__(
        self,
        allow_local_test_urls: bool = False,
        resolver: Optional[Callable[[str], Sequence[str]]] = None,
    ) -> None:
        self.allow_local_test_urls = bool(allow_local_test_urls)
        self.resolver: Callable[[str], Sequence[str]] = resolver or system_resolver

    def check(self, url: str, *, resolve: bool = False) -> str:
        """Return the normalised URL, or raise :class:`UrlBlocked`.

        ``resolve=True`` is for the paths that are about to navigate. A string
        check alone cannot see a name that points at a private address.
        """
        raw = str(url or "").strip()
        if not raw:
            raise UrlBlocked("browser: an empty url")
        # A scheme with no slashes (javascript:, data:, mailto:) has to be caught
        # before the https:// prefix is added, or it would look like a host name.
        prefix = re.match(r"^([A-Za-z][A-Za-z0-9+-]*):", raw)
        if prefix and "://" not in raw:
            named = prefix.group(1).lower()
            if named in self.BLOCKED_SCHEMES or named not in ("http", "https"):
                raise UrlBlocked(
                    f"browser: {named}: urls are blocked; only http and https pages are opened"
                )
        candidate = raw if "://" in raw else f"https://{raw}"
        try:
            parts = urlsplit(candidate)
        except ValueError as exc:
            raise UrlBlocked(f"browser: cannot parse {raw!r} ({exc})") from exc
        scheme = (parts.scheme or "").lower()
        if scheme in self.BLOCKED_SCHEMES:
            raise UrlBlocked(
                f"browser: {scheme}: urls are blocked; only http and https pages are opened"
            )
        if scheme not in ("http", "https"):
            raise UrlBlocked(f"browser: {scheme or 'unknown'}: only http and https are allowed")
        host = (parts.hostname or "").lower().rstrip(".")
        if not host:
            raise UrlBlocked(f"browser: {raw!r} has no host")
        if host in self.ALWAYS_BLOCKED:
            raise UrlBlocked(
                f"browser: {host} is a cloud metadata address; it is never opened from a model"
            )
        literal = None
        try:
            literal = ipaddress.ip_address(host)
        except ValueError:
            literal = None
        if literal is not None:
            if literal.is_loopback or literal.is_private or literal.is_link_local or literal.is_reserved or literal.is_unspecified:
                if not (self.allow_local_test_urls and literal.is_loopback):
                    raise UrlBlocked(
                        f"browser: {host} is a private or loopback address; set "
                        "BROWSER_ALLOW_LOCAL_TEST_URLS=true only for a local fixture"
                    )
            return candidate
        if host in self.BLOCKED_HOSTS or host.endswith(".localhost") or host.endswith(".internal"):
            if not (self.allow_local_test_urls and host in ("localhost", "localhost.localdomain")):
                raise UrlBlocked(f"browser: {host} is a local or internal name")
        if resolve:
            self._check_resolution(host)
        return candidate

    async def acheck(self, url: str, *, resolve: bool = False) -> str:
        """The same check, without blocking the event loop.

        A real navigation resolves a name, and ``getaddrinfo`` is a blocking
        syscall: on the event loop it stalls every other coroutine in the
        process for as long as the resolver takes. The route guard runs on every
        request, so this is the form it uses.
        """
        return await asyncio.to_thread(self.check, url, resolve=resolve)

    def _check_resolution(self, host: str) -> None:
        """Resolve ``host`` and refuse if any answer is internal.

        Every answer is checked, not the first one: a name with one public and one
        private record is a name whose private record the browser may pick.

        A name that cannot be resolved is refused rather than allowed. The guard
        cannot see where it points, and the browser would fail on it anyway, so
        the only thing allowing it buys is the case where resolution fails in the
        guard and succeeds in the browser, which is exactly the rebinding window.
        """
        try:
            answers = list(self.resolver(host) or [])
        except Exception as exc:  # noqa: BLE001 - every failure is a refusal
            raise UrlBlocked(
                f"browser: {host} could not be resolved ({type(exc).__name__}); "
                "a name the guardrail cannot check is not opened"
            ) from exc
        if not answers:
            raise UrlBlocked(
                f"browser: {host} resolved to no address; "
                "a name the guardrail cannot check is not opened"
            )
        for answer in answers:
            try:
                address = ipaddress.ip_address(str(answer).strip().strip("[]").split("%")[0])
            except ValueError as exc:
                raise UrlBlocked(
                    f"browser: {host} resolved to {answer!r}, which is not an address"
                ) from exc
            if address in self._always_blocked_addresses():
                raise UrlBlocked(
                    f"browser: {host} resolves to {address}, a cloud metadata address; "
                    "it is never opened from a model"
                )
            internal = (
                address.is_loopback
                or address.is_private
                or address.is_link_local
                or address.is_reserved
                or address.is_unspecified
                or address.is_multicast
            )
            if internal and not (self.allow_local_test_urls and address.is_loopback):
                raise UrlBlocked(
                    f"browser: {host} resolves to {address}, a private or loopback address; "
                    "set BROWSER_ALLOW_LOCAL_TEST_URLS=true only for a local fixture"
                )

    @classmethod
    def _always_blocked_addresses(cls) -> frozenset:
        return frozenset(ipaddress.ip_address(item) for item in cls.ALWAYS_BLOCKED)


@dataclass
class ActionRecord:
    action: str
    target: str
    url: str
    dom_hash: str
    at: float = field(default_factory=time.time)

    def key(self) -> Tuple[str, str, str, str]:
        return (self.action, self.target, self.url, self.dom_hash)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "action": self.action,
            "target": self.target,
            "url": self.url,
            "dom_hash": self.dom_hash,
        }


class StuckLoopDetector:
    """Three identical actions with no page change means the loop is stuck."""

    def __init__(self, threshold: int = 3, window: int = 8) -> None:
        self.threshold = max(2, int(threshold))
        self.window = max(self.threshold, int(window))
        self._records: List[ActionRecord] = []

    def record(self, action: str, target: str, url: str, dom_hash: str) -> None:
        self._records.append(ActionRecord(action=action, target=target, url=url, dom_hash=dom_hash))
        del self._records[:-self.window]
        recent = self._records[-self.threshold:]
        if len(recent) < self.threshold:
            return
        keys = {record.key() for record in recent}
        if len(keys) == 1:
            raise StuckLoopDetected({
                "action": action,
                "target": target,
                "url": url,
                "repeats": self.threshold,
                "history": [record.as_dict() for record in self._records],
            })

    def reset(self) -> None:
        self._records.clear()

    def history(self) -> List[Dict[str, Any]]:
        return [record.as_dict() for record in self._records]


#: Label readers used to classify a target the model named only by selector.
LABEL_JS = """
(() => {
  const selector = %s;
  const el = document.querySelector(selector);
  if (!el) return {found: false, label: '', in_form: false, tag: ''};
  const attr = (name) => (el.getAttribute ? (el.getAttribute(name) || '') : '');
  const text = (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim();
  let label = attr('aria-label') || attr('title') || '';
  if (!label) label = text;
  if (!label && (attr('type') === 'submit' || attr('type') === 'button')) label = String(el.value || '');
  if (!label && el.labels && el.labels.length) {
    label = Array.from(el.labels).map((n) => (n.innerText || '').trim()).join(' ');
  }
  return {
    found: true,
    label: label.slice(0, 160),
    in_form: Boolean(el.form),
    tag: el.tagName.toLowerCase(),
    type: attr('type').toLowerCase()
  };
})()
"""

#: Extraction modes. ``__ROOT__`` is replaced by the scope element: the selector
#: the caller named, or ``document.body`` when it named none.
EXTRACT_TEMPLATES: Dict[str, str] = {
    "text": (
        "(() => { const root = __ROOT__; if (!root) return ''; "
        "return root.innerText || root.textContent || ''; })()"
    ),
    "links": (
        "(() => { const root = __ROOT__; if (!root) return ''; "
        "return Array.from(root.querySelectorAll('a[href]'))"
        ".map((a) => ((a.innerText || '').replace(/\\s+/g, ' ').trim() + ' -> ' + a.href))"
        ".join('\\n'); })()"
    ),
    "table": (
        "(() => { const root = __ROOT__; if (!root) return ''; "
        "return Array.from(root.querySelectorAll('table'))"
        ".map((t) => Array.from(t.rows).map((r) => Array.from(r.cells)"
        ".map((c) => (c.innerText || '').replace(/\\s+/g, ' ').trim()).join(' | ')).join('\\n'))"
        ".join('\\n\\n'); })()"
    ),
    "markdown": """
(() => {
  const root = __ROOT__;
  if (!root) return '';
  const out = [];
  root.querySelectorAll('h1,h2,h3,h4,p,li,pre,blockquote,table,a[href],img[alt]').forEach((el) => {
    const tag = el.tagName.toLowerCase();
    const text = (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim();
    if (tag === 'h1' && text) out.push('# ' + text);
    else if (tag === 'h2' && text) out.push('## ' + text);
    else if (tag === 'h3' && text) out.push('### ' + text);
    else if (tag === 'h4' && text) out.push('#### ' + text);
    else if (tag === 'li' && text) out.push('- ' + text);
    else if (tag === 'pre' && text) out.push('```\\n' + text + '\\n```');
    else if (tag === 'blockquote' && text) out.push('> ' + text);
    else if (tag === 'a' && text) out.push('[' + text + '](' + el.href + ')');
    else if (tag === 'img') out.push('![' + (el.getAttribute('alt') || '') + '](' + el.src + ')');
    else if (tag === 'table') out.push((el.innerText || '').replace(/\\s+/g, ' ').trim());
    else if (text) out.push(text);
  });
  return out.join('\\n\\n');
})()
""",
}


def build_extract_js(mode: str, selector: Optional[str] = None) -> str:
    """The page expression for one extraction mode, scoped to one element.

    The mode and the scope are independent, and the old code made them
    exclusive: a selector replaced the mode and returned raw ``innerText``, so
    ``extract("links", "#results")`` quietly stopped being an extraction of
    links. They are built together here. An unmatched selector returns an empty
    string rather than falling back to the whole page, because a caller that
    named one element did not ask for the rest of the document.
    """
    name = str(mode or "markdown").lower()
    if name not in EXTRACT_TEMPLATES:
        raise BrowserPolicyError(
            f"browser: extract mode {name!r} is not one of {sorted(EXTRACT_TEMPLATES)}"
        )
    target = str(selector or "").strip()
    root = f"document.querySelector({json.dumps(target)})" if target else "document.body"
    return EXTRACT_TEMPLATES[name].replace("__ROOT__", root)


#: The unscoped expression per mode, kept for callers that index it directly.
EXTRACT_JS: Dict[str, str] = {name: build_extract_js(name) for name in EXTRACT_TEMPLATES}


class BrowserOperator:
    """Every browser action, guarded, recorded and reported the same way."""

    def __init__(
        self,
        session: BrowserSession,
        *,
        config: Optional[BrowserConfig] = None,
        policy: Optional[BrowserPolicy] = None,
        bridge: Optional[CredentialBridge] = None,
        redactor: Optional[SecretRedactor] = None,
        som: Optional[SoMGrounder] = None,
        guardrail: Optional[UrlGuardrail] = None,
        download_dir: Optional[str] = None,
        delivery: Optional[Any] = None,
        clock: Callable[[], float] = None,
    ) -> None:
        self.session = session
        self.config = config or BrowserConfig()
        self.policy = policy or BrowserPolicy()
        self.bridge = bridge
        self.redactor = redactor
        self.som = som or SoMGrounder(budget=self.config.observation_budget)
        self.guardrail = guardrail or UrlGuardrail(self.config.allow_local_test_urls)
        self.download_dir = download_dir or self.config.download_dir or "downloads"
        self.delivery = delivery
        self.clock = clock or time.time
        self.loop = StuckLoopDetector()
        self._map: Optional[SoMMap] = None
        self._page: Optional[PageDriver] = None
        self._guard_installed = False

    # ------------------------------------------------------------- helpers
    async def page(self) -> PageDriver:
        if self._page is None:
            await self._install_request_guard()
            self._page = await self.session.page()
        return self._page

    async def _install_request_guard(self) -> None:
        """Put the request guard on the session, once, before the first page.

        A session that has no route layer (the fake in the suite) is not an
        error: the post-navigation check in :meth:`_check_final_url` is the part
        that still runs there.
        """
        if self._guard_installed:
            return
        installer = getattr(self.session, "set_request_guard", None)
        if installer is None:
            return
        self._guard_installed = True
        await installer(self._check_request)

    async def _check_request(self, request: RequestCheck) -> bool:
        """Judge one request the page is about to make. True lets it through.

        This is the answer to a redirect, a ``<meta refresh>``, a form post, a
        script navigation and an ``<img src="http://169.254.169.254/">``: none of
        them passes through ``goto``, so the pre-navigation check never sees
        them. Every http(s) request is resolved and refused if any answer is
        internal; a main-frame navigation is also held to the domain allowlist.
        """
        url = str(request.url or "").strip()
        if not url:
            return False
        # Playwright opens one empty tab of its own before anything is asked for.
        # That bootstrap is allowed; an about: url the model supplied is not,
        # because the guardrail refuses the scheme before this is reached.
        if url == "about:blank" and request.is_navigation and request.resource_type in ("", "document"):
            return True
        scheme = urlsplit(url).scheme.lower()
        if scheme in NO_DESTINATION_SCHEMES:
            # data: and blob: carry their own bytes: there is no host to walk to
            # and no file to read. They are refused as a navigation, which is the
            # shape that can carry a whole document, and allowed as a subresource,
            # which is what an inline image or a canvas export is.
            return not request.is_navigation
        if scheme not in ("http", "https"):
            return False
        try:
            await self.guardrail.acheck(url, resolve=True)
        except BrowserPolicyError:
            return False
        if request.is_navigation and request.is_main_frame:
            if not self.policy.domain_allowed(host_of(url)):
                return False
        return True

    def _check_final_url(self, url: str) -> None:
        """Judge where the browser actually landed.

        The guard on the request catches a redirect where a route layer exists.
        This is the same judgement made after the fact, from the page's own URL,
        so a fake page in a test and a real browser both get the check.
        """
        final = str(url or "").strip()
        if not final or urlsplit(final).scheme.lower() not in ("http", "https"):
            return
        self.guardrail.check(final, resolve=False)
        self.policy.check_domain(host_of(final), risk=GUARDED)

    def _invalidate(self) -> None:
        """A page that just changed invalidates its own numbers."""
        self._map = None

    async def _label(self, page: PageDriver, selector: str) -> Dict[str, Any]:
        try:
            info = await page.evaluate(LABEL_JS % json.dumps(selector)) or {}
        except Exception:  # noqa: BLE001 - a page that cannot be read is not a page we trust
            return {"found": False, "label": "", "in_form": False, "tag": "", "type": ""}
        return info if isinstance(info, dict) else {"found": False, "label": "", "in_form": False, "tag": "", "type": ""}

    async def _resolve(self, page: PageDriver, mark_id: Optional[int], selector: Optional[str]) -> Tuple[str, str]:
        """Turn a mark id or a selector into a selector, plus the label for risk."""
        if mark_id is not None:
            if self._map is None:
                raise SoMError("there is no map yet; call observe first, then use its mark ids")
            dom_hash = await self.som.dom_hash(page)
            self._map.ensure_fresh(str(page.url), dom_hash)
            element = self._map.get(int(mark_id))
            return element.css_selector, element.accessible_name
        if not selector:
            raise SoMError("give a mark id from observe, or a css selector")
        info = await self._label(page, selector)
        if not info.get("found"):
            raise SoMError(f"no element matches {selector!r} on this page")
        return str(selector), str(info.get("label") or "")
    def _upload_target(self, file_path: Any) -> Path:
        """The file an upload will actually read: contained first, measured after.

        Containment runs before anything looks at the path. ``is_file()`` on a
        path outside the workspace answers a question about the host's filesystem
        to whoever asked it, which is an existence oracle for a model that can
        guess names; the delivery engine's own rule runs first so an outside path
        is refused instead of described.
        """
        raw = str(file_path or "")
        path = Path(raw)
        if self.delivery is not None:
            path = Path(self.delivery.resolve_within(path))
        if not path.is_file():
            raise BrowserPolicyError(f"browser: {raw or '(no path)'} is not a file")
        return path

    def _context(
        self,
        action: str,
        *,
        url: str,
        selector: str = "",
        label: str = "",
        args: Optional[Dict[str, Any]] = None,
    ) -> ActionContext:
        return ActionContext(
            action=action,
            url=str(url),
            domain=host_of(url),
            target_selector=str(selector),
            target_label=str(label),
            args=dict(args or {}),
        )

    def _result(
        self,
        action: str,
        risk: str,
        challenge: Optional[ApprovalChallenge],
        extra: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        result: Dict[str, Any] = {"ok": True, "action": action, "risk": risk}
        if challenge is not None:
            # The digest and the deadline are the receipt; the nonce is the half
            # of the token that makes it usable, so it stays out of here.
            result["approval"] = {
                "digest": challenge.digest,
                "expires_at": challenge.expires_at,
            }
        result.update(extra or {})
        return result

    async def _record(self, page: PageDriver, action: str, selector: str) -> None:
        try:
            dom_hash = await self.som.dom_hash(page)
        except Exception:  # noqa: BLE001 - a page mid-navigation may not answer
            dom_hash = ""
        self.loop.record(action, selector, str(page.url), dom_hash)
        # The marks stay valid while the page stays the same: a click that changed
        # nothing did not move the numbers. A page that did change invalidates
        # them, so a stale number can never be clicked.
        if self._map is not None and (
            dom_hash != self._map.dom_hash or str(page.url) != self._map.url
        ):
            self._invalidate()

    # -------------------------------------------------------------- approve
    async def approve(self, action: str, **kwargs: Any) -> Dict[str, Any]:
        """Issue the challenge for an action without running it.

        This is what a planner calls when the operator told it an action needs
        approval: the same arguments, the same digest, and the deadline. What it
        returns is the public half - no token, no nonce - because a planner that
        could read its own approval token could approve itself. The token goes to
        an out-of-band sink instead: the policy's ``on_challenge`` hook, or
        :meth:`issue_approval_challenge` for a trusted caller.
        """
        context = await self._context_for(action, **kwargs)
        return self.policy.challenge(context).public_dict()

    async def issue_approval_challenge(self, action: str, **kwargs: Any) -> ApprovalChallenge:
        """The whole challenge, token included, for a trusted out-of-band caller.

        A console prompt, a phone notification, or a test uses this to hold the
        token that satisfies an approval. Nothing that formats a string a model
        or a log will read may call it: use :meth:`approve` there.
        """
        context = await self._context_for(action, **kwargs)
        return self.policy.challenge(context)

    async def _context_for(self, action: str, **kwargs: Any) -> ActionContext:
        """Build the exact context an action will be authorised with.

        ``approve()`` and the action itself both go through this, so the digest a
        person approves is the digest the action is checked against.
        """
        page = await self.page()
        action = str(action)
        if action == "navigate":
            url = self.guardrail.check(str(kwargs.get("url") or ""))
            return self._context("navigate", url=url, args={"url": url})
        if action == "click":
            selector, label = await self._resolve(page, kwargs.get("mark_id"), kwargs.get("selector"))
            args = {
                "button": str(kwargs.get("button") or "left"),
                "click_count": int(kwargs.get("click_count") or 1),
            }
            return self._context("click", url=str(page.url), selector=selector, label=label, args=args)
        if action == "type_text":
            selector, label = await self._resolve(page, kwargs.get("mark_id"), kwargs.get("selector"))
            text = str(kwargs.get("text") or "")
            info = await self._label(page, selector)
            press_enter = bool(kwargs.get("press_enter"))
            args = {
                "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                "clear_first": bool(kwargs.get("clear_first", True)),
                "press_enter": press_enter,
                "in_form": bool(info.get("in_form")),
                # The policy has to be able to see what is being typed without
                # the text itself entering the digest, the receipt or a log.
                "text_destructive": bool(looks_destructive(text)),
            }
            return self._context("type_text", url=str(page.url), selector=selector, label=label, args=args)
        if action == "fill_secret":
            selector, label = await self._resolve(page, kwargs.get("mark_id"), kwargs.get("selector"))
            args = {"vault_key": str(kwargs.get("vault_key") or ""), "submit": bool(kwargs.get("submit"))}
            return self._context("fill_secret", url=str(page.url), selector=selector, label=label, args=args)
        if action == "select_option":
            selector, label = await self._resolve(page, kwargs.get("mark_id"), kwargs.get("selector"))
            args = {"value": kwargs.get("value"), "label": kwargs.get("label")}
            return self._context("select_option", url=str(page.url), selector=selector, label=label, args=args)
        if action == "upload_file":
            selector, label = await self._resolve(page, kwargs.get("mark_id"), kwargs.get("selector"))
            path = self._upload_target(kwargs.get("file_path"))
            args = {
                "file_name": path.name,
                "byte_size": int(path.stat().st_size),
                "file_sha256": sha256_file(path),
            }
            return self._context("upload_file", url=str(page.url), selector=selector, label=label, args=args)
        if action == "scroll":
            return self._context(
                "scroll",
                url=str(page.url),
                args={"direction": str(kwargs.get("direction") or "down"), "amount": int(kwargs.get("amount") or 600)},
            )
        if action == "wait_for":
            return self._context(
                "wait_for",
                url=str(page.url),
                selector=str(kwargs.get("selector") or ""),
                args={"text": kwargs.get("text"), "state": kwargs.get("state")},
            )
        if action == "extract":
            return self._context(
                "extract",
                url=str(page.url),
                selector=str(kwargs.get("selector") or ""),
                args={"mode": str(kwargs.get("mode") or "markdown")},
            )
        if action == "tabs":
            sub = str(kwargs.get("tabs_action") or kwargs.get("tabs") or "list").lower()
            target_url = kwargs.get("url")
            if sub == "new" and target_url:
                # The host that matters is the one the new tab opens, not the one
                # the current tab is on: passing page.url here checked the old
                # origin and let any URL through.
                target_url = await self.guardrail.acheck(str(target_url), resolve=True)
            return self._context(
                "tabs_" + sub,
                url=str(target_url or page.url),
                args={"tab_id": kwargs.get("tab_id"), "url": target_url},
            )
        if action == "download":
            selector, label = await self._resolve(page, kwargs.get("mark_id"), kwargs.get("selector"))
            return self._context("download", url=str(page.url), selector=selector, label=label, args={})
        raise BrowserPolicyError(f"browser: unknown action {action!r}")

    # ------------------------------------------------------------- actions
    async def navigate(self, url: str, *, approval_token: Optional[str] = None) -> Dict[str, Any]:
        page = await self.page()
        # resolve=True: a name is only cleared once its records are checked.
        target = self.guardrail.check(url, resolve=True)
        context = self._context("navigate", url=target, args={"url": target})
        risk, challenge = self.policy.authorize(context, approval_token)
        await page.goto(target)
        # A redirect, a meta refresh or a script can land somewhere the guardrail
        # never saw; this is the second look, and it needs no route layer.
        self._check_final_url(str(page.url))
        self.loop.reset()
        self._invalidate()
        return self._result("navigate", risk, challenge, {"url": str(page.url)})

    async def observe(
        self, *, include_screenshot: bool = True, full_page: bool = False
    ) -> Dict[str, Any]:
        page = await self.page()
        mask = self.bridge.masking if self.bridge is not None else None
        observation: PageObservation = await self.som.observe(
            page, include_screenshot=include_screenshot, full_page=full_page, mask=mask
        )
        self._map = SoMMap(observation.url, observation.dom_hash, observation.elements)
        text = observation.to_text()
        if self.redactor is not None:
            text = self.redactor.redact(text)
        return {
            "ok": True,
            "action": "observe",
            "risk": SAFE,
            "text": text,
            "observation": observation.as_dict(),
            "screenshot_png": observation.screenshot_png,
        }

    async def click(
        self,
        *,
        mark_id: Optional[int] = None,
        selector: Optional[str] = None,
        button: str = "left",
        click_count: int = 1,
        approval_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        page = await self.page()
        selector, label = await self._resolve(page, mark_id, selector)
        args = {"button": button, "click_count": int(click_count)}
        context = self._context("click", url=str(page.url), selector=selector, label=label, args=args)
        risk, challenge = self.policy.authorize(context, approval_token)
        await page.click(selector, button=button, click_count=int(click_count))
        await self._record(page, "click", selector)
        return self._result("click", risk, challenge, {"target": selector, "label": label})

    async def type_text(
        self,
        text: str,
        *,
        mark_id: Optional[int] = None,
        selector: Optional[str] = None,
        clear_first: bool = True,
        press_enter: bool = False,
        approval_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        page = await self.page()
        selector, label = await self._resolve(page, mark_id, selector)
        info = await self._label(page, selector)
        args = {
            "text_sha256": hashlib.sha256(str(text).encode("utf-8")).hexdigest(),
            "clear_first": bool(clear_first),
            "press_enter": bool(press_enter),
            "in_form": bool(info.get("in_form")),
            "text_destructive": bool(looks_destructive(str(text))),
        }
        context = self._context("type_text", url=str(page.url), selector=selector, label=label, args=args)
        risk, challenge = self.policy.authorize(context, approval_token)
        await page.type_text(selector, text, clear_first=clear_first, press_enter=press_enter)
        await self._record(page, "type_text", selector)
        return self._result("type_text", risk, challenge, {"target": selector, "length": len(str(text))})

    async def fill_secret(
        self,
        vault_key: str,
        *,
        mark_id: Optional[int] = None,
        selector: Optional[str] = None,
        submit: bool = False,
        approval_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        if self.bridge is None:
            raise BrowserPolicyError("browser: no credential bridge is configured, so no secret can be filled")
        page = await self.page()
        selector, label = await self._resolve(page, mark_id, selector)
        args = {"vault_key": str(vault_key), "submit": bool(submit)}
        context = self._context("fill_secret", url=str(page.url), selector=selector, label=label, args=args)
        risk, challenge = self.policy.authorize(context, approval_token)
        # The bridge re-checks the domain and is the only thing that ever holds
        # the plaintext; the operator sees a receipt.
        receipt = await self.bridge.fill_secret(page, vault_key, selector=selector, submit=submit)
        await self._record(page, "fill_secret", selector)
        return self._result("fill_secret", risk, challenge, {"target": selector, "receipt": receipt})

    async def select_option(
        self,
        *,
        value: Optional[str] = None,
        label: Optional[str] = None,
        mark_id: Optional[int] = None,
        selector: Optional[str] = None,
        approval_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        page = await self.page()
        selector, element_label = await self._resolve(page, mark_id, selector)
        args = {"value": value, "label": label}
        context = self._context("select_option", url=str(page.url), selector=selector, label=element_label, args=args)
        risk, challenge = self.policy.authorize(context, approval_token)
        await page.select_option(selector, value=value, label=label)
        await self._record(page, "select_option", selector)
        return self._result("select_option", risk, challenge, {"target": selector})

    async def scroll(
        self, direction: str = "down", amount: int = 600, mark_id: Optional[int] = None
    ) -> Dict[str, Any]:
        page = await self.page()
        context = self._context(
            "scroll", url=str(page.url), args={"direction": direction, "amount": int(amount)}
        )
        risk, challenge = self.policy.authorize(context, None)
        if mark_id is not None:
            selector, _label = await self._resolve(page, mark_id, None)
            await page.evaluate(
                "(() => { const el = document.querySelector(%s); if (el) el.scrollIntoView({block:'center'}); })()"
                % json.dumps(selector)
            )
        else:
            await page.scroll(direction=direction, amount=int(amount))
        await self._record(page, "scroll", f"{direction}:{amount}")
        return self._result("scroll", risk, challenge, {"direction": direction, "amount": int(amount)})

    async def wait_for(
        self,
        *,
        selector: Optional[str] = None,
        text: Optional[str] = None,
        state: str = "networkidle",
        timeout_ms: int = 10000,
    ) -> Dict[str, Any]:
        page = await self.page()
        context = self._context(
            "wait_for",
            url=str(page.url),
            selector=str(selector or ""),
            args={"text": text, "state": state},
        )
        risk, challenge = self.policy.authorize(context, None)
        await page.wait_for(selector=selector, text=text, state=state, timeout_ms=int(timeout_ms))
        return self._result("wait_for", risk, challenge, {"state": state})

    async def extract(self, mode: str = "markdown", selector: Optional[str] = None) -> Dict[str, Any]:
        page = await self.page()
        mode = str(mode or "markdown").lower()
        expression = build_extract_js(mode, selector)
        context = self._context("extract", url=str(page.url), selector=str(selector or ""), args={"mode": mode})
        risk, challenge = self.policy.authorize(context, None)
        await self.som.cleanup(page)
        content = str(await page.evaluate(expression) or "")
        if self.redactor is not None:
            content = self.redactor.redact(content)
        return self._result(
            "extract", risk, challenge, {"mode": mode, "content": content, "characters": len(content)}
        )

    async def tabs(
        self,
        action: str = "list",
        *,
        tab_id: Optional[str] = None,
        url: Optional[str] = None,
        approval_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        page = await self.page()
        sub = str(action or "list").lower()
        target_url = url
        if sub == "new" and target_url:
            # The domain check has to see the host being opened. This used to
            # pass page.url, so a new tab to a blocked host was checked against
            # the tab it was opened from.
            target_url = await self.guardrail.acheck(str(target_url), resolve=True)
        context = self._context(
            "tabs_" + sub, url=str(target_url or page.url), args={"tab_id": tab_id, "url": target_url}
        )
        risk, challenge = self.policy.authorize(context, approval_token)
        result = await self.session.tabs(sub, tab_id=tab_id, url=target_url)
        if sub == "new" and isinstance(result, dict) and result.get("url"):
            self._check_final_url(str(result["url"]))
        if sub in ("switch", "new", "close"):
            self._page = None
            self._invalidate()
        return self._result("tabs", risk, challenge, {"tabs": result})

    async def upload_file(
        self,
        file_path: str,
        *,
        mark_id: Optional[int] = None,
        selector: Optional[str] = None,
        approval_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        page = await self.page()
        path = self._upload_target(file_path)
        selector, label = await self._resolve(page, mark_id, selector)
        args = {
            "file_name": path.name,
            "byte_size": int(path.stat().st_size),
            "file_sha256": sha256_file(path),
        }
        context = self._context("upload_file", url=str(page.url), selector=selector, label=label, args=args)
        risk, challenge = self.policy.authorize(context, approval_token)
        # The token covered a digest of the file's bytes. Hashing again here
        # closes the window between the digest and the page call: a file swapped
        # for another one with the same name and size is refused, not uploaded.
        if sha256_file(path) != args["file_sha256"]:
            raise BrowserPolicyError(
                "browser: the upload file changed after it was approved; the digest no longer matches"
            )
        await page.set_input_files(selector, str(path))
        await self._record(page, "upload_file", selector)
        return self._result("upload_file", risk, challenge, {"target": selector, "file_name": path.name})

    async def download(
        self,
        *,
        mark_id: Optional[int] = None,
        selector: Optional[str] = None,
        constraints: Optional[Any] = None,
        approval_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Click a download, keep it inside the byte limit, hand it to delivery."""
        page = await self.page()
        selector, label = await self._resolve(page, mark_id, selector)
        context = self._context("download", url=str(page.url), selector=selector, label=label)
        risk, challenge = self.policy.authorize(context, approval_token)
        # Downloads land inside the delivery engine's staging area when there is
        # one, because a file outside the workspace roots is a file the engine is
        # right to refuse. Quarantine first, then deliver.
        destination = self.download_dir
        if self.delivery is not None:
            destination = str(Path(getattr(self.delivery, "staging_dir", destination)) / "downloads")
        download: DownloadResult = await page.download(
            selector, max_bytes=self.config.max_download_bytes, destination=destination
        )
        await self._record(page, "download", selector)
        result = self._result(
            "download",
            risk,
            challenge,
            {
                "file_name": download.suggested_filename,
                "byte_size": download.byte_size,
                "sha256": download.sha256,
            },
        )
        if self.delivery is not None:
            # deliver_download, not deliver: the file goes into quarantine, its
            # digest is recomputed there and compared with the one the driver
            # reported, and only a match reaches the delivery path. Calling
            # deliver() here would skip both steps on the only path that runs in
            # production.
            delivery = self.delivery.deliver_download(
                download, constraints, expected_sha256=download.sha256
            )
            result["delivery"] = delivery.as_dict()
        return result

    # -------------------------------------------------------------- session
    async def save_session_state(self, store: EncryptedSessionStore) -> Dict[str, Any]:
        state = await self.session.storage_state()
        return store.save(state)

    async def restore_session_state(self, store: EncryptedSessionStore) -> Dict[str, Any]:
        state = store.load()
        await self.session.set_storage_state(state)
        self._page = None
        self._invalidate()
        return {"cookies": len(state.get("cookies") or []), "origins": len(state.get("origins") or [])}

    async def close(self) -> None:
        await self.session.close()
        self._page = None
        self._invalidate()


class BrowserSessionManager:
    """Owns the browser process: one lazy launch, one clean teardown.

    Nothing is started until the first action, so a run that never browses never
    pays for a browser. ``close()`` is safe to call twice and is what the
    ``finally`` in a caller's loop should use; a Chromium that outlives the
    process is a leaked process.
    """

    def __init__(
        self,
        config: Optional[BrowserConfig] = None,
        *,
        session_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.config = config or BrowserConfig()
        self._session_factory = session_factory
        self._session: Optional[BrowserSession] = None
        self._closed = False

    async def session(self) -> BrowserSession:
        if self._closed:
            raise DriverError("browser: this session manager is closed")
        if self._session is None:
            if self._session_factory is not None:
                self._session = await self._session_factory()
            else:
                self._session = await PlaywrightBrowserDriver.launch(self.config)
        return self._session

    async def operator(self, **kwargs: Any) -> BrowserOperator:
        session = await self.session()
        kwargs.setdefault("config", self.config)
        return BrowserOperator(session, **kwargs)

    async def close(self) -> None:
        self._closed = True
        if self._session is not None:
            try:
                await self._session.close()
            finally:
                self._session = None

    async def __aenter__(self) -> "BrowserSessionManager":
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.close()


def operator_from_settings(
    settings: Any,
    session: BrowserSession,
    *,
    vault: Any = None,
    redactor: Optional[SecretRedactor] = None,
    gate: Any = None,
    delivery: Any = None,
    on_challenge: Optional[Callable[[ApprovalChallenge], None]] = None,
) -> BrowserOperator:
    """Wire an operator the way the console does: settings, vault, policy, bridge."""
    config = BrowserConfig.from_settings(settings)
    policy = policy_from_settings(settings, gate=gate, on_challenge=on_challenge)
    bridge = None
    if vault is not None:
        bridge = CredentialBridge(
            vault,
            redactor=redactor,
            gate=gate,
            allow_insecure=bool(getattr(settings, "browser_allow_local_test_urls", False)),
        )
    return BrowserOperator(
        session,
        config=config,
        policy=policy,
        bridge=bridge,
        redactor=redactor,
        delivery=delivery,
        download_dir=config.download_dir or str(Path(getattr(settings, "workspace_dir", "workspace")) / "downloads"),
    )
