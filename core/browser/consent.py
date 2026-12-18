"""Cookie-consent detection and the privacy-first default (4C-2.3 groundwork).

The default is refuse: a banner is answered with the narrowest choice it offers,
never "accept all", unless the caller has explicitly opted in. A button is only
a candidate if it sits inside a container that really is a consent surface, and
its label goes through the same destructive classifier as any other click, so a
"Delete account" button inside a fake banner is refused rather than pressed.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

#: Words that make a banner a banner, in both languages.
CONSENT_WORDS = (
    "cookie", "cookies", "consent", "gdpr", "privacy", "tracking", "trackers",
    "ملفات تعريف الارتباط", "الكوكيز", "كوكيز", "الخصوصية", "الموافقة",
)
#: The narrow choices, best first. Rejecting everything is the default.
REJECT_WORDS = (
    "reject all", "reject", "refuse", "decline", "deny", "only necessary",
    "necessary only", "essential only", "accept necessary", "accept only necessary",
    "رفض الكل", "رفض", "قبول الضروري", "الضروري فقط", "رفض الكل",
)
#: The broad choice. Never taken unless the caller opted in.
ACCEPT_WORDS = ("accept all", "allow all", "agree", "accept", "قبول الكل", "موافق", "قبول")
MANAGE_WORDS = ("manage preferences", "manage options", "preferences", "settings",
                "إدارة التفضيلات", "الإعدادات")

CONSENT_JS = r"""
(() => {
  const spec = __SPEC__;
  const WORDS = spec.consent_words.map((w) => w.toLowerCase());
  const REJECT = spec.reject_words.map((w) => w.toLowerCase());
  const ACCEPT = spec.accept_words.map((w) => w.toLowerCase());
  const MANAGE = spec.manage_words.map((w) => w.toLowerCase());
  const MAX_DEPTH = 8;
  const MAX_NODES = 5000;
  let visited = 0;

  const attr = (el, name) => {
    try { return el && el.getAttribute ? (el.getAttribute(name) || '') : ''; }
    catch (err) { return ''; }
  };
  const label = (el) => {
    const text = (el && (el.innerText || el.textContent)) || '';
    return String(text).replace(/\s+/g, ' ').trim().toLowerCase();
  };
  const aria = (el) => attr(el, 'aria-label').toLowerCase();
  const name = (el) => (aria(el) + ' ' + label(el)).trim();

  const matches = (value, words) => words.some((w) => w && value.indexOf(w) >= 0);

  // Walk the document and every open shadow root, depth-capped.
  const elements = [];
  const collect = (root, depth) => {
    if (!root || depth > MAX_DEPTH) return;
    let all = [];
    try { all = root.querySelectorAll ? Array.from(root.querySelectorAll('*')) : []; }
    catch (err) { all = []; }
    for (const el of all) {
      visited += 1;
      if (visited > MAX_NODES) return;
      elements.push(el);
      let shadow = null;
      try { shadow = el.shadowRoot; } catch (err) { shadow = null; }
      if (shadow) collect(shadow, depth + 1);
    }
  };
  collect(document, 0);

  const containerOf = (el) => {
    let node = el;
    let hops = 0;
    while (node && hops < 6) {
      const tag = (node.tagName || '').toLowerCase();
      // The page body is not a banner: a page that merely mentions cookies
      // somewhere must not turn every button on it into a consent choice.
      if (tag === 'body' || tag === 'html') return null;
      const role = attr(node, 'role').toLowerCase();
      const cls = (attr(node, 'class') + ' ' + attr(node, 'id')).toLowerCase();
      const text = label(node).slice(0, 400);
      const isSurface = tag === 'dialog' || role === 'dialog' || role === 'alertdialog'
        || role === 'region' || role === 'banner' || cls.indexOf('cookie') >= 0
        || cls.indexOf('consent') >= 0 || cls.indexOf('gdpr') >= 0
        || matches(text, WORDS);
      if (isSurface) return {node: node, tag: tag || role || 'div'};
      node = node.parentElement;
      hops += 1;
    }
    return null;
  };

  const buttons = [];
  for (const el of elements) {
    const tag = (el.tagName || '').toLowerCase();
    const role = attr(el, 'role').toLowerCase();
    if (tag !== 'button' && tag !== 'a' && role !== 'button') continue;
    const text = name(el);
    if (!text) continue;
    const surface = containerOf(el);
    if (!surface) continue;
    let kind = 'other';
    if (matches(text, REJECT)) kind = 'reject';
    else if (matches(text, ACCEPT)) kind = 'accept';
    else if (matches(text, MANAGE)) kind = 'manage';
    if (kind === 'other') continue;
    // Mark the element so the operator can click exactly this one without
    // guessing a selector, and hand back the marker.
    const marker = 'sov-consent-' + buttons.length;
    try { el.setAttribute('data-sov-consent', marker); } catch (err) { continue; }
    buttons.push({kind: kind, label: text.slice(0, 120), tag: tag,
                  selector: '[data-sov-consent="' + marker + '"]',
                  in_shadow: Boolean(el.getRootNode && el.getRootNode().host)});
  }
  // The narrow choice wins whenever it exists; accept-all is only reported.
  const order = {reject: 0, manage: 1, accept: 2, other: 3};
  buttons.sort((a, b) => order[a.kind] - order[b.kind]);
  return {found: buttons.length > 0, buttons: buttons.slice(0, 10)};
})()
"""


def build_consent_js(spec: Optional[Dict[str, Any]] = None) -> str:
    payload = {
        "consent_words": list(CONSENT_WORDS),
        "reject_words": list(REJECT_WORDS),
        "accept_words": list(ACCEPT_WORDS),
        "manage_words": list(MANAGE_WORDS),
    }
    if spec:
        payload.update(spec)
    return CONSENT_JS.replace("__SPEC__", json.dumps(payload, ensure_ascii=False))


def choose(buttons: List[Dict[str, Any]], *, allow_accept_all: bool = False) -> Optional[Dict[str, Any]]:
    """The button to press: the narrowest one, or nothing at all.

    ``allow_accept_all`` is the caller's explicit opt-in; without it an
    accept-all button is never returned, even when it is the only one.
    """
    for wanted in ("reject", "manage"):
        for button in buttons:
            if button.get("kind") == wanted:
                return button
    if allow_accept_all:
        for button in buttons:
            if button.get("kind") == "accept":
                return button
    return None
