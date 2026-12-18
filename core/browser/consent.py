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
    "رفض الكل", "رفض", "قبول الضروري", "الضروري فقط",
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

  // A phrase matches on a word boundary and never through a negation:
  // "غير موافق" is not "موافق", "disagree" is not "agree", "acceptable" is not "accept".
  const escape = (text) => String(text).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const matches = (value, words) => words.some((word) => {
    if (!word) return false;
    const pattern = new RegExp('(^|[^\\p{L}])' + escape(word) + '([^\\p{L}]|$)', 'iu');
    if (!pattern.test(value)) return false;
    // Negation in either language: "غير موافق" is not "موافق", and
    // "do not accept" is not "accept".
    const negated = new RegExp(
      '(^|[^\\p{L}])(غير|ليس|لا)\\s+' + escape(word) + '|\\b(do not|don[\\u0027\\u2019]t|not)\\s+' + escape(word), 'iu');
    return !negated.test(value);
  });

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
      // role="region" and role="banner" are a normal page header on most sites,
      // so neither is a consent surface on its own.
      const isSurface = tag === 'dialog' || role === 'dialog' || role === 'alertdialog'
        || cls.indexOf('cookie') >= 0
        || cls.indexOf('consent') >= 0 || cls.indexOf('gdpr') >= 0
        || matches(text, WORDS);
      if (isSurface) return {node: node, tag: tag || role || 'div'};
      let parent = node.parentElement;
      if (!parent) {
        // A shadow root has no parentElement, so a banner built as a custom
        // element with an open shadow root was invisible here: the climb stopped
        // inside the root and never reached the host that carries the class.
        let root = null;
        try { root = node.getRootNode ? node.getRootNode() : null; } catch (err) { root = null; }
        parent = (root && root.host) || null;
      }
      node = parent;
      hops += 1;
    }
    return null;
  };

  // A button inside a shadow root cannot be clicked by a plain selector, so every
  // host on the way down is marked and its selector returned as the path.
  let hostSeq = 0;
  const hostPath = (el) => {
    const path = [];
    let node = el;
    let hops = 0;
    while (node && hops < 8) {
      let root = null;
      try { root = node.getRootNode ? node.getRootNode() : null; } catch (err) { root = null; }
      if (!root || !root.host) break;
      const host = root.host;
      let marker = '';
      try { marker = host.getAttribute('data-sov-host') || ''; } catch (err) { marker = ''; }
      if (!marker) {
        // A counter, not the depth: two hosts at the same depth used to share a
        // marker, so a path could point at the wrong one.
        hostSeq += 1;
        marker = 'sov-host-' + hostSeq;
        try { host.setAttribute('data-sov-host', marker); } catch (err) { return []; }
      }
      path.unshift('[data-sov-host="' + marker + '"]');
      node = host;
      hops += 1;
    }
    return path;
  };

  // Markers from an earlier call belong to elements that may be gone.
  for (const el of elements) {
    try {
      if (el.removeAttribute && (el.getAttribute('data-sov-consent') || el.getAttribute('data-sov-host'))) {
        el.removeAttribute('data-sov-consent');
        el.removeAttribute('data-sov-host');
      }
    } catch (err) { /* nothing to clear */ }
  }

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
    // The whole label goes back, not a prefix: a destructive phrase appended
    // after the first 120 characters would never reach the classifier.
    // The label is not cut: the classifier has to see all of it. It is capped
    // only to bound the message size, well past anything a button says.
    buttons.push({kind: kind, label: text.slice(0, 2000), tag: tag,
                  selector: '[data-sov-consent="' + marker + '"]',
                  shadow_path: hostPath(el),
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
