"""Structured extraction and schema validation for the browser operator.

The page is untrusted: every string that comes back is page content, every
attribute is page content, and a record that does not match the caller's schema
is refused rather than coerced. The JavaScript does the walking, because only the
page can see into an open shadow root; the validation happens here, in Python,
where a refusal is cheap and a hostile record cannot pretend to be policy.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any, Dict, List, Optional, Tuple

#: Overlays the SoM scanner adds. They are not page content.
BADGE_CLASS = "__sovereign-som-badge"
MASK_CLASS = "__sovereign-som-mask"

MAX_SHADOW_DEPTH = 8
MAX_NODES = 20000
MAX_FIELD_CHARS = 2000
MAX_ITEMS = 200
MAX_PATTERN_CHARS = 200
MAX_PATTERN_SUBJECT = 1000
MAX_SCHEMA_DEPTH = 12
MAX_PAGES = 25
MAX_SCROLLS = 50
MAX_TOTAL_BYTES = 8 * 1024 * 1024
MAX_SELECTOR_CHARS = 200

#: Attributes a field may read, beyond text. A data-* name is allowed only when
#: the caller names it, so a page cannot push an arbitrary attribute into a record.
_ATTR_ALLOWED = re.compile(r"^(?:href|src|alt|title|aria-label|data-[a-z0-9-]{1,40})\Z")
_BAD_SCHEME = re.compile(r"^(?:javascript|data|vbscript|file):", re.IGNORECASE)
#: A quantifier inside a group that is itself quantified: (a+)+, (a|aa)+, (.*)*.
#: A quantified group that itself contains a quantifier or an alternation, at any
#: nesting depth: (a+)+, (a|aa)+, ((a+))+. The character class is the whole
#: A quantifier applied to a group that itself repeats: (a+)+, (a|aa)+, ((a+))+.
#: The pattern is scanned once, left to right, with a stack of open groups; a
#: regex could not see past the first closing parenthesis of a nested group.
_QUANTIFIERS = frozenset("+*")


_WORD_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")
_SPACE_CHARS = frozenset(" \t\n\r\f\v")


def _atom_overlaps(atom: str, char: str) -> bool:
    """Whether a quantifier over ``atom`` can also consume ``char``.

    Conservative on purpose: a group or a dot answers yes, because guessing wrong
    in that direction refuses a harmless pattern, and guessing the other way
    leaves a hang in place.
    """
    if not atom or atom == "." or atom == "group":
        return True
    if atom.startswith("\\"):
        kind = atom[1]
        if kind == "w":
            return char in _WORD_CHARS
        if kind == "d":
            return char.isdigit()
        if kind == "s":
            return char in _SPACE_CHARS
        if kind == "W":
            return char not in _WORD_CHARS
        if kind == "D":
            return not char.isdigit()
        if kind == "S":
            return char not in _SPACE_CHARS
        return atom[1:] == char
    if atom.startswith("["):
        body = atom[1:-1].lstrip("^")
        if char in body:
            return True
        for position in range(len(body) - 2):
            if body[position + 1] == "-" and body[position] <= char <= body[position + 2]:
                return True
        return False
    return atom == char


def _has_nested_quantifier(pattern: str) -> bool:
    """True when a quantified group can backtrack over a variable-length run.

    Linear in the length of the pattern and safe on hostile input, which is the
    point: a regex that looks for this shape can itself be made to backtrack.

    A group is dangerous when it is itself quantified and its body ends in a
    variable-length run that the following literal cannot rule out. Three things
    make a body variable: a quantifier (``+``, ``*``, ``?``, or a brace with a
    range), an alternation, and a quantified group. What follows only makes it
    safe when the following literal cannot be consumed by the quantified atom:
    ``(\\(a+\\))+`` is safe because ``)`` is not an ``a``, while ``(a+a)+`` and
    ``(\\w+a)+`` are not, because the trailing ``a`` can come from the quantifier
    itself. Measured here: ``(a+)+$`` and ``(a+a)+$`` against 28 characters plus
    one that fails take seconds, and ``(\\(a+\\))+$`` at the same length takes
    0.0002 s.
    """
    frames: List[Dict[str, Any]] = []
    in_class = False
    class_start = False
    class_text: List[str] = []
    escaped = False
    index = 0
    length = len(pattern)
    previous_atom = ""

    def quantified_at(at: int) -> bool:
        probe = at
        while probe < length and pattern[probe] in " \t":
            probe += 1
        if probe >= length:
            return False
        char = pattern[probe]
        if char in "+*?":
            return True
        if char == "{":
            close = pattern.find("}", probe)
            if close == -1:
                return False
            return pattern[probe + 1:close].strip() != "1"
        return False

    while index < length:
        char = pattern[index]
        if escaped:
            escaped = False
            atom = "\\" + char
            previous_atom = atom
            if frames:
                frames[-1]["tail"] += atom
            index += 1
            continue
        if char == "\\":
            escaped = True
            index += 1
            continue
        if in_class:
            class_text.append(char)
            if char == "]" and not class_start:
                in_class = False
                atom = "".join(class_text)
                previous_atom = atom
                if frames:
                    frames[-1]["tail"] += atom
            class_start = False
            index += 1
            continue
        if char == "[":
            in_class = True
            class_start = True
            class_text = ["["]
            index += 1
            if index < length and pattern[index] == "^":
                class_text.append("^")
                index += 1
            continue
        if char == "(":
            frames.append({"var": False, "atom": "", "tail": ""})
            previous_atom = ""
            index += 1
            continue
        if char == ")":
            if not frames:
                index += 1
                continue
            frame = frames.pop()
            tail = frame["tail"]
            variable = bool(frame["var"])
            if variable and tail:
                if tail.startswith("\\") and len(tail) > 1:
                    kind = tail[1]
                    # A class escape such as \w or \s can match almost anything,
                    # so it never makes the group safe.
                    variable = True if kind in "wdsWDS" else _atom_overlaps(frame["atom"], kind)
                else:
                    variable = _atom_overlaps(frame["atom"], tail[0])
            if variable and quantified_at(index + 1):
                return True
            if frames:
                frames[-1]["tail"] += "group"
                if variable:
                    frames[-1]["var"] = True
                    frames[-1]["atom"] = "group"
                    frames[-1]["tail"] = ""
            previous_atom = "group"
            index += 1
            continue
        if char == "{":
            close = pattern.find("}", index)
            if close == -1:
                if frames:
                    frames[-1]["tail"] += char
                index += 1
                continue
            body = pattern[index + 1:close].strip()
            if frames and body != "1":
                frames[-1]["var"] = True
                frames[-1]["atom"] = previous_atom or "."
                frames[-1]["tail"] = ""
            elif frames:
                frames[-1]["tail"] += "x"
            index = close + 1
            continue
        if char in "+*?":
            if frames:
                frames[-1]["var"] = True
                frames[-1]["atom"] = previous_atom or "."
                frames[-1]["tail"] = ""
            index += 1
            continue
        if char == "|":
            if frames:
                frames[-1]["var"] = True
                frames[-1]["atom"] = previous_atom or "."
                frames[-1]["tail"] = ""
            index += 1
            continue
        previous_atom = char
        if frames:
            frames[-1]["tail"] += char
        index += 1
    return False


class ExtractionError(RuntimeError):
    """Extraction could not be done, or its answer could not be trusted."""


class SchemaError(ExtractionError):
    """The schema itself is unusable."""


EXTRACT_JS = r"""
(() => {
  const spec = __SPEC__;
  const MAX_NODES = spec.max_nodes || 20000;
  const MAX_CHARS = spec.max_field_chars || 2000;
  const MAX_ITEMS = spec.max_items || 200;
  const MAX_DEPTH = spec.max_shadow_depth || 8;
  // The light DOM nests far deeper than a shadow tree: a component library
  // routinely puts a card twelve levels down, and a cap of 8 hid its text.
  const MAX_DOM_DEPTH = 128;
  const SKIP = ['__sovereign-som-badge', '__sovereign-som-mask'];
  const BAD = /^(javascript|data|vbscript|file):/i;
  let visited = 0;
  let truncated = false;

  const attr = (el, name) => {
    try { return el && el.getAttribute ? (el.getAttribute(name) || '') : ''; }
    catch (err) { return ''; }
  };
  const skip = (el) => {
    const cls = attr(el, 'class');
    if (!cls) return false;
    const parts = String(cls).split(/\s+/);
    return SKIP.some((name) => parts.indexOf(name) >= 0);
  };
  // A text-entry control holds what a person typed: a textarea's initial content
  // is its value, a select's text is every option run together, and a
  // contenteditable element is the field itself. None of that is a label.
  const isTextEntry = (el) => {
    const tag = (el && el.tagName ? el.tagName : '').toLowerCase();
    let editable = false;
    try { editable = Boolean(el && el.isContentEditable); } catch (err) { editable = false; }
    // jsdom does not implement isContentEditable, and a bare <div contenteditable>
    // or contenteditable="" is editable in real HTML: the attribute being present
    // is what decides, and only an explicit "false" turns it off.
    if (!editable && el && el.hasAttribute) {
      let present = false;
      try { present = el.hasAttribute('contenteditable'); } catch (err) { present = false; }
      if (present) {
        const flag = String(attr(el, 'contenteditable') || '').trim().toLowerCase();
        editable = flag !== 'false';
      }
    }
    if (tag === 'textarea' || tag === 'select' || editable) return true;
    if (tag === 'input') {
      const type = String(attr(el, 'type') || '').toLowerCase();
      return type !== 'submit' && type !== 'button' && type !== 'reset';
    }
    return false;
  };
  // The text of an element is gathered node by node, and a subtree that is a
  // text-entry control or an overlay is skipped whole. Reading textContent on the
  // element would take a textarea's value, a select's options, a contenteditable
  // field or a badge along with it whenever the caller's selector names a parent.
  const text = (el) => {
    if (!el) return '';
    let out = '';
    let nodes = 0;
    // The text walk has its own budget and its own depth cap: the light DOM nests
    // deeper than a shadow tree, and a walk that ran out must not look empty.
    const visit = (node, depth) => {
      if (!node) return;
      // The field's own character cap clips one value and is not a truncation of
      // the extraction; a depth or node budget that runs out is.
      if (depth > MAX_DOM_DEPTH || out.length > MAX_CHARS) return;
      nodes += 1;
      if (nodes > MAX_NODES) { truncated = true; return; }
      const tag = (node.tagName || '').toLowerCase();
      if (tag && (skip(node) || isTextEntry(node))) return;
      // A script or a style sheet is not page text, and innerText never shows it.
      if (tag === 'script' || tag === 'style' || tag === 'noscript' || tag === 'template') return;
      if (node.nodeType === 3) {
        out += ' ' + String(node.nodeValue || '');
        return;
      }
      let children = [];
      try { children = node.childNodes ? Array.from(node.childNodes) : []; }
      catch (err) { truncated = true; return; }
      // The depth cap applies to the plain DOM too, not only to shadow roots: a
      // thousand nested divs must not blow the stack.
      for (const child of children) {
        if (depth + 1 > MAX_DOM_DEPTH) { truncated = true; continue; }
        visit(child, depth + 1);
      }
      let shadow = null;
      try { shadow = node.shadowRoot; } catch (err) { truncated = true; return; }
      if (shadow) {
        if (depth + 1 > MAX_DOM_DEPTH) { truncated = true; } else { visit(shadow, depth + 1); }
      }
    };
    try { visit(el, 0); } catch (err) { truncated = true; return ''; }
    const collapsed = out.replace(/\s+/g, ' ').trim();
    return collapsed.length > MAX_CHARS ? collapsed.slice(0, MAX_CHARS) : collapsed;
  };
  const queryAll = (root, selector) => {
    try { return root && root.querySelectorAll ? Array.from(root.querySelectorAll(selector)) : []; }
    catch (err) { truncated = true; return []; }
  };
  // Every hop is guarded: a detached shadow root or a frame that dies mid-walk
  // must not turn into a partial record set that looks complete.
  const collect = (root, selector, out, depth) => {
    if (!root || depth > MAX_DEPTH || visited > MAX_NODES) return;
    for (const el of queryAll(root, selector)) {
      visited += 1;
      if (visited > MAX_NODES) { truncated = true; return; }
      if (!skip(el)) out.push(el);
    }
    let hosts = [];
    try { hosts = root.querySelectorAll ? Array.from(root.querySelectorAll('*')) : []; }
    catch (err) { hosts = []; truncated = true; }
    for (const el of hosts) {
      visited += 1;
      if (visited > MAX_NODES) { truncated = true; return; }
      let shadow = null;
      try { shadow = el.shadowRoot; } catch (err) { shadow = null; }
      if (shadow) collect(shadow, selector, out, depth + 1);
    }
  };
  const fieldValue = (el, field) => {
    if (!el) return null;
    if (!field.attr) return text(el);
    let raw = null;
    try { raw = el.getAttribute ? el.getAttribute(field.attr) : null; }
    catch (err) { return null; }
    if (raw === null || raw === undefined) return null;
    const value = String(raw).trim();
    if (field.attr === 'href' || field.attr === 'src') {
      // The check is on the parsed URL, not the raw string: "java\tscript:alert(1)"
      // fails a regex on the text and then parses to a javascript: URL.
      let parsed = null;
      // Relative to the document the element is actually in: an href inside an
      // iframe resolves against that frame's base, not the top page's.
      const base = (el.ownerDocument && el.ownerDocument.baseURI) || document.baseURI || location.href;
      try { parsed = new URL(value, base); }
      catch (err) { return null; }
      if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return null;
      const absolute = parsed.href;
      return absolute.length > MAX_CHARS ? absolute.slice(0, MAX_CHARS) : absolute;
    }
    return value.length > MAX_CHARS ? value.slice(0, MAX_CHARS) : value;
  };
  const first = (root, selector) => {
    const found = queryAll(root, selector);
    for (const el of found) { if (!skip(el)) return el; }
    return null;
  };

  // Same-origin frames are part of the page: a record inside one is a record.
  // A cross-origin frame cannot be read, and is skipped rather than failing the
  // whole extraction, because its absence is not an error in what was readable.
  const frameDocs = (root, depth) => {
    const docs = [];
    if (!root || depth > MAX_DEPTH) return docs;
    let frames = [];
    try { frames = root.querySelectorAll ? Array.from(root.querySelectorAll('iframe')) : []; }
    catch (err) { frames = []; }
    for (const frame of frames) {
      let doc = null;
      try { doc = frame.contentDocument; } catch (err) { doc = null; }
      if (doc) { docs.push(doc); docs.push(...frameDocs(doc, depth + 1)); }
    }
    return docs;
  };

  const roots = [];
  collect(document, spec.record_selector, roots, 0);
  for (const doc of frameDocs(document, 0)) {
    collect(doc, spec.record_selector, roots, 1);
  }
  const records = [];
  for (const root of roots) {
    if (records.length >= MAX_ITEMS) { truncated = true; break; }
    const record = {};
    for (const field of spec.fields) {
      let el = null;
      if (field.selector) {
        try { el = root.querySelector ? root.querySelector(field.selector) : null; }
        catch (err) { el = null; }
        // A field may sit inside the record's own shadow root.
        if (!el) { const holder = []; collect(root, field.selector, holder, 0); el = holder[0] || null; }
      } else {
        el = root;
      }
      record[field.name] = fieldValue(el, field);
    }
    records.push(record);
  }
  let nextHref = null;
  let nextSelector = null;
  let nextShadowPath = [];
  let nextHostSeq = 0;
  // The next control can be inside an open shadow root, so the search is the
  // deep walk rather than a document-level querySelector.
  // A marker from an earlier call can belong to a page that is gone. One pass
  // clears both kinds, and it does not spend the record budget: a page that is
  // near the node cap must not lose its record walk to housekeeping.
  const clearMarkers = (root, depth) => {
    if (!root || depth > MAX_DOM_DEPTH) return;
    let marked = [];
    try {
      marked = Array.from(root.querySelectorAll('[data-sov-next],[data-sov-host^="sov-next-host-"]'));
    } catch (err) { marked = []; }
    for (const el of marked) {
      try { el.removeAttribute('data-sov-next'); } catch (err) { /* gone */ }
      let host = '';
      try { host = el.getAttribute('data-sov-host') || ''; } catch (err) { host = ''; }
      if (host.indexOf('sov-next-host-') === 0) {
        try { el.removeAttribute('data-sov-host'); } catch (err) { /* gone */ }
      }
    }
    let hosts = [];
    try { hosts = root.querySelectorAll ? Array.from(root.querySelectorAll('*')) : []; }
    catch (err) { hosts = []; }
    for (const el of hosts) {
      let shadow = null;
      try { shadow = el.shadowRoot; } catch (err) { shadow = null; }
      if (shadow) clearMarkers(shadow, depth + 1);
    }
  };
  clearMarkers(document, 0);
  for (const doc of frameDocs(document, 0)) { clearMarkers(doc, 1); }
  const nextCandidates = [];
  const nextSelectorSpec = spec.next_selector || 'a[rel="next"],link[rel="next"]';
  collect(document, nextSelectorSpec, nextCandidates, 0);
  for (const doc of frameDocs(document, 0)) {
    collect(doc, nextSelectorSpec, nextCandidates, 1);
  }
  const nextEl = nextCandidates[0] || null;
  if (nextEl) {
    const hostPath = () => {
      const path = [];
      let node = nextEl;
      let hops = 0;
      while (node && hops < 8) {
        let root = null;
        try { root = node.getRootNode ? node.getRootNode() : null; } catch (err) { root = null; }
        if (!root || !root.host) break;
        const host = root.host;
        let marker = '';
        try { marker = host.getAttribute('data-sov-host') || ''; } catch (err) { marker = ''; }
        if (!marker) {
          nextHostSeq += 1;
          marker = 'sov-next-host-' + nextHostSeq;
          try { host.setAttribute('data-sov-host', marker); } catch (err) { return []; }
        }
        path.unshift('[data-sov-host="' + marker + '"]');
        node = host;
        hops += 1;
      }
      return path;
    };
    // The href is decided first: whether the element is safe to press depends on
    // whether its href survived the scheme check, so that answer has to exist.
    // fieldValue resolves the URL and refuses a scheme that is not http(s), so a
    // non-null answer here is a link the operator may follow.
    const resolved = fieldValue(nextEl, {attr: 'href'});
    if (resolved) nextHref = resolved;
    const tag = (nextEl.tagName || '').toLowerCase();
    const rawHref = tag === 'a' || tag === 'link' ? attr(nextEl, 'href') : '';
    const hrefRefused = Boolean(rawHref) && !nextHref;
    // A selector is only addressable in the document the operator clicks in, so a
    // control found inside a frame is followed by its href, never by a selector.
    let inTopDocument = true;
    try {
      inTopDocument = !nextEl.ownerDocument || nextEl.ownerDocument === document;
    } catch (err) { inTopDocument = false; }
    if (!hrefRefused && inTopDocument) {
      try { nextEl.setAttribute('data-sov-next', '1'); } catch (err) { /* not addressable */ }
      nextSelector = '[data-sov-next="1"]';
      nextShadowPath = hostPath();
    }
  }

  const nextText = nextEl ? text(nextEl) : '';
  return {records: records, truncated: truncated, visited: visited,
          next_href: nextHref, next_text: nextText,
          next_selector: nextSelector, next_shadow_path: nextShadowPath};
})()
"""


def build_extract_js(spec: Dict[str, Any]) -> str:
    """The snippet with this call's spec baked in, validated first."""
    return EXTRACT_JS.replace("__SPEC__", json.dumps(spec, ensure_ascii=False))


# ---------------------------------------------------------------------------
# Schema validation
# ---------------------------------------------------------------------------
def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check_pattern(pattern: str) -> "re.Pattern[str]":
    if not isinstance(pattern, str) or not pattern:
        raise SchemaError("a pattern has to be a non-empty string")
    if len(pattern) > MAX_PATTERN_CHARS:
        raise SchemaError(f"a pattern is capped at {MAX_PATTERN_CHARS} characters")
    if _has_nested_quantifier(pattern):
        # (a+)+ and its relatives are how a hostile pattern eats a CPU.
        raise SchemaError("a pattern may not nest one quantifier inside another")
    try:
        return re.compile(pattern)
    except re.error as exc:
        raise SchemaError(f"a pattern does not compile: {exc}") from exc


def _error(path: str, expected: str) -> Dict[str, str]:
    # The value is never echoed: an extracted value is page content.
    return {"path": path or "$", "expected": expected}


def _validate_value(value: Any, schema: Dict[str, Any], path: str, depth: int,
                    errors: List[Dict[str, str]]) -> None:
    if depth > MAX_SCHEMA_DEPTH:
        errors.append(_error(path, f"at most {MAX_SCHEMA_DEPTH} levels of schema"))
        return
    if not isinstance(schema, dict):
        errors.append(_error(path, "a schema object"))
        return
    kind = schema.get("type")
    if kind is not None:
        kinds = kind if isinstance(kind, list) else [kind]
        ok = False
        for one in kinds:
            if one == "object" and isinstance(value, dict):
                ok = True
            elif one == "array" and isinstance(value, list):
                ok = True
            elif one == "string" and isinstance(value, str):
                ok = True
            elif (one == "integer" and _is_number(value) and math.isfinite(float(value))
                  and float(value) == int(float(value))):
                ok = True
            elif one == "number" and _is_number(value) and math.isfinite(float(value)):
                ok = True
            elif one == "boolean" and isinstance(value, bool):
                ok = True
            elif one == "null" and value is None:
                ok = True
        if not ok:
            errors.append(_error(path, f"type {kind}"))
            return

    if "enum" in schema:
        allowed = schema["enum"]
        if not isinstance(allowed, list) or value not in allowed:
            errors.append(_error(path, "one of the enumerated values"))

    for bound in ("minLength", "maxLength", "minItems", "maxItems"):
        if bound in schema and not (
            _is_number(schema[bound]) and math.isfinite(float(schema[bound]))
            and float(schema[bound]) == int(float(schema[bound]))
        ):
            errors.append(_error(path, f"{bound} has to be a whole number in the schema"))
            return
    if isinstance(value, str):
        if "minLength" in schema and len(value) < int(schema["minLength"]):
            errors.append(_error(path, f"at least {schema['minLength']} characters"))
        if "maxLength" in schema and len(value) > int(schema["maxLength"]):
            errors.append(_error(path, f"at most {schema['maxLength']} characters"))
        if "pattern" in schema:
            compiled = _check_pattern(str(schema["pattern"]))
            if len(value) > MAX_PATTERN_SUBJECT:
                errors.append(_error(path, f"a pattern subject of at most {MAX_PATTERN_SUBJECT} characters"))
            elif compiled.search(value) is None:
                errors.append(_error(path, "a value matching the pattern"))

    for bound in ("minimum", "maximum"):
        if bound in schema and not (_is_number(schema[bound]) and math.isfinite(float(schema[bound]))):
            errors.append(_error(path, f"{bound} has to be a number in the schema"))
            return
    if _is_number(value):
        number = float(value)
        if not math.isfinite(number):
            errors.append(_error(path, "a finite number"))
        if "minimum" in schema and number < float(schema["minimum"]):
            errors.append(_error(path, f"a number at least {schema['minimum']}"))
        if "maximum" in schema and number > float(schema["maximum"]):
            errors.append(_error(path, f"a number at most {schema['maximum']}"))

    if isinstance(value, list):
        if "minItems" in schema and len(value) < int(schema["minItems"]):
            errors.append(_error(path, f"at least {schema['minItems']} items"))
        if "maxItems" in schema and len(value) > int(schema["maxItems"]):
            errors.append(_error(path, f"at most {schema['maxItems']} items"))
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for index, item in enumerate(value):
                _validate_value(item, item_schema, f"{path}[{index}]", depth + 1, errors)

    if isinstance(value, dict):
        for name in schema.get("required") or []:
            if name not in value:
                errors.append(_error(f"{path}.{name}", "a required property"))
        properties = schema.get("properties") or {}
        for name, sub in properties.items():
            if name in value:
                _validate_value(value[name], sub, f"{path}.{name}", depth + 1, errors)
        extra = schema.get("additionalProperties", True)
        if extra is False:
            for name in value:
                if name not in properties:
                    errors.append(_error(f"{path}.{name}", "no additional properties"))
        elif isinstance(extra, dict):
            for name in value:
                if name not in properties:
                    _validate_value(value[name], extra, f"{path}.{name}", depth + 1, errors)


def validate_records(records: Any, schema: Dict[str, Any], *,
                     max_items: int = MAX_ITEMS) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    """The records that match the schema, and the errors for those that do not.

    An invalid record is dropped, never repaired: coercing "3" into 3 would let a
    page decide what the caller sees.
    """
    if not isinstance(schema, dict) or not isinstance(schema.get("properties"), dict):
        raise SchemaError("the schema has to be an object with properties")
    if not isinstance(records, list):
        raise ExtractionError("the page returned no record list")
    accepted: List[Dict[str, Any]] = []
    errors: List[Dict[str, str]] = []
    for index, record in enumerate(records[:max_items]):
        problems: List[Dict[str, str]] = []
        _validate_value(record, schema, "", 0, problems)
        if problems:
            for problem in problems:
                errors.append({"record": str(index), **problem})
        elif isinstance(record, dict):
            accepted.append(record)
    return accepted, errors


def extract_spec(schema: Dict[str, Any], *, max_items: int = MAX_ITEMS,
                 next_selector: Optional[str] = None) -> Dict[str, Any]:
    """The in-page spec for one call, built from the caller's schema.

    A field carries its selector as ``x-selector`` and, if it is not text, the
    attribute it wants as ``x-attr``. Anything else is refused here rather than in
    the page, so a schema cannot ask the snippet to read an arbitrary attribute.
    """
    if not isinstance(schema, dict):
        raise SchemaError("the schema has to be an object")
    properties = schema.get("properties")
    if not isinstance(properties, dict) or not properties:
        raise SchemaError("the schema has to declare at least one property")
    fields: List[Dict[str, Any]] = []
    for name, sub in properties.items():
        if not isinstance(sub, dict):
            raise SchemaError(f"{name}: a property has to be an object")
        selector = str(sub.get("x-selector") or "")
        if not selector:
            raise SchemaError(f"{name}: a property needs an x-selector")
        if len(selector) > MAX_SELECTOR_CHARS:
            raise SchemaError(f"{name}: a selector is capped at {MAX_SELECTOR_CHARS} characters")
        field: Dict[str, Any] = {"name": str(name), "selector": selector}
        attr = sub.get("x-attr")
        if attr:
            if not _ATTR_ALLOWED.match(str(attr)):
                raise SchemaError(f"{name}: {attr!r} is not an attribute a field may read")
            field["attr"] = str(attr)
        fields.append(field)
    record_selector = str(schema.get("x-record-selector") or "")
    if not record_selector:
        raise SchemaError("the schema needs an x-record-selector")
    if len(record_selector) > MAX_SELECTOR_CHARS:
        raise SchemaError(f"a record selector is capped at {MAX_SELECTOR_CHARS} characters")
    spec = {
        "record_selector": record_selector,
        "fields": fields,
        "max_items": int(max_items),
        "max_field_chars": MAX_FIELD_CHARS,
        "max_nodes": MAX_NODES,
        "max_shadow_depth": MAX_SHADOW_DEPTH,
    }
    if next_selector:
        if len(str(next_selector)) > MAX_SELECTOR_CHARS:
            # Truncating a selector silently changes which element it names.
            raise SchemaError(f"a next selector is capped at {MAX_SELECTOR_CHARS} characters")
        spec["next_selector"] = str(next_selector)
    return spec


def record_key(record: Dict[str, Any]) -> str:
    """A stable key for deduplication across pages."""
    import hashlib

    normalized = json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()
