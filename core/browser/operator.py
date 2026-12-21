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
import math
import re
import socket
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

from core.browser.credentials import CredentialBridge, DomainMismatch, EncryptedSessionStore, host_of
from core.browser.consent import build_consent_js, choose
from core.browser.transfers import TransferRefused, check_upload
from core.browser.recovery import (
    CircuitBreaker,
    RecoveryConfig,
    RecoveryError,
    build_config,
    run as run_with_recovery,
    wait_for_stable_dom,
)
from core.browser.extract import (
    ExtractionError,
    MAX_ITEMS,
    MAX_PAGES,
    MAX_SCROLLS,
    MAX_SELECTOR_CHARS,
    MAX_TOTAL_BYTES,
    SchemaError,
    build_extract_js as build_record_js,
    extract_spec,
    record_key,
    validate_records,
)
from core.browser.dialogs import (
    DialogController,
    DialogDecision,
    DialogEvent,
    looks_sensitive,
)
from core.browser.driver import (
    BrowserSession,
    DownloadResult,
    DriverError,
    FrameInfo,
    PageDriver,
    PlaywrightBrowserDriver,
    RequestCheck,
    sha256_file,
)
from core.browser.policy import (
    RISK_ORDER,
    ActionContext,
    ApprovalChallenge,
    BrowserPolicy,
    BrowserPolicyError,
    CRITICAL,
    GUARDED,
    SAFE,
    looks_destructive,
    policy_from_settings,
    split_key,
    validate_key,
    COMMIT_BASES,
)
from core.browser.som import (
    ElementDescriptor,
    PageObservation,
    SoMError,
    SoMGrounder,
    SoMMap,
    StaleSoMMap,
    fingerprint_selector,
    som_label_js,
    som_scroll_js,
)
from core.browser.visual import ResolvedVisualTarget, VisualGrounder, VisualGroundingError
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
    #: Where an upload may come from. Empty means the operator's own download
    #: directory plus the delivery engine's staging area, which is the fail-closed
    #: answer; a caller with a real workspace names it here.
    upload_roots: Tuple[str, ...] = ()
    observation_budget: int = 6000
    max_download_bytes: int = 100 * 1024 * 1024
    #: The download and upload types this operator will accept, as extensions.
    #: Empty means the default: the dangerous-extension denylist plus the magic
    #: check. A caller that names types gets exactly those, and the denylist and
    #: the magic check still apply, so an allowlist can only narrow.
    allowed_extensions: Tuple[str, ...] = ()
    download_dir: str = ""
    session_state_path: str = ""
    #: A coordinate click on an element the page did not describe is a blind
    #: click. A cross-origin iframe is already critical; this makes every blind
    #: click critical too, which is what a cautious operator wants and what a
    #: canvas app cannot live with by default.
    strict_blind_clicks: bool = False
    #: The domains this browser may visit, as the policy sees them. At launch
    #: every one is resolved, validated and mapped with --host-resolver-rules,
    #: and every other name fails to resolve. Empty means no pin: the operator's
    #: URL guard stays the boundary, and a browser with no allowlist has nothing
    #: to enumerate.
    allowed_domains: Tuple[str, ...] = ()
    #: Whether a page may pull styles, scripts and fonts from hosts outside the
    #: allowlist. Off by default: with it off the launch pin refuses every name
    #: nobody enumerated, which is the strongest boundary and renders a real site
    #: bare. On, the pin still holds for the allowed domains and the request guard
    #: still refuses every private destination, and every request is logged.
    allow_external_subresources: bool = False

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
            strict_blind_clicks=bool(getattr(settings, "browser_strict_blind_clicks", False)),
            allowed_domains=tuple(
                str(domain) for domain in (getattr(settings, "browser_allowed_domains", []) or [])),
            allow_external_subresources=bool(
                getattr(settings, "browser_allow_external_subresources", False)),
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

    def resolve_address(self, url: str) -> str:
        """The address this URL may be connected to, checked once and returned.

        The point is the return value: a caller that resolves the name again at
        connect time reopens the window between the check and the connection.
        This resolves once, judges every answer, and hands back the one the
        connection must use.
        """
        candidate = self.check(url, resolve=False)
        host = (urlsplit(candidate).hostname or "").lower().rstrip(".")
        return self._validated_addresses(host)[0]

    async def aresolve_address(self, url: str) -> str:
        """The same, off the event loop: a real pin resolves a real name."""
        return await asyncio.to_thread(self.resolve_address, url)

    def _check_resolution(self, host: str) -> None:
        """Resolve ``host`` and refuse if any answer is internal.

        Every answer is checked, not the first one: a name with one public and one
        private record is a name whose private record the browser may pick.

        A name that cannot be resolved is refused rather than allowed. The guard
        cannot see where it points, and the browser would fail on it anyway, so
        the only thing allowing it buys is the case where resolution fails in the
        guard and succeeds in the browser, which is exactly the rebinding window.
        """
        self._validated_addresses(host)

    def _validated_addresses(self, host: str) -> List[str]:
        """Every answer for ``host``, or a refusal naming the one that is internal."""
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
        validated: List[str] = []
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
            validated.append(str(address))
        return validated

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
  // What he can see first: a page can put "Place order" on the button and
  // aria-label="Close" on it, and grading the invisible word would let a
  // commitment through on a label nobody - the owner or the model - can read.
  let label = text || attr('aria-label') || attr('title') || '';
  if (!label && (attr('type') === 'submit' || attr('type') === 'button')) label = String(el.value || '');
  if (!label && el.labels && el.labels.length) {
    label = Array.from(el.labels).map((n) => (n.innerText || '').trim()).join(' ');
  }
  return {
    found: true,
    label: label.slice(0, 160),
    in_form: Boolean(el.form),
    tag: el.tagName.toLowerCase(),
    type: attr('type').toLowerCase(),
    role: attr('role').toLowerCase(),
    href: (el.href ? String(el.href) : ''),
    has_href: Boolean(el.hasAttribute && el.hasAttribute('href')),
    form_action: (el.form && el.form.action) ? String(el.form.action) : '',
    // A search landmark is not enough: a newsletter box in a header sits in one
    // on half the web, and Enter on it subscribes. The structural signals are the
    // input's own declared type or role, or a form that names a search.
    search_box: Boolean(
      attr('type') === 'search' || attr('role') === 'searchbox'
      || (el.form && (String(el.form.getAttribute('role') || '') === 'search'
                      || /search/i.test(String(el.form.getAttribute('action') || ''))))
    ),
    in_tablist: Boolean(el.closest && el.closest('[role="tablist"]') !== null)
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


#: What is actually under a coordinate, so a blind click is never blind.
#:
#: It descends into open shadow roots and same-origin iframes because that is
#: where ``elementFromPoint`` has to be re-asked; a cross-origin iframe cannot be
#: inspected at all, and the answer says so instead of pretending it saw nothing.
HIT_TEST_JS = r"""
(() => {
  const x = %s;
  const y = %s;
  const textOf = (el) => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, ' ').trim();
  const attr = (el, name) => (el.getAttribute ? (el.getAttribute(name) || '') : '');
  const describe = (el, crossOrigin) => {
    if (!el) return {found: false, is_cross_origin_frame: false};
    let selector = '';
    try {
      if (window.__sovereignSoM && window.__sovereignSoM.selectorFor) {
        selector = window.__sovereignSoM.selectorFor(el, el.getRootNode ? el.getRootNode() : document);
      }
    } catch (err) { selector = ''; }
    const type = attr(el, 'type').toLowerCase();
    const tag = (el.tagName || '').toLowerCase();
    // A <button> renders its content, not its value attribute, so only a submit,
    // button or reset input has a value that is shown to a person.
    const isButton = tag === 'input' && (type === 'submit' || type === 'button' || type === 'reset');
    // A field's value is not a label: a password, a token or a one-time code
    // would otherwise be read out into an approval error.
    const label = attr(el, 'aria-label') || attr(el, 'title') || textOf(el) || (isButton ? String(el.value || '') : '');
    return {
      found: true,
      tag: el.tagName.toLowerCase(),
      role: attr(el, 'role') || el.tagName.toLowerCase(),
      label: String(label || '').slice(0, 160),
      in_form: Boolean(el.form),
      css_selector: selector || '',
      is_sensitive: type === 'password' || attr(el, 'autocomplete').toLowerCase().indexOf('password') >= 0,
      is_cross_origin_frame: Boolean(crossOrigin)
    };
  };
  let hit = null;
  try {
    hit = document.elementFromPoint(x, y);
  } catch (err) {
    return describe(null, true);
  }
  let guard = 0;
  while (hit && hit.shadowRoot && guard < 8) {
    let inner = null;
    try {
      inner = hit.shadowRoot.elementFromPoint(x, y);
    } catch (err) {
      // A shadow root that refuses the question is not a place we can see into.
      return describe(hit, true);
    }
    if (!inner || inner === hit) break;
    hit = inner;
    guard += 1;
  }
  // Iframes nest, so this is a loop, not an if: a cross-origin frame inside a
  // same-origin one is two hops down and must still be reported as unreadable.
  // Each hop subtracts its own rect from the running point, because a child's
  // coordinates are relative to its parent document, not to the top one.
  let cx = x;
  let cy = y;
  let depth = 0;
  while (hit && hit.tagName && hit.tagName.toLowerCase() === 'iframe') {
    if (depth >= 5) return describe(hit, true);
    const rect = hit.getBoundingClientRect();
    let doc = null;
    try {
      doc = hit.contentDocument;
    } catch (err) {
      return describe(hit, true);
    }
    if (!doc) return describe(hit, true);
    cx -= rect.left;
    cy -= rect.top;
    let inner = null;
    try {
      inner = doc.elementFromPoint(cx, cy);
    } catch (err) {
      return describe(hit, true);
    }
    let innerGuard = 0;
    while (inner && inner.shadowRoot && innerGuard < 8) {
      let deeper = null;
      try {
        deeper = inner.shadowRoot.elementFromPoint(cx, cy);
      } catch (err) {
        // Outside a try, this exception reached _hit_test and became hit = {},
        // which is the fail-open answer this whole walk exists to avoid.
        return describe(hit, true);
      }
      if (!deeper || deeper === inner) break;
      inner = deeper;
      innerGuard += 1;
    }
    if (!inner) return describe(hit, true);
    hit = inner;
    depth += 1;
  }
  return describe(hit, false);
})()
"""


#: What has focus, for a key press that names no element. A key with no target
#: goes to the active element, so that element is the one whose form membership
#: and label decide the risk of pressing Enter or Space.
FOCUS_JS = r"""
(() => {
  const attr = (el, name) => (el.getAttribute ? (el.getAttribute(name) || '') : '');
  const textOf = (el) => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, ' ').trim();
  // Text-entry controls carry a value, and a textarea's initial content IS its
  // value, so their text is never used as a label.
  const TEXT_ENTRY = /^(text|password|email|tel|url|search|number|date|datetime-local|month|time|week|color|file|hidden|range)$/;
  // A contenteditable element and a select hold what the person typed or chose,
  // and a select's textOf is every option's text run together, so neither is a
  // label either.
  const isTextEntry = (el, tag, type) => tag === 'textarea' || tag === 'select'
    || Boolean(el.isContentEditable)
    || (tag === 'input' && (type === '' || TEXT_ENTRY.test(type)));
  // A form can be outside the shadow root an element lives in, so the lookup
  // walks out to the host as well.
  const formOf = (node) => {
    let el = node;
    let guard = 0;
    while (el && guard < 12) {
      if (el.form) return el.form;
      if (el.closest) {
        try { const found = el.closest('form'); if (found) return found; } catch (err) { /* not a form */ }
      }
      const root = el.getRootNode ? el.getRootNode() : null;
      if (root && root.host) { el = root.host; guard += 1; continue; }
      break;
    }
    return null;
  };
  const describe = (el, crossOrigin) => {
    if (!el) return {found: false, label: '', in_form: false, tag: '', cross_origin: Boolean(crossOrigin)};
    const tag = (el.tagName || '').toLowerCase();
    const ownerBody = el.ownerDocument ? el.ownerDocument.body : null;
    if (tag === 'body' || tag === 'html' || (ownerBody && el === ownerBody)) {
      // The body of the focused document is not a control. Treating it as one
      // pulled a whole document's text in as a "label", which could match any
      // destructive word anywhere on the page.
      return {found: false, label: '', in_form: false, tag: tag, cross_origin: Boolean(crossOrigin)};
    }
    const type = attr(el, 'type').toLowerCase();
    const isButton = tag === 'input' && (type === 'submit' || type === 'button' || type === 'reset');
    const label = attr(el, 'aria-label') || attr(el, 'title')
      || (isTextEntry(el, tag, type) ? '' : textOf(el))
      || (isButton ? String(el.value || '') : '');
    return {
      found: true,
      label: String(label || '').slice(0, 160),
      in_form: Boolean(formOf(el)),
      tag: tag,
      cross_origin: Boolean(crossOrigin)
    };
  };
  const deepActive = (root, limit) => {
    let el = root ? root.activeElement : null;
    let guard = 0;
    while (el && el.shadowRoot && el.shadowRoot.activeElement && guard < limit) {
      el = el.shadowRoot.activeElement;
      guard += 1;
    }
    return el;
  };
  let el = deepActive(document, 8);
  let depth = 0;
  // Iframes nest, so this is a loop. At the cap, or when the frame cannot be
  // read, the answer is "focused inside a frame nobody can inspect", which the
  // operator treats as committing.
  while (el && el.tagName && el.tagName.toLowerCase() === 'iframe') {
    if (depth >= 5) return describe(el, true);
    let doc = null;
    try { doc = el.contentDocument; } catch (err) { return describe(el, true); }
    if (!doc) return describe(el, true);
    let inner = null;
    try {
      inner = deepActive(doc, 8);
    } catch (err) {
      return describe(el, true);
    }
    if (!inner) return describe(el, true);
    el = inner;
    depth += 1;
  }
  return describe(el, false);
})()
"""


def _cap(value: Any, name: str, ceiling: int) -> int:
    """A whole-number cap, refused rather than clamped when it is out of range."""
    try:
        number = int(_visual_number(value, name, integral=True))
    except VisualGroundingError as exc:
        raise BrowserPolicyError(f"browser: {exc}") from exc
    if number < 1 or number > ceiling:
        raise BrowserPolicyError(f"browser: {name} has to be between 1 and {ceiling}, not {number}")
    return number


def _visual_number(value: Any, name: str, *, integral: bool = False) -> float:
    """A finite number from a resolved target, or a refusal.

    ``bool`` is a subclass of ``int`` in Python, so True would otherwise sail
    through as 1 and become a click at coordinate one.
    """
    if isinstance(value, bool):
        raise VisualGroundingError(f"{name} has to be a number, not a boolean")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise VisualGroundingError(f"{name} has to be numeric, not {value!r}") from exc
    if not math.isfinite(number):
        raise VisualGroundingError(f"{name} has to be finite, not {value!r}")
    if integral and number != int(number):
        raise VisualGroundingError(f"{name} has to be a whole number, not {value!r}")
    return number


def _is_search_box(info: Dict[str, Any]) -> bool:
    """Whether the element is the site's own search box.

    The probe answers this itself when it can. The two things every search box
    carries are checked here as well, because the mark-based path reads a smaller
    description: ``type="search"`` and ``role="searchbox"``. A plain text input
    inside a search form is only recognised by the probe, so where the smaller
    description is used the answer is "not a search box" - which asks the owner
    rather than typing into something else.
    """
    if info.get("search_box"):
        return True
    element_type = str(info.get("type") or "").lower()
    role = str(info.get("role") or "").lower()
    return element_type == "search" or role == "searchbox"


@dataclass(frozen=True)
class ResolvedTarget:
    """One target, fully described: where it is, and what it is called.

    The frame and the shadow path are part of the target rather than part of the
    call because they are part of the *identity* of the element: ``#submit`` in
    the top document and ``#submit`` in an embedded frame are two different
    buttons, and an approval for one must not be spendable on the other.
    """

    selector: str
    label: str = ""
    frame_id: str = "main"
    frame_url: str = ""
    is_cross_origin: bool = False
    shadow_path: Tuple[str, ...] = ()
    in_form: bool = False
    element_type: str = ""
    #: The element's ARIA role, when it has one. A ``<div role="button">`` commits
    #: exactly like a ``<button>`` and carries no label the policy could trust.
    role: str = ""
    #: Where a link points, when the element is one. The scope needs it: a click
    #: that leaves the site the owner named is not reading, it is going elsewhere.
    href: str = ""
    #: Whether the element really carries an href, and whether the probe said so at
    #: all. An anchor with no href is a control the page runs, and a page that does
    #: not report the fact is graded the way it was before, not worse.
    has_href: bool = False
    href_known: bool = False
    #: The element's tag, lower case, so the policy can tell a link from a control.
    tag: str = ""
    #: The URL a form on this element would submit to. A search box whose form
    #: posts to another site is a search that leaves the site.
    form_action: str = ""
    #: Whether this element is the site's own search box. The `search` action is
    #: free only here, so the model cannot call a comment box a search.
    search_box: bool = False
    #: Whether the element sits inside a ``role="tablist"``: a tab shows another
    #: part of the same page, which is reading.
    in_tablist: bool = False
    mark_id: Optional[int] = None

    def as_dict(self) -> Dict[str, Any]:
        return {
            "selector": self.selector,
            "label": self.label,
            "frame_id": self.frame_id,
            "frame_url": self.frame_url,
            "is_cross_origin": self.is_cross_origin,
            "shadow_path": list(self.shadow_path),
            "in_form": self.in_form,
            "element_type": self.element_type,
            "role": self.role,
            "href": self.href,
            "has_href": self.has_href,
            "href_known": self.href_known,
            "tag": self.tag,
            "form_action": self.form_action,
            "search_box": self.search_box,
            "in_tablist": self.in_tablist,
            "mark_id": self.mark_id,
        }

    def element_args(self) -> Dict[str, Any]:
        """What a click or a search tells the policy about this element.

        The facts the page reported travel with the action: what the element is,
        where a link goes, and whether a form on it would submit elsewhere. A
        click and the challenge that approves it both come from here, so the
        digest a person approves is the digest the click is checked against.
        ``has_href`` is passed only when the page answered, so a driver that
        cannot tell is graded the way it was before instead of being assumed to
        be a control.
        """
        args: Dict[str, Any] = {
            "in_form": bool(self.in_form),
            "element_type": str(self.element_type or ""),
            "role": str(self.role or ""),
            "href": str(self.href or ""),
            "tag": str(self.tag or ""),
            "form_action": str(self.form_action or ""),
            "search_box": bool(self.search_box),
            "in_tablist": bool(self.in_tablist),
        }
        if self.href_known:
            args["has_href"] = bool(self.has_href)
        return args


def _effective_port(parts: Any) -> Optional[int]:
    """The port a URL connects to, or None when the URL is not a web origin."""
    if parts.scheme.lower() not in ("http", "https"):
        return None
    if not (parts.hostname or "").strip():
        return None
    if parts.port is not None:
        return int(parts.port)
    return 443 if parts.scheme.lower() == "https" else 80


def _extension_allowlist(value: Any, fallback: Any = ()) -> Optional[Tuple[str, ...]]:
    """Normalise an extension allowlist, or refuse it.

    A bare string is refused rather than iterated: ``".pdf"`` would become
    ``".", "p", "d", "f"`` and quietly allow every one-letter extension. Items are
    lower-cased and given a leading dot, so ``"PDF"`` and ``".pdf"`` are the same
    type. An empty list is not a request to widen: passing ``[]`` to a caller
    that has a configured ``allowed_extensions`` leaves that configuration in
    place, because "I did not name any" and "I name none at all" are different
    answers. ``None`` means the same thing - it falls back to the configuration
    too - so an empty value of any kind never widens anything. With nothing
    configured, empty still means "no allowlist": the default denylist plus the
    magic check, which is the narrower behaviour.
    """
    source = value
    if source is None:
        source = fallback
    elif isinstance(source, (list, tuple, set, frozenset)) and not source:
        # ``[]`` used to fall through to ``None`` below and widen a configured
        # allowlist back to the denylist. It now means "leave the configuration
        # alone".
        source = fallback
    if source is None or (isinstance(source, (list, tuple, set, frozenset)) and not source):
        return None
    if isinstance(source, (str, bytes)) or not isinstance(source, (list, tuple, set, frozenset)):
        raise BrowserPolicyError(
            "browser: allowed_extensions has to be a list of extensions, not a single string")
    cleaned: List[str] = []
    for item in source:
        if not isinstance(item, str) or not item.strip():
            raise BrowserPolicyError("browser: every allowed extension has to be a non-empty string")
        text = item.strip().lower()
        cleaned.append(text if text.startswith(".") else "." + text)
    return tuple(cleaned) if cleaned else None


def _host_key(host: str) -> str:
    """The exact host a site record is keyed by: lower case, no port, no dot."""
    value = str(host or "").strip().lower().rstrip(".")
    if "://" in value:
        # urlsplit keeps a trailing dot in the hostname ("Example.COM." is a
        # legal absolute name), so the dot comes off after the split as well.
        value = (urlsplit(value).hostname or "").rstrip(".")
    else:
        authority = value.split("/")[0]
        if authority.startswith("["):
            # An IPv6 literal has colons inside it: splitting on ":" returned
            # "[" for "[::1]:8080". The brackets are the authority's, not the
            # host's, so they come off and the literal inside them is the key.
            closing = authority.find("]")
            value = authority[1:closing] if closing != -1 else authority.lstrip("[")
        else:
            value = authority.split(":")[0]
    if not value:
        raise BrowserPolicyError("browser: a session needs a host")
    return value


def _same_origin(left: str, right: str) -> bool:
    """Exact origin: scheme, host and effective port all equal.

    Used inside a single read, where a page that was opened and checked on one
    origin has no legitimate reason to move to another one mid-read. A URL that
    is not a web origin at all answers False, so ``file:`` and ``javascript:``
    never compare equal to anything.
    """
    try:
        a = urlsplit(left)
        b = urlsplit(right)
    except ValueError:
        return False
    try:
        from_port = _effective_port(a)
        to_port = _effective_port(b)
    except ValueError:
        # .port raises on a malformed or out-of-range port.
        return False
    if from_port is None or to_port is None:
        return False
    return (a.scheme.lower(), (a.hostname or "").lower(), from_port) == \
        (b.scheme.lower(), (b.hostname or "").lower(), to_port)


def _same_host_or_upgrade(left: str, right: str) -> bool:
    """Same host and port, or the one upgrade a site may legitimately make.

    Pagination may follow ``http`` on port 80 to ``https`` on port 443 and
    nothing else: a downgrade, a change of port, or a move to another host is
    refused, because each of them changes which server the read is talking to.
    """
    try:
        a = urlsplit(left)
        b = urlsplit(right)
    except ValueError:
        return False
    if (a.hostname or "").lower() != (b.hostname or "").lower():
        return False
    try:
        from_port = _effective_port(a)
        to_port = _effective_port(b)
    except ValueError:
        return False
    if from_port is None or to_port is None:
        return False
    from_scheme = a.scheme.lower()
    to_scheme = b.scheme.lower()
    if (from_scheme, from_port) == (to_scheme, to_port):
        return True
    return (from_scheme, from_port, to_scheme, to_port) == ("http", 80, "https", 443)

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
        visual_grounder: Optional[VisualGrounder] = None,
        recovery: Optional[RecoveryConfig] = None,
        site_memory: Optional[Any] = None,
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
        # Native dialogs are answered here, immediately, by a controller that can
        # never wait for a person: Playwright freezes the page until the handler
        # returns, so an approval round trip inside it would hold the page's own
        # JavaScript hostage.
        self.dialogs = DialogController(redactor=redactor, clock=self.clock)
        self.visual = visual_grounder
        # Bounded retry is only ever applied to work that can be repeated; the
        # breaker is per host, so one dead host cannot stall the rest.
        self.recovery = recovery or build_config()
        self.memory = site_memory
        self.breaker = CircuitBreaker(
            failures=self.recovery.circuit_failures,
            cooldown_s=self.recovery.circuit_cooldown_s,
            clock=lambda: self.clock(),
        )
        self._map: Optional[SoMMap] = None
        self._page: Optional[PageDriver] = None
        #: Every request the page made, in order: the host it went to, what it was
        #: for, and whether it was allowed. A policy that lets a page talk to the
        #: wider internet owes the person an answer to "who did it talk to".
        self.request_log: List[Dict[str, Any]] = []
        self._request_log_limit = 500
        self._guard_installed = False
        self._dialog_installed = False

    # ------------------------------------------------------------- helpers
    async def page(self) -> PageDriver:
        if self._page is None:
            await self._install_request_guard()
            self._page = await self.session.page()
            await self._install_dialog_handler()
        return self._page

    async def restore_session(self, host: str) -> int:
        """Load the cookies saved for this exact host into the session.

        Every failure here is a refusal, never a quiet empty session: no site
        memory attached is a refusal, a host the guardrail blocks raises out of
        ``load_cookies``, and a memory with no master key raises there too
        because there is no plaintext fallback. Values that come back are
        registered with the redactor inside ``load_cookies``.
        """
        if self.memory is None:
            raise BrowserPolicyError(
                "browser: no site memory is attached, so there is no session to restore")
        key = _host_key(host)
        cookies = self.memory.load_cookies(key, guardrail=self.guardrail)
        if not cookies:
            return 0
        # The session replaces its context, so the request guard and the dialog
        # handler are re-attached by the driver and by page() respectively.
        await self.session.set_storage_state({"cookies": cookies, "origins": []})
        self._page = None
        return len(cookies)

    async def save_session(self, host: str, *, enabled: bool = False) -> int:
        """Save this exact host's cookies, and only when the caller opts in.

        An unauthenticated or throwaway session must not write cookies to disk by
        accident, so saving is opt-in per call. A cookie is kept when its domain
        attribute, with one leading dot removed, is this host: ``example.com``
        and ``.example.com`` are both kept for host ``example.com``, and
        ``sub.example.com`` is not. The leading dot is stripped because it marks
        a domain cookie, not a different host - the browser sends a
        ``.example.com`` cookie to ``example.com`` as well, so dropping it here
        would lose the session this call exists to save. The consequence is
        stated rather than implied: a domain cookie that also reaches this
        host's subdomains is stored, and no suffix matching is done here or in
        the store, so ``sub.example.com``'s own cookie is never saved under
        ``example.com``.
        """
        if not enabled:
            raise BrowserPolicyError(
                "browser: saving cookies is opt-in; pass enabled=True to write them")
        if self.memory is None:
            raise BrowserPolicyError(
                "browser: no site memory is attached, so there is nowhere to save the session")
        key = _host_key(host)
        state = await self.session.storage_state()
        kept = [
            cookie for cookie in (state.get("cookies") or [])
            if str(cookie.get("domain") or "").removeprefix(".").lower() == key
        ]
        saved = self.memory.save_cookies(key, kept)
        return int(saved.get("cookies") or 0)

    async def _install_dialog_handler(self) -> None:
        """Register the dialog controller on the session, once, before any click.

        The session re-attaches it on a new tab and after ``set_storage_state``;
        this is the first attachment, and a session without the seam (a minimal
        double) is not an error.
        """
        if self._dialog_installed:
            return
        installer = getattr(self.session, "set_dialog_handler", None)
        if installer is None:
            return
        self._dialog_installed = True
        await installer(self.dialogs.handle)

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
            # A refusal is the interesting half of the log: "who did it talk to"
            # includes the hosts it was stopped from talking to.
            self._log_request(url, request, allowed=False, reason="refused by the url guard")
            return False
        if request.is_navigation and request.is_main_frame:
            if not self.policy.domain_allowed(host_of(url)):
                self._log_request(url, request, allowed=False, reason="not in the allowlist")
                return False
        self._log_request(url, request, allowed=True)
        return True

    def _log_request(self, url: str, request: Any, *, allowed: bool, reason: str = "") -> None:
        """Record one outbound request. Bounded, so a long session cannot grow it."""
        entry = {
            "host": host_of(url),
            "resource_type": str(getattr(request, "resource_type", "") or ""),
            "navigation": bool(getattr(request, "is_navigation", False)),
            "allowed": bool(allowed),
        }
        if reason:
            entry["reason"] = reason
        self.request_log.append(entry)
        if len(self.request_log) > self._request_log_limit:
            del self.request_log[: len(self.request_log) - self._request_log_limit]

    def network_log(self) -> List[Dict[str, Any]]:
        """The requests this page made, oldest first."""
        return [dict(entry) for entry in self.request_log]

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

    async def _frame_evaluate(self, page: PageDriver, frame_id: Optional[str], expression: str) -> Any:
        """One expression inside one frame, with the main frame as the default."""
        if frame_id in (None, "", "main"):
            return await page.evaluate(expression)
        runner = getattr(page, "frame_evaluate", None)
        if runner is None:
            return await page.evaluate(expression)
        return await runner(str(frame_id), expression)

    async def _label(
        self,
        page: PageDriver,
        selector: str,
        frame_id: str = "main",
        shadow_path: Sequence[str] = (),
    ) -> Dict[str, Any]:
        """One target's label, read in the frame and shadow root it lives in.

        A label read from the wrong root is a label for nothing, and this is the
        string the risk classifier reads, so the lookup has to happen where the
        element is: ``document.querySelector`` cannot see into a shadow root, and
        the top document cannot see into any iframe at all.
        """
        empty = {"found": False, "label": "", "in_form": False, "tag": "", "type": ""}
        try:
            info = await self._frame_evaluate(
                page, frame_id, som_label_js(selector, tuple(shadow_path or ()))
            )
        except Exception:  # noqa: BLE001 - a page that cannot be read is not a page we trust
            info = None
        if not isinstance(info, dict) or not info.get("found"):
            # The scanner may not be installed in a frame yet (a page that just
            # navigated), so the plain reader is the fallback rather than a
            # failure: an unlabelled target would skip the risk check entirely.
            if frame_id in (None, "", "main") and not shadow_path:
                try:
                    fallback = await page.evaluate(LABEL_JS % json.dumps(selector)) or {}
                except Exception:  # noqa: BLE001
                    return empty
                return fallback if isinstance(fallback, dict) else empty
            return empty
        return info

    async def _resolve_target(
        self,
        page: PageDriver,
        mark_id: Optional[int] = None,
        selector: Optional[str] = None,
        frame_id: Optional[str] = None,
        shadow_path: Sequence[str] = (),
    ) -> ResolvedTarget:
        """Everything about the element an action is aimed at.

        A mark id is answered from the map, so the frame, the shadow path and the
        cross-origin flag come with it. A bare selector has no map entry, so the
        frame is whatever the caller named and the shadow path is recovered from
        the map when that selector is on the current page.
        """
        if mark_id is not None:
            if self._map is None:
                raise SoMError("there is no map yet; call observe first, then use its mark ids")
            dom_hash = await self.som.dom_hash(page)
            self._map.ensure_fresh(str(page.url), dom_hash)
            element = self._map.get(int(mark_id))
            if frame_id not in (None, "") and str(frame_id) != element.frame_id:
                raise SoMError(
                    f"mark [{mark_id}] is in frame {element.frame_id!r}, not {frame_id!r}"
                )
            info = await self._label(page, element.css_selector, element.frame_id, element.shadow_path)
            return ResolvedTarget(
                selector=element.css_selector,
                label=str(info.get("label") or element.accessible_name),
                frame_id=element.frame_id or "main",
                frame_url=element.frame_url or str(page.url),
                is_cross_origin=bool(element.is_cross_origin),
                shadow_path=tuple(element.shadow_path),
                in_form=bool(info.get("in_form")),
                element_type=str(info.get("type") or element.input_type),
                role=str(info.get("role") or ""),
                href=str(info.get("href") or ""),
                has_href=bool(info.get("has_href")),
                href_known="has_href" in info,
                tag=str(info.get("tag") or element.tag or "").lower(),
                form_action=str(info.get("form_action") or ""),
                search_box=_is_search_box(info),
                in_tablist=bool(info.get("in_tablist")),
                mark_id=int(mark_id),
            )
        if not selector:
            raise SoMError("give a mark id from observe, or a css selector")
        target_frame = str(frame_id or "main")
        # A caller that names the host chain gets its label read in that root: the
        # consent path does exactly this, and without it the probe ran in the top
        # document and reported "no element matches" for a button it could see.
        shadow_path: Tuple[str, ...] = tuple(str(part) for part in shadow_path)
        frame_url = str(page.url)
        cross_origin = False
        if self._map is not None:
            for element in self._map.elements:
                if element.css_selector == str(selector) and element.frame_id == target_frame:
                    shadow_path = tuple(element.shadow_path)
                    frame_url = element.frame_url or frame_url
                    cross_origin = bool(element.is_cross_origin)
                    break
        info = await self._label(page, str(selector), target_frame, shadow_path)
        if not info.get("found"):
            raise SoMError(f"no element matches {selector!r} on this page")
        return ResolvedTarget(
            selector=str(selector),
            label=str(info.get("label") or ""),
            frame_id=target_frame,
            frame_url=frame_url,
            is_cross_origin=cross_origin,
            shadow_path=shadow_path,
            in_form=bool(info.get("in_form")),
            element_type=str(info.get("type") or ""),
            role=str(info.get("role") or ""),
            href=str(info.get("href") or ""),
            has_href=bool(info.get("has_href")),
            href_known="has_href" in info,
            tag=str(info.get("tag") or "").lower(),
            form_action=str(info.get("form_action") or ""),
            search_box=_is_search_box(info),
            in_tablist=bool(info.get("in_tablist")),
        )

    @staticmethod
    def _frame_args(target: ResolvedTarget) -> Dict[str, Any]:
        """The frame and shadow binding that goes into the approval digest.

        A token issued for ``#submit`` in the top document carries no frame, and
        an iframe target carries its frame id, so the two digests differ and one
        approval cannot be spent on the other. A main-frame target keeps the empty
        shape it had before frames existed, so existing approvals and callers are
        unaffected.
        """
        bound: Dict[str, Any] = {}
        if target.frame_id and target.frame_id != "main":
            bound["frame_id"] = target.frame_id
            bound["frame_url"] = target.frame_url
        if target.shadow_path:
            bound["shadow_path"] = list(target.shadow_path)
        return bound

    async def _resolve(
        self, page: PageDriver, mark_id: Optional[int], selector: Optional[str]
    ) -> Tuple[str, str]:
        """The selector and label of a target, for callers that need only those."""
        target = await self._resolve_target(page, mark_id, selector)
        return target.selector, target.label
    def _upload_target(self, file_path: Any,
                       allowed_extensions: Optional[Sequence[str]] = None) -> Path:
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
        # The delivery engine owns the root allowlist (resolve_within above). What
        # it cannot know is what the file is: a symlink, a device, an executable,
        # or one of the user's own secret files that happens to sit inside the
        # workspace. Those are refused here, before the digest is even taken.
        # The roots are the operator's own directories, not the file's parent: a
        # parent is always a root, which would make the check meaningless. With no
        # delivery engine the download directory is the only place an upload may
        # come from, and that is the fail-closed answer.
        roots = [Path(root) for root in (self.config.upload_roots or ())]
        if not roots:
            roots = [Path(self.download_dir)]
            staging = getattr(self.delivery, "staging_dir", None) if self.delivery is not None else None
            if staging:
                roots.append(Path(staging))
        try:
            check_upload(
                path,
                allowed_roots=roots,
                max_bytes=self.config.max_download_bytes,
                allowed_extensions=_extension_allowlist(
                    allowed_extensions, self.config.allowed_extensions),
            )
        except TransferRefused as exc:
            raise BrowserPolicyError(f"browser: {exc}") from exc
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
            target = await self._resolve_target(
                page, kwargs.get("mark_id"), kwargs.get("selector"), kwargs.get("frame_id")
            )
            # The same shadow path the action itself applies, or a click inside a
            # shadow root would be challenged under one identity and run under
            # another, and its own token would be refused as tampered.
            path = tuple(kwargs.get("shadow_path") or ())
            if path:
                # Re-resolve with the path, so the label is read in the root the
                # click will actually land in.
                target = await self._resolve_target(
                    page, kwargs.get("mark_id"), kwargs.get("selector"),
                    kwargs.get("frame_id"), shadow_path=path)
            args = {
                "button": str(kwargs.get("button") or "left"),
                "click_count": int(kwargs.get("click_count") or 1),
                # The same two facts the action itself reports, or a challenge
                # issued here would describe a different action than the click it
                # is meant to approve and every token would be refused as tampered.
                "in_form": bool(target.in_form),
                "element_type": str(target.element_type or ""),
                "role": str(target.role or ""),
                "href": str(target.href or ""),
            }
            args.update(target.element_args())
            args.update(self._frame_args(target))
            return self._context(
                "click", url=str(page.url), selector=target.selector, label=target.label, args=args
            )
        if action == "type_text":
            target = await self._resolve_target(
                page, kwargs.get("mark_id"), kwargs.get("selector"), kwargs.get("frame_id")
            )
            text = str(kwargs.get("text") or "")
            press_enter = bool(kwargs.get("press_enter"))
            args = {
                "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                "clear_first": bool(kwargs.get("clear_first", True)),
                "press_enter": press_enter,
                "in_form": bool(target.in_form),
                # The policy has to be able to see what is being typed without
                # the text itself entering the digest, the receipt or a log.
                "text_destructive": bool(looks_destructive(text)),
            }
            args.update(self._frame_args(target))
            return self._context(
                "type_text", url=str(page.url), selector=target.selector, label=target.label, args=args
            )
        if action == "search":
            # The same arguments the action itself builds, or a challenge issued
            # here would describe a different action than the search it approves
            # and its own token would be refused as tampered.
            target = await self._resolve_target(
                page, kwargs.get("mark_id"), kwargs.get("selector"), kwargs.get("frame_id")
            )
            text = str(kwargs.get("text") or "")
            args = {"text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}
            args.update(target.element_args())
            args.update(self._frame_args(target))
            return self._context(
                "search", url=str(page.url), selector=target.selector, label=target.label, args=args
            )
        if action == "fill_secret":
            target = await self._resolve_target(
                page, kwargs.get("mark_id"), kwargs.get("selector"), kwargs.get("frame_id")
            )
            args = {"vault_key": str(kwargs.get("vault_key") or ""), "submit": bool(kwargs.get("submit"))}
            args.update(self._frame_args(target))
            return self._context(
                "fill_secret", url=str(page.url), selector=target.selector, label=target.label, args=args
            )
        if action == "select_option":
            target = await self._resolve_target(
                page, kwargs.get("mark_id"), kwargs.get("selector"), kwargs.get("frame_id")
            )
            args = {"value": kwargs.get("value"), "label": kwargs.get("label")}
            args.update(self._frame_args(target))
            return self._context(
                "select_option", url=str(page.url), selector=target.selector, label=target.label, args=args
            )
        if action == "upload_file":
            target = await self._resolve_target(
                page, kwargs.get("mark_id"), kwargs.get("selector"), kwargs.get("frame_id")
            )
            path = self._upload_target(kwargs.get("file_path"))
            args = {
                "file_name": path.name,
                "byte_size": int(path.stat().st_size),
                "file_sha256": sha256_file(path),
            }
            args.update(self._frame_args(target))
            return self._context(
                "upload_file", url=str(page.url), selector=target.selector, label=target.label, args=args
            )
        if action == "press_key":
            validated = validate_key(str(kwargs.get("key") or ""))
            times = int(kwargs.get("repeat") or 1)
            if times < 1 or times > 20:
                raise BrowserPolicyError(f"browser: repeat must be between 1 and 20, not {times}")
            target, args, label = await self._press_key_target(
                page, validated, times, kwargs.get("mark_id"), kwargs.get("selector"), kwargs.get("frame_id")
            )
            return self._context(
                "press_key",
                url=str(page.url),
                selector=target.selector if target is not None else "",
                label=label,
                args=args,
            )
        if action == "hover":
            if kwargs.get("x") is not None or kwargs.get("y") is not None:
                px, py = self._point(page, kwargs.get("x"), kwargs.get("y"))
                return self._context("hover", url=str(page.url), args={"x": px, "y": py, "hit_kind": "point"})
            target = await self._resolve_target(
                page, kwargs.get("mark_id"), kwargs.get("selector"), kwargs.get("frame_id")
            )
            return self._context(
                "hover",
                url=str(page.url),
                selector=target.selector,
                label=target.label,
                args=self._frame_args(target),
            )
        if action == "drag_and_drop":
            moves = int(kwargs.get("steps") or 10)
            if moves < 1 or moves > 50:
                raise BrowserPolicyError(f"browser: steps must be between 1 and 50, not {moves}")
            start = None
            end = None
            if kwargs.get("source_mark_id") is not None or kwargs.get("source_selector"):
                start = await self._resolve_target(
                    page, kwargs.get("source_mark_id"), kwargs.get("source_selector"), kwargs.get("source_frame_id")
                )
            if kwargs.get("target_mark_id") is not None or kwargs.get("target_selector"):
                end = await self._resolve_target(
                    page, kwargs.get("target_mark_id"), kwargs.get("target_selector"), kwargs.get("target_frame_id")
                )
            from_point = self._point(page, *kwargs["source_xy"]) if kwargs.get("source_xy") else None
            to_point = self._point(page, *kwargs["target_xy"]) if kwargs.get("target_xy") else None
            args: Dict[str, Any] = {
                "steps": moves,
                "source_label": start.label if start is not None else "",
                "target_label": end.label if end is not None else "",
                "source_selector": start.selector if start is not None else "",
                "target_selector": end.selector if end is not None else "",
            }
            if from_point is not None:
                args["source_xy"] = [from_point[0], from_point[1]]
            if to_point is not None:
                args["target_xy"] = [to_point[0], to_point[1]]
            if start is not None:
                args.update({f"source_{key}": value for key, value in self._frame_args(start).items()})
            if end is not None:
                args.update({f"target_{key}": value for key, value in self._frame_args(end).items()})
            return self._context(
                "drag_and_drop",
                url=str(page.url),
                selector=end.selector if end is not None else "",
                label=end.label if end is not None else "",
                args=args,
            )
        if action == "click_at":
            px, py = self._point(page, kwargs.get("x"), kwargs.get("y"))
            hit, args = await self._click_at_args(
                page, px, py, str(kwargs.get("button") or "left"), int(kwargs.get("click_count") or 1)
            )
            return self._context(
                "click_at",
                url=str(page.url),
                selector=str(hit.get("css_selector") or ""),
                label=str(hit.get("label") or ""),
                args=args,
            )
        if action == "handle_dialog":
            args = self._dialog_args(
                str(kwargs.get("decision") or "dismiss").lower(),
                str(kwargs.get("dialog_type") or "confirm").lower(),
                str(kwargs.get("message_pattern") or ""),
                kwargs.get("prompt_text"),
            )
            return self._context("handle_dialog", url=str(page.url), args=args)
        if action == "locate_visual":
            return self._context(
                "locate_visual", url=str(page.url), args={"query": str(kwargs.get("query") or "")}
            )
        if action == "click_visual":
            # A visual click has no digest of its own: it resolves the target and
            # then runs click() or click_at(), and those are what a person
            # approves. approve("click_visual", query=..., target=<resolved>) is
            # the supported shape: the same resolved target is passed to
            # click_visual, so the vision model is not asked twice and the pixel
            # the token covers is the pixel that gets clicked.
            resolved = await self._visual_target(
                str(kwargs.get("query") or ""),
                target=kwargs.get("target"),
                min_confidence=float(kwargs.get("min_confidence") or 0.5),
            )
            if resolved.get("mark_id") is not None and str(resolved.get("strategy")) in (
                "mark_hit",
                "nearest_mark",
            ):
                return await self._context_for(
                    "click",
                    mark_id=int(resolved["mark_id"]),
                    button=kwargs.get("button") or "left",
                    click_count=kwargs.get("click_count") or 1,
                )
            return await self._context_for(
                "click_at",
                x=float(resolved.get("x") or 0.0),
                y=float(resolved.get("y") or 0.0),
                button=kwargs.get("button") or "left",
                click_count=kwargs.get("click_count") or 1,
            )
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
            target = await self._resolve_target(
                page, kwargs.get("mark_id"), kwargs.get("selector"), kwargs.get("frame_id")
            )
            return self._context(
                "download",
                url=str(page.url),
                selector=target.selector,
                label=target.label,
                args=self._frame_args(target),
            )
        raise BrowserPolicyError(f"browser: unknown action {action!r}")

    # ------------------------------------------------------------- actions
    async def navigate(self, url: str, *, approval_token: Optional[str] = None) -> Dict[str, Any]:
        page = await self.page()
        # resolve=True: a name is only cleared once its records are checked.
        target = self.guardrail.check(url, resolve=True)
        context = self._context("navigate", url=target, args={"url": target})
        risk, challenge = self.policy.authorize(context, approval_token)
        mark = self.dialogs.sequence()
        try:
            # repeatable=False: a navigation that timed out may still have
            # happened, and asking again could submit the same form twice.
            await run_with_recovery(
                lambda: page.goto(target),
                config=self.recovery,
                host=host_of(target),
                breaker=self.breaker,
                clock=lambda: self.clock(),
                repeatable=False,
            )
        except Exception as exc:  # noqa: BLE001 - a held beforeunload lands here
            # With no dialog listener Playwright accepts beforeunload itself. Once
            # one is registered it stops doing that and hands the dialog over, and
            # the controller's default is dismiss, which means "stay on the page".
            # So a navigation away from unsaved work waits and then fails, which is
            # the safe direction but an opaque error. Only the dialogs raised by
            # *this* goto count, and only a dismissal does: an accepted dialog or
            # one from earlier in the session says nothing about this navigation.
            pending = [
                event
                for event in self.dialogs.since(mark)
                if event.dialog_type == "beforeunload" and event.decision == "dismiss"
            ]
            if pending:
                raise BrowserPolicyError(
                    "browser: this page has a beforeunload handler and the navigation was held by "
                    "its dialog, which is dismissed by default to keep unsaved work. Arm "
                    "handle_dialog('accept', dialog_type='beforeunload', message_pattern=..., "
                    "approval_token=...) and navigate again."
                ) from exc
            raise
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
        # Native dialogs are merged in alongside the DOM alerts, in the same
        # shape and with the same prefix, because a page that just asked
        # "Delete this account?" is part of what the page looks like now.
        native = [event.alert_line() for event in self.dialogs.recent()]
        if native:
            observation.alerts = (native + list(observation.alerts))[:8]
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
        frame_id: Optional[str] = None,
        button: str = "left",
        click_count: int = 1,
        shadow_path: Sequence[str] = (),
        approval_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        # The path is checked before anything is resolved: a caller that knows the
        # host chain can name it, but it cannot be bolted onto a mark (that would
        # keep the mark's safe label and click something else), and a path that is
        # not a short list of selectors is refused rather than passed on.
        path: Tuple[str, ...] = ()
        if shadow_path:
            if mark_id is not None:
                raise BrowserPolicyError(
                    "browser: shadow_path cannot be combined with mark_id; name the element "
                    "with a selector, or drop the path"
                )
            if isinstance(shadow_path, (str, bytes)):
                raise BrowserPolicyError(
                    "browser: shadow_path is a list of host selectors, not a string"
                )
            path = tuple(str(part) for part in shadow_path)
            if not 1 <= len(path) <= 8:
                raise BrowserPolicyError("browser: a shadow path is 1 to 8 hosts deep")
            for part in path:
                if not part.strip() or len(part) > 200:
                    raise BrowserPolicyError("browser: a shadow host selector is 1 to 200 characters")
        page = await self.page()
        target = await self._resolve_target(page, mark_id, selector, frame_id, shadow_path=path)
        if path:
            target = replace(target, shadow_path=path)
        args = {"button": button, "click_count": int(click_count),
                # A label is the page's own words, and a page can call its commit
                # button "Continue". What the element *is* and whether it sits in a
                # form are facts the policy can act on; the label is a hint.
                "in_form": bool(target.in_form),
                "element_type": str(target.element_type or ""),
                "role": str(target.role or ""),
                "href": str(target.href or "")}
        args.update(target.element_args())
        args.update(self._frame_args(target))
        context = self._context(
            "click", url=str(page.url), selector=target.selector, label=target.label, args=args
        )
        risk, challenge = self.policy.authorize(context, approval_token)
        await page.click(
            target.selector,
            button=button,
            click_count=int(click_count),
            frame_id=target.frame_id,
            shadow_path=target.shadow_path,
        )
        await self._record(page, "click", target.selector)
        return self._result(
            "click",
            risk,
            challenge,
            {"target": target.selector, "label": target.label, "frame_id": target.frame_id},
        )

    async def type_text(
        self,
        text: str,
        *,
        mark_id: Optional[int] = None,
        selector: Optional[str] = None,
        frame_id: Optional[str] = None,
        clear_first: bool = True,
        press_enter: bool = False,
        approval_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        page = await self.page()
        target = await self._resolve_target(page, mark_id, selector, frame_id)
        args = {
            "text_sha256": hashlib.sha256(str(text).encode("utf-8")).hexdigest(),
            "clear_first": bool(clear_first),
            "press_enter": bool(press_enter),
            "in_form": bool(target.in_form),
            "text_destructive": bool(looks_destructive(str(text))),
        }
        args.update(self._frame_args(target))
        context = self._context(
            "type_text", url=str(page.url), selector=target.selector, label=target.label, args=args
        )
        risk, challenge = self.policy.authorize(context, approval_token)
        await page.type_text(
            target.selector,
            text,
            clear_first=clear_first,
            press_enter=press_enter,
            frame_id=target.frame_id,
            shadow_path=target.shadow_path,
        )
        await self._record(page, "type_text", target.selector)
        return self._result(
            "type_text",
            risk,
            challenge,
            {"target": target.selector, "length": len(str(text)), "frame_id": target.frame_id},
        )

    async def fill_secret(
        self,
        vault_key: str,
        *,
        mark_id: Optional[int] = None,
        selector: Optional[str] = None,
        frame_id: Optional[str] = None,
        submit: bool = False,
        approval_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        if self.bridge is None:
            raise BrowserPolicyError("browser: no credential bridge is configured, so no secret can be filled")
        page = await self.page()
        target = await self._resolve_target(page, mark_id, selector, frame_id)
        args = {"vault_key": str(vault_key), "submit": bool(submit)}
        args.update(self._frame_args(target))
        context = self._context(
            "fill_secret", url=str(page.url), selector=target.selector, label=target.label, args=args
        )
        risk, challenge = self.policy.authorize(context, approval_token)
        # The bridge re-checks the domain - against the frame's own origin, which
        # is what stops a cross-origin login iframe - and is the only thing that
        # ever holds the plaintext; the operator sees a receipt.
        receipt = await self.bridge.fill_secret(
            page,
            vault_key,
            selector=target.selector,
            frame_url=target.frame_url,
            frame_id=target.frame_id,
            shadow_path=target.shadow_path,
            submit=submit,
        )
        await self._record(page, "fill_secret", target.selector)
        return self._result(
            "fill_secret",
            risk,
            challenge,
            {"target": target.selector, "frame_id": target.frame_id, "receipt": receipt},
        )

    async def search_site(
        self,
        text: str,
        *,
        selector: Optional[str] = None,
        mark_id: Optional[int] = None,
        frame_id: Optional[str] = None,
        approval_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Search inside the site, using the site's own box.

        Its own action, not "type and press Enter": the owner's request to search
        a site he named is the permission to search it, and that permission must
        not also cover typing into a comment box and pressing Enter. The policy
        grades this free only when the element really is a search box, which is
        why the element is resolved first and its own facts travel with the call.
        """
        page = await self.page()
        target = await self._resolve_target(page, mark_id, selector, frame_id)
        args = {"text_sha256": hashlib.sha256(str(text).encode("utf-8")).hexdigest()}
        args.update(target.element_args())
        args.update(self._frame_args(target))
        context = self._context(
            "search", url=str(page.url), selector=target.selector,
            label=target.label, args=args,
        )
        risk, challenge = self.policy.authorize(context, approval_token)
        await page.type_text(target.selector, text, clear_first=True, press_enter=True,
                             frame_id=target.frame_id, shadow_path=target.shadow_path)
        await self._record(page, "search", target.selector)
        return self._result("search", risk, challenge,
                            {"target": target.selector, "search_box": bool(target.search_box)})

    async def select_option(
        self,
        *,
        value: Optional[str] = None,
        label: Optional[str] = None,
        mark_id: Optional[int] = None,
        selector: Optional[str] = None,
        frame_id: Optional[str] = None,
        approval_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        page = await self.page()
        target = await self._resolve_target(page, mark_id, selector, frame_id)
        args = {"value": value, "label": label}
        args.update(self._frame_args(target))
        context = self._context(
            "select_option", url=str(page.url), selector=target.selector, label=target.label, args=args
        )
        risk, challenge = self.policy.authorize(context, approval_token)
        await page.select_option(
            target.selector,
            value=value,
            label=label,
            frame_id=target.frame_id,
            shadow_path=target.shadow_path,
        )
        await self._record(page, "select_option", target.selector)
        return self._result("select_option", risk, challenge, {"target": target.selector})

    async def scroll(
        self, direction: str = "down", amount: int = 600, mark_id: Optional[int] = None
    ) -> Dict[str, Any]:
        page = await self.page()
        context = self._context(
            "scroll", url=str(page.url), args={"direction": direction, "amount": int(amount)}
        )
        risk, challenge = self.policy.authorize(context, None)
        if mark_id is not None:
            target = await self._resolve_target(page, mark_id, None)
            await self._frame_evaluate(
                page, target.frame_id, som_scroll_js(target.selector, target.shadow_path)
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

    async def handle_cookie_banner(
        self, *, allow_accept_all: bool = False, approval_token: Optional[str] = None
    ) -> Dict[str, Any]:
        """Answer a cookie banner with the narrowest choice it offers.

        The default is refuse, the same direction as a beforeunload dismissal:
        accepting non-essential cookies is a choice a person makes, not one an
        operator makes for them. A button whose label reads as a commitment is
        refused rather than pressed, even if it sits inside something that looks
        like a banner.
        """
        page = await self.page()
        host = host_of(str(page.url))
        payload = await self._frame_evaluate(page, None, build_consent_js())
        if not isinstance(payload, dict) or not payload.get("found"):
            return self._result("handle_cookie_banner", SAFE, None,
                                {"handled": False, "reason": "no_banner"})
        buttons = [b for b in (payload.get("buttons") or []) if isinstance(b, dict)]
        chosen = choose(buttons, allow_accept_all=bool(allow_accept_all))
        if chosen is None:
            return self._result("handle_cookie_banner", SAFE, None,
                                {"handled": False, "reason": "no_narrow_choice"})
        destructive = looks_destructive(str(chosen.get("label") or ""))
        if destructive:
            raise BrowserPolicyError(
                f"browser: the consent button {chosen.get('label')!r} reads as {destructive}; "
                "refusing to press it"
            )
        selector = str(chosen.get("selector") or "")
        if not selector:
            raise BrowserPolicyError("browser: the consent button could not be addressed")
        pressed = await self.click(
            selector=selector,
            shadow_path=tuple(chosen.get("shadow_path") or ()),
            approval_token=approval_token,
        )
        if self.memory is not None:
            try:
                self.memory.put_template(host, {"cookie_hint": str(chosen.get("kind"))})
            except Exception:  # noqa: BLE001 - memory is a convenience, not a gate
                pass
        return self._result(
            "handle_cookie_banner",
            pressed.get("risk", SAFE),
            pressed.get("challenge"),
            {
                "handled": True,
                "kind": str(chosen.get("kind")),
                "label": str(chosen.get("label") or "")[:120],
                "untrusted": True,
            },
        )

    async def wait_ready(self) -> Dict[str, Any]:
        """Wait until the page's DOM hash stops moving.

        A ticker or a clock never settles, so the wait is bounded: the answer
        says whether it stabilised and which hash it saw last.
        """
        async def sample() -> str:
            observation = await self.observe(include_screenshot=False)
            return str((observation.get("observation") or {}).get("dom_hash") or "")

        result = await wait_for_stable_dom(sample, config=self.recovery,
                                           clock=lambda: self.clock())
        return self._result("wait_ready", SAFE, None, result)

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
            "extract", risk, challenge,
            # The address belongs to the read: without it an answer that cites the
            # page it just read cannot be told from one that invented a page.
            {"mode": mode, "content": content, "characters": len(content),
             "url": str(page.url)},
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
        try:
            if sub == "new" and isinstance(result, dict) and result.get("url"):
                try:
                    self._check_final_url(str(result["url"]))
                except Exception:
                    # The tab we just opened landed somewhere refused, and it is the
                    # browser's current tab. Close it rather than leave it there for
                    # a later SAFE command to read, then re-raise the refusal.
                    try:
                        opened = result.get("active") if isinstance(result, dict) else None
                        await self.session.tabs(
                            "close", tab_id=str(opened) if opened is not None else None
                        )
                    except Exception:  # noqa: BLE001 - closing must not mask the refusal
                        pass
                    raise
        finally:
            # The tab changed before the landing URL was judged. If the judgement
            # refuses it, the cached page handle must still be dropped, or the
            # operator would keep acting on the old tab while the browser's
            # current tab is the one it just refused.
            if sub in ("switch", "new", "close"):
                self._page = None
                self._invalidate()
        return self._result("tabs", risk, challenge, {"tabs": result})

    # ------------------------------------------------------------- extraction
    async def extract_records(
        self,
        schema: Dict[str, Any],
        *,
        mark_id: Optional[int] = None,
        selector: Optional[str] = None,
        frame_id: Optional[str] = None,
        max_items: int = 100,
        next_selector: Optional[str] = None,
        approval_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Read the page into records, validated against the caller's schema.

        The page is untrusted, so nothing here trusts it: the snippet reads text
        and allowlisted attributes only, the records are validated against the
        schema in Python, and the result is tagged as untrusted page content so a
        caller cannot mistake an extracted sentence for an instruction.
        """
        limit = _cap(max_items, "max_items", MAX_ITEMS)
        spec = extract_spec(schema, max_items=limit, next_selector=next_selector)
        page = await self.page()
        target: Optional[ResolvedTarget] = None
        if mark_id is not None or selector:
            target = await self._resolve_target(page, mark_id, selector, frame_id)
        context = self._context(
            "extract",
            url=str(page.url),
            selector=target.selector if target is not None else "",
            args={"fields": len(spec["fields"]), "max_items": limit},
        )
        risk, challenge = self.policy.authorize(context, approval_token)
        initial_url = str(page.url)

        async def read_once() -> Any:
            # Both are looked up per attempt: a re-observe replaces the page, and a
            # closure over the old handle would read a page that is already gone.
            attempt_page = await self.page()
            if not _same_origin(initial_url, str(attempt_page.url)):
                # The policy authorized a read on one host; a page that moved to
                # another is not covered by it, and the breaker's host key would
                # be wrong too.
                raise BrowserPolicyError(
                    "browser: the page moved to another origin during the read; observe again "
                    "before reading it"
                )
            attempt_target = None
            if mark_id is not None or selector is not None:
                attempt_target = await self._resolve_target(
                    attempt_page, mark_id, selector, frame_id
                )
            try:
                return await self._frame_evaluate(
                    attempt_page,
                    attempt_target.frame_id if attempt_target is not None else None,
                    build_record_js(spec),
                )
            except SoMError:
                # The map belongs to a page that is gone: drop it, drop the page
                # handle with it, observe again, and let the retry read the new
                # page. An approval token never crosses this, because a read needs
                # none.
                self._invalidate()
                self._page = None
                await self.observe(include_screenshot=False)
                raise

        payload, recovery = await run_with_recovery(
            read_once,
            config=self.recovery,
            host=host_of(str(page.url)),
            breaker=self.breaker,
            clock=lambda: self.clock(),
            # A read is repeatable: running it again reads again, and nothing was
            # dispatched. Said here rather than left to a default, because the
            # default is now the other way round.
            repeatable=True,
        )
        if not isinstance(payload, dict) or "records" not in payload:
            raise ExtractionError("browser: the page returned no extraction result")
        accepted, errors = validate_records(payload.get("records"), schema, max_items=limit)
        next_href = payload.get("next_href")
        next_text = str(payload.get("next_text") or "")[:200]
        if self.redactor is not None:
            accepted = json.loads(self.redactor.redact(json.dumps(accepted, ensure_ascii=False)))
            if next_href:
                next_href = self.redactor.redact(str(next_href))
            next_text = self.redactor.redact(next_text)
        data = {
            "records": accepted,
            "count": len(accepted),
            "errors": errors[:10],
            "error_count": len(errors),
            "truncated": bool(payload.get("truncated")),
            # A next href can carry a token in its query string, so it goes
            # through the redactor with the records.
            "next_href": next_href,
            "next_text": next_text,
            "next_selector": payload.get("next_selector"),
            "next_present": bool(payload.get("next_present")),
            "next_disabled": bool(payload.get("next_disabled")),
            "next_shadow_path": list(payload.get("next_shadow_path") or []),
            "untrusted": True,
            "recovery": recovery,
        }
        await self._record(page, "extract", target.selector if target is not None else "page")
        return self._result("extract_records", risk, challenge, data)

    async def extract_records_paginated(
        self,
        schema: Dict[str, Any],
        *,
        mode: str = "next",
        max_pages: int = 5,
        max_items: int = 100,
        max_scrolls: int = 10,
        max_total_bytes: int = 2_000_000,
        next_selector: Optional[str] = None,
        url_template: Optional[str] = None,
        approval_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Walk pages, stopping on a cap, a loop, or anything the policy refuses.

        Every hop goes through the normal pipeline: the host is resolved and
        checked, the landing URL is judged, and the navigation itself is
        authorised. A "Next" whose label reads as a commitment is refused rather
        than clicked, and a next hop to another host is refused rather than
        followed.
        """
        pages = _cap(max_pages, "max_pages", MAX_PAGES)
        items = _cap(max_items, "max_items", MAX_ITEMS)
        scrolls = _cap(max_scrolls, "max_scrolls", MAX_SCROLLS)
        budget = _cap(max_total_bytes, "max_total_bytes", MAX_TOTAL_BYTES)
        if mode not in ("next", "url", "scroll"):
            raise BrowserPolicyError(f"browser: {mode!r} is not a pagination mode")
        if mode == "url" and not url_template:
            raise BrowserPolicyError("browser: url pagination needs a url_template")

        # A stored pagination hint is consulted only when the caller named no
        # selector. It came from a page, so it gets the same caps as a caller's
        # selector, and the walk below still puts every hop through the policy:
        # a hint changes which control is pressed, never whether it is allowed.
        hint_host: Optional[str] = None
        hint_used = False
        if self.memory is not None and mode == "next" and not next_selector:
            try:
                # The same key the store writes: _host_key lower-cases and drops a
                # trailing dot, which urlsplit keeps, so "Example.COM." looked up a
                # record that had been stored under "example.com".
                hint_host = _host_key(str((await self.page()).url))
            except Exception:  # noqa: BLE001 - a page without a URL has no hint
                hint_host = ""
            stored = None
            if hint_host:
                try:
                    stored = self.memory.get_template(hint_host)
                except Exception:  # noqa: BLE001 - memory is a convenience, not a gate
                    stored = None
            hint = str((stored or {}).get("pagination_selector") or "").strip()
            if (hint and len(hint) <= MAX_SELECTOR_CHARS
                    and not hint.lower().startswith("javascript:")):
                next_selector = hint
                hint_used = True

        records: List[Dict[str, Any]] = []
        seen: set = set()
        visited: set = set()
        stop_reason = "completed"
        blocked: Optional[str] = None
        read_risk: str = SAFE
        bytes_used = 0
        hops = 0
        scrolls_done = 0

        while True:
            page = await self.page()
            url = str(page.url)
            result = await self.extract_records(
                schema,
                max_items=items,
                next_selector=next_selector,
                approval_token=approval_token,
            )
            batch = result["records"]
            # The walk reports the highest risk any of its reads ran at, not the
            # last one's.
            candidate = result.get("risk", SAFE)
            if RISK_ORDER.get(candidate, 0) > RISK_ORDER.get(read_risk, 0):
                read_risk = candidate
            # The whole batch, not its first record: a scroll or a "load more"
            # appends to the same URL, so the marker is every record key in order.
            marker = (url, tuple(record_key(record) for record in batch))
            if marker in visited:
                stop_reason = "no_next" if mode == "scroll" else "loop_detected"
                break
            visited.add(marker)
            for record in batch:
                key = record_key(record)
                if key in seen:
                    continue
                size = len(json.dumps(record, ensure_ascii=False).encode("utf-8"))
                if bytes_used + size > budget:
                    # The budget is checked before the record is kept, so the
                    # answer never carries more than it says it does.
                    stop_reason = "max_bytes"
                    break
                seen.add(key)
                records.append(record)
                bytes_used += size
                if len(records) >= items:
                    stop_reason = "max_items"
                    break
            if stop_reason in ("max_items", "max_bytes"):
                break
            if mode == "scroll":
                if scrolls_done >= scrolls:
                    stop_reason = "max_scrolls"
                    break
                await self.scroll("down")
                scrolls_done += 1
                hops += 1
                continue
            if hops + 1 >= pages:
                stop_reason = "max_pages"
                break
            if mode == "url":
                # Only {page} is substituted. A template that leaves it out, or
                # carries any other brace, is refused rather than half-built.
                template = str(url_template)
                remainder = template.replace("{page}", "")
                if "{page}" not in template or "{" in remainder or "}" in remainder:
                    stop_reason = "policy_blocked"
                    blocked = "the url template must contain {page} and nothing else"
                    break
                href = template.replace("{page}", str(hops + 2))
                if not _same_host_or_upgrade(str(page.url), href):
                    stop_reason = "policy_blocked"
                    blocked = "the next hop leaves the host or port, or is not an http to https upgrade"
                    break
            else:
                href = str(result.get("next_href") or "")
                if result.get("next_disabled"):
                    # The site's own control says the list has ended: that is the
                    # one piece of evidence that makes "completed" a fact rather
                    # than a guess, and pressing a disabled control would only
                    # produce the same page again.
                    stop_reason = "completed"
                    break
                if not href and result.get("next_selector"):
                    # A pagination control that is a button has no href: press it,
                    # through the normal click and its policy, with its host path.
                    if looks_destructive(result.get("next_text") or ""):
                        stop_reason = "policy_blocked"
                        blocked = "the next control reads as a commitment"
                        break
                    await self.click(
                        selector=str(result["next_selector"]),
                        shadow_path=tuple(result.get("next_shadow_path") or ()),
                        approval_token=approval_token,
                    )
                    hops += 1
                    continue
                if not href:
                    # Gap 1: a control that did not match is not proof the list
                    # ended. It used to be called "completed" after the first
                    # page, which is the same evidence a selector that stopped
                    # matching gives - so a walk that silently lost its pagination
                    # reported a finished one. Only a control that exists and says
                    # it is done (above) is completion; a missing control is
                    # reported as exactly that, and the caller is told the result
                    # is not proven complete.
                    if result.get("next_present"):
                        stop_reason = "next_unusable"
                    else:
                        stop_reason = "no_next" if hops == 0 else "next_selector_missing"
                    break
                if looks_destructive(result.get("next_text") or ""):
                    stop_reason = "policy_blocked"
                    blocked = "the next control reads as a commitment"
                    break
            try:
                target_url = await self.guardrail.acheck(href, resolve=True)
            except UrlBlocked as exc:
                stop_reason = "policy_blocked"
                blocked = f"the next hop is blocked: {exc}"
                break
            except Exception as exc:  # noqa: BLE001 - a resolution failure is a refusal
                stop_reason = "policy_blocked"
                blocked = f"the next hop could not be resolved: {type(exc).__name__}"
                break
            if not _same_host_or_upgrade(str(page.url), target_url):
                stop_reason = "policy_blocked"
                blocked = "the next hop is another host"
                break
            try:
                self._check_final_url(target_url)
            except Exception as exc:  # noqa: BLE001 - a refused landing URL stops the walk
                stop_reason = "policy_blocked"
                blocked = f"the next hop was refused: {exc}"
                break
            await self.navigate(target_url, approval_token=approval_token)
            hops += 1

        if hint_used and hint_host:
            # Three failures quarantine the hint inside SiteMemory; a policy block
            # is a failure too, so a selector that keeps landing on a refused page
            # is retired instead of retried forever. Recording a result cannot lift
            # a quarantine - not a failure, and not a success either - and the only
            # thing that does is put_template(reset_quarantine=True), which this
            # path never calls.
            # ``no_next`` counts as settled, and that has a consequence worth
            # naming: a stored selector that no longer matches anything on the
            # site stops the walk at hop 0 with ``no_next``, which is recorded as
            # a success, so that selector is never quarantined for being broken.
            # The alternative - calling it a failure - would quarantine a hint
            # the first time a site legitimately has a single page, which is a
            # worse trade: the hint is only ever a guess the caller may override.
            settled = stop_reason in ("completed", "max_items", "max_bytes", "max_pages", "no_next")
            try:
                self.memory.record_template_result(hint_host, ok=settled)
            except Exception:  # noqa: BLE001 - memory is a convenience, not a gate
                pass
        data = {
            "records": records,
            "count": len(records),
            "pages": hops + 1,
            "stop_reason": stop_reason,
            # The one claim a caller is allowed to build on. Only a stop the site
            # itself signalled counts; every other reason says "not proven".
            "complete": stop_reason == "completed",
            "blocked_reason": blocked,
            "bytes": bytes_used,
            "untrusted": True,
            "read_risk": read_risk,
        }
        return self._result("extract_records_paginated", read_risk, None, data)

    async def upload_file(
        self,
        file_path: str,
        *,
        mark_id: Optional[int] = None,
        selector: Optional[str] = None,
        frame_id: Optional[str] = None,
        approval_token: Optional[str] = None,
        allowed_extensions: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        page = await self.page()
        path = self._upload_target(file_path, allowed_extensions)
        target = await self._resolve_target(page, mark_id, selector, frame_id)
        args = {
            "file_name": path.name,
            "byte_size": int(path.stat().st_size),
            "file_sha256": sha256_file(path),
        }
        args.update(self._frame_args(target))
        context = self._context(
            "upload_file", url=str(page.url), selector=target.selector, label=target.label, args=args
        )
        risk, challenge = self.policy.authorize(context, approval_token)
        # The token covered a digest of the file's bytes. Hashing again here
        # closes the window between the digest and the page call: a file swapped
        # for another one with the same name and size is refused, not uploaded.
        if sha256_file(path) != args["file_sha256"]:
            raise BrowserPolicyError(
                "browser: the upload file changed after it was approved; the digest no longer matches"
            )
        await page.set_input_files(
            target.selector, str(path), frame_id=target.frame_id, shadow_path=target.shadow_path
        )
        await self._record(page, "upload_file", target.selector)
        return self._result(
            "upload_file", risk, challenge, {"target": target.selector, "file_name": path.name}
        )

    async def download(
        self,
        *,
        mark_id: Optional[int] = None,
        selector: Optional[str] = None,
        frame_id: Optional[str] = None,
        constraints: Optional[Any] = None,
        approval_token: Optional[str] = None,
        allowed_extensions: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        """Click a download, keep it inside the byte limit, hand it to delivery."""
        page = await self.page()
        target = await self._resolve_target(page, mark_id, selector, frame_id)
        args = self._frame_args(target)
        context = self._context(
            "download", url=str(page.url), selector=target.selector, label=target.label, args=args
        )
        risk, challenge = self.policy.authorize(context, approval_token)
        # Downloads land inside the delivery engine's staging area when there is
        # one, because a file outside the workspace roots is a file the engine is
        # right to refuse. Quarantine first, then deliver.
        destination = self.download_dir
        if self.delivery is not None:
            destination = str(Path(getattr(self.delivery, "staging_dir", destination)) / "downloads")
        allowlist = _extension_allowlist(allowed_extensions, self.config.allowed_extensions)

        #: Every hop already judged, so the next one is compared with the hop it
        #: actually followed rather than only with the page's own URL. Comparing
        #: with page.url alone lets http -> https -> http through: the second
        #: hop is an upgrade from the page's http, so the downgrade from the
        #: https hop in between is never seen.
        judged: List[str] = []

        async def hop_check(url: str) -> str:
            """Judge one hop of the download before it is fetched.

            The stream fetches the file itself, so every redirect is judged here:
            the guardrail resolves the host, the origin/upgrade rule refuses a
            different host or a downgrade, and the landing-URL check runs on the
            resolved address. The reference is the previous hop once there is
            one, and the page's URL before that.
            """
            resolved = await self.guardrail.acheck(url, resolve=True)
            address = await self.guardrail.aresolve_address(url)
            reference = judged[-1] if judged else str(page.url)
            if not _same_host_or_upgrade(reference, resolved):
                raise BrowserPolicyError(
                    "browser: the download hop leaves the host or port, or is not an "
                    "http to https upgrade")
            self._check_final_url(resolved)
            judged.append(str(resolved))
            # Returned, not discarded: this is the address the fetch connects to,
            # so the name is not resolved a second time by the HTTP client.
            return address

        download: DownloadResult = await page.download(
            target.selector,
            max_bytes=self.config.max_download_bytes,
            destination=destination,
            frame_id=target.frame_id,
            shadow_path=target.shadow_path,
            allowed_extensions=allowlist,
            hop_check=hop_check,
            pin=hop_check,
        )
        await self._record(page, "download", target.selector)
        result = self._result(
            "download",
            risk,
            challenge,
            {
                "file_name": download.suggested_filename,
                "byte_size": download.byte_size,
                "sha256": download.sha256,
                # The hops the counted stream took, in order. A two-hop download
                # that changed host or type now leaves the record behind that
                # #4a's claim about the chain needs.
                "redirect_chain": [
                    {"url": str(hop[0]), "status": int(hop[1]), "content_type": str(hop[2])}
                    for hop in (download.chain or ())
                ],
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

    # ---------------------------------------------- keyboard, pointer, visual
    def _point(self, page: PageDriver, x: Any, y: Any) -> Tuple[float, float]:
        """A coordinate inside the viewport, or a refusal.

        A NaN reaches the browser as a mouse move to nowhere, and a point outside
        the viewport lands on whatever happens to be at the clamped edge, which is
        a click on a different element than the one that was approved.
        """
        try:
            px = float(x)
            py = float(y)
        except (TypeError, ValueError) as exc:
            raise BrowserPolicyError(f"browser: a point must be numeric, not ({x!r}, {y!r})") from exc
        if not math.isfinite(px) or not math.isfinite(py):
            raise BrowserPolicyError("browser: a point must be a finite number, not NaN or infinity")
        width, height = (int(self.config.viewport[0]), int(self.config.viewport[1]))
        if px < 0 or py < 0 or px > width or py > height:
            raise BrowserPolicyError(
                f"browser: the point ({px:.0f}, {py:.0f}) is outside the {width}x{height} viewport"
            )
        return px, py

    async def _hit_test(self, page: PageDriver, x: float, y: float) -> Dict[str, Any]:
        """What is under a point, so a coordinate click is never a blind one.

        Page script can answer for the top document, for open shadow roots and for
        same-origin iframes. A cross-origin iframe cannot be inspected at all, and
        that is exactly the case the policy has to know about: the point is inside
        a frame nobody can read, so the click is treated as destructive.
        """
        try:
            hit = await page.evaluate(HIT_TEST_JS % (json.dumps(x), json.dumps(y))) or {}
        except Exception:  # noqa: BLE001 - a page that cannot be read is not a page we trust
            hit = {}
        found: Dict[str, Any] = dict(hit) if isinstance(hit, dict) else {}
        try:
            frames = list(await page.frames() or [])
        except Exception:  # noqa: BLE001 - a minimal page double has no frame list
            frames = []
        for frame in frames:
            if bool(getattr(frame, "is_main", True)):
                continue
            box = tuple(getattr(frame, "bbox", (0, 0, 0, 0)) or (0, 0, 0, 0))
            if len(box) < 4 or int(box[2]) <= 0 or int(box[3]) <= 0:
                continue
            inside = int(box[0]) <= x <= int(box[0]) + int(box[2]) and int(box[1]) <= y <= int(box[1]) + int(box[3])
            if not inside:
                continue
            # Every containing frame is checked, not just the first: a same-origin
            # frame can contain a cross-origin one, and stopping at the parent
            # would report a point inside a frame nobody can read as inspectable.
            if bool(getattr(frame, "is_cross_origin", False)):
                found["is_cross_origin_frame"] = True
                found["frame_id"] = str(getattr(frame, "frame_id", ""))
                found.setdefault("found", True)
                found.setdefault("tag", "iframe")
                break
        return found

    async def _focused_element(self, page: PageDriver, frame_id: Optional[str] = None) -> Dict[str, Any]:
        """What has focus, in the frame the caller named, if it named one.

        A page that cannot be read is not trusted: the answer says the focus may
        be inside a frame nobody can inspect, which makes the key press critical
        rather than calm.
        """
        unreadable = {"found": False, "label": "", "in_form": False, "cross_origin": True}
        try:
            info = await self._frame_evaluate(page, frame_id, FOCUS_JS)
        except Exception:  # noqa: BLE001 - an unreadable page is not a safe page
            return unreadable
        if not isinstance(info, dict) or "found" not in info:
            # Nothing came back, which is not the same as "nothing is focused".
            return unreadable
        return info

    async def _press_key_target(
        self,
        page: PageDriver,
        key: str,
        repeat: int,
        mark_id: Optional[int],
        selector: Optional[str],
        frame_id: Optional[str],
    ) -> Tuple[Optional[ResolvedTarget], Dict[str, Any], str]:
        """The element a key goes to, if any, and the arguments that describe it."""
        target: Optional[ResolvedTarget] = None
        if mark_id is not None or selector:
            target = await self._resolve_target(page, mark_id, selector, frame_id)
        elif frame_id not in (None, "", "main"):
            # A key with no element goes to whatever the browser has focused, which
            # is not scoped to a frame: accepting a frame_id here would let a caller
            # name a safe frame while the key lands somewhere else.
            raise BrowserPolicyError(
                "browser: a key press with no mark id or selector goes to the focused element, "
                "which is not frame-scoped; name the element, or omit frame_id"
            )
        in_form = bool(target.in_form) if target is not None else False
        label = target.label if target is not None else ""
        focused_cross = False
        if target is None and split_key(key)[0] in COMMIT_BASES:
            # With no element named, the key goes to whatever is focused, so the
            # focused element is the target: Enter inside a form submits it, and
            # Space on a destructive button presses it. Assuming "no form, no
            # label" made both of those guarded.
            focused = await self._focused_element(page, frame_id)
            in_form = bool(focused.get("in_form"))
            label = str(focused.get("label") or "")
            focused_cross = bool(focused.get("cross_origin"))
        args: Dict[str, Any] = {
            "key": key,
            "repeat": int(repeat),
            "in_form": in_form,
            # A key with no element named lands wherever the page happens to have
            # focus, and on a site whose commit control is not inside a <form>
            # that is exactly where a submit happens. The policy treats a bare
            # Enter as committing, because nothing here can prove it is not.
            "bare": target is None,
            "focus_cross_origin": bool(focused_cross),
        }
        if target is not None:
            args.update(self._frame_args(target))
        return target, args, label

    async def _click_at_args(
        self, page: PageDriver, x: float, y: float, button: str, click_count: int
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """The hit test and the arguments a coordinate click is approved with."""
        hit = await self._hit_test(page, x, y)
        args = {
            "x": x,
            "y": y,
            "button": str(button or "left"),
            "click_count": int(click_count),
            "hit_kind": str(hit.get("tag") or "none"),
            "hit_selector": str(hit.get("css_selector") or ""),
            "hit_cross_origin": bool(hit.get("is_cross_origin_frame")),
            "hit_in_form": bool(hit.get("in_form")),
            "strict_blind_clicks": bool(self.config.strict_blind_clicks),
        }
        if hit.get("frame_id"):
            args["frame_id"] = str(hit["frame_id"])
        return hit, args

    @staticmethod
    def _dialog_args(
        decision: str, dialog_type: str, message_pattern: str, prompt_text: Optional[str]
    ) -> Dict[str, Any]:
        """What a dialog decision is approved on, with the answer hashed.

        The prompt text is what will be typed into the page, and it can be a
        password or a one-time code, so only its digest and whether it looks
        sensitive are allowed into the context that becomes a receipt.
        """
        return {
            "decision": decision,
            "dialog_type": dialog_type,
            "message_pattern": str(message_pattern or ""),
            "prompt_text_sha256": (
                hashlib.sha256(str(prompt_text).encode("utf-8")).hexdigest() if prompt_text else ""
            ),
            "prompt_sensitive": bool(prompt_text is not None and looks_sensitive(str(prompt_text))),
        }

    async def press_key(
        self,
        key: str,
        *,
        mark_id: Optional[int] = None,
        selector: Optional[str] = None,
        frame_id: Optional[str] = None,
        repeat: int = 1,
        approval_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Press a key on an element, or on whatever is focused.

        The key is validated against Playwright's own grammar first: a malformed
        key is a silent no-op at best, and the whole point of this action is that
        it does something specific.
        """
        validated = validate_key(key)
        times = int(repeat)
        if times < 1 or times > 20:
            raise BrowserPolicyError(f"browser: repeat must be between 1 and 20, not {times}")
        page = await self.page()
        target, args, label = await self._press_key_target(
            page, validated, times, mark_id, selector, frame_id
        )
        context = self._context(
            "press_key",
            url=str(page.url),
            selector=target.selector if target is not None else "",
            label=label,
            args=args,
        )
        risk, challenge = self.policy.authorize(context, approval_token)
        for _ in range(times):
            if target is not None:
                await page.press(
                    target.selector, validated, frame_id=target.frame_id, shadow_path=target.shadow_path
                )
            else:
                await page.press_keyboard(validated)
        target_key = target.selector if target is not None else f"keyboard:{validated}"
        await self._record(page, "press_key", target_key)
        return self._result(
            "press_key",
            risk,
            challenge,
            {"key": validated, "repeat": times, "target": target_key},
        )

    async def hover(
        self,
        *,
        mark_id: Optional[int] = None,
        selector: Optional[str] = None,
        frame_id: Optional[str] = None,
        x: Optional[float] = None,
        y: Optional[float] = None,
        approval_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Move the mouse over an element, or over a point.

        A hover is how a menu, a tooltip or a submenu is revealed: without it a
        model can see a menu it cannot open.
        """
        page = await self.page()
        if x is not None or y is not None:
            px, py = self._point(page, x, y)
            args = {"x": px, "y": py, "hit_kind": "point"}
            context = self._context("hover", url=str(page.url), args=args)
            risk, challenge = self.policy.authorize(context, approval_token)
            await page.hover_at(px, py)
            await self._record(page, "hover", f"xy:{int(round(px))},{int(round(py))}")
            return self._result("hover", risk, challenge, {"x": px, "y": py})
        target = await self._resolve_target(page, mark_id, selector, frame_id)
        args = self._frame_args(target)
        context = self._context(
            "hover", url=str(page.url), selector=target.selector, label=target.label, args=args
        )
        risk, challenge = self.policy.authorize(context, approval_token)
        await page.hover(target.selector, frame_id=target.frame_id, shadow_path=target.shadow_path)
        await self._record(page, "hover", target.selector)
        return self._result("hover", risk, challenge, {"target": target.selector})

    async def drag_and_drop(
        self,
        *,
        source_mark_id: Optional[int] = None,
        source_selector: Optional[str] = None,
        target_mark_id: Optional[int] = None,
        target_selector: Optional[str] = None,
        source_frame_id: Optional[str] = None,
        target_frame_id: Optional[str] = None,
        source_xy: Optional[Tuple[float, float]] = None,
        target_xy: Optional[Tuple[float, float]] = None,
        steps: int = 10,
        approval_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Drag from one place to another: a slider, a kanban card, a dropzone.

        Selector to selector in one frame is Playwright's own drag; anything that
        crosses a frame or names a point is a press, a series of moves and a
        release, because a slider only responds to the moves.
        """
        moves = int(steps)
        if moves < 1 or moves > 50:
            raise BrowserPolicyError(f"browser: steps must be between 1 and 50, not {moves}")
        page = await self.page()
        start: Optional[ResolvedTarget] = None
        end: Optional[ResolvedTarget] = None
        if (source_selector and source_mark_id is None) or (target_selector and target_mark_id is None):
            # A bare selector's shadow path comes from the map, and an empty map
            # would mean shadow_path=() and Playwright's .first picking whichever
            # host came first. Refuse rather than drag the wrong element.
            if self._map is None:
                raise SoMError(
                    "a drag by selector needs a current map: call observe first, so the shadow "
                    "path of each end is known"
                )
        if source_mark_id is not None or source_selector:
            start = await self._resolve_target(page, source_mark_id, source_selector, source_frame_id)
        if target_mark_id is not None or target_selector:
            end = await self._resolve_target(page, target_mark_id, target_selector, target_frame_id)
        if (start is None) == (source_xy is None):
            raise BrowserPolicyError(
                "browser: give a source selector or source coordinates, and not both"
            )
        if (end is None) == (target_xy is None):
            raise BrowserPolicyError(
                "browser: give a target selector or target coordinates, and not both"
            )
        from_point = self._point(page, *source_xy) if source_xy is not None else None
        to_point = self._point(page, *target_xy) if target_xy is not None else None
        args: Dict[str, Any] = {
            "steps": moves,
            "source_label": start.label if start is not None else "",
            "target_label": end.label if end is not None else "",
            "source_selector": start.selector if start is not None else "",
            "target_selector": end.selector if end is not None else "",
        }
        if from_point is not None:
            args["source_xy"] = [from_point[0], from_point[1]]
        if to_point is not None:
            args["target_xy"] = [to_point[0], to_point[1]]
        if start is not None:
            args.update({f"source_{key}": value for key, value in self._frame_args(start).items()})
        if end is not None:
            args.update({f"target_{key}": value for key, value in self._frame_args(end).items()})
        context = self._context(
            "drag_and_drop",
            url=str(page.url),
            selector=end.selector if end is not None else "",
            label=end.label if end is not None else "",
            args=args,
        )
        risk, challenge = self.policy.authorize(context, approval_token)
        await page.drag_and_drop(
            start.selector if start is not None else None,
            end.selector if end is not None else None,
            source_frame_id=start.frame_id if start is not None else None,
            target_frame_id=end.frame_id if end is not None else None,
            source_xy=from_point,
            target_xy=to_point,
            steps=moves,
            source_shadow_path=start.shadow_path if start is not None else (),
            target_shadow_path=end.shadow_path if end is not None else (),
        )
        target_key = end.selector if end is not None else f"xy:{int(round(to_point[0]))},{int(round(to_point[1]))}"
        await self._record(page, "drag_and_drop", target_key)
        return self._result(
            "drag_and_drop",
            risk,
            challenge,
            {"source": start.selector if start is not None else None, "target": target_key},
        )

    async def click_at(
        self,
        x: float,
        y: float,
        *,
        button: str = "left",
        click_count: int = 1,
        approval_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Click a point, with a hit test so the click is never blind.

        The point is what a canvas, an image map or a closed shadow root leaves a
        model to work with. The hit test is what keeps that from being a way to
        click "Delete" without the classifier ever seeing the word.
        """
        page = await self.page()
        px, py = self._point(page, x, y)
        hit, args = await self._click_at_args(page, px, py, button, click_count)
        context = self._context(
            "click_at",
            url=str(page.url),
            selector=str(hit.get("css_selector") or ""),
            label=str(hit.get("label") or ""),
            args=args,
        )
        risk, challenge = self.policy.authorize(context, approval_token)
        await page.click_at(px, py, button=str(button or "left"), click_count=int(click_count))
        await self._record(page, "click_at", f"xy:{int(round(px))},{int(round(py))}")
        return self._result(
            "click_at",
            risk,
            challenge,
            {
                "x": px,
                "y": py,
                "hit": {
                    "tag": str(hit.get("tag") or ""),
                    "label": str(hit.get("label") or ""),
                    "selector": str(hit.get("css_selector") or ""),
                    "cross_origin": bool(hit.get("is_cross_origin_frame")),
                },
            },
        )

    # ------------------------------------------------------------- dialogs
    async def handle_dialog(
        self,
        decision: str,
        *,
        dialog_type: str = "confirm",
        message_pattern: str = "",
        prompt_text: Optional[str] = None,
        approval_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Arm one answer for the next matching native dialog.

        Arming rather than answering is the whole point: the page is frozen while
        a dialog is open, so the decision has to exist before the click that
        raises it. One shot, because an approval for this dialog is not an
        approval for the next one.
        """
        action = str(decision or "").strip().lower()
        if action not in ("accept", "dismiss"):
            raise BrowserPolicyError(
                f"browser: a dialog decision is accept or dismiss, not {decision!r}"
            )
        kind = str(dialog_type or "confirm").strip().lower()
        if kind not in ("alert", "confirm", "prompt", "beforeunload"):
            raise BrowserPolicyError(f"browser: {dialog_type!r} is not a dialog type")
        page = await self.page()
        args = self._dialog_args(action, kind, message_pattern, prompt_text)
        context = self._context("handle_dialog", url=str(page.url), args=args)
        risk, challenge = self.policy.authorize(context, approval_token)
        self.dialogs.arm(
            DialogDecision(
                action=action,
                prompt_text=prompt_text,
                one_shot=True,
                dialog_type=kind,
                message_contains=str(message_pattern or "") or None,
                approved=bool(approval_token),
            )
        )
        return self._result(
            "handle_dialog",
            risk,
            challenge,
            {"armed": action, "dialog_type": kind, "pending": self.dialogs.pending()},
        )

    def recent_dialogs(self, clear: bool = False) -> Dict[str, Any]:
        """Every native dialog this operator answered, newest last.

        Redacted at the source: a dialog can quote back an address, a code or a
        value the page knows, and none of that belongs in a receipt.
        """
        events = self.dialogs.recent(clear=clear)
        return {
            "ok": True,
            "action": "recent_dialogs",
            "risk": SAFE,
            "count": len(events),
            "dialogs": [event.as_dict() for event in events],
        }

    # -------------------------------------------------------------- visual
    async def _visual_observation(self, page: PageDriver) -> PageObservation:
        """A fresh, masked observation: the only screenshot a visual model sees."""
        mask = self.bridge.masking if self.bridge is not None else None
        observation = await self.som.observe(page, include_screenshot=True, mask=mask)
        self._map = SoMMap(observation.url, observation.dom_hash, observation.elements)
        return observation

    async def _visual_target(
        self,
        query: str,
        *,
        target: Optional[Dict[str, Any]] = None,
        min_confidence: float = 0.5,
    ) -> Dict[str, Any]:
        """The resolved target, reusing a resolved one instead of asking again.

        A vision model is not deterministic, and it is not free. If a caller
        resolves a target, gets it approved and then clicks it, the pixel has to
        be the pixel the approval was issued for: asking the model twice can move
        the point and the digest would refuse the click. So a target that is
        already resolved is passed straight through, and only an absent one is
        looked up.
        """
        if target is not None:
            if not isinstance(target, dict):
                raise VisualGroundingError("a resolved target has to be a mapping")
            payload = dict(target)
            strategy = str(payload.get("strategy") or "")
            if strategy not in ("mark_hit", "nearest_mark", "coordinate_fallback"):
                # A missing strategy used to be ignored and the vision model asked
                # again; an unknown one used to fall through to the coordinate
                # branch and click whatever was at (0, 0) of the page.
                raise VisualGroundingError(f"{strategy!r} is not a visual strategy")
            if strategy in ("mark_hit", "nearest_mark"):
                payload["mark_id"] = int(
                    _visual_number(payload.get("mark_id"), "mark_id", integral=True)
                )
            else:
                payload["x"] = _visual_number(payload.get("x"), "x")
                payload["y"] = _visual_number(payload.get("y"), "y")
            # The threshold is a number from outside, so it goes through the same
            # check as every other one: a bool is not 1.0 or 0.0, and a word is a
            # refusal rather than a ValueError out of float().
            threshold = _visual_number(min_confidence, "min_confidence")
            if threshold < 0.0 or threshold > 1.0:
                raise VisualGroundingError(
                    f"min_confidence has to be a probability between 0 and 1, not {min_confidence!r}"
                )
            confidence = payload.get("confidence")
            if confidence is None:
                raise VisualGroundingError("a resolved target has to carry its confidence")
            payload["confidence"] = _visual_number(confidence, "confidence")
            if payload["confidence"] > 1.0:
                raise VisualGroundingError(
                    f"a confidence is a probability, so it cannot be {payload['confidence']:.2f}"
                )
            if payload["confidence"] < threshold:
                # A target that arrives from outside is re-checked: the threshold
                # is the caller's, not the producer's.
                raise VisualGroundingError(
                    f"the target confidence {payload['confidence']:.2f} is below the "
                    f"{threshold:.2f} minimum"
                )
            return payload
        grounder = self.visual or VisualGrounder()
        page = await self.page()
        observation = await self._visual_observation(page)
        som_map = self._map or SoMMap(observation.url, observation.dom_hash, observation.elements)
        resolved, _recovery = await run_with_recovery(
            lambda: grounder.locate(
                query,
                observation,
                som_map,
                min_confidence=min_confidence,
                fallback_viewport=self.config.viewport,
            ),
            config=self.recovery,
            host=host_of(str(observation.url)),
            breaker=self.breaker,
            # Locating an element reads the page; it dispatches nothing.
            repeatable=True,
        )
        payload = resolved.as_dict()
        if self.redactor is not None:
            payload = json.loads(self.redactor.redact(json.dumps(payload, ensure_ascii=False)))
        return payload

    async def locate_visual(
        self, query: str, *, min_confidence: float = 0.5
    ) -> Dict[str, Any]:
        """Resolve a description to a mark or a point, without clicking anything."""
        payload = await self._visual_target(query, min_confidence=min_confidence)
        return self._result("locate_visual", SAFE, None, {"query": str(query), "target": payload})

    async def click_visual(
        self,
        query: str,
        *,
        min_confidence: float = 0.5,
        button: str = "left",
        click_count: int = 1,
        target: Optional[Dict[str, Any]] = None,
        approval_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Click what a description points at, through click() or click_at().

        The delegation is deliberate: a visual click inherits every check the
        action it delegates to makes - the stale-map check, the hit test, the
        destructive classifier, the SHA-256 digest and the stuck-loop record - so
        there is no second, weaker path to a click.
        """
        resolved = await self._visual_target(
            query, target=target, min_confidence=min_confidence
        )
        mark_id = resolved.get("mark_id")
        if mark_id is not None and str(resolved.get("strategy")) in ("mark_hit", "nearest_mark"):
            result = await self.click(
                mark_id=int(mark_id),
                button=button,
                click_count=int(click_count),
                approval_token=approval_token,
            )
        else:
            result = await self.click_at(
                float(resolved.get("x") or 0.0),
                float(resolved.get("y") or 0.0),
                button=button,
                click_count=int(click_count),
                approval_token=approval_token,
            )
        result["visual"] = {
            "strategy": resolved.get("strategy"),
            "label": resolved.get("label"),
            "confidence": resolved.get("confidence"),
        }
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
