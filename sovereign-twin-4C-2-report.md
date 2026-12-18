# sovereign-twin: Phase 4C-2, the full account

The table below lists every commit in the range, one row each, with the numbers that commit's own runner produced. This document's own commit comes after the range and is not in it: the table ends at the last commit it describes.

Branch `feat/phase4-web-operator`, from `4a0e019` to `0c7d3cc`. The table has one row per commit, the starting point included: 36 commits after it, each one a sub-phase of the specification. Every code block below is extracted from the repository at the named commit, by qualified name through the syntax tree or by literal markers, so nothing here is retyped from memory.

One renderer limitation, stated rather than hidden: Arabic inside a monospace code block is shaped for display, but the bidirectional algorithm can still reorder the ASCII punctuation around it, so a regex that mixes the two reads more reliably in the Markdown source than in this PDF. Where a pattern matters, the prose gives it as code points, which cannot be reordered.

## The commits

| Commit | Sub-phase | What it is | Collected | Pass | Skip | Node file |
| --- | --- | --- | --- | --- | --- | --- |
| `4a0e019` | - | the state 4C-2 started from | 634 | 624 | 10 | 31 |
| `8d4f2cb` | 4C-2.0 | Arabic attached prefixes | 635 | 625 | 10 | 31 |
| `5f51b9a` | 4C-2.1 | structured extraction and safe pagination | 653 | 643 | 10 | 38 |
| `cc7af99` | 4C-2.2 | retry, recovery, breaker and readiness | 661 | 651 | 10 | 38 |
| `e60dcdd` | 4C-2.3 | site memory and cookie consent | 679 | 669 | 10 | 43 |
| `a6d243a` | 4C-2.4 | download and upload guards | 690 | 680 | 10 | 43 |
| `a7b9e5d` | 4C-2.5 | the report | 690 | 680 | 10 | 43 |
| `34d9a0e` | 4C-2.5 | the deep document | 690 | 680 | 10 | 43 |
| `580982a` | 4C-2.6 | the five critical groups | 702 | 692 | 10 | 50 |
| `90ffd8e` | 4C-2.6 | the unbuilt spec items | 708 | 698 | 10 | 52 |
| `a0a11d5` | 4C-2.6 | the cleanups and the report | 708 | 698 | 10 | 52 |
| `c739a58` | 4C-2.7 | the five critical findings | 713 | 703 | 10 | 54 |
| `d2ddca2` | 4C-2.7 | the sixteen missing tests | 729 | 719 | 10 | 54 |
| `62fd725` | 4C-2.7 | the medium and small notes | 730 | 720 | 10 | 55 |
| `b90d240` | 4C-2.7 | the report | 730 | 720 | 10 | 55 |
| `f84552a` | 4C-2.8 | the five critical and the medium notes | 735 | 725 | 10 | 58 |
| `18d465f` | 4C-2.8 | declared_mime through the driver | 737 | 727 | 10 | 58 |
| `0374d80` | 4C-2.8 | the report | 737 | 727 | 10 | 58 |
| `da4c1fa` | 4C-2.8 | the report's commit table | 737 | 727 | 10 | 58 |
| `0a60af8` | 4C-2.9 | declared_mime, the pattern scanner, truncation and the cleanups | 737 | 727 | 10 | 58 |
| `b93001e` | 4C-2.9 | the regression tests | 749 | 739 | 10 | 61 |
| `bd1e750` | 4C-2.9 | the report | 749 | 739 | 10 | 61 |
| `2c03ab9` | 4C-2.9 | the runners block and the footer from the build | 749 | 739 | 10 | 61 |
| `68932f3` | 4C-2.10 | the scanner, the merged marker pass, the tightened tests | 751 | 741 | 10 | 61 |
| `8210026` | 4C-2.10 | the report table and the row-to-name check | 751 | 741 | 10 | 61 |
| `58a1826` | 4C-2.10 | the commit count derived and verified | 751 | 741 | 10 | 61 |
| `fb10af5` | 4C-2.11 | the strict repeated-group rule and the origin helpers | 755 | 745 | 10 | 61 |
| `1be8b40` | 4C-2.11 | the report's 4C-2.10 section | 755 | 745 | 10 | 61 |
| `c455f8f` | 4C-2.12 | the origin guard, the escape whitelist, the property and mutation checks | 757 | 747 | 10 | 61 |
| `aecfc09` | 4C-2.12 | the report's 4C-2.11 and 4C-2.12 sections | 757 | 747 | 10 | 61 |
| `a8e17f5` | 4C-2.13 | the escape-atom and backreference bypasses | 757 | 747 | 10 | 61 |
| `54d3c6b` | 4C-2.13 | the report, the label and the threshold | 757 | 747 | 10 | 61 |
| `8d3ff01` | 4C-2.13 | the row and the prose | 757 | 747 | 10 | 61 |
| `3fed95f` | 4C-2.14 | the property subject, the missing escapes and the mutation | 759 | 749 | 10 | 61 |
| `40a1a4c` | 4C-2.14 | the report | 759 | 749 | 10 | 61 |
| `139e81b` | 4C-2.14 | the guard count and the row's wording | 759 | 749 | 10 | 61 |
| `0c7d3cc` | 4C-2.14 | the comments, the control suffixes and the split count | 759 | 749 | 10 | 61 |

## The two runners on the final tree

```
python -m unittest discover -s tests -t . -q
Ran 759 tests in 79.228s
OK (skipped=10)

python -m pytest -q
749 passed, 10 skipped, 1 warning, 92 subtests passed in 78.98s (0:01:18)
```

Both runs above were recorded on this tree at 21:41:20: this box runs one process at a time, so the two runners in one command do not fit inside the time a single command is allowed, and the verifier re-reads the same record rather than starting them again. The numbers are a real run of this tree, not an estimate.

The ten skips are the real-Chromium classes. **No live browser ran in this phase.** The JavaScript claims are proven by execution in Node: jsdom for the real-DOM cases, and a purpose-built stub for the geometry cases, faithful about `.form` on a div, `closest('form')`, `getBoundingClientRect()`, a shared `ownerDocument.body`, a throwing `shadowRoot.elementFromPoint` and a throwing cross-origin `contentDocument` getter.

## How to read the test tables

**Guard-proving** means the test fails without the guard it names; I measured that by removing or inverting the guard and re-running, and the measurement is written beside the test. **Contract pin** means the behaviour was already right and the test keeps it right; it is not presented as a fix. Where a guard is new code that never existed before, the test is the first thing that exercises it, and the table says so rather than claiming an old-code failure that could not have happened.

## 4C-2.0 - Arabic attached prefixes (`8d4f2cb`)

**What the spec asked for.** Close the pinned 4C-1 gap for attached Arabic prefixes (للحجز, وإلغاء, بالتوقيع) using `(?:[\u0648\u0628\u0641\u0643]?\u0627\u0644|\u0644\u0644)?`, check the doubling and hamza forms, apply it only to the longer nouns, exclude the short root رد so ورد and برد never fire, keep the narrowed sign lookahead intact, and add explicit negatives.

**What the code does.** Two named constants sit above the pattern table. `AR_ATTACHED` is the looser prefix for every noun of three letters or more; `AR_ARTICLE_ONLY` is the article alone, and the two-letter root keeps it. The conjunction is optional and separate from the article: on a hamza form it attaches directly, while a form that already carries a prepositional prefix needs both, and the doubled article is the lam of purpose written twice. The Arabic-letter boundary on both sides is untouched, which is what keeps حجوزاتي, طبيعي, ربيع and مبيعات clean.

**Before** (`4a0e019`):

```python
# 4a0e019:core/browser/policy.py  (the book_ar line before: article only)
        ("book_ar", r"(?<![\u0621-\u064A])(?:ال)?(?:حجز|احجز|أحجز)(?![\u0621-\u064A])"),
```

**After** (`0c7d3cc`), the constants and the same line:

```python
# 0c7d3cc:core/browser/policy.py  (the two prefix constants)
AR_ATTACHED = r"(?:[وبفك]?(?:ال)?|لل|ل)?"

#: The two-letter root رد is the one exception. و + رد is ورد ("a rose") and ب +
#: رد is برد ("cold"), so it keeps the article-only prefix: a bare conjunction in
#: front of it must not fire.
AR_ARTICLE_ONLY = r"(?:ال)?"
```

```python
# 0c7d3cc:core/browser/policy.py  (the book_ar line after)
        ("book_ar", r"(?<![\u0621-\u064A])" + AR_ATTACHED + r"(?:حجز|احجز|أحجز)(?![\u0621-\u064A])"),
```

**Which tests prove it.**

| Test | Kind | What it shows |
| --- | --- | --- |
| `test_arabic_attached_prefixes_are_destructive` | guard-proving | fails on 4a0e019 with None != 'book_ar' : للحجز |
| `test_a_prefixed_short_root_still_does_not_fire` | contract pin | ورد and برد were already clean and stay clean |
| `test_the_arabic_negatives_still_do_not_fire` | contract pin | extended with prefixed benign forms |

The measured failure on the old code is `AssertionError: None != 'book_ar' : للحجز`. The fourteen positives are asserted against the exact pattern name that must fire, not just against "something matched", so a looser future rule cannot satisfy them by accident.

## 4C-2.1 - Structured extraction and safe pagination (`5f51b9a`)

**What the spec asked for.** An in-page extraction snippet aware of open shadow roots and same-origin iframes with hard caps and no `.value` reads; a pure-Python JSON Schema subset validator; redaction and untrusted tagging; three pagination modes with numeric caps, deduplication, loop detection and every hop through the policy pipeline; and tests for each.

**What the code does.** `core/browser/extract.py` holds the snippet, the validator and the spec builder. The operator surface is `extract_records()` and `extract_records_paginated()`; the names carry `_records` because the operator already had `extract(mode=...)` from 4B, and a first cut that shadowed it was caught by four existing tests before it could ship.

The snippet walks open shadow roots depth-capped at 8 with a try/catch on every hop, skips the SoM badge and mask classes, reads text and allowlisted attributes only, refuses `javascript:`, `data:`, `vbscript:` and `file:` hrefs, and never reads a text-entry control. The validator refuses rather than repairs: `bool` is not an integer, NaN and Inf are not numbers, `additionalProperties: false` is enforced, and a pattern is capped at 200 characters with a 1000-character subject and a refusal of nested quantifiers before anything compiles. Pagination resolves every next hop through `guardrail.acheck(resolve=True)`, refuses a different host, judges the landing URL and navigates through `navigate()` so the policy runs; a next control whose label classifies as a commitment is refused before anything is clicked.

**The whole new module**, because a diff of a new file is unreadable:

```python
# 0c7d3cc:core/browser/extract.py  (the whole file, 811 lines)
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
_SPACE_CHARS = frozenset(" \t\n\r\f\v")

#: Escapes that name a character directly. Everything else names one indirectly
#: (\x61, \u0061, \141, \N{...}), names no character at all (\b, \B, \A, \Z),
#: or is a backreference (\1), and none of those can make a group safe.
_LITERAL_ESCAPES = frozenset({
    "\\(", "\\)", "\\[", "\\]", "\\{", "\\}", "\\.", "\\-", "\\/",
    "\\|", "\\?", "\\*", "\\+", "\\^", "\\$", "\\\\",
})


def _class_matches(body: str, char: str) -> bool:
    """Whether a character class body matches ``char``.

    Only the standard class escapes are read here. A class whose body carries any
    other escape never reaches this function: the caller refuses that group
    outright rather than reasoning about a character it cannot see.
    """
    index = 0
    length = len(body)
    items: List[str] = []
    while index < length:
        char_at = body[index]
        if char_at == "\\" and index + 1 < length:
            kind = body[index + 1]
            if kind == "w" and (char.isalnum() or char == "_"):
                return True
            if kind == "d" and char.isdigit():
                return True
            if kind == "s" and (char in _SPACE_CHARS or char.isspace()):
                return True
            if kind == "W" and not (char.isalnum() or char == "_"):
                return True
            if kind == "D" and not char.isdigit():
                return True
            if kind == "S" and not (char in _SPACE_CHARS or char.isspace()):
                return True
            index += 2
            continue
        items.append(char_at)
        index += 1
    position = 0
    while position < len(items):
        if position + 2 < len(items) and items[position + 1] == "-":
            if items[position] <= char <= items[position + 2]:
                return True
            position += 3
            continue
        if items[position] == char:
            return True
        position += 1
    return False


def _atom_matches(atom: str, char: str) -> bool:
    """Whether a single atom can match ``char``."""
    if not atom:
        return True
    if atom == ".":
        return True
    if atom.startswith("\\"):
        return _class_matches(atom, char) if atom[1:2] in "wdsWDS" else atom[1:] == char
    if atom.startswith("["):
        body = atom[1:-1]
        if body.startswith("^"):
            return not _class_matches(body[1:], char)
        return _class_matches(body, char)
    return atom == char


def _has_nested_quantifier(pattern: str) -> bool:
    """True when a repeated group can backtrack over a variable-length run.

    The rule is strict on purpose. A group that is repeated is refused when its
    body contains a variable quantifier, an alternation or a flag, unless the
    body is one quantified atom, every other item a plain literal or one of the
    punctuation escapes, with a trailing literal the atom cannot match: ``(\\(a+\\))+`` is safe because ``)`` is not an ``a``, while
    ``(a+a)+``, ``([\\w]+)+``, ``([^x]+a)+`` and ``(a+|b)+`` are not. Every
    attempt to be cleverer than this has opened a new family, so the answer here
    is the narrow rule rather than a better guess.

    Linear in the length of the pattern, and safe on hostile input: a regex that
    looked for this shape could itself be made to backtrack.
    """
    frames: List[Dict[str, Any]] = []
    in_class = False
    class_start = False
    class_text: List[str] = []
    escaped = False
    index = 0
    length = len(pattern)
    flags_seen = [False]

    def repeated_at(at: int) -> bool:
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

    def close(frame: Dict[str, Any]) -> bool:
        items = frame["items"]
        variable = frame["alt"] or frame["flag"] or any(item["quantified"] for item in items)
        if not variable:
            return False
        if flags_seen[0]:
            # (?i) makes case comparisons unreliable, and a group under a flag is
            # not a place to be clever.
            return True
        # The one exception: exactly one quantified atom, every other item a
        # plain literal or one of the punctuation escapes below, with a trailing
        # literal the atom cannot match.
        quantified = [item for item in items if item["quantified"]]
        trailing = items[-1] if items else None
        # The exception is a closed whitelist, not a guess about escapes: exactly
        # one quantified atom, every other item a plain literal or one of the
        # punctuation escapes below, and the trailing literal one the atom cannot
        # match. A group may therefore be wrapped in delimiters - (\(a+\))+ has
        # three items and is the safe example - but it may not carry anything else. A hex, unicode, octal, named, control or boundary escape is not a
        # literal, and a backreference is not a character at all.
        if not quantified:
            return True
        others = [item for item in items if item is not quantified[0]]
        plain = all(
            item["kind"] == "literal"
            or (item["kind"] == "escape" and item["text"] in _LITERAL_ESCAPES)
            for item in others
        )
        if (len(quantified) == 1 and not frame["alt"] and not frame["flag"]
                and trailing is items[-1] and not trailing["quantified"] and plain):
            trailing_kind = trailing["kind"]
            text = trailing["text"]
            if trailing_kind == "escape":
                if text not in _LITERAL_ESCAPES:
                    return True
                text = text[1:]
            elif trailing_kind != "literal":
                return True
            if len(text) != 1:
                return True
            atom = quantified[0]
            if atom["kind"] == "group":
                return True
            if atom["kind"] == "class" and "\\" in atom["text"]:
                # A class whose body carries an escape can hide the trailing
                # character; do not reason about it.
                return True
            if atom["kind"] == "escape" and atom["text"] not in _LITERAL_ESCAPES \
                    and atom["text"][1:2] not in "wdsWDS":
                # \t, \n, \0 and \1 name a character indirectly or name no
                # character at all; comparing their letter would be a guess.
                return True
            return _atom_matches(atom["text"], text)
        return True

    while index < length:
        char = pattern[index]
        if in_class:
            if escaped:
                class_text.append("\\" + char)
                escaped = False
                index += 1
                continue
            if char == "\\":
                escaped = True
                class_start = False
                index += 1
                continue
            if char == "]" and not class_start:
                in_class = False
                class_text.append("]")
                if frames:
                    frames[-1]["items"].append(
                        {"kind": "class", "text": "".join(class_text), "quantified": False}
                    )
                index += 1
                continue
            class_text.append(char)
            class_start = False
            index += 1
            continue
        if escaped:
            escaped = False
            if frames:
                frames[-1]["items"].append(
                    {"kind": "escape", "text": "\\" + char, "quantified": False}
                )
            index += 1
            continue
        if char == "\\":
            escaped = True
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
            frames.append({"items": [], "alt": False, "flag": False})
            # a flag group such as (?i) is not a matching group
            if (pattern.startswith("(?", index) and index + 2 < length
                    and pattern[index + 2] in "aiLmsux"):
                # (?i), (?m) and the like: a flag, not a group that matches.
                if frames:
                    frames[-1]["flag"] = True
                flags_seen[0] = True
            index += 1
            continue
        if char == ")":
            if not frames:
                index += 1
                continue
            frame = frames.pop()
            dangerous = close(frame)
            if dangerous and repeated_at(index + 1):
                return True
            if frames:
                frames[-1]["items"].append(
                    {"kind": "group", "text": "", "quantified": dangerous}
                )
                if dangerous:
                    frames[-1]["alt"] = True
            index += 1
            continue
        if char == "{":
            close_at = pattern.find("}", index)
            if close_at == -1:
                if frames:
                    frames[-1]["items"].append({"kind": "literal", "text": char, "quantified": False})
                index += 1
                continue
            body = pattern[index + 1:close_at].strip()
            if frames and frames[-1]["items"] and body != "1":
                frames[-1]["items"][-1]["quantified"] = True
            elif frames and frames[-1]["items"]:
                frames[-1]["items"][-1]["quantified"] = False
            index = close_at + 1
            continue
        if char in "+*?":
            if frames and frames[-1]["items"]:
                frames[-1]["items"][-1]["quantified"] = True
            index += 1
            continue
        if char == "|":
            if frames:
                frames[-1]["alt"] = True
            index += 1
            continue
        if frames:
            kind = "dot" if char == "." else "literal"
            frames[-1]["items"].append({"kind": kind, "text": char, "quantified": False})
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
  const clearMarkers = (root, depth, cap) => {
    if (!root || depth > cap) return;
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
      // A shadow tree is capped like the collector that marked it, not like the
      // light DOM: nothing below MAX_DEPTH can carry a marker.
      if (shadow) clearMarkers(shadow, depth + 1, MAX_DEPTH);
    }
  };
  clearMarkers(document, 0, MAX_DOM_DEPTH);
  for (const doc of frameDocs(document, 0)) { clearMarkers(doc, 1, MAX_DOM_DEPTH); }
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
```

**The operator surface** (new methods, so there is no before):

```python
# 0c7d3cc:core/browser/operator.py  (BrowserOperator.extract_records, lines 1838-1937)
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
    ... (trimmed; the whole definition is in the diff)
```

```python
# 0c7d3cc:core/browser/operator.py  (BrowserOperator.extract_records_paginated, lines 1939-2102)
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
                if not href and result.get("next_selector"):
                    # A pagination control that is a button has no href: press it,
                    # through the normal click and its policy, with its host path.
    ... (trimmed; the whole definition is in the diff)
```

**Which tests prove it.**

| Test | Kind | What it shows |
| --- | --- | --- |
| `test_extract_validates_records_and_drops_the_invalid_one` | guard-proving | fails with validation replaced by pass-through |
| `test_extract_redacts_a_secret_before_it_returns` | guard-proving | the value never appears in the receipt |
| `test_max_items_is_refused_when_it_is_not_a_whole_number` | guard-proving | True, 0, 10000 and 2.5 all refused |
| `test_a_schema_without_a_record_selector_is_refused` | guard-proving | and onclick as an attribute is refused |
| `test_pagination_collects_two_pages_and_stops_at_no_next` | guard-proving | the walk itself |
| `test_a_repeated_page_is_a_loop` | guard-proving | loop detection on (dom_hash, url) |
| `test_max_items_stops_the_walk` | guard-proving | the cap stops it |
| `test_a_next_button_is_pressed_when_there_is_no_href` | guard-proving | pagination could only follow an href |
| `test_a_malformed_port_is_refused_not_raised` | contract pin | the helpers already answered False for a malformed or out-of-range port at 8d3ff01, because _effective_port is read inside the try; this locks it |
| `test_the_walk_refuses_a_downgrade_in_the_url_template` | contract pin | the walk already refused a downgrade carried by a url_template at 8d3ff01; this drives the walk rather than the helper |
| `test_a_pagination_downgrade_is_refused` | guard-proving | the helper is new: https to http, and any port change, is refused while http:80 to https:443 is allowed |
| `test_the_url_mode_walks_two_pages` | contract pin | the url mode walks two pages and stops |
| `test_a_bad_url_template_is_refused` | guard-proving | a stray brace in the template was accepted and the walk ran to max_pages |
| `test_a_re_observe_that_lands_on_another_host_is_refused` | guard-proving | a re-observe onto another host was read under the old host's authorization |
| `test_scroll_appending_records_is_not_a_loop` | guard-proving | the marker was the first record, so an appended batch looked like a loop |
| `test_a_shadow_path_cannot_be_bolted_onto_a_mark` | guard-proving | shadow_path overrode a resolved mark with no validation |
| `test_the_retry_after_a_stale_map_uses_the_new_page` | guard-proving | the retry read the dead page handle |
| `test_a_stale_map_re_observes_instead_of_failing_the_read` | guard-proving | SoMError ended the read instead of re-observing |
| `test_a_destructive_next_label_is_refused` | guard-proving | fails with the label check removed |
| `test_a_next_hop_to_another_host_is_refused` | guard-proving | fails with the host comparison removed |
| `test_a_blocked_next_hop_is_refused` | guard-proving | a guardrail-blocked host stops the walk |
| `test_injected_text_in_a_record_does_not_change_the_risk` | contract pin | the read stays SAFE and the text comes back tagged |
| `test_a_deep_dom_reports_truncation` | guard-proving | the deep walk returned a short record with truncated false |
| `test_repeated_extraction_does_not_reuse_a_host_marker` | guard-proving | a second call handed host B the marker host A still carried |
| `test_a_record_inside_an_open_shadow_root_is_extracted` | guard-proving | the snippet walks shadow roots |
| `test_badges_and_masks_are_not_extracted` | contract pin | overlay exclusion, kept |
| `test_a_text_entry_value_is_never_extracted` | guard-proving | failed before the isTextEntry guard |
| `test_a_javascript_href_is_dropped` | contract pin | scheme refusal, kept |
| `test_a_record_inside_a_same_origin_iframe_is_extracted` | guard-proving | the walk never left the top document |
| `test_a_good_next_link_keeps_its_selector` | guard-proving | hrefRefused was computed before nextHref, so every real link lost its selector |
| `test_text_survives_a_deep_plain_dom` | contract pin | a card twelve levels down keeps its text under the new depth budget |
| `test_a_refused_href_does_not_leave_a_next_selector` | guard-proving | a javascript: next link came back as a clickable selector |
| `test_two_shadow_hosts_get_different_markers` | guard-proving | two hosts at the same depth shared one marker |
| `test_the_next_control_is_found_inside_a_shadow_root` | guard-proving | next discovery was a document-level query |
| `test_a_parent_selector_does_not_leak_a_text_entry_value` | guard-proving | a selector on the parent returned the textarea's value before the walk skipped text entries |
| `test_a_bare_contenteditable_attribute_is_treated_as_editable` | guard-proving | a bare contenteditable attribute was read as text before the attribute test |
| `test_a_tab_inside_a_javascript_scheme_is_refused` | guard-proving | java	script: passed the raw-string check and was then parsed into a javascript: URL |
| `test_the_node_cap_truncates_instead_of_hanging` | guard-proving | the cap truncates |
| `test_the_next_link_is_resolved_and_its_text_returned` | guard-proving | absolute next_href and its label |
| `test_a_javascript_next_link_is_not_followed` | contract pin | a javascript: next link yields nothing |

Measured: with validation replaced by a pass-through the schema test fails; with the destructive-label check removed the next-label test fails; with the host comparison removed the cross-host test fails; and the text-entry Node test failed against the snippet before that guard existed.

## 4C-2.2 - Retry, recovery, breaker and readiness (`cc7af99`)

**What the spec asked for.** A strict retryable/non-retryable taxonomy, a re-observe invariant that never reuses an approval token across a changed DOM, bounded backoff with an injectable clock and sleep, a per-host circuit breaker, structured telemetry, and a bounded DOM-stability wait.

**What the code does.** The rule that shapes the module is one line: `if not repeatable or not retryable: raise`. Navigation runs with `repeatable=False`, because a navigation that timed out may still have happened; reads are repeatable and carry telemetry. The typed refusals are classified first because several of them subclass OSError and would otherwise look transient.

**The whole new module:**

```python
# 0c7d3cc:core/browser/recovery.py  (the whole file, 273 lines)
"""Bounded retry, recovery and readiness for the browser operator.

The rule that shapes this module: a retry is only safe when repeating the work
cannot repeat its effect. A read can be repeated. A commit cannot, and once a
commit has been dispatched and its outcome is unknown, asking again is how an
order is placed twice.
"""

from __future__ import annotations

import asyncio
import math
import random
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, Optional, Tuple

#: HTTP statuses that mean "later", not "no".
RETRYABLE_STATUS = frozenset({429, 502, 503, 504})
#: Statuses that mean the answer will not change.
FINAL_STATUS = frozenset({400, 401, 403, 404, 405, 410, 422})

#: Driver messages that mean the page moved under us, not that the work failed.
#: Narrow on purpose: "navigation" and "stale" alone appear in errors that are
#: not transient, and retrying those would repeat work that cannot succeed.
TRANSIENT_MARKERS = (
    "detached", "execution context was destroyed", "context was destroyed",
    "target closed", "target page, context or browser has been closed",
    "frame was detached", "element is not attached", "net::err_",
)


class RecoveryError(RuntimeError):
    """Recovery refused to continue: the circuit is open, or the budget is spent."""


@dataclass(frozen=True)
class RecoveryConfig:
    """Every number here comes from outside, so every one is validated."""

    max_attempts: int = 3
    base_backoff_s: float = 0.05
    max_backoff_s: float = 1.0
    jitter: float = 0.0
    deadline_s: float = 10.0
    circuit_failures: int = 3
    circuit_cooldown_s: float = 30.0
    stability_polls: int = 3
    stability_timeout_s: float = 3.0
    poll_interval_s: float = 0.05


def number(value: Any, name: str, *, integral: bool = False,
           minimum: Optional[float] = None, maximum: Optional[float] = None) -> float:
    """A finite number from outside, or a refusal. ``bool`` is not a number."""
    if isinstance(value, bool):
        raise RecoveryError(f"{name} has to be a number, not a boolean")
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise RecoveryError(f"{name} has to be numeric, not {value!r}") from exc
    if not math.isfinite(result):
        raise RecoveryError(f"{name} has to be finite, not {value!r}")
    if integral and result != int(result):
        raise RecoveryError(f"{name} has to be a whole number, not {value!r}")
    if minimum is not None and result < minimum:
        raise RecoveryError(f"{name} has to be at least {minimum}, not {result}")
    if maximum is not None and result > maximum:
        raise RecoveryError(f"{name} has to be at most {maximum}, not {result}")
    return result


def build_config(**kwargs: Any) -> RecoveryConfig:
    """A validated config; anything unusable is refused before it runs."""
    base = RecoveryConfig()
    fields = {
        "max_attempts": (int(number(kwargs.get("max_attempts", base.max_attempts), "max_attempts",
                                   integral=True, minimum=1, maximum=10))),
        "base_backoff_s": number(kwargs.get("base_backoff_s", base.base_backoff_s), "base_backoff_s",
                                 minimum=0.0, maximum=60.0),
        "max_backoff_s": number(kwargs.get("max_backoff_s", base.max_backoff_s), "max_backoff_s",
                                minimum=0.0, maximum=120.0),
        "jitter": number(kwargs.get("jitter", base.jitter), "jitter", minimum=0.0, maximum=10.0),
        "deadline_s": number(kwargs.get("deadline_s", base.deadline_s), "deadline_s",
                             minimum=0.0, maximum=600.0),
        "circuit_failures": int(number(kwargs.get("circuit_failures", base.circuit_failures),
                                       "circuit_failures", integral=True, minimum=1, maximum=100)),
        "circuit_cooldown_s": number(kwargs.get("circuit_cooldown_s", base.circuit_cooldown_s),
                                     "circuit_cooldown_s", minimum=0.0, maximum=3600.0),
        "stability_polls": int(number(kwargs.get("stability_polls", base.stability_polls),
                                      "stability_polls", integral=True, minimum=1, maximum=50)),
        "stability_timeout_s": number(kwargs.get("stability_timeout_s", base.stability_timeout_s),
                                      "stability_timeout_s", minimum=0.0, maximum=120.0),
        "poll_interval_s": number(kwargs.get("poll_interval_s", base.poll_interval_s),
                                  "poll_interval_s", minimum=0.0, maximum=10.0),
    }
    if fields["max_backoff_s"] < fields["base_backoff_s"]:
        raise RecoveryError("max_backoff_s cannot be below base_backoff_s")
    return RecoveryConfig(**fields)


def classify(exc: BaseException) -> Tuple[bool, str]:
    """Whether repeating the work could help, and what kind of failure it was.

    The order matters: the typed refusals are checked first, because several of
    them subclass OSError or RuntimeError and would otherwise look transient.
    """
    from core.browser.credentials import DomainMismatch
    from core.browser.policy import BrowserPolicyError
    from core.browser.visual import VisualGroundingError

    from core.browser.som import SoMError

    if isinstance(exc, SoMError):
        # The page moved under the read. The caller re-observes before retrying;
        # a mutating action is never repeated, so this only helps a read.
        return True, "stale_dom"
    if isinstance(exc, DomainMismatch):
        return False, "domain"
    if isinstance(exc, VisualGroundingError):
        return False, "grounding"
    if isinstance(exc, BrowserPolicyError):
        # A refusal is the system working. Approval failures live here too.
        return False, "policy"
    status = getattr(exc, "status", None) or getattr(exc, "status_code", None)
    if isinstance(status, int):
        if status in FINAL_STATUS:
            return False, "http_final"
        if status in RETRYABLE_STATUS:
            return True, "http_transient"
    name = type(exc).__name__
    if name in ("BeforeunloadHold", "DialogHold"):
        return False, "beforeunload"
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return True, "timeout"
    if isinstance(exc, (ConnectionError, OSError)):
        return True, "network"
    message = str(exc).lower()
    if any(marker in message for marker in TRANSIENT_MARKERS):
        return True, "transient_dom"
    return False, "unknown"


class CircuitBreaker:
    """Per-host breaker: closed, open, half-open."""

    def __init__(self, *, failures: int = 3, cooldown_s: float = 30.0,
                 clock: Callable[[], float] = time.monotonic) -> None:
        # These two come from a config, and a config can be wrong.
        self.failures = int(number(failures, "circuit_failures", integral=True, minimum=1, maximum=100))
        self.cooldown_s = number(cooldown_s, "circuit_cooldown_s", minimum=0.0, maximum=3600.0)
        self.clock = clock
        self._state: Dict[str, Dict[str, float]] = {}

    def _entry(self, host: str) -> Dict[str, float]:
        return self._state.setdefault(host, {"count": 0.0, "opened_at": 0.0})

    def state(self, host: str) -> str:
        entry = self._entry(host)
        if entry["count"] < self.failures:
            return "closed"
        if self.clock() - entry["opened_at"] >= self.cooldown_s:
            return "half_open"
        return "open"

    def allow(self, host: str) -> bool:
        return self.state(host) != "open"

    def record_failure(self, host: str) -> None:
        entry = self._entry(host)
        entry["count"] += 1
        if entry["count"] >= self.failures:
            entry["opened_at"] = self.clock()

    def record_success(self, host: str) -> None:
        self._state[host] = {"count": 0.0, "opened_at": 0.0}


async def run(
    operation: Callable[[], Awaitable[Any]],
    *,
    config: RecoveryConfig,
    host: str = "",
    breaker: Optional[CircuitBreaker] = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    clock: Callable[[], float] = time.monotonic,
    rng: Callable[[], float] = random.random,
    repeatable: bool = True,
) -> Tuple[Any, Dict[str, Any]]:
    """Run one operation, retrying only what may safely be repeated.

    ``repeatable=False`` is for anything that has already been dispatched: the
    first failure is final, whatever its class, because a second attempt could
    repeat the effect.
    """
    started = clock()
    attempts = 0
    last_kind = ""
    while True:
        attempts += 1
        if breaker is not None and not breaker.allow(host):
            raise RecoveryError(f"the circuit for {host or 'this host'} is open")
        try:
            result = await operation()
        except BaseException as exc:  # noqa: BLE001 - the class decides, not the caller
            retryable, kind = classify(exc)
            last_kind = kind
            if not repeatable or not retryable:
                raise
            if breaker is not None:
                breaker.record_failure(host)
            elapsed = clock() - started
            if attempts >= config.max_attempts or elapsed >= config.deadline_s:
                raise
            delay = min(config.base_backoff_s * (2 ** (attempts - 1)), config.max_backoff_s)
            if config.jitter:
                delay += config.jitter * rng()
            if elapsed + delay > config.deadline_s:
                raise
            await sleep(delay)
            continue
        if breaker is not None:
            breaker.record_success(host)
        telemetry = {
            "attempts": attempts,
            "error_kind": last_kind,
            "stop_reason": "ok" if attempts == 1 else "recovered",
            "elapsed_ms": int((clock() - started) * 1000),
        }
        return result, telemetry


async def wait_for_stable_dom(
    sample: Callable[[], Awaitable[str]],
    *,
    config: RecoveryConfig,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Dict[str, Any]:
    """Wait until the page's hash stops moving, within a bounded window.

    A page with a clock or a ticker never settles, so the window is the answer:
    the caller gets the last hash it saw and a stop reason that says so.
    """
    started = clock()
    last = ""
    stable = 0
    polls = 0
    while polls < config.stability_polls:
        polls += 1
        current = str(await sample() or "")
        if not current:
            # A page that cannot report a hash has not settled: two empty answers
            # are two failures to look, not two matching ones.
            stable = 0
            last = ""
            if clock() - started >= config.stability_timeout_s:
                return {"stable": False, "hash": "", "polls": polls, "stop_reason": "no_hash"}
            await sleep(config.poll_interval_s)
            continue
        if current == last:
            stable += 1
        else:
            stable = 1
            last = current
        if stable >= 2:
            return {"stable": True, "hash": last, "polls": polls, "stop_reason": "stable"}
        if clock() - started >= config.stability_timeout_s:
            return {"stable": False, "hash": last, "polls": polls, "stop_reason": "timeout"}
        await sleep(config.poll_interval_s)
    # No sample ever produced a hash: that is "no_hash", not "max_polls".
    reason = "no_hash" if not last else "max_polls"
    return {"stable": False, "hash": last, "polls": polls, "stop_reason": reason}
```

**Navigation before** (`4a0e019`) and **after** (`a7b9e5d`):

```python
# 4a0e019:core/browser/operator.py  (BrowserOperator.navigate, lines 1303-1338)
# before: the goto runs once, unclassified
    async def navigate(self, url: str, *, approval_token: Optional[str] = None) -> Dict[str, Any]:
        page = await self.page()
        # resolve=True: a name is only cleared once its records are checked.
        target = self.guardrail.check(url, resolve=True)
        context = self._context("navigate", url=target, args={"url": target})
        risk, challenge = self.policy.authorize(context, approval_token)
        mark = self.dialogs.sequence()
        try:
            await page.goto(target)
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
    ... (trimmed; the whole definition is in the diff)
```

```python
# 0c7d3cc:core/browser/operator.py  (after: repeatable=False)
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
```

**Which tests prove it.**

| Test | Kind | What it shows |
| --- | --- | --- |
| `test_a_transient_read_is_retried_and_succeeds` | guard-proving | attempts 3, kind timeout |
| `test_a_policy_refusal_is_not_retried` | guard-proving | fails when every error is treated as retryable |
| `test_a_dispatched_navigation_is_not_repeated` | guard-proving | fails with repeatable=True |
| `test_the_circuit_opens_and_fails_fast` | guard-proving | an open circuit does not touch the page |
| `test_the_circuit_half_opens_after_the_cooldown` | guard-proving | closed -> open -> half_open -> closed |
| `test_a_recovery_config_refuses_what_is_not_a_number` | guard-proving | bool, NaN, Inf, negative, string, zero |
| `test_wait_ready_reports_a_stable_page` | guard-proving | the wait itself |
| `test_a_page_with_no_hash_is_not_a_stable_page` | guard-proving | two empty hashes were called stable |
| `test_an_infinite_number_is_a_validation_error_not_a_crash` | guard-proving | inf and NaN raised out of int() instead of a validation error |
| `test_wait_ready_gives_up_on_a_page_that_never_settles` | guard-proving | timeout or max_polls, never a hang |

No new in-page JavaScript was introduced here: the readiness wait samples the existing `domHash`, which the 4C-1 Node tests already execute, so there is no new Node test to add and this document does not pretend otherwise.

## 4C-2.3 - Site memory and privacy-first cookie consent (`e60dcdd`)

**What the spec asked for.** Hardened SQLite with WAL and a busy timeout, exact-origin keying, encrypted cookie blobs with no plaintext fallback, scoping on restore, TTL and purge, data-only templates with demotion, and a bilingual consent detector whose default is to refuse.

**What the code does.** `site_memory.py` stores one row per exact host and encrypts cookies with the vault envelope before they touch the file; with no master key, save and load both raise, and there is no plaintext path in the module to fall back to. Templates hold three named fields and refuse anything else by name. `consent.py` only treats a button as a candidate inside a real consent surface, classifies labels reject, manage or accept in English and Arabic, and `choose()` returns the narrowest option; the page body is deliberately not a surface, which a test caught.

**The whole new module, site memory:**

```python
# 0c7d3cc:core/browser/site_memory.py  (the whole file, 286 lines)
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
                "SELECT failures FROM templates WHERE host = ?", (key,)
            ).fetchone()
            if row is None:
                return {"host": key, "recorded": False}
            failures = 0 if ok else int(row[0]) + 1
            quarantined = 1 if failures >= DEMOTE_AFTER else 0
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
```

**The whole new module, consent:**

```python
# 0c7d3cc:core/browser/consent.py  (the whole file, 208 lines)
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
      node = node.parentElement;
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
```

**The operator hook:**

```python
# 0c7d3cc:core/browser/operator.py  (BrowserOperator.handle_cookie_banner, lines 1709-1760)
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
```

**Which tests prove it.**

| Test | Kind | What it shows |
| --- | --- | --- |
| `test_cookies_round_trip_and_are_never_plaintext_on_disk` | guard-proving | the raw DB and WAL bytes carry no value |
| `test_a_missing_key_fails_closed` | guard-proving | no plaintext fallback exists to take |
| `test_hosts_are_exact_so_a_lookalike_gets_nothing` | guard-proving | a.com vs evil-a.com vs a.com.evil.com vs sub.a.com |
| `test_a_cookie_for_another_host_is_not_stored_here` | guard-proving | the cookie's own domain decides |
| `test_expired_cookies_are_dropped` | guard-proving | on write and on read |
| `test_a_ttl_drops_the_whole_record` | guard-proving | the record expires |
| `test_a_guardrail_blocked_host_restores_nothing` | guard-proving | raises rather than returning an empty list |
| `test_a_template_may_not_hold_authority_or_code` | guard-proving | fails with the allowlist removed |
| `test_a_store_written_by_another_schema_is_refused` | guard-proving | schema_version was written and never read |
| `test_a_loaded_cookie_is_registered_with_the_redactor` | guard-proving | a decrypted cookie value never reached the redactor |
| `test_a_template_is_quarantined_after_repeated_failures` | guard-proving | three failures and it is dropped |
| `test_a_new_hint_merges_instead_of_replacing_the_record` | guard-proving | a new cookie hint wiped the stored pagination selector |
| `test_concurrent_reads_and_writes_do_not_raise` | guard-proving | four threads, no lock error |
| `test_the_narrow_choice_wins_and_accept_all_needs_opt_in` | guard-proving | fails with accept ordered first |
| `test_the_operator_presses_the_reject_button` | guard-proving | the press goes through click() |
| `test_a_destructive_phrase_after_the_old_cut_is_still_refused` | guard-proving | a commitment phrase past character 120 was cut before classification |
| `test_a_shadow_button_is_clicked_through_its_host_path` | guard-proving | the press landed in the top document, not in the shadow tree |
| `test_a_destructive_button_inside_a_banner_is_refused` | guard-proving | fails with the destructive check removed |
| `test_a_banner_is_found_and_reject_sorts_first` | guard-proving | the detector itself |
| `test_a_banner_inside_an_open_shadow_root_is_found_in_arabic` | guard-proving | shadow root and Arabic |
| `test_a_button_outside_a_consent_surface_is_not_a_candidate` | guard-proving | added because it failed without the body rule |
| `test_a_destructive_button_in_a_fake_banner_is_not_a_consent_choice` | guard-proving | the fake banner contributes nothing |
| `test_a_negated_choice_is_not_a_choice` | guard-proving | غير موافق was read as موافق |
| `test_both_apostrophes_negate_and_a_near_miss_does_not` | guard-proving | don.t matched donxt, so a near miss was treated as a negation |
| `test_an_arabic_negation_and_a_settings_button_survive` | guard-proving | لا موافق read as accept and تغيير الإعدادات was swallowed |
| `test_an_english_negation_is_not_a_choice` | guard-proving | do not accept was read as accept |
| `test_a_page_header_is_not_a_consent_surface` | guard-proving | role=banner was treated as a banner to answer |
| `test_a_shadow_button_comes_back_with_its_host_path` | guard-proving | a button inside an open shadow root came back without a path to it |
| `test_a_long_label_is_returned_whole` | guard-proving | a destructive phrase after character 120 was cut off before classification |
| `test_every_candidate_carries_a_selector_to_click` | guard-proving | the marker and selector |

## 4C-2.4 - Download and upload guards (`a6d243a`)

**What the spec asked for.** A byte limit, extension and MIME checks plus magic-byte inspection, zip safety, filename hardening, atomic writes with `realpath` containment and symlink refusal, an upload allowlist with a self-protection denylist, and the digest and shadow-path behaviour preserved.

**What the code does.** `transfers.py` sniffs the bytes before a file is installed anywhere, inspects a zip for entry count, total size, ratio and unsafe paths, sanitises names, and installs atomically through a `.part` file. The upload side refuses symlinks, non-regular files, dangerous extensions and the user's own secret files even inside an allowed root; the root allowlist itself stays with the delivery engine's `resolve_within`.

**The whole new module:**

```python
# 0c7d3cc:core/browser/transfers.py  (the whole file, 345 lines)
"""Guards for the two directions a file can travel.

A download is a file the far side chose the name and the bytes of; an upload is a
file from the user's disk that a page will read. Both are checked before they
land anywhere: the bytes decide what the file really is, the name decides where it
may go, and a path is only trusted after ``realpath`` has agreed with it.
"""

from __future__ import annotations

import os
import re
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, Iterable, Optional, Sequence

#: Executables and scripts, by their first bytes.
MAGIC = (
    (b"MZ", "application/x-msdownload"),
    (b"\x7fELF", "application/x-executable"),
    (b"\xcf\xfa\xed\xfe", "application/x-mach-binary"),
    (b"\xce\xfa\xed\xfe", "application/x-mach-binary"),
    (b"\xca\xfe\xba\xbe", "application/x-mach-binary"),
    (b"#!", "text/x-shellscript"),
    (b"%PDF", "application/pdf"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF8", "image/gif"),
    (b"PK\x03\x04", "application/zip"),
    (b"RIFF", "application/riff"),
)

#: Extensions that are never a download and never an upload.
DANGEROUS_EXTENSIONS = frozenset({
    ".exe", ".dll", ".so", ".bat", ".cmd", ".com", ".scr", ".msi", ".ps1", ".sh",
    ".py", ".jar", ".apk", ".app", ".dmg", ".vbs", ".js", ".hta", ".lnk",
})
#: Files a person's own project keeps secrets in. Refused even inside an allowed
#: root, because "inside the workspace" is not the same as "safe to hand over".
SENSITIVE_NAMES = frozenset({
    ".env", ".netrc", ".npmrc", ".pypirc", "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519",
    "credentials", "secrets.json", "site.db", "site.db-wal", "site.db-shm",
})
SENSITIVE_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".keystore", ".db-wal", ".db-shm",
                      ".sqlite", ".sqlite3", ".kdbx")
#: Names that are a secret by their prefix: .env.local and .env.production are the
#: same file family, and an id_rsa.pub sits beside the private key it belongs to,
#: so the whole family is refused rather than guessing which member is harmless.
SENSITIVE_PREFIXES = (".env", "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "vault.db",
                      "site.db", "credentials")

RESERVED_NAMES = frozenset({
    "con", "prn", "aux", "nul",
    *{f"com{i}" for i in range(1, 10)},
    *{f"lpt{i}" for i in range(1, 10)},
})

MAX_FILENAME = 120
MAX_ZIP_ENTRIES = 200
MAX_ZIP_UNCOMPRESSED = 200 * 1024 * 1024
MAX_ZIP_RATIO = 100.0

_CONTROL = re.compile(r"[\x00-\x1f\x7f\u200e\u200f\u202a-\u202e\u2066-\u2069]")


class TransferRefused(RuntimeError):
    """A file was refused before it could land, or before it could leave."""


def sniff(head: bytes) -> str:
    """What the bytes say the file is, which is not what its name says."""
    for magic, kind in MAGIC:
        if head.startswith(magic):
            # RIFF is a container: WebP is the one a browser may keep.
            if kind == "application/riff":
                if len(head) >= 12 and head[8:12] == b"WEBP":
                    return "image/webp"
                return "application/riff"
            return kind
    # The whole sample, not its first 512 bytes: a comment longer than that in
    # front of <svg> or <html> hid the tag from the check.
    lowered = head.lower()
    if b"<svg" in lowered:
        return "image/svg+xml"
    if b"<html" in lowered or b"<!doctype html" in lowered:
        return "text/html"
    return "application/octet-stream"


def sanitize_filename(suggested: str, *, fallback: str = "download.bin") -> str:
    """A name that cannot climb out of its directory or lie about itself."""
    raw = str(suggested or "")
    raw = _CONTROL.sub("", raw).replace("\\", "/")
    name = raw.split("/")[-1].strip()
    name = name.replace("\x00", "")
    name = name.strip().strip(".")
    if not name or name in (".", ".."):
        return fallback
    # A reserved name can carry more than one dot: CON.tar.gz is still CON.
    for part in name.split("."):
        if part.lower() in RESERVED_NAMES:
            name = "_" + name
            break
    stem, dot, extension = name.rpartition(".")
    if not dot:
        stem, extension = name, ""
    stem = stem.strip().strip(".")
    if not stem:
        return fallback
    if stem.lower() in RESERVED_NAMES:
        stem = f"_{stem}"
    extension = f".{extension.strip()}" if extension else ""
    if len(extension) > 12:
        extension = extension[:12]
    room = max(8, MAX_FILENAME - len(extension))
    return f"{stem[:room]}{extension}"


def _extension(name: str) -> str:
    return ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""


#: The types sniff() can name from the bytes themselves. A server claiming one of
#: these while the magic bytes say nothing is a contradiction, not a gap.
SNIFFABLE_TYPES = frozenset({
    "application/pdf",
    "image/png",
    "image/jpeg",
    "image/gif",
    "application/zip",
    "text/html",
    "image/svg+xml",
    "image/webp",
    # A server that names an executable type is telling the truth about something
    # this build refuses outright, so a claim of one over unknown bytes is a
    # contradiction rather than a gap.
    "application/x-msdownload",
    "application/x-executable",
    "application/x-mach-binary",
    "text/x-shellscript",
})

#: The three Office Open XML types. All three are zip containers, so zip magic is
#: their correct and only shape.
OPENXML_TYPES = frozenset({
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
})

#: A server saying one of these is saying nothing: they mean "bytes I will not
#: name", not a type.
SILENT_TYPES = frozenset({"", "application/octet-stream", "binary/octet-stream"})


def _declared_conflict(declared: str, kind: str) -> Optional[str]:
    """The refusal message for a server type that contradicts the bytes, or None.

    WebP has its own signature, so a WebP claim is checked against the bytes like
    any other. ``sniff()`` answers ``application/octet-stream`` when it cannot
    name the bytes, which covers text, csv, json and markdown; in that case only a
    claim of a type sniff *can* name is a contradiction, and a plain text file
    declared ``text/plain`` is honest, not suspicious.
    """
    if declared in SILENT_TYPES:
        return None
    if declared in OPENXML_TYPES:
        if kind == "application/zip":
            return None
        return f"the server declared {declared} and the bytes are {kind}"
    if kind == "application/octet-stream":
        if declared in SNIFFABLE_TYPES:
            return f"the server declared {declared} and the bytes are not recognisable as one"
        return None
    if declared != kind:
        return f"the server declared {declared} and the bytes are {kind}"
    return None


def check_download(
    path: Path,
    *,
    max_bytes: int,
    declared_mime: Optional[str] = None,
    allowed_extensions: Optional[Iterable[str]] = None,
    name: Optional[str] = None,
) -> Dict[str, Any]:
    """Refuse a downloaded file that is not what its name claims.

    ``name`` is the name the far side suggested, which is the name the file will
    carry; the temp file's own name is meaningless.
    """
    path = Path(path)
    size = path.stat().st_size
    if size > int(max_bytes):
        raise TransferRefused(f"the download is {size} bytes, over the {int(max_bytes)} byte limit")
    name = sanitize_filename(name or path.name)
    extension = _extension(name)
    if extension in DANGEROUS_EXTENSIONS:
        raise TransferRefused(f"{extension} is never a download")
    if allowed_extensions is not None:
        # A caller that names its types gets exactly those; the default is the
        # denylist plus the magic check, because a browser cannot know every
        # harmless extension a site will serve.
        allowed = {
            (str(item).lower() if str(item).startswith(".") else "." + str(item).lower())
            for item in allowed_extensions
        }
        if allowed and extension not in allowed:
            raise TransferRefused(f"{extension or 'no extension'} is not an allowed download type")
    with path.open("rb") as handle:
        # A script tag can sit past the first 512 bytes of an SVG or an HTML file.
        head = handle.read(8192)
    kind = sniff(head)
    if kind in ("application/x-msdownload", "application/x-executable",
                "application/x-mach-binary", "text/x-shellscript"):
        raise TransferRefused(f"the bytes are {kind}, whatever the name says")
    if kind == "text/html" and extension not in (".html", ".htm", ".txt"):
        raise TransferRefused("the bytes are a web page, not the file the name claims")
    if kind == "image/svg+xml":
        # SVG is executable content: an onload handler needs no <script> tag, so
        # the type itself is refused rather than pattern-matched for one.
        raise TransferRefused("the bytes are an SVG, which is executable content")
    if declared_mime:
        declared = str(declared_mime).split(";")[0].strip().lower()
        conflict = _declared_conflict(declared, kind)
        if conflict:
            raise TransferRefused(conflict)
    if extension == ".pdf" and kind != "application/pdf":
        raise TransferRefused("a .pdf whose bytes are not a PDF")
    if extension in (".png", ".jpg", ".jpeg", ".gif", ".webp") and not kind.startswith("image/"):
        raise TransferRefused(f"a {extension} whose bytes are not an image")
    if extension == ".zip" and kind != "application/zip":
        raise TransferRefused("a .zip whose bytes are not a zip")
    if kind == "application/zip":
        # .docx, .xlsx, .pptx and anything else carrying zip magic is a zip, and a
        # zip bomb does not care what it is called.
        inspect_zip(path)
    return {"name": name, "size": size, "mime": kind, "extension": extension}


def inspect_zip(path: Path, *, max_entries: int = MAX_ZIP_ENTRIES,
                max_uncompressed: int = MAX_ZIP_UNCOMPRESSED,
                max_ratio: float = MAX_ZIP_RATIO) -> Dict[str, Any]:
    """Refuse a zip that would fill the disk, or that writes outside itself."""
    path = Path(path)
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            if len(infos) > max_entries:
                raise TransferRefused(f"the zip has {len(infos)} entries, over {max_entries}")
            total = sum(info.file_size for info in infos)
            compressed = sum(info.compress_size for info in infos) or 1
            if total > max_uncompressed:
                raise TransferRefused("the zip expands past the size limit")
            if total / compressed > max_ratio:
                raise TransferRefused("the zip expands far past its compressed size")
            for info in infos:
                name = info.filename.replace("\\", "/")
                if name.startswith("/") or ".." in name.split("/") or ":" in name.split("/")[0]:
                    raise TransferRefused(f"the zip holds an unsafe path: {name[:80]}")
            return {"entries": len(infos), "uncompressed": total, "ratio": total / compressed}
    except zipfile.BadZipFile as exc:
        raise TransferRefused("the zip cannot be read") from exc


def install(source: Path, target_dir: Path, name: str) -> Path:
    """Copy a checked file into its directory atomically, refusing symlinks."""
    source = Path(source)
    directory = Path(target_dir)
    # The symlink check comes before the directory is created, and it uses lstat:
    # exists() answers False for a broken symlink, which is exactly the one an
    # attacker leaves behind.
    if directory.is_symlink() or (directory.exists() and os.path.islink(directory)):
        raise TransferRefused("the download directory is a symlink")
    directory.mkdir(parents=True, exist_ok=True)
    root = Path(os.path.realpath(directory))
    target = root / sanitize_filename(name)
    if os.path.islink(target):
        raise TransferRefused("the download target is a symlink")
    if Path(os.path.realpath(target)).parent != root:
        raise TransferRefused("the download target escapes its directory")
    handle, temporary_name = tempfile.mkstemp(dir=str(root), prefix=".sov-download-", suffix=".part")
    temporary = Path(temporary_name)
    try:
        with source.open("rb") as reader, os.fdopen(handle, "wb") as writer:
            while True:
                chunk = reader.read(1024 * 1024)
                if not chunk:
                    break
                writer.write(chunk)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def check_upload(
    path: Any,
    *,
    allowed_roots: Sequence[Any],
    max_bytes: int,
    allowed_extensions: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Refuse an upload that is a symlink, a device, or somebody's secret."""
    candidate = Path(str(path))
    if candidate.is_symlink():
        raise TransferRefused("the upload source is a symlink")
    resolved = Path(os.path.realpath(candidate))
    roots = [Path(os.path.realpath(str(root))) for root in allowed_roots]
    if not any(resolved == root or root in resolved.parents for root in roots):
        raise TransferRefused("the upload source is outside every allowed root")
    if not resolved.is_file():
        raise TransferRefused("the upload source is not a regular file")
    size = resolved.stat().st_size
    if size > int(max_bytes):
        raise TransferRefused(f"the upload is {size} bytes, over the {int(max_bytes)} byte limit")
    name = resolved.name
    lowered = name.lower()
    if lowered in SENSITIVE_NAMES or lowered.endswith(SENSITIVE_SUFFIXES):
        raise TransferRefused(f"{name} is a secret this operator will not hand over")
    if any(lowered.startswith(prefix) for prefix in SENSITIVE_PREFIXES):
        raise TransferRefused(f"{name} is a secret this operator will not hand over")
    parts = {part.lower() for part in resolved.parts}
    if ".git" in parts:
        raise TransferRefused("a file inside .git is not an upload")

    extension = _extension(name)
    if extension in DANGEROUS_EXTENSIONS:
        raise TransferRefused(f"{extension} is never an upload")
    with resolved.open("rb") as handle:
        head = handle.read(8192)
    kind = sniff(head)
    if kind in ("application/x-msdownload", "application/x-executable",
                "application/x-mach-binary", "text/x-shellscript", "image/svg+xml"):
        raise TransferRefused(f"the upload's bytes are {kind}, whatever the name says")
    if allowed_extensions is not None:
        allowed = {
            (str(item).lower() if str(item).startswith(".") else "." + str(item).lower())
            for item in allowed_extensions
        }
        if allowed and extension not in allowed:
            raise TransferRefused(f"{extension or 'no extension'} is not an allowed upload type")
    return {"path": str(resolved), "name": name, "size": size}
```

**Download before** (`4a0e019`):

```python
# 4a0e019:core/browser/driver.py  (before: a copy, no inspection)
        target_dir = Path(destination)
        target_dir.mkdir(parents=True, exist_ok=True)
        name = safe_download_name(str(download.suggested_filename or ""))
        # The timestamp alone collides: two files with the same name saved in the
        # same second land on one path and the second overwrites the first.
        target = target_dir / f"{int(time.time())}-{secrets.token_hex(4)}-{name}"
        shutil.copyfile(source, target)
        source.unlink(missing_ok=True)
```

**Download after** (`0c7d3cc`):

```python
# 0c7d3cc:core/browser/driver.py  (after: sniff, inspect, install)
        name = sanitize_filename(str(download.suggested_filename or ""))
        # The bytes decide what the file is, before it is installed anywhere. A
        # refusal still has to remove Playwright's own temporary file.
        download_url = str(getattr(download, "url", "") or "")
        try:
            verdict = check_download(
                source,
                max_bytes=int(max_bytes),
                name=name,
                declared_mime=declared.get(download_url) or None,
            )
        except Exception:
            source.unlink(missing_ok=True)
            raise
        # The timestamp alone collides: two files with the same name saved in the
        # same second land on one path and the second overwrites the first.
        target = install(
            source, Path(destination), f"{int(time.time())}-{secrets.token_hex(4)}-{verdict['name']}"
        )
        source.unlink(missing_ok=True)
```

**Upload before and after** (`_upload_target`):

```python
# 4a0e019:core/browser/operator.py  (BrowserOperator._upload_target, lines 971-986)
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
```

```python
# 0c7d3cc:core/browser/operator.py  (BrowserOperator._upload_target, lines 1083-1116)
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
    ... (trimmed; the whole definition is in the diff)
```

**Which tests prove it.**

| Test | Kind | What it shows |
| --- | --- | --- |
| `test_a_mz_file_named_pdf_is_refused` | guard-proving | fails with the magic-byte branch disabled |
| `test_a_shell_script_named_csv_is_refused` | guard-proving | fails with the magic-byte branch disabled |
| `test_an_svg_with_script_named_png_is_refused` | guard-proving | the SVG-with-script rule |
| `test_an_oversized_download_leaves_nothing_behind` | guard-proving | the destination stays empty |
| `test_a_zip_bomb_is_refused` | guard-proving | ratio and total size |
| `test_a_zip_slip_entry_is_refused` | guard-proving | .. in an entry path |
| `test_a_hostile_file_name_is_made_safe` | guard-proving | RLO, CON.txt, traversal, null byte, trailing dot, dotfile |
| `test_a_symlinked_destination_is_refused` | guard-proving | install() refuses a symlinked directory |
| `test_a_secret_file_inside_the_workspace_is_refused` | guard-proving | .env, id_rsa, site.db, cert.pem |
| `test_a_symlinked_source_is_refused` | guard-proving | the upload source |
| `test_an_ordinary_file_is_still_allowed` | contract pin | an ordinary file still uploads |

Measured: with the magic-byte branch disabled the MZ and shebang tests fail. The rest guard new code, and their tests are the first thing to exercise it.

## 4C-2.5 - Verification (`a7b9e5d`)

**What the spec asked for.** README counts that satisfy its own test, both runners, a `git status` and diff inspection for dead lines and leftovers, and this report.

**What was done.** The README at `a7b9e5d` stated 690 tests with 212 in `test_phase4c_01.py` and 43 in `test_phase4c_02_js.py`, and its machine-checked test pairs every test file with its own count and requires the prose sentence to contain every one of them. `git status` was clean, and the diff from `4a0e019` to `a7b9e5d` was:

```
README.md                     |  12 +-
 core/browser/consent.py       | 151 ++++++++++
 core/browser/driver.py        |  12 +-
 core/browser/extract.py       | 366 +++++++++++++++++++++++
 core/browser/operator.py      | 336 ++++++++++++++++++++-
 core/browser/policy.py        |  36 ++-
 core/browser/recovery.py      | 253 ++++++++++++++++
 core/browser/site_memory.py   | 238 +++++++++++++++
 core/browser/transfers.py     | 243 +++++++++++++++
 sovereign-twin-4C-2-report.md | 190 ++++++++++++
 tests/test_phase4c_01.py      | 673 +++++++++++++++++++++++++++++++++++++++++-
 tests/test_phase4c_02_js.py   | 199 +++++++++++++
 12 files changed, 2671 insertions(+), 38 deletions(-)
```

## Final verification (`4a0e019`..`0c7d3cc`)

Both runners are at the head of this document, and the cumulative diff is:

```
README.md                     |   19 +-
 core/browser/consent.py       |  208 +++
 core/browser/driver.py        |   62 +-
 core/browser/extract.py       |  811 ++++++++++++
 core/browser/operator.py      |  518 +++++++-
 core/browser/policy.py        |   34 +-
 core/browser/recovery.py      |  273 ++++
 core/browser/site_memory.py   |  286 ++++
 core/browser/transfers.py     |  345 +++++
 sovereign-twin-4C-2-report.md | 2881 +++++++++++++++++++++++++++++++++++++++++
 tests/test_phase4b.py         |    3 +-
 tests/test_phase4c_01.py      | 1523 +++++++++++++++++++++-
 tests/test_phase4c_02_js.py   |  484 +++++++
 13 files changed, 7402 insertions(+), 45 deletions(-)
```

## 4C-2.6 - the fix pass after the third review

The review found real defects in the shipped 4C-2 code and three contradictions in this document. Three commits close them. At `a0a11d5`, the suite stood at 708 tests and the Node file at 52.

| Commit | What it closes |
| --- | --- |
| `580982a` | the five critical groups: the EXTRACT_JS parent-element leak and the contenteditable and scheme checks, the consent shadow path and label truncation and word-boundary matching, the site-memory merge that wiped hints and quarantine, the transfers SVG-as-image and zip-by-magic and upload-root and symlink findings, and the empty-hash, integer-overflow and pagination-marker findings |
| `90ffd8e` | the spec items that were never implemented: same-origin frame traversal, next discovery inside shadow roots, pressing a next button with its shadow path, re-observe on DOM drift with SoMError classified, schema-version check on open, redactor registration on cookie load, redacted next fields, and the README module list |
| `a0a11d5` | the contradictions and the dead code: the thread count in this document, the prefix and reserved-name details, the dead imports, the pattern anchors, the schema-bound type checks, the narrow transient markers, the validated breaker numbers, and the test cleanups |

The first commit's fixes each have a test that fails on `34d9a0e` and passes on it, and the review's own failing shapes are those tests. The coverage claim in the first version of this section was too wide and has been replaced: sixteen of the guards had no test when it was written, and 4C-2.7 added them (see below).

## 4C-2.7 - the fourth review

Three commits close the five critical findings, the medium and small notes, and the coverage gap. At `62fd725`, the suite stood at 730 tests and the Node file at 55.

| Commit | What it closes |
| --- | --- |
| `c739a58` | `sniff()` reading its own 512-byte slice, a refused href still leaving a clickable next, scroll and load-more reported as loops, two shadow hosts sharing a marker, and `shadow_path` bolted onto a resolved mark |
| `d2ddca2` | sixteen tests for guards the previous report claimed without them: declared_mime, zip-by-magic, upload sniffing, .ENV and id_rsa prefixes, mkstemp, the driver temp cleanup, the single lam, SVG without a script, the UTF-8 budget, next-field redaction, read_risk, the long next selector, the alternation ReDoS, ttl_s and the breaker numbers |
| `62fd725` | the medium and small notes - script and style in text(), the plain-DOM depth, isfinite on the schema bounds, per-frame base URIs, next discovery across frames, declared_mime against legitimate types, re-observe dropping the page handle, read_risk keeping the highest, the clock threaded, the url template, ttl_s and expires types, the consent label and English negation - and the README module map, which had `browser/` under `tests/` |

The coverage sentence is now this, and only this: fifteen guards have a test that was measured failing on `34d9a0e`; a sixteenth, the broken-symlink case, passed on that commit for a different reason and is labelled a contract pin rather than a proof; and everything else in this document is either a code excerpt or a runner output, both of which can be checked against the repository.

## Every test in this phase, in one table

This phase took the suite from 634 tests to 759: 125 more, of which 30 are in `test_phase4c_02_js.py` (31 to 61), with the real-browser skips unchanged at ten. Of the 131 tests the table below lists, that net increase and the table differ because the table also carries tests that existed before this phase and were extended. The table lists the 131 tests that cover this phase's work, 113 of them guard-proving and 18 of them contract pins; the counts are computed from the rows themselves, not typed. One more Arabic test, `test_the_arabic_negatives_still_do_not_fire`, existed before this phase and was extended rather than added.

| Test | Kind | What it shows |
| --- | --- | --- |
| `test_extract_validates_records_and_drops_the_invalid_one` | guard-proving | fails with validation replaced by pass-through |
| `test_extract_redacts_a_secret_before_it_returns` | guard-proving | the value never appears in the receipt |
| `test_max_items_is_refused_when_it_is_not_a_whole_number` | guard-proving | True, 0, 10000 and 2.5 all refused |
| `test_a_schema_without_a_record_selector_is_refused` | guard-proving | and onclick as an attribute is refused |
| `test_pagination_collects_two_pages_and_stops_at_no_next` | guard-proving | the walk itself |
| `test_a_repeated_page_is_a_loop` | guard-proving | loop detection on (dom_hash, url) |
| `test_max_items_stops_the_walk` | guard-proving | the cap stops it |
| `test_a_next_button_is_pressed_when_there_is_no_href` | guard-proving | pagination could only follow an href |
| `test_a_malformed_port_is_refused_not_raised` | contract pin | the helpers already answered False for a malformed or out-of-range port at 8d3ff01, because _effective_port is read inside the try; this locks it |
| `test_the_walk_refuses_a_downgrade_in_the_url_template` | contract pin | the walk already refused a downgrade carried by a url_template at 8d3ff01; this drives the walk rather than the helper |
| `test_a_pagination_downgrade_is_refused` | guard-proving | the helper is new: https to http, and any port change, is refused while http:80 to https:443 is allowed |
| `test_the_url_mode_walks_two_pages` | contract pin | the url mode walks two pages and stops |
| `test_a_bad_url_template_is_refused` | guard-proving | a stray brace in the template was accepted and the walk ran to max_pages |
| `test_a_re_observe_that_lands_on_another_host_is_refused` | guard-proving | a re-observe onto another host was read under the old host's authorization |
| `test_scroll_appending_records_is_not_a_loop` | guard-proving | the marker was the first record, so an appended batch looked like a loop |
| `test_a_shadow_path_cannot_be_bolted_onto_a_mark` | guard-proving | shadow_path overrode a resolved mark with no validation |
| `test_the_retry_after_a_stale_map_uses_the_new_page` | guard-proving | the retry read the dead page handle |
| `test_a_stale_map_re_observes_instead_of_failing_the_read` | guard-proving | SoMError ended the read instead of re-observing |
| `test_a_destructive_next_label_is_refused` | guard-proving | fails with the label check removed |
| `test_a_next_hop_to_another_host_is_refused` | guard-proving | fails with the host comparison removed |
| `test_a_blocked_next_hop_is_refused` | guard-proving | a guardrail-blocked host stops the walk |
| `test_injected_text_in_a_record_does_not_change_the_risk` | contract pin | the read stays SAFE and the text comes back tagged |
| `test_a_transient_read_is_retried_and_succeeds` | guard-proving | attempts 3, kind timeout |
| `test_a_policy_refusal_is_not_retried` | guard-proving | fails when every error is treated as retryable |
| `test_a_dispatched_navigation_is_not_repeated` | guard-proving | fails with repeatable=True |
| `test_the_circuit_opens_and_fails_fast` | guard-proving | an open circuit does not touch the page |
| `test_the_circuit_half_opens_after_the_cooldown` | guard-proving | closed -> open -> half_open -> closed |
| `test_a_recovery_config_refuses_what_is_not_a_number` | guard-proving | bool, NaN, Inf, negative, string, zero |
| `test_wait_ready_reports_a_stable_page` | guard-proving | the wait itself |
| `test_a_page_with_no_hash_is_not_a_stable_page` | guard-proving | two empty hashes were called stable |
| `test_an_infinite_number_is_a_validation_error_not_a_crash` | guard-proving | inf and NaN raised out of int() instead of a validation error |
| `test_wait_ready_gives_up_on_a_page_that_never_settles` | guard-proving | timeout or max_polls, never a hang |
| `test_cookies_round_trip_and_are_never_plaintext_on_disk` | guard-proving | the raw DB and WAL bytes carry no value |
| `test_a_missing_key_fails_closed` | guard-proving | no plaintext fallback exists to take |
| `test_hosts_are_exact_so_a_lookalike_gets_nothing` | guard-proving | a.com vs evil-a.com vs a.com.evil.com vs sub.a.com |
| `test_a_cookie_for_another_host_is_not_stored_here` | guard-proving | the cookie's own domain decides |
| `test_expired_cookies_are_dropped` | guard-proving | on write and on read |
| `test_a_ttl_drops_the_whole_record` | guard-proving | the record expires |
| `test_a_guardrail_blocked_host_restores_nothing` | guard-proving | raises rather than returning an empty list |
| `test_a_template_may_not_hold_authority_or_code` | guard-proving | fails with the allowlist removed |
| `test_a_store_written_by_another_schema_is_refused` | guard-proving | schema_version was written and never read |
| `test_a_loaded_cookie_is_registered_with_the_redactor` | guard-proving | a decrypted cookie value never reached the redactor |
| `test_a_template_is_quarantined_after_repeated_failures` | guard-proving | three failures and it is dropped |
| `test_a_new_hint_merges_instead_of_replacing_the_record` | guard-proving | a new cookie hint wiped the stored pagination selector |
| `test_concurrent_reads_and_writes_do_not_raise` | guard-proving | four threads, no lock error |
| `test_the_narrow_choice_wins_and_accept_all_needs_opt_in` | guard-proving | fails with accept ordered first |
| `test_the_operator_presses_the_reject_button` | guard-proving | the press goes through click() |
| `test_a_destructive_phrase_after_the_old_cut_is_still_refused` | guard-proving | a commitment phrase past character 120 was cut before classification |
| `test_a_shadow_button_is_clicked_through_its_host_path` | guard-proving | the press landed in the top document, not in the shadow tree |
| `test_a_destructive_button_inside_a_banner_is_refused` | guard-proving | fails with the destructive check removed |
| `test_a_secret_file_inside_the_workspace_is_refused` | guard-proving | .env, id_rsa, site.db, cert.pem |
| `test_a_symlinked_source_is_refused` | guard-proving | the upload source |
| `test_an_ordinary_file_is_still_allowed` | contract pin | an ordinary file still uploads |
| `test_a_deep_dom_reports_truncation` | guard-proving | the deep walk returned a short record with truncated false |
| `test_repeated_extraction_does_not_reuse_a_host_marker` | guard-proving | a second call handed host B the marker host A still carried |
| `test_a_record_inside_an_open_shadow_root_is_extracted` | guard-proving | the snippet walks shadow roots |
| `test_badges_and_masks_are_not_extracted` | contract pin | overlay exclusion, kept |
| `test_a_text_entry_value_is_never_extracted` | guard-proving | failed before the isTextEntry guard |
| `test_a_javascript_href_is_dropped` | contract pin | scheme refusal, kept |
| `test_a_record_inside_a_same_origin_iframe_is_extracted` | guard-proving | the walk never left the top document |
| `test_a_good_next_link_keeps_its_selector` | guard-proving | hrefRefused was computed before nextHref, so every real link lost its selector |
| `test_text_survives_a_deep_plain_dom` | contract pin | a card twelve levels down keeps its text under the new depth budget |
| `test_a_refused_href_does_not_leave_a_next_selector` | guard-proving | a javascript: next link came back as a clickable selector |
| `test_two_shadow_hosts_get_different_markers` | guard-proving | two hosts at the same depth shared one marker |
| `test_the_next_control_is_found_inside_a_shadow_root` | guard-proving | next discovery was a document-level query |
| `test_a_parent_selector_does_not_leak_a_text_entry_value` | guard-proving | a selector on the parent returned the textarea's value before the walk skipped text entries |
| `test_a_bare_contenteditable_attribute_is_treated_as_editable` | guard-proving | a bare contenteditable attribute was read as text before the attribute test |
| `test_a_tab_inside_a_javascript_scheme_is_refused` | guard-proving | java	script: passed the raw-string check and was then parsed into a javascript: URL |
| `test_the_node_cap_truncates_instead_of_hanging` | guard-proving | the cap truncates |
| `test_the_next_link_is_resolved_and_its_text_returned` | guard-proving | absolute next_href and its label |
| `test_a_javascript_next_link_is_not_followed` | contract pin | a javascript: next link yields nothing |
| `test_a_banner_is_found_and_reject_sorts_first` | guard-proving | the detector itself |
| `test_a_banner_inside_an_open_shadow_root_is_found_in_arabic` | guard-proving | shadow root and Arabic |
| `test_a_button_outside_a_consent_surface_is_not_a_candidate` | guard-proving | added because it failed without the body rule |
| `test_a_destructive_button_in_a_fake_banner_is_not_a_consent_choice` | guard-proving | the fake banner contributes nothing |
| `test_a_negated_choice_is_not_a_choice` | guard-proving | غير موافق was read as موافق |
| `test_both_apostrophes_negate_and_a_near_miss_does_not` | guard-proving | don.t matched donxt, so a near miss was treated as a negation |
| `test_an_arabic_negation_and_a_settings_button_survive` | guard-proving | لا موافق read as accept and تغيير الإعدادات was swallowed |
| `test_an_english_negation_is_not_a_choice` | guard-proving | do not accept was read as accept |
| `test_a_page_header_is_not_a_consent_surface` | guard-proving | role=banner was treated as a banner to answer |
| `test_a_shadow_button_comes_back_with_its_host_path` | guard-proving | a button inside an open shadow root came back without a path to it |
| `test_a_long_label_is_returned_whole` | guard-proving | a destructive phrase after character 120 was cut off before classification |
| `test_every_candidate_carries_a_selector_to_click` | guard-proving | the marker and selector |
| `test_a_legitimate_declared_mime_is_not_a_contradiction` | guard-proving | an Office type over zip bytes was refused because the suffix test never matched |
| `test_a_declared_mime_that_contradicts_the_bytes_is_refused` | guard-proving | declared_mime was accepted and ignored |
| `test_a_zip_bomb_named_docx_is_inspected_by_its_bytes` | guard-proving | a .docx was not opened as a zip, so the bomb check never ran |
| `test_an_upload_is_sniffed_not_just_named` | guard-proving | an upload was judged by its name only |
| `test_an_uppercase_env_and_a_public_key_are_both_refused` | guard-proving | the denylist was case-sensitive and matched id_rsa literally |
| `test_a_broken_symlink_target_is_refused` | contract pin | the old realpath check refused it too; this keeps the refusal |
| `test_a_predictable_part_file_cannot_redirect_the_write` | guard-proving | the temp file name was target + .part, so a symlink there was followed |
| `test_a_refused_download_removes_the_browsers_temp_file` | guard-proving | a refused download left Playwright's temp file behind |
| `test_a_single_lam_prefix_is_matched` | guard-proving | لحجز and لتوقيع were not matched |
| `test_an_svg_without_a_script_tag_is_still_refused` | guard-proving | an SVG was refused only when it carried a script tag |
| `test_the_byte_budget_counts_bytes_not_characters` | guard-proving | the budget counted characters, so Arabic cost half its real size |
| `test_the_next_fields_are_redacted` | guard-proving | next_href and next_text went out unredacted |
| `test_the_walk_keeps_the_risk_of_the_read_it_did` | guard-proving | the walk returned a hardcoded SAFE instead of the read's risk |
| `test_a_next_selector_that_is_too_long_is_refused` | guard-proving | a long next selector was truncated, naming a different element |
| `test_the_rule_agrees_with_measured_backtracking` | guard-proving | fails on fb10af5: the old rule allowed ([ab]+\B)+ (0.042 s here) and the escape atoms; it also fails when the escape-atom guard is dropped, which the version written at 8d3ff01 could not see |
| `test_the_escape_families_are_refused` | guard-proving | hex, unicode, octal, named, boundary and control escapes were read as plain literals, and named groups were read as flags |
| `test_the_strict_rule_refuses_the_ten_families` | guard-proving | the tail heuristic allowed ([\w]+)+, ([a\w]+b)+, ([^x]+a)+, (a+\|b)+, (a+b?a)+, (a+.)+, (a+[ab])+, (a+(a))+, (?i)(a+A)+ and (\w+é)+ |
| `test_the_nested_quantifier_suite` | guard-proving | the old regex missed ((a+))+ , ((?:a+))+ and (((a+)))+ ; the function is new |
| `test_an_alternation_quantifier_is_refused_as_redos` | guard-proving | (a\|aa)+ passed the old guard |
| `test_a_ttl_that_is_not_a_number_is_refused` | guard-proving | ttl_s accepted a bool, a NaN and a negative |
| `test_the_breaker_refuses_numbers_it_cannot_use` | guard-proving | the breaker took its numbers from config unvalidated |
| `test_a_chunked_digest_matches_the_whole_file_digest` | contract pin | the chunked digest equals sha256 of the whole file |
| `test_the_download_digest_is_the_file_digest` | contract pin | the receipt's sha256 is the file's own digest |
| `test_two_downloads_in_the_same_second_get_different_paths` | guard-proving | two files in one second landed on one path before the timestamp gained a random suffix |
| `test_a_mz_file_named_pdf_is_refused` | guard-proving | fails with the magic-byte branch disabled |
| `test_a_shell_script_named_csv_is_refused` | guard-proving | fails with the magic-byte branch disabled |
| `test_a_downloads_declared_type_reaches_the_check` | guard-proving | the driver never passed the server's Content-Type |
| `test_a_mixed_case_content_type_header_is_read` | contract pin | sends Content-Type: image/png over CSV bytes and requires a refusal, so a driver that ignored the header fails |
| `test_a_text_file_declared_plain_is_not_refused` | guard-proving | text/plain over octet-stream bytes was refused before the matrix fix |
| `test_a_matching_declared_type_is_not_refused` | contract pin | a matching type still installs, so the plumbing refuses nothing by default |
| `test_a_long_comment_before_the_tag_is_still_seen` | guard-proving | sniff() sliced its own sample to 512 bytes |
| `test_an_svg_with_script_named_png_is_refused` | guard-proving | the SVG-with-script rule |
| `test_an_oversized_download_leaves_nothing_behind` | guard-proving | the destination stays empty |
| `test_a_zip_bomb_is_refused` | guard-proving | ratio and total size |
| `test_a_zip_slip_entry_is_refused` | guard-proving | .. in an entry path |
| `test_a_hostile_file_name_is_made_safe` | guard-proving | RLO, CON.txt, traversal, null byte, trailing dot, dotfile |
| `test_a_symlinked_destination_is_refused` | guard-proving | install() refuses a symlinked directory |
| `test_a_dangerous_suggested_name_is_made_safe` | guard-proving | a suggested name carrying a path or a dangerous extension is refused or rewritten |
| `test_a_dot_only_name_lands_on_a_real_file` | contract pin | a name of dots only cannot produce an empty filename |
| `test_legitimate_declared_types_are_accepted` | guard-proving | text/plain, text/csv, application/json, text/markdown and image/webp were refused as contradictions |
| `test_office_types_with_zip_bytes_are_accepted` | contract pin | the three OpenXML types over zip bytes still install |
| `test_a_server_that_names_an_executable_type_is_refused` | guard-proving | x-msdownload, x-executable and text/x-shellscript over unknown bytes were accepted |
| `test_a_webp_named_file_with_wrong_bytes_is_refused` | guard-proving | the extension check covered png, jpg and gif but not webp |
| `test_a_mach_binary_claim_over_unknown_bytes_is_refused` | guard-proving | x-mach-binary was missing from the types a server may not claim over unknown bytes |
| `test_a_fake_webp_is_refused` | guard-proving | a RIFF container that is not WebP passed as image/webp |
| `test_a_sniffable_type_over_unknown_bytes_is_refused` | contract pin | a sniffable type claimed over unknown bytes is still refused |
| `test_arabic_attached_prefixes_are_destructive` | guard-proving | fails on 4a0e019 with None != 'book_ar' : للحجز |
| `test_a_prefixed_short_root_still_does_not_fire` | contract pin | ورد and برد were already clean and stay clean |

## 4C-2.8 - the fourth review

Four commits: three closed the five critical findings and the medium notes, and the fourth put the report's own commit table right.

| Commit | What it closed |
| --- | --- |
| `f84552a` | hrefRefused computed before nextHref (every real next link lost its selector), declared_mime refusing legitimate files, the light-DOM depth cap at 8, the retry reading the dead page handle, the Arabic negation losing لا |
| `18d465f` | the server's Content-Type captured through a response listener and passed to check_download |
| `0374d80` | the document: the commit table, the numbers, the Arabic patterns as code points |
| `da4c1fa` | the commit table's own last row |

Measured on the commit before each fix: `test_a_good_next_link_keeps_its_selector` failed with a null selector, `test_a_legitimate_declared_mime_is_not_a_contradiction` with a refusal of a real .docx, `test_the_retry_after_a_stale_map_uses_the_new_page` with the second page never read, `test_an_arabic_negation_and_a_settings_button_survive` with لا موافق read as accept, and `test_a_downloads_declared_type_reaches_the_check` with the declared type never reaching the check.

## 4C-2.9 - the closeout pass

| Commit | What it closed |
| --- | --- |
| `0a60af8` | declared_mime as a matrix rather than a suffix test; a linear scanner in place of the nested-quantifier regex; text() reporting structural truncation instead of setting an attribute nothing read; the sov-next-host markers cleared between calls; don't and don’t; the url template refusing a stray brace and another host; a re-observe onto another host refused |
| `b93001e` | the regression tests: the MIME matrix, the ReDoS suite, mode=url, the cross-host re-observe, the deep-DOM truncation, host marker reuse, both apostrophes |

Measured on `da4c1fa`, with the exact failures: the legitimate-type matrix raised `TransferRefused: the server declared text/csv and the bytes are application/octet-stream`; the mixed-case header and the plain text file raised the same refusal; the nested-quantifier suite could not import `_has_nested_quantifier`, and the old regex returned False for `((a+))+`, `((?:a+))+` and `(((a+)))+`; the url template accepted a stray brace and ran to max_pages; the cross-host re-observe read the new host; the deep DOM returned truncated false; the second extraction handed host B the marker host A still carried; `don.t` matched `donxt`, so a near miss was treated as a negation. Two of the new tests pass on `da4c1fa` and are labelled contract pins: the Office types over zip bytes, and a sniffable type over unknown bytes.

## 4C-2.10 - the fifth review

| Commit | What it closed |
| --- | --- |
| `68932f3` | the nested-quantifier scanner: `{m,n}` consumed as a block, `?` as a quantifier, and the trailing-literal rule replaced by an atom-versus-literal comparison; the marker cleanup merged into one pass that does not spend the record budget; the shadow hop past the depth budget now reports truncation; x-msdownload, x-executable, x-shellscript and webp added to the sniffable types, with a real RIFF/WEBP signature |
| `8210026` | the report: `TestDeclaredMimeMatrix` in the master table, the commit sentence, the 4C-2.8 text, and a verifier that matches table rows against the repository's test names |
| `58a1826` | the commit count in the prose, derived from the table and checked |

Measured on `2c03ab9`: the seven patterns `(a{1,5})+`, `(a{2,})+`, `((a){2,})+`, `(a+?)+`, `((a+)?)+`, `(a+a?)+` and `(a+a)+` each failed with `AssertionError: False is not true`; the executable-type test failed on three subtests; the fake-WebP test failed. The mixed-case header, the re-observe and the repeated-extraction tests pass there and are labelled contract pins.

## 4C-2.11 - the sixth review

| Commit | What it closed |
| --- | --- |
| `fb10af5` | the nested-quantifier heuristic replaced by the strict rule: a repeated group is refused when its body holds a variable quantifier, an alternation or a flag, with one exception for a single quantified atom followed by one explicit literal it cannot match; `.webp` in the extension check; `application/x-mach-binary` in the sniffable types; the origin helpers, exact origin for a re-observe and host-plus-port with an http to https upgrade for pagination |
| `1be8b40` | this document: the 4C-2.10 section and the corrected mixed-case row |

Measured on `58a1826`: all ten families `([\w]+)+`, `([a\w]+b)+`, `([^x]+a)+`, `(a+|b)+`, `(a+b?a)+`, `(a+.)+`, `(a+[ab])+`, `(a+(a))+`, `(?i)(a+A)+` and `(\w+é)+` failed with `AssertionError: False is not true`, and the origin helper did not exist at all.

## 4C-2.12 - the seventh review

| Commit | What it closed |
| --- | --- |
| `c455f8f` | the re-observe guard reads `initial_url` instead of the live page, so a page that navigates in place cannot pass it; the strict exception is a closed whitelist that rejects hex, unicode, octal, named, boundary and control escapes and every backreference; class escapes and ranges are decoded; `_effective_port` refuses a URL that is not a web origin; a named group is no longer read as a flag; the dead `_QUANTIFIERS` and `last_atom` are gone; the property test and the mutation check |

Measured on `fb10af5`: `(a+\x61)+`, `(a+\u0061)+`, `(a+\141)+`, `(a+\N{LATIN SMALL LETTER A})+`, `(a+\B)+`, `(0+\B)+`, `([\x61]+a)+`, `([\u0061]+a)+`, `([a-\x7a]+b)+`, `([A-\]]+])+`, `(\t+<TAB>)+` and `([\t]+<TAB>)+` all passed; the re-observe test only covered the fresh-page shape, which is how the in-place regression hid.

The property test times generated `(<atom>+<suffix>)+$` patterns against a failing subject and requires the rule to refuse everything that crosses 20 ms. It found two shapes the case list does not name, `(\w+\B)+` and `([ab]+\B)+`, and the rule refuses both. The mutation check breaks twelve guards in a scratch copy of the repository and requires the named test to fail for each; it runs inside the verifier, so a document cannot be written while a guard is unproven. It covers twelve of the guard-proving rows, not all of them, and the rest are proven by their own measurement recorded above rather than by mutation.

## 4C-2.13 - the eighth review

| Commit | What it closed |
| --- | --- |
| `a8e17f5` | an escape atom that is neither punctuation nor a standard class is refused outright, which closes `\t`, `\n`, `\r`, `\f`, `\v`, `\a`, `\0` and the backreferences `\1` to `\9` in one place; the property test covers those atoms and a subject that can backtrack; the dead class-escape decoding is deleted, because the refusal comes from the class short-circuit, not from decoding; `_effective_port` is read inside the try in both helpers, so a malformed port answers False instead of raising |

Measured on `aecfc09`: `(\t+<TAB>)+`, `(\n+<NL>)+`, `(\0+<NUL>)+`, `(a)(\1+a)+` and `(\w)(\1+a)+` all passed, five subtests of `test_the_escape_families_are_refused`. The case that was meant to catch this was written without an `r` prefix, so both escapes became real characters: the test did run, but as `(<TAB>+<TAB>)+` rather than as `(\t+\t)+`, so the escape form itself was never exercised; that is fixed. Measured on `fb10af5`, `test_the_rule_agrees_with_measured_backtracking` fails, so it is guard-proving and no longer labelled a contract pin. Its threshold is 20 ms in the code and now in this document too.

A note on copying text out of this PDF: the monospace face carries no ToUnicode mapping for a few glyphs, so a copied `|` can arrive as `l` and a copied `1` as `l`, while the rendered page shows the right character. The Markdown is the reference for copying.

## 4C-2.14 - the ninth review

| Commit | What it closed |
| --- | --- |
| `3fed95f` | the property test's subject comes from each pattern's own alphabet, so a tab, NUL or digit pattern can actually backtrack; the subject length follows how many characters one repetition consumes; `\r`, `\f`, `\v`, `\a` and a NUL suffix are covered and `\d` gets a digit subject; a backreference template is measured; the escape-atom guard is proven by mutation, not by the named case list; two pins for a malformed port and for a downgrade in a `url_template`; the `In that case` sentence in `_declared_conflict` now follows the sentence it refers to. The second comment above `close()` was already correct; the first one is fixed in the cleanup commit |

The finding was real and the report was wrong about it. At `8d3ff01` the property test still timed every generated pattern against `"a" * 20 + "!"`, so a pattern built on `\t`, `\0` or `\d` failed on its first character, never backtracked, and measured microseconds. Measured here: with the escape-atom guard replaced by `if False:`, the old test passes in 0.296 s, which is the worst outcome - a guard counted as covered by a test that cannot see it. The claim in the 4C-2.13 section that the property test covered "a subject that can backtrack" was true only for the families built on `a`.

What the property test measures now, and how the subject is chosen: one repetition of `(<atom>+<suffix>)+` consumes one character when the suffix is empty and at least two otherwise, so the empty-suffix forms are timed on twenty characters and the rest on thirty. That is the addendum's arithmetic, and it is why the twenty-character subject could not trip: `(\t+<TAB>)+$` needs two tabs per repetition, so twenty characters give 4,181 complete splits, not a million. Patterns are written here with the suffix as the real character - `\t` is an escape, `<TAB>` is a tab - because that is what the test builds, and it has to: a trailing escape such as `\t` is refused by the escape whitelist before the escape-atom guard is reached, so only a literal trailing tab exercises the guard. Measured on this machine, one run each, at thirty characters: `(\t+<TAB>)+$` 0.093 s, `(\n+<NL>)+$` 0.096 s, `(\r+<CR>)+$` 0.094 s, `(\f+<FF>)+$` 0.090 s, `(\v+<VT>)+$` 0.095 s, `(\a+<BEL>)+$` 0.102 s, `(\0+<NUL>)+$` 0.105 s and `(a)(\1+a)+$` 0.138 s; at twenty characters `(\t+)+$` 0.047 s, `(a+)+$` 0.048 s, `([ab]+\B)+$` 0.042 s and `(\w+\B)+$` 0.047 s. Every one is more than twice the 20 ms budget.

The mutation is the proof the review asked for. `verify_mutations.py` gained a twelfth entry that replaces the escape-atom guard with `if False:` in a scratch copy and runs `test_the_rule_agrees_with_measured_backtracking` alone - not `test_the_escape_families_are_refused`, which is the named case list. With the guard dropped, the property test fails and names exactly eight patterns as "measured slow and were allowed": `(\t+<TAB>)+$`, `(\n+<NL>)+$`, `(\r+<CR>)+$`, `(\f+<FF>)+$`, `(\v+<VT>)+$`, `(\a+<BEL>)+$`, `(\0+<NUL>)+$` and `(a)(\1+a)+$`. So the escape atoms are covered by the property, and the case list is no longer the only thing between a broken guard and a green suite. The mutation check runs inside the verifier, so this document could not be written if the property test had not caught it.

Two pins, and why they are pins rather than guards. The review asked for a test of a malformed or out-of-range port on `_same_origin` and `_same_host_or_upgrade`, and for a downgrade carried through `extract_records_paginated` rather than through the helper directly. Both were added, and both pass against `8d3ff01`'s `operator.py` unchanged, because `_effective_port` is read inside the try since `a8e17f5` and the walk already consults the origin check on a `url_template`. They are labelled contract pins because that is what they are: no guard was broken when they were written, and calling them guard-proving would be the same mistake this section is about.

Three text defects from the review, closed. The `close()` comment and the `_has_nested_quantifier` docstring said "exactly one explicit literal" where the code allows one quantified atom plus plain literals and punctuation escapes; both now say that, and the docstring names `(\(a+\))+` as the safe example it is. The `_declared_conflict` docstring in `transfers.py` had the `In that case` sentence before the WebP sentence it refers to; the order is fixed. And `([\t]+<TAB>)+` is back in `test_the_escape_families_are_refused` alongside the five cases that replaced it.

At `3fed95f`, the suite stood at 759 tests: 749 passed, 10 skipped for the missing Chromium, and 61 JavaScript tests. The mutation check runs twelve guards.

A cleanup commit, `0c7d3cc`, changes no behaviour. The first comment above `close()` now says what the second comment and the docstring say - one quantified atom, every other item a plain literal or a punctuation escape, with a trailing literal the atom cannot match - and the docstring no longer says "explicit literal". The property test's suffixes are the real control characters, because a trailing escape is refused by the escape whitelist before the escape-atom guard is reached; that also restored `\b` and `\B`, so the `([ab]+\B)+` claim in the row above is measured again at 0.042 s, and CR, FF, VT and BEL joined the set, which brings the mutation's catch to eight patterns. The comment on the tab assertion now says that the assertion also passes for `(\t+)+`, which is refused before the guard, so mutation 12 is what proves the two-character case. And the split count is the real 4,181.

At `0c7d3cc`, the suite stood at 759 tests: 749 passed, 10 skipped, 61 JavaScript.

## Deferred to 4C-3, with their exact scope

1. **The download byte limit is post-hoc.** Playwright hands over a finished file, so `max_bytes` bounds what is kept, not what is transferred. A true streaming cap needs the driver to read the response body; the module's docstring says so.
2. **The site-memory wiring.** `SiteMemory` is built and tested, but the pagination walk and the session handshake do not consult it yet.
3. **An opt-in extension allowlist.** `allowed_extensions` exists and is tested; no caller passes one yet, so the default is the denylist plus the magic check.
4. **Redirect chains and declared_mime.** The driver matches the download URL exactly; a download that follows a redirect is matched on its final URL, and a Content-Type carried only by an intermediate response is not seen. Stated here rather than pretended away.

`mode="scroll"` and `mode="url"` are both tested now and are not on this list.

