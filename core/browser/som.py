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
import json
from dataclasses import dataclass, field, replace
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

from core.browser.driver import FrameInfo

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

  // Open shadow roots are walked to this depth, and a scan stops at this many
  // controls. A closed shadow root cannot be enumerated by script at all: its
  // contents are invisible here, and the answer for those is a visual point.
  const MAX_SHADOW_DEPTH = 8;
  const MAX_ELEMENTS = 500;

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
        const ref = document.getElementById(id) || (el.getRootNode && el.getRootNode().getElementById ? el.getRootNode().getElementById(id) : null);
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

  const escapeIdent = (value) => {
    if (window.CSS && window.CSS.escape) return window.CSS.escape(value);
    return String(value).replace(/[^a-zA-Z0-9_-]/g, (ch) => '\\' + ch);
  };

  // A selector that resolves to one element inside its own root: the document
  // for light DOM, the shadow root for anything inside one. document.querySelector
  // cannot see into a shadow root at all, so the scope has to be the root.
  const selectorFor = (el, scope) => {
    const root = scope || document;
    if (el.id) {
      const candidate = '#' + escapeIdent(el.id);
      try { if (root.querySelectorAll(candidate).length === 1) return candidate; } catch (err) { /* fall through */ }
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

  // Open shadow roots under a root, in tree order. A closed root (mode
  // 'closed') is not reachable from here and never appears.
  const shadowHosts = (root) => {
    try {
      return Array.from(root.querySelectorAll('*')).filter((node) => node.shadowRoot);
    } catch (err) {
      return [];
    }
  };

  const allRoots = () => {
    const roots = [document];
    const visit = (root, depth) => {
      if (!root || depth > MAX_SHADOW_DEPTH) return;
      for (const host of shadowHosts(root)) {
        roots.push(host.shadowRoot);
        visit(host.shadowRoot, depth + 1);
      }
    };
    visit(document, 0);
    return roots;
  };

  // Every candidate control, with the chain of shadow hosts that contains it.
  const walkControls = (root, shadowPath, out, depth) => {
    if (!root || depth > MAX_SHADOW_DEPTH || out.length >= MAX_ELEMENTS) return;
    let nodes = [];
    try { nodes = Array.from(root.querySelectorAll(CANDIDATE_SELECTOR)); } catch (err) { nodes = []; }
    for (const el of nodes) {
      out.push({ el: el, scope: root, shadowPath: shadowPath.slice() });
      if (out.length >= MAX_ELEMENTS) return;
    }
    for (const host of shadowHosts(root)) {
      const hostSelector = selectorFor(host, root);
      walkControls(host.shadowRoot, shadowPath.concat([hostSelector]), out, depth + 1);
      if (out.length >= MAX_ELEMENTS) return;
    }
  };

  const collect = () => {
    const out = [];
    walkControls(document, [], out, 0);
    return out;
  };

  // The one lookup every deep operation shares: walk the shadow path, then
  // query inside the root that owns the element.
  const queryDeep = (selector, shadowPath) => {
    let scope = document;
    const path = shadowPath || [];
    for (const hostSelector of path) {
      const host = scope.querySelector(hostSelector);
      if (!host || !host.shadowRoot) return null;
      scope = host.shadowRoot;
    }
    return scope.querySelector(selector);
  };

  const labelOf = (selector, shadowPath) => {
    const el = queryDeep(selector, shadowPath);
    if (!el) return { found: false, label: '', in_form: false, tag: '', type: '' };
    // The visible text first, for the same reason: aria-label can say "Close"
    // on a button that reads "Place order", and the grade would be the invisible
    // word rather than the one he and the model can both see.
    let label = textOf(el) || attr(el, 'aria-label') || attr(el, 'title') || '';
    if (!label && (attr(el, 'type') === 'submit' || attr(el, 'type') === 'button')) label = String(el.value || '');
    if (!label && el.labels && el.labels.length) {
      label = Array.from(el.labels).map((n) => (n.innerText || '').trim()).join(' ');
    }
    // What the element *is*, not only what it says. A click that is graded on a
    // label can be talked past; these facts cannot. The form action is here
    // because a search box whose form posts to another site leaves the site.
    const form = el.form || null;
    return {
      found: true,
      label: label.slice(0, 160),
      in_form: Boolean(form),
      tag: el.tagName.toLowerCase(),
      type: attr(el, 'type').toLowerCase(),
      role: attr(el, 'role').toLowerCase(),
      href: (el.href ? String(el.href) : ''),
      has_href: Boolean(el.hasAttribute && el.hasAttribute('href')),
      form_action: (form && form.action) ? String(form.action) : '',
      // A search landmark is not enough: a newsletter box in a header sits in one
      // on half the web, and Enter on it subscribes. The structural signals are
      // the input's own declared type or role, or a form that names a search.
      search_box: Boolean(
        attr(el, 'type') === 'search' || attr(el, 'role') === 'searchbox'
        || (form && (String(attr(form, 'role')) === 'search'
                     || /search/i.test(String(attr(form, 'action')))))
      ),
      in_tablist: Boolean(el.closest && el.closest('[role="tablist"]') !== null)
    };
  };

  const scrollIntoViewDeep = (selector, shadowPath) => {
    const el = queryDeep(selector, shadowPath);
    if (!el) return false;
    el.scrollIntoView({ block: 'center' });
    return true;
  };

  // The text of a subtree, including every open shadow root under it.
  // cloneNode() cannot be used for this: ShadowRoot.clonable defaults to false,
  // so a clone silently drops shadow content and a change that happened only
  // inside a web component would leave the digest identical.
  const deepText = (root) => {
    const parts = [];
    const visit = (node, depth) => {
      if (!node || depth > MAX_SHADOW_DEPTH) return;
      if (node.nodeType === 3) { parts.push(node.nodeValue || ''); return; }
      if (node.nodeType !== 1 && node.nodeType !== 11) return;
      if (node.nodeType === 1 && node.classList
          && (node.classList.contains(BADGE_CLASS) || node.classList.contains(MASK_CLASS))) return;
      if (node.nodeType === 1 && node.shadowRoot) visit(node.shadowRoot, depth + 1);
      // Only entering a shadow root costs depth. An ordinary child inherits
      // the current depth, or a page nested ten light-DOM divs deep would
      // stop being hashed at level eight.
      const children = node.childNodes || [];
      for (let i = 0; i < children.length; i += 1) visit(children[i], depth);
    };
    visit(root, 0);
    return parts.join(' ').replace(/\s+/g, ' ');
  };

  // The same walk, counting matches of one selector in every root.
  const deepCount = (selector) => {
    let total = 0;
    const visit = (root, depth) => {
      if (!root || depth > MAX_SHADOW_DEPTH) return;
      try { total += root.querySelectorAll(selector).length; } catch (err) { /* a closed root */ }
      for (const host of shadowHosts(root)) visit(host.shadowRoot, depth + 1);
    };
    visit(document, 0);
    return total;
  };

  const domHash = () => {
    const body = document.body;
    if (!body) return 'empty';
    // The text is collected with the overlay layers skipped, so a page has the
    // same hash whether or not badges and masks are currently drawn on it.
    // Input values are properties, not text nodes, so a typed password is never
    // part of this string. Only text the page itself rendered is hashed.
    let text = deepText(body);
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
      deepCount('input,textarea,select'),
      deepCount('button,[role="button"]'),
      deepCount('a[href]'),
      deepCount('table'),
      deepCount('img'),
      deepCount('iframe')
    ].join(',');
    const source = counts + '|' + (document.title || '') + '|' + fullLength + '|' + text;
    return 'h' + djb2(source).toString(16) + '_' + fnv1a(source).toString(16) + '_' + fullLength;
  };

  const scan = () => {
    const found = [];
    let index = 0;
    for (const entry of collect()) {
      const el = entry.el;
      if (!isVisible(el)) continue;
      const selector = selectorFor(el, entry.scope);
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
        enabled: !(el.disabled || attr(el, 'aria-disabled') === 'true'),
        shadow_path: entry.shadowPath,
        in_shadow: entry.shadowPath.length > 0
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

  const mark = (offset) => {
    clear();
    // Marks are numbered across the whole page, not per frame: the frame this
    // runs in starts its badges at `offset`, so [7] means one element on the
    // page and not one element in each of several frames.
    const base = Number.isFinite(offset) ? Number(offset) : 0;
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
      badge.setAttribute('data-som-mark', String(item.mark_id + base));
      badge.textContent = String(item.mark_id + base);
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
        mark_id: item.mark_id + base,
        css_selector: item.css_selector,
        shadow_path: item.shadow_path,
        badge: { x: rect.left, y: rect.top, width: size, height: size }
      });
    }
    return { marks: marks, count: marks.length, dom_hash: domHash(), items: items };
  };

  // Masking has to reach inside every open shadow root as well: a password field
  // in a web component is still a password field on the screenshot.
  const mask = () => {
    let masked = 0;
    for (const root of allRoots()) {
      let nodes = [];
      try { nodes = Array.from(root.querySelectorAll('input,textarea,[contenteditable="true"]')); } catch (err) { nodes = []; }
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
    }
    return { masked: masked };
  };

  const unmask = () => {
    let removed = 0;
    for (const root of allRoots()) {
      let nodes = [];
      try { nodes = Array.from(root.querySelectorAll('.' + MASK_CLASS + ',[data-som-original-security]')); } catch (err) { nodes = []; }
      for (const node of nodes) {
        if (node.classList && node.classList.contains(MASK_CLASS)) {
          node.remove();
          removed += 1;
          continue;
        }
        const original = node.getAttribute('data-som-original-security') || '';
        if (original) node.style.setProperty('-webkit-text-security', original);
        else node.style.removeProperty('-webkit-text-security');
        node.removeAttribute('data-som-original-security');
      }
    }
    return removed;
  };

  const markFilled = (selector, shadowPath) => {
    const el = queryDeep(selector, shadowPath);
    if (!el) return false;
    el.setAttribute(FILLED_ATTR, '1');
    return true;
  };

  const api = {
    version: VERSION, scan, mark, clear, mask, unmask, domHash, markFilled, selectorFor,
    queryDeep, labelOf, scrollIntoViewDeep, collect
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


def som_mark_js(offset: int = 0) -> str:
    """Draw the badges, numbering them from ``offset`` for a child frame."""
    return som_call(f"mark({int(offset)})")
SOM_CLEAR_JS = som_call("clear()")
SOM_MASK_JS = som_call("mask()")
SOM_UNMASK_JS = som_call("unmask()")
SOM_DOM_HASH_JS = som_call("domHash()")


def som_label_js(selector: str, shadow_path: Sequence[str] = ()) -> str:
    """One element's label, read inside its own frame and shadow root.

    The label is what the risk classifier reads, so it has to come from the same
    place the element lives: a lookup from the top document cannot see into a
    shadow root, and a label read from the wrong root is a label for nothing.
    """
    return som_call(f"labelOf({json.dumps(selector)}, {json.dumps(list(shadow_path))})")


def som_mark_filled_js(selector: str, shadow_path: Sequence[str] = ()) -> str:
    """Mark a field as filled, inside the frame and shadow root it lives in."""
    return som_call(f"markFilled({json.dumps(selector)}, {json.dumps(list(shadow_path))})")


def som_scroll_js(selector: str, shadow_path: Sequence[str] = ()) -> str:
    return som_call(f"scrollIntoViewDeep({json.dumps(selector)}, {json.dumps(list(shadow_path))})")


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
    #: Which frame the element is in, and whether that frame is cross-origin.
    frame_id: str = "main"
    is_cross_origin: bool = False
    #: The chain of shadow hosts that contains the element, outermost first. An
    #: empty tuple means it is in the light DOM, where document.querySelector
    #: reaches it. A non-empty one means every lookup has to walk that chain
    #: first: a closed shadow root is not reachable from script at all.
    shadow_path: Tuple[str, ...] = ()
    in_shadow: bool = False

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
            frame_id=str(payload.get("frame_id") or "main"),
            is_cross_origin=bool(payload.get("is_cross_origin")),
            shadow_path=tuple(str(item) for item in (payload.get("shadow_path") or ())),
            in_shadow=bool(payload.get("in_shadow")),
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
        if self.frame_id not in ("", "main"):
            if self.is_cross_origin:
                flags.append("cross-origin-frame")
            else:
                host = ""
                try:
                    host = (urlsplit(self.frame_url).hostname or "")
                except ValueError:
                    host = ""
                flags.append(f"frame: {host or self.frame_id}")
        if self.in_shadow:
            flags.append("shadow")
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
            "frame_id": self.frame_id,
            "is_cross_origin": self.is_cross_origin,
            "shadow_path": list(self.shadow_path),
            "in_shadow": self.in_shadow,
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
    """Scans, marks and observes a page through a driver handle.

    Frames are walked from Python, not from page script. Script inside the top
    document cannot read a cross-origin iframe's ``contentDocument`` at all, so
    a scanner that lived only in the page could never number a payment frame -
    and a scanner that could would be a browser bug. Each frame gets its own
    evaluation, and the results are merged here:

    * mark ids are globally sequential across frames, so ``[7]`` means one
      element on the page and not one per frame;
    * a child frame's boxes are offset by the iframe's own position, so a mark
      lands where the element is on the full-page screenshot;
    * the page digest is built from every frame's digest, so a change inside an
      iframe invalidates the map and trips the stuck-loop detector.
    """

    #: Deeper than this and a frame tree is not a page any more.
    MAX_FRAME_DEPTH = 5

    def __init__(self, budget: int = 6000) -> None:
        self.budget = int(budget)

    # ------------------------------------------------------------- frames
    async def frames(self, page: Any) -> List[FrameInfo]:
        """Every frame on the page, or just the main one for a minimal double."""
        getter = getattr(page, "frames", None)
        fallback = [
            FrameInfo(
                frame_id="main",
                parent_frame_id=None,
                url=str(getattr(page, "url", "") or ""),
                name="",
                is_main=True,
                is_cross_origin=False,
            )
        ]
        if getter is None:
            return fallback
        try:
            found = list(await getter() or [])
        except Exception:  # noqa: BLE001 - a page mid-navigation has no frame list
            return fallback
        return found or fallback

    def _depth(self, frame: FrameInfo, frames: Sequence[FrameInfo]) -> int:
        depth = 0
        cursor = frame
        seen = {frame.frame_id}
        while cursor.parent_frame_id:
            if cursor.parent_frame_id in seen:
                break
            seen.add(cursor.parent_frame_id)
            depth += 1
            parent = next((item for item in frames if item.frame_id == cursor.parent_frame_id), None)
            if parent is None:
                break
            cursor = parent
        return depth

    def _walkable(self, frames: Sequence[FrameInfo]) -> List[FrameInfo]:
        return [
            frame
            for frame in frames
            if frame.accessible and self._depth(frame, frames) <= self.MAX_FRAME_DEPTH
        ]

    async def _evaluate(self, page: Any, frame_id: str, expression: str) -> Any:
        if frame_id in (None, "", "main"):
            return await page.evaluate(expression)
        runner = getattr(page, "frame_evaluate", None)
        if runner is None:
            return None
        return await runner(frame_id, expression)

    # -------------------------------------------------------------- merge
    @staticmethod
    def _decorate(descriptor: ElementDescriptor, frame: FrameInfo) -> ElementDescriptor:
        """Attach the frame, and move the box into the main viewport."""
        offset_x, offset_y = int(frame.bbox[0]), int(frame.bbox[1])
        if frame.is_main or (offset_x == 0 and offset_y == 0):
            bbox = descriptor.bbox
        else:
            bbox = (
                descriptor.bbox[0] + offset_x,
                descriptor.bbox[1] + offset_y,
                descriptor.bbox[2],
                descriptor.bbox[3],
            )
        return replace(
            descriptor,
            bbox=bbox,
            frame_id=frame.frame_id,
            frame_url=descriptor.frame_url or frame.url,
            is_cross_origin=frame.is_cross_origin,
        )

    @staticmethod
    def _number(elements: Sequence[ElementDescriptor]) -> List[ElementDescriptor]:
        return [
            replace(element, mark_id=index)
            for index, element in enumerate(elements, start=1)
        ]

    @staticmethod
    def aggregate_hash(parts: Sequence[Tuple[str, str, str]]) -> str:
        """One digest from every frame's digest, in a fixed order.

        Sorted by frame id so the result does not depend on the order the browser
        happened to list frames in, and includes the frame's URL so a frame that
        navigated counts as a change even if its text came out identical.
        """
        payload = "|".join(
            f"{frame_id}:{url}:{digest}" for frame_id, url, digest in sorted(parts)
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest() if payload else ""

    # ------------------------------------------------------------ scanning
    async def scan(self, page: Any) -> List[ElementDescriptor]:
        elements: List[ElementDescriptor] = []
        for frame in self._walkable(await self.frames(page)):
            try:
                payload = await self._evaluate(page, frame.frame_id, SOM_SCAN_JS)
            except Exception:  # noqa: BLE001 - a detached frame is skipped, not fatal
                continue
            for item in payload or []:
                elements.append(self._decorate(ElementDescriptor.from_payload(item), frame))
        return self._number(elements)

    async def mark(self, page: Any) -> SoMMap:
        """Draw the badges and return the map in one round trip per frame."""
        elements: List[ElementDescriptor] = []
        parts: List[Tuple[str, str, str]] = []
        for frame in self._walkable(await self.frames(page)):
            try:
                result = await self._evaluate(page, frame.frame_id, som_mark_js(len(elements))) or {}
            except Exception:  # noqa: BLE001 - a detached frame is skipped, not fatal
                continue
            payload = result.get("items")
            if not isinstance(payload, list):
                # A minimal page double answers mark() without the items list. The
                # fallback is inside its own try, so a frame that dies between the
                # two calls is skipped rather than aborting the whole scan.
                try:
                    payload = await self._evaluate(page, frame.frame_id, SOM_SCAN_JS) or []
                except Exception:  # noqa: BLE001 - a detached frame is skipped, not fatal
                    continue
            for item in payload:
                elements.append(self._decorate(ElementDescriptor.from_payload(item), frame))
            parts.append((frame.frame_id, frame.url, str(result.get("dom_hash") or "")))
        return SoMMap(
            url=str(getattr(page, "url", "") or ""),
            dom_hash=self.aggregate_hash(parts),
            elements=self._number(elements),
        )

    async def cleanup(self, page: Any) -> int:
        """Remove every badge, in every frame. Before a screenshot or extraction."""
        removed = 0
        for frame in self._walkable(await self.frames(page)):
            try:
                removed += int(await self._evaluate(page, frame.frame_id, SOM_CLEAR_JS) or 0)
            except Exception:  # noqa: BLE001 - a detached frame is skipped, not fatal
                continue
        return removed

    async def dom_hash(self, page: Any) -> str:
        parts: List[Tuple[str, str, str]] = []
        for frame in self._walkable(await self.frames(page)):
            try:
                digest = await self._evaluate(page, frame.frame_id, SOM_DOM_HASH_JS)
            except Exception:  # noqa: BLE001 - a detached frame contributes nothing
                continue
            parts.append((frame.frame_id, frame.url, str(digest or "")))
        return self.aggregate_hash(parts)

    async def alerts(self, page: Any) -> List[str]:
        """DOM alerts and open dialogs, from every frame."""
        found: List[str] = []
        expression = (
            "(() => Array.from(document.querySelectorAll('[role=alert],[role=dialog],dialog[open]'))"
            ".map((n) => (n.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 200))"
            ".filter(Boolean).slice(0, 5))()"
        )
        for frame in self._walkable(await self.frames(page)):
            try:
                lines = await self._evaluate(page, frame.frame_id, expression)
            except Exception:  # noqa: BLE001 - a dialog probe must not fail an observation
                continue
            for line in lines or []:
                if line not in found:
                    found.append(str(line))
            if len(found) >= 5:
                break
        return found[:5]

    async def observe(
        self,
        page: Any,
        *,
        include_screenshot: bool = True,
        full_page: bool = False,
        mask: Optional[Any] = None,
    ) -> PageObservation:
        """The full page state, with badges removed and secrets masked first.

        ``mask`` is an async context manager that hides sensitive fields; the
        operator passes the credential bridge's masking guard so a screenshot can
        never contain a filled password, in any frame.
        """
        elements = await self.scan(page)
        dom_hash = await self.dom_hash(page)
        alerts = await self.alerts(page)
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
