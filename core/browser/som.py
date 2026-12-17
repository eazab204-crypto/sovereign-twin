"""Set-of-Mark grounding: turn a live page into something a model can point at.

An LLM cannot click a button it can only read about, and XPath guessing is how
browser agents break. This module does what a person does with a screenshot and
a pen: it numbers every interactive element on the page, records where each
number is, and hands over a compact table instead of a DOM dump.

Three pieces:

* :data:`SOM_JS_DEFS` installs ``window.__sovereignSoM`` in the page. It is
  idempotent, so a second call costs nothing, and it never keeps a reference to
  an element after a scan: descriptors carry a CSS selector and a fingerprint,
  not a node, because a node cannot cross the bridge back to Python.
* :class:`SoMMap` is the Python half: ``mark_id`` to :class:`ElementDescriptor`,
  with the URL and a DOM hash attached. When either changes the map is stale and
  refuses to resolve, so a stale number can never be clicked on a new page.
* :class:`PageObservation` is what the model sees: url, title, viewport, scroll
  position, an element table, dialogs, all inside a character budget.

Badges are drawn in a fixed-position overlay layer, not inside the elements, so
a badge cannot change layout, cannot be typed into, and is removed by one call
before a screenshot or a text extraction.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

#: Installs the scanner and returns its version. Idempotent: a page that already
#: has it returns the version without touching anything.
SOM_JS_DEFS = r"""
(() => {
  const VERSION = 2;
  if (window.__sovereignSoM && window.__sovereignSoM.version === VERSION) return VERSION;

  const CANDIDATE_SELECTOR = 'a[href],button,input,textarea,select,[role="button"],[role="link"],[role="textbox"],[role="checkbox"],[role="menuitem"],[contenteditable="true"],[tabindex]:not([tabindex="-1"])';
  const BADGE_CLASS = '__sovereign-som-badge';
  const MASK_CLASS = '__sovereign-som-mask';
  const FILLED_ATTR = 'data-som-filled';
  const SENSITIVE = /pass(word|wd)?|passphrase|otp|one[-_]?time|cvv|cvc|card[-_]?number|iban|secret|token|pin\b/i;

  // The page digest keeps a bounded amount of text, and keeps both ends of it.
  const HASH_TEXT_CAP = 250000;
  const HASH_TEXT_HEAD = 100000;
  const HASH_TEXT_MIDDLE = 50000;
  const HASH_TEXT_TAIL = 100000;

  // Two independent 32-bit digests, so a collision in one is still a difference
  // in the other. Math.imul keeps the multiplies exact in 32-bit space; a plain
  // `*` overflows the 53-bit float mantissa and loses low bits.
  const fnv1a = (text) => {
    let hash = 0x811c9dc5;
    for (let i = 0; i < text.length; i += 1) {
      hash = Math.imul(hash ^ text.charCodeAt(i), 0x01000193) >>> 0;
    }
    return hash >>> 0;
  };

  const djb2 = (text) => {
    let hash = 5381;
    for (let i = 0; i < text.length; i += 1) {
      hash = (Math.imul(hash, 33) ^ text.charCodeAt(i)) >>> 0;
    }
    return hash >>> 0;
  };

  const textOf = (el) => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, ' ').trim();

  const isVisible = (el) => {
    const rect = el.getBoundingClientRect();
    if (rect.width < 2 || rect.height < 2) return false;
    const style = window.getComputedStyle(el);
    if (!style) return false;
    if (style.visibility === 'hidden' || style.display === 'none') return false;
    if (parseFloat(style.opacity || '1') === 0) return false;
    return true;
  };

  const inViewport = (rect) => {
    const height = window.innerHeight || 0;
    const width = window.innerWidth || 0;
    return rect.bottom > 0 && rect.right > 0 && rect.top < height && rect.left < width;
  };

  const attr = (el, name) => (el.getAttribute ? (el.getAttribute(name) || '') : '');

  const labelFor = (el) => {
    const aria = attr(el, 'aria-label').trim();
    if (aria) return aria;
    const labelledBy = attr(el, 'aria-labelledby').trim();
    if (labelledBy) {
      const parts = labelledBy.split(/\s+/).map((id) => {
        const ref = document.getElementById(id);
        return ref ? textOf(ref) : '';
      }).filter(Boolean);
      if (parts.length) return parts.join(' ').trim();
    }
    if (el.labels && el.labels.length) {
      const text = Array.from(el.labels).map(textOf).filter(Boolean).join(' ').trim();
      if (text) return text;
    }
    const placeholder = attr(el, 'placeholder').trim();
    if (placeholder) return placeholder;
    const alt = attr(el, 'alt').trim();
    if (alt) return alt;
    const type = attr(el, 'type').toLowerCase();
    if (type === 'submit' || type === 'button' || type === 'reset') {
      const value = String(el.value || '').trim();
      if (value) return value;
    }
    const text = textOf(el);
    if (text) return text.slice(0, 120);
    const title = attr(el, 'title').trim();
    if (title) return title;
    return (attr(el, 'name') || attr(el, 'id') || '').trim();
  };

  const roleOf = (el) => {
    const explicit = attr(el, 'role').toLowerCase();
    if (explicit) return explicit;
    const tag = el.tagName.toLowerCase();
    if (tag === 'a') return 'link';
    if (tag === 'button') return 'button';
    if (tag === 'select') return 'combobox';
    if (tag === 'textarea') return 'textbox';
    if (tag === 'input') {
      const type = (attr(el, 'type') || 'text').toLowerCase();
      if (type === 'checkbox' || type === 'radio') return type;
      if (type === 'submit' || type === 'button' || type === 'reset') return 'button';
      if (type === 'search') return 'searchbox';
      return 'textbox';
    }
    if (el.isContentEditable) return 'textbox';
    return tag;
  };

  const isSensitive = (el) => {
    const type = attr(el, 'type').toLowerCase();
    if (type === 'password') return true;
    const autocomplete = attr(el, 'autocomplete').toLowerCase();
    if (autocomplete.indexOf('password') >= 0) return true;
    if (autocomplete.indexOf('one-time-code') >= 0) return true;
    if (autocomplete.indexOf('cc-') === 0) return true;
    const blob = [attr(el, 'name'), attr(el, 'id'), attr(el, 'placeholder'), attr(el, 'aria-label')]
      .filter(Boolean).join(' ');
    if (blob && SENSITIVE.test(blob)) return true;
    return el.hasAttribute && el.hasAttribute(FILLED_ATTR);
  };

  const escapeIdent = (value) => {    if (window.CSS && window.CSS.escape) return window.CSS.escape(value);
    return String(value).replace(/[^a-zA-Z0-9_-]/g, (ch) => '\\' + ch);
  };

  const selectorFor = (el) => {
    if (el.id) {
      const candidate = '#' + escapeIdent(el.id);
      try { if (document.querySelectorAll(candidate).length === 1) return candidate; } catch (err) { /* fall through */ }
    }
    const parts = [];
    let node = el;
    let depth = 0;
    while (node && node.nodeType === 1 && depth < 6) {
      if (node.id) {
        parts.unshift('#' + escapeIdent(node.id));
        break;
      }
      const tag = node.tagName.toLowerCase();
      let part = tag;
      const parent = node.parentElement;
      if (parent) {
        const sameTag = Array.from(parent.children).filter((child) => child.tagName === node.tagName);
        if (sameTag.length > 1) part += ':nth-of-type(' + (sameTag.indexOf(node) + 1) + ')';
      }
      parts.unshift(part);
      node = parent;
      depth += 1;
    }
    return parts.join(' > ');
  };

  const fingerprint = (el, selector) => {
    const attrs = ['name', 'type', 'role', 'aria-label', 'placeholder']
      .map((key) => attr(el, key)).join('|');
    return [el.tagName.toLowerCase(), roleOf(el), selector, attrs, labelFor(el).slice(0, 40)].join('~');
  };

  const domHash = () => {
    const body = document.body;
    if (!body) return 'empty';
    // Hash a copy with the overlay layers removed, so a page has the same hash
    // whether or not badges and masks are currently drawn on it.
    const clone = body.cloneNode(true);
    Array.from(clone.querySelectorAll('.' + BADGE_CLASS + ',.' + MASK_CLASS)).forEach((node) => node.remove());
    // Input values are properties, not text nodes, so a typed password is never
    // part of this string. Only text the page itself rendered is hashed.
    let text = (clone.textContent || '').replace(/\s+/g, ' ');
    const fullLength = text.length;
    // A cap that only keeps the first 4,000 characters cannot see a paginated
    // list grow, a comment thread append, or a table page over: the page changed
    // and the hash did not. The cap here is large enough for a real document, and
    // when it is exceeded the head, the middle and the tail are all kept, so a
    // change anywhere in a very long page still moves the digest.
    if (fullLength > HASH_TEXT_CAP) {
      const middleStart = Math.max(HASH_TEXT_HEAD, Math.floor((fullLength - HASH_TEXT_MIDDLE) / 2));
      text = text.slice(0, HASH_TEXT_HEAD)
        + '\u0001' + text.slice(middleStart, middleStart + HASH_TEXT_MIDDLE)
        + '\u0001' + text.slice(fullLength - HASH_TEXT_TAIL);
    }
    const counts = [
      clone.querySelectorAll('input,textarea,select').length,
      clone.querySelectorAll('button,[role="button"]').length,
      clone.querySelectorAll('a[href]').length,
      clone.querySelectorAll('table').length,
      clone.querySelectorAll('img').length,
      clone.querySelectorAll('iframe').length
    ].join(',');
    const source = counts + '|' + (document.title || '') + '|' + fullLength + '|' + text;
    return 'h' + djb2(source).toString(16) + '_' + fnv1a(source).toString(16) + '_' + fullLength;
  };

  const scan = () => {
    const found = [];
    let index = 0;
    const nodes = Array.from(document.querySelectorAll(CANDIDATE_SELECTOR));
    for (const el of nodes) {
      if (!isVisible(el)) continue;
      const selector = selectorFor(el);
      if (!selector) continue;
      const rect = el.getBoundingClientRect();
      index += 1;
      found.push({
        mark_id: index,
        tag: el.tagName.toLowerCase(),
        role: roleOf(el),
        accessible_name: labelFor(el) || '',
        input_type: attr(el, 'type'),
        css_selector: selector,
        frame_url: (window.location && window.location.href) || '',
        bbox: {
          x: Math.round(rect.x), y: Math.round(rect.y),
          width: Math.round(rect.width), height: Math.round(rect.height)
        },
        is_sensitive: isSensitive(el),
        dom_fingerprint: fingerprint(el, selector),
        in_viewport: inViewport(rect),
        enabled: !(el.disabled || attr(el, 'aria-disabled') === 'true')
      });
    }
    return found;
  };

  const clear = () => {
    let removed = 0;
    Array.from(document.querySelectorAll('.' + BADGE_CLASS)).forEach((node) => {
      node.remove();
      removed += 1;
    });
    return removed;
  };

  const rectsOverlap = (a, b) => !(a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top);

  const mark = () => {
    clear();
    const size = 18;
    const step = 4;
    const placed = [];
    const marks = [];
    const items = scan();
    for (const item of items) {
      const rect = {
        left: item.bbox.x, top: item.bbox.y,
        right: item.bbox.x + size, bottom: item.bbox.y + size
      };
      let attempts = 0;
      while (attempts < 24 && placed.some((other) => rectsOverlap(rect, other))) {
        // Down first, then across, so a column of inputs stacks cleanly.
        if (attempts % 4 === 3) {
          rect.left += size + 2;
          rect.right += size + 2;
        } else {
          rect.top += step;
          rect.bottom += step;
        }
        attempts += 1;
      }
      placed.push({ left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom });
      const badge = document.createElement('div');
      badge.className = BADGE_CLASS;
      badge.setAttribute('data-som-mark', String(item.mark_id));
      badge.textContent = String(item.mark_id);
      badge.style.cssText = [
        'position:fixed', 'z-index:2147483647', 'pointer-events:none',
        'left:' + rect.left + 'px', 'top:' + rect.top + 'px',
        'min-width:' + size + 'px', 'height:' + size + 'px',
        'line-height:' + size + 'px', 'text-align:center',
        'font:bold 11px/18px monospace', 'color:#fff', 'background:#0b63ce',
        'border:1px solid #fff', 'border-radius:3px', 'box-shadow:0 0 0 1px #0b63ce'
      ].join(';');
      document.body.appendChild(badge);
      marks.push({
        mark_id: item.mark_id,
        css_selector: item.css_selector,
        badge: { x: rect.left, y: rect.top, width: size, height: size }
      });
    }
    return { marks: marks, count: marks.length, dom_hash: domHash(), items: items };
  };

  const mask = () => {
    let masked = 0;
    const nodes = Array.from(document.querySelectorAll('input,textarea,[contenteditable="true"]'));
    for (const el of nodes) {
      if (!(isSensitive(el) || el.hasAttribute(FILLED_ATTR))) continue;
      const rect = el.getBoundingClientRect();
      if (rect.width < 1 || rect.height < 1) continue;
      const overlay = document.createElement('div');
      overlay.className = MASK_CLASS;
      overlay.style.cssText = [
        'position:fixed', 'z-index:2147483646', 'pointer-events:none',
        'left:' + Math.round(rect.x) + 'px', 'top:' + Math.round(rect.y) + 'px',
        'width:' + Math.round(rect.width) + 'px', 'height:' + Math.round(rect.height) + 'px',
        'background:#111', 'color:transparent', 'border-radius:2px'
      ].join(';');
      document.body.appendChild(overlay);
      if (!el.getAttribute('data-som-original-security')) {
        el.setAttribute('data-som-original-security', el.style.getPropertyValue('-webkit-text-security') || '');
        el.style.setProperty('-webkit-text-security', 'disc');
      }
      masked += 1;
    }
    return { masked: masked };
  };

  const unmask = () => {
    let removed = 0;
    Array.from(document.querySelectorAll('.' + MASK_CLASS)).forEach((node) => {
      node.remove();
      removed += 1;
    });
    Array.from(document.querySelectorAll('[data-som-original-security]')).forEach((el) => {
      const original = el.getAttribute('data-som-original-security') || '';
      if (original) el.style.setProperty('-webkit-text-security', original);
      else el.style.removeProperty('-webkit-text-security');
      el.removeAttribute('data-som-original-security');
    });
    return removed;
  };

  const markFilled = (selector) => {
    const el = document.querySelector(selector);
    if (!el) return false;
    el.setAttribute(FILLED_ATTR, '1');
    return true;
  };

  const api = {
    version: VERSION, scan, mark, clear, mask, unmask, domHash, markFilled, selectorFor
  };
  window.__sovereignSoM = api;
  return VERSION;
})()
"""


def som_call(expression: str) -> str:
    """One page evaluation that installs the scanner, then calls into it."""
    return f"{SOM_JS_DEFS} && window.__sovereignSoM.{expression}"


SOM_SCAN_JS = som_call("scan()")
SOM_MARK_JS = som_call("mark()")
SOM_CLEAR_JS = som_call("clear()")
SOM_MASK_JS = som_call("mask()")
SOM_UNMASK_JS = som_call("unmask()")
SOM_DOM_HASH_JS = som_call("domHash()")


class SoMError(RuntimeError):
    """The map cannot answer: it is stale, or the mark does not exist."""


class StaleSoMMap(SoMError):
    """The page changed under a map, so its numbers no longer mean anything."""


@dataclass(frozen=True)
class ElementDescriptor:
    """One interactive element, as the model sees it and the operator clicks it."""

    mark_id: int
    tag: str
    role: str
    accessible_name: str
    css_selector: str
    bbox: Tuple[int, int, int, int] = (0, 0, 0, 0)
    input_type: str = ""
    frame_url: str = ""
    is_sensitive: bool = False
    dom_fingerprint: str = ""
    in_viewport: bool = True
    enabled: bool = True

    @classmethod
    def from_payload(cls, payload: Dict[str, Any]) -> "ElementDescriptor":
        box = payload.get("bbox") or {}
        return cls(
            mark_id=int(payload.get("mark_id") or 0),
            tag=str(payload.get("tag") or ""),
            role=str(payload.get("role") or ""),
            accessible_name=str(payload.get("accessible_name") or ""),
            css_selector=str(payload.get("css_selector") or ""),
            bbox=(
                int(box.get("x") or 0),
                int(box.get("y") or 0),
                int(box.get("width") or 0),
                int(box.get("height") or 0),
            ),
            input_type=str(payload.get("input_type") or ""),
            frame_url=str(payload.get("frame_url") or ""),
            is_sensitive=bool(payload.get("is_sensitive")),
            dom_fingerprint=str(payload.get("dom_fingerprint") or ""),
            in_viewport=bool(payload.get("in_viewport", True)),
            enabled=bool(payload.get("enabled", True)),
        )

    def row(self) -> str:
        """One line for the observation table. Never contains a typed value."""
        label = self.accessible_name.replace("\n", " ")[:70] or "(no name)"
        flags = []
        if self.is_sensitive:
            flags.append("secret-field")
        if not self.enabled:
            flags.append("disabled")
        if not self.in_viewport:
            flags.append("offscreen")
        suffix = ("  [" + ", ".join(flags) + "]") if flags else ""
        return f"[{self.mark_id}] {self.role} \"{label}\" @ {self.css_selector}{suffix}"

    def as_dict(self) -> Dict[str, Any]:
        return {
            "mark_id": self.mark_id,
            "tag": self.tag,
            "role": self.role,
            "accessible_name": self.accessible_name,
            "css_selector": self.css_selector,
            "bbox": list(self.bbox),
            "input_type": self.input_type,
            "frame_url": self.frame_url,
            "is_sensitive": self.is_sensitive,
            "in_viewport": self.in_viewport,
            "enabled": self.enabled,
        }


@dataclass
class PageObservation:
    """The page state a model is allowed to see, inside a character budget."""

    url: str
    title: str
    viewport: str = ""
    scroll_pct: int = 0
    elements: List[ElementDescriptor] = field(default_factory=list)
    alerts: List[str] = field(default_factory=list)
    dom_hash: str = ""
    screenshot_png: Optional[bytes] = None
    truncated: bool = False
    budget: int = 6000

    def to_text(self) -> str:
        """Render the observation, dropping rows rather than cutting one in half."""
        header = [
            f"url: {self.url}",
            f"title: {self.title}",
        ]
        if self.viewport:
            header.append(f"viewport: {self.viewport} at {self.scroll_pct}% scrolled")
        if self.alerts:
            header.append("alerts: " + " | ".join(self.alerts))
        rows: List[str] = []
        used = sum(len(line) + 1 for line in header) + 32
        dropped = 0
        for element in self.elements:
            row = element.row()
            if used + len(row) + 1 > self.budget:
                dropped = len(self.elements) - len(rows)
                self.truncated = True
                break
            rows.append(row)
            used += len(row) + 1
        lines = list(header)
        if rows:
            lines.append("interactive elements:")
            lines.extend(rows)
        if dropped:
            lines.append(f"... {dropped} more element(s) not shown; call observe again or narrow the target")
        if not self.elements:
            lines.append("interactive elements: none found")
        return "\n".join(lines)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "url": self.url,
            "title": self.title,
            "viewport": self.viewport,
            "scroll_pct": self.scroll_pct,
            "dom_hash": self.dom_hash,
            "truncated": self.truncated,
            "alerts": list(self.alerts),
            "elements": [element.as_dict() for element in self.elements],
            "has_screenshot": self.screenshot_png is not None,
        }


class SoMMap:
    """The numbers on the page, tied to the page they were drawn on."""

    def __init__(self, url: str, dom_hash: str, elements: Sequence[ElementDescriptor]) -> None:
        self.url = url
        self.dom_hash = dom_hash
        self.elements = list(elements)
        self._by_mark = {element.mark_id: element for element in self.elements}

    def __len__(self) -> int:
        return len(self.elements)

    def is_stale(self, url: str, dom_hash: str) -> bool:
        return url != self.url or dom_hash != self.dom_hash

    def ensure_fresh(self, url: str, dom_hash: str) -> None:
        if self.is_stale(url, dom_hash):
            raise StaleSoMMap(
                "the page changed since this map was made, so its mark numbers no longer "
                "refer to the same elements; call observe again"
            )

    def get(self, mark_id: int) -> ElementDescriptor:
        try:
            return self._by_mark[int(mark_id)]
        except (KeyError, TypeError, ValueError) as exc:
            raise SoMError(f"mark [{mark_id}] is not on this page; call observe to get current marks") from exc

    def find(self, selector: str) -> Optional[ElementDescriptor]:
        for element in self.elements:
            if element.css_selector == selector:
                return element
        return None

    def resolve(self, mark_id: Optional[int] = None, selector: Optional[str] = None) -> str:
        """A CSS selector from a mark id, or a selector as given."""
        if mark_id is not None:
            return self.get(int(mark_id)).css_selector
        if selector:
            return str(selector)
        raise SoMError("give a mark id or a selector")

    def as_dict(self) -> Dict[str, Any]:
        return {"url": self.url, "dom_hash": self.dom_hash, "count": len(self.elements)}


class SoMGrounder:
    """Scans, marks and observes a page through a driver handle."""

    def __init__(self, budget: int = 6000) -> None:
        self.budget = int(budget)

    async def scan(self, page: Any) -> List[ElementDescriptor]:
        payload = await page.evaluate(SOM_SCAN_JS)
        return [ElementDescriptor.from_payload(item) for item in (payload or [])]

    async def mark(self, page: Any) -> SoMMap:
        """Draw the badges and return the map in one round trip.

        The page hands back the elements it drew badges for. Scanning again
        afterwards was a second read of a page that had just changed under the
        first one: a control that appeared between the two reads got a badge and
        no mark, or a mark and no badge. The list that was marked is the list that
        comes back.
        """
        result = await page.evaluate(SOM_MARK_JS) or {}
        payload = result.get("items")
        if isinstance(payload, list):
            elements = [ElementDescriptor.from_payload(item) for item in payload]
        else:
            # A minimal page double answers mark() without the items list.
            elements = await self.scan(page)
        return SoMMap(
            url=str(getattr(page, "url", "") or ""),
            dom_hash=str(result.get("dom_hash") or ""),
            elements=elements,
        )

    async def cleanup(self, page: Any) -> int:
        """Remove every badge. Call this before a screenshot or a text extraction."""
        removed = await page.evaluate(SOM_CLEAR_JS)
        return int(removed or 0)

    async def dom_hash(self, page: Any) -> str:
        return str(await page.evaluate(SOM_DOM_HASH_JS) or "")

    async def observe(
        self,
        page: Any,
        *,
        include_screenshot: bool = True,
        full_page: bool = False,
        mask: Optional[Any] = None,
    ) -> PageObservation:
        """The full page state, with badges removed and secrets masked first.

        ``mask`` is an async callable that hides sensitive fields; the operator
        passes the credential bridge's masking guard so a screenshot can never
        contain a filled password.
        """
        elements = await self.scan(page)
        dom_hash = await self.dom_hash(page)
        alerts: List[str] = []
        try:
            alerts = list(await page.evaluate(
                "(() => Array.from(document.querySelectorAll('[role=alert],[role=dialog],dialog[open]'))"
                ".map((n) => (n.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 200))"
                ".filter(Boolean).slice(0, 5))()"
            ) or [])
        except Exception:  # noqa: BLE001 - an observation must not fail on a dialog probe
            alerts = []
        scroll_pct = 0
        viewport = ""
        try:
            metrics = await page.evaluate(
                "(() => ({pct: Math.round(((window.scrollY || 0) / Math.max(1, "
                "(document.body ? document.body.scrollHeight : 1) - window.innerHeight)) * 100), "
                "w: window.innerWidth, h: window.innerHeight}))()"
            ) or {}
            scroll_pct = int(metrics.get("pct") or 0)
            viewport = f"{int(metrics.get('w') or 0)}x{int(metrics.get('h') or 0)}"
        except Exception:  # noqa: BLE001 - metrics are nice to have, not required
            pass
        await self.cleanup(page)
        screenshot: Optional[bytes] = None
        if include_screenshot:
            if mask is not None:
                async with mask(page):
                    screenshot = await page.screenshot(full_page=full_page)
            else:
                screenshot = await page.screenshot(full_page=full_page)
        return PageObservation(
            url=str(getattr(page, "url", "") or ""),
            title=await page.title(),
            viewport=viewport,
            scroll_pct=scroll_pct,
            elements=elements,
            alerts=alerts,
            dom_hash=dom_hash,
            screenshot_png=screenshot,
            budget=self.budget,
        )


def fingerprint_selector(url: str, dom_hash: str, selector: str) -> str:
    """A short, stable identity for one target on one page state.

    Used by the stuck-loop detector: the same action on the same target in the
    same page state is a no-op, and three of those mean the operator is stuck.
    """
    raw = f"{url}|{dom_hash}|{selector}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]
