"""Phase 4C-2 preview: the in-page JavaScript, executed for real in Node.

The first attempt at these fixes was "proven" by asserting on the text of the
JavaScript, which proves nothing: a snippet can contain the right words and still
do the wrong thing. The tests here take the exact snippet out of the module, hand
it to Node, and check what it returns. The DOM comes from jsdom where layout is
not needed, and from small purpose-built stubs where it is (``elementFromPoint``
and iframe geometry have no meaning without a layout engine).

Skip conditions are honest and narrow: no Node, no run; no jsdom, no DOM-based
run. The stub-based tests need only Node.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.browser.operator import FOCUS_JS, HIT_TEST_JS  # noqa: E402
from core.browser.consent import build_consent_js  # noqa: E402
from core.browser.extract import build_extract_js  # noqa: E402
from core.browser.som import SOM_JS_DEFS  # noqa: E402

NODE = shutil.which("node")


def jsdom_home() -> Optional[str]:
    """A directory whose node_modules holds jsdom, or None."""
    for candidate in (os.environ.get("JSDOM_HOME"), "/tmp/jsh", str(PROJECT_ROOT)):
        if candidate and (Path(candidate) / "node_modules" / "jsdom").is_dir():
            return candidate
    return None


JSDOM_HOME = jsdom_home()


def run_node(harness: str, snippet: str, spec: Dict[str, Any]) -> Dict[str, Any]:
    """Run one harness in Node against one snippet, and return its JSON answer."""
    if NODE is None:
        raise unittest.SkipTest("node is not installed")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "harness.js").write_text(harness, encoding="utf-8")
        (root / "snippet.js").write_text(snippet, encoding="utf-8")
        (root / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
        env = dict(os.environ)
        if JSDOM_HOME:
            env["JSDOM_HOME"] = JSDOM_HOME
        env["NODE_PATH"] = os.pathsep.join(
            filter(None, [str(Path(JSDOM_HOME) / "node_modules") if JSDOM_HOME else "", env.get("NODE_PATH", "")])
        )
        # encoding="utf-8": text=True alone decodes with the system default, which
        # on Windows is cp1252, so the first Arabic page in a fixture raised
        # UnicodeDecodeError before the test could look at the result.
        proc = subprocess.run(
            [NODE, str(root / "harness.js"), str(root / "snippet.js"), str(root / "spec.json")],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=120, cwd=tmp, env=env,
        )
    if proc.returncode != 0:
        raise AssertionError(f"node failed: {(proc.stderr or proc.stdout)[-1500:]}")
    out = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""
    if out.startswith("SKIP:"):
        raise unittest.SkipTest(out[5:].strip())
    return json.loads(out)


# ---------------------------------------------------------------------------
# The hash: deepText and deepCount, against a real DOM
# ---------------------------------------------------------------------------
HASH_HARNESS = r"""
const fs = require('fs');
const path = require('path');
let jsdom = null;
const bases = [process.env.JSDOM_HOME, process.cwd()].filter(Boolean);
for (const base of bases) {
  try { jsdom = require(path.join(base, 'node_modules', 'jsdom')); break; } catch (err) { /* next */ }
}
if (!jsdom) { try { jsdom = require('jsdom'); } catch (err) { console.log('SKIP:jsdom is not installed'); process.exit(0); } }
const { JSDOM } = jsdom;
const defs = fs.readFileSync(process.argv[2], 'utf8');
const spec = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const dom = new JSDOM(spec.html, {runScripts: 'dangerously'});
global.window = dom.window;
global.document = dom.window.document;
const version = eval(defs);
const before = window.__sovereignSoM.domHash();
const mutation = spec.mutate || {};
if (mutation.kind === 'text') {
  document.querySelector(mutation.selector).textContent = mutation.value;
} else if (mutation.kind === 'shadowText') {
  document.querySelector(mutation.host).shadowRoot.querySelector(mutation.selector).textContent = mutation.value;
} else if (mutation.kind === 'badge') {
  const badge = document.createElement('div');
  badge.className = '__sovereign-som-badge';
  badge.textContent = '7';
  document.body.appendChild(badge);
}
const after = window.__sovereignSoM.domHash();
console.log(JSON.stringify({version: version, before: before, after: after}));
"""


def deep_document(depth: int, leaf_text: str) -> str:
    """A page whose only text sits inside ``depth`` nested divs."""
    inner = f'<span id="leaf">{leaf_text}</span>'
    for level in range(depth):
        inner = f'<div class="level-{level}">{inner}</div>'
    return f"<!doctype html><html><body>{inner}</body></html>"


@unittest.skipUnless(NODE, "node is not installed")
class TestShadowDomHashExecutes(unittest.TestCase):
    def hash_document(self, html: str, mutate: Dict[str, Any]) -> Dict[str, Any]:
        return run_node(HASH_HARNESS, SOM_JS_DEFS, {"html": html, "mutate": mutate})

    def test_text_deep_in_the_light_dom_is_hashed(self):
        # The depth guard counts shadow hops, not ordinary children. Twelve nested
        # divs used to be past the cap, so the leaf text was never in the string.
        result = self.hash_document(deep_document(12, "DEEP-TEXT"), {"kind": "text", "selector": "#leaf", "value": "DEEP-TEXT-CHANGED"})
        self.assertEqual(result["version"], 2)
        self.assertNotEqual(result["before"], result["after"])

    def test_a_change_inside_an_open_shadow_root_moves_the_hash(self):
        html = (
            "<!doctype html><html><body><div id='host'></div>"
            "<script>document.getElementById('host').attachShadow({mode:'open'})"
            ".innerHTML = \"<span id='inner'>SHADOW-A</span>\";</script></body></html>"
        )
        result = self.hash_document(
            html, {"kind": "shadowText", "host": "#host", "selector": "#inner", "value": "SHADOW-B"}
        )
        self.assertNotEqual(result["before"], result["after"])

    def test_the_hash_is_stable_before_and_after_a_badge(self):
        html = "<!doctype html><html><body><button id='b'>Pay now</button></body></html>"
        result = self.hash_document(html, {"kind": "badge"})
        self.assertEqual(result["before"], result["after"])

    def test_a_deep_tree_with_shadow_badges_masks_and_a_secret(self):
        # Everything the reviewer asked for in one page: twelve levels of light
        # DOM, an open shadow root, a badge, a mask and a filled password field.
        inner = "<span id='leaf'>DEEP</span>"
        for level in range(12):
            inner = f"<div class='level-{level}'>{inner}</div>"
        html = (
            "<!doctype html><html><body>"
            + inner
            + "<div id='host'></div>"
            + "<input id='pw' type='password' value='hunter2-secret'>"
            + "<div class='__sovereign-som-badge'>7</div>"
            + "<div class='__sovereign-som-mask' style='position:fixed'></div>"
            + "<script>document.getElementById('host').attachShadow({mode:'open'})"
            + ".innerHTML = \"<span id='inner'>SHADOW</span>\";</script>"
            + "</body></html>"
        )
        first = self.hash_document(html, {"kind": "text", "selector": "#leaf", "value": "DEEP-CHANGED"})
        self.assertNotEqual(first["before"], first["after"], "text twelve levels down has to be hashed")
        second = self.hash_document(
            html, {"kind": "shadowText", "host": "#host", "selector": "#inner", "value": "SHADOW-CHANGED"}
        )
        self.assertNotEqual(second["before"], second["after"], "shadow text has to be hashed")
        # The answer here is hashes only, so asserting the secret is absent from
        # it proved nothing. What "the value is never hashed" means is that the
        # same page with a different password value digests identically.
        other = self.hash_document(html.replace("hunter2-secret", "another-secret"), {"kind": "none"})
        self.assertEqual(
            second["before"], other["before"], "a filled value must not change the digest"
        )
        self.assertEqual(first["before"], second["before"], "the digest is stable across runs")


# ---------------------------------------------------------------------------
# The hit test: nesting, arithmetic, fail-closed, and the value leak
# ---------------------------------------------------------------------------
HIT_HARNESS = r"""
const fs = require('fs');
const spec = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const snippet = fs.readFileSync(process.argv[2], 'utf8');
const seen = [];
function element(leaf) {
  const node = {
    tagName: leaf.tag || 'div',
    value: leaf.value === undefined ? '' : leaf.value,
    form: leaf.formTag ? {tagName: 'FORM'} : undefined,
    innerText: leaf.text || '',
    textContent: leaf.text || '',
    getAttribute: (name) => (leaf.attrs || {})[name] || '',
    rect: leaf.rect || {left: 0, top: 0, width: 400, height: 300},
    closest: (selector) => (selector === 'form' && leaf.inForm ? {tagName: 'FORM'} : null),
    getRootNode: () => document,
    shadowRoot: null,
    contentDocument: null
  };
  node.getBoundingClientRect = () => node.rect;
  if (leaf.shadowThrows) {
    node.shadowRoot = {elementFromPoint: () => { throw new Error('shadow detached'); }};
  }
  if (leaf.shadowHit) {
    const inner = element(leaf.shadowHit);
    node.shadowRoot = {elementFromPoint: (x, y) => (inside(x, y, node.rect) ? inner : null)};
  }
  return node;
}
function inside(x, y, rect) {
  const r = rect || {left: 0, top: 0, width: 400, height: 300};
  return x >= r.left && y >= r.top && x <= r.left + r.width && y <= r.top + r.height;
}
function frame(level) {
  const rect = level.rect || {left: 0, top: 0};
  const node = element({tag: 'iframe', rect: {left: rect.left, top: rect.top, width: 400, height: 300}});
  if (level.crossOrigin) {
    Object.defineProperty(node, 'contentDocument', {get() { throw new Error('cross-origin'); }});
    return node;
  }
  const child = level.child ? build(level.child) : element(level.leaf || {});
  node.contentDocument = {
    elementFromPoint: (x, y) => {
      seen.push([x, y]);
      return inside(x, y, {left: 0, top: 0, width: 400, height: 300}) ? child : null;
    }
  };
  return node;
}
function build(level) {
  if (level.kind === 'iframe') return frame(level);
  return element(level);
}
global.document = {
  body: element({}),
  elementFromPoint: (x, y) => {
    seen.push([x, y]);
    return inside(x, y, {left: 0, top: 0, width: 400, height: 300}) ? build(spec.top) : null;
  }
};
global.window = {__sovereignSoM: {selectorFor: () => '#resolved'}};
const result = eval(snippet.replace('%s', spec.x).replace('%s', spec.y));
console.log(JSON.stringify({result: result, seen: seen}));
"""


EXTRACT_HARNESS = r"""
const fs = require('fs');
const path = require('path');
let jsdom = null;
for (const base of [process.env.JSDOM_HOME, process.cwd()].filter(Boolean)) {
  try { jsdom = require(path.join(base, 'node_modules', 'jsdom')); break; } catch (err) { /* next */ }
}
if (!jsdom) { try { jsdom = require('jsdom'); } catch (err) { console.log('SKIP:jsdom is not installed'); process.exit(0); } }
const { JSDOM } = jsdom;
const spec = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const snippet = fs.readFileSync(process.argv[2], 'utf8');
const dom = new JSDOM(spec.html, {runScripts: 'dangerously', url: 'https://example.com/list'});
global.window = dom.window;
global.document = dom.window.document;
global.location = dom.window.location;
global.URL = dom.window.URL;
console.log(JSON.stringify({result: eval(snippet)}));
"""


EXTRACT_REPEAT_HARNESS = r"""
const fs = require('fs');
const path = require('path');
let jsdom = null;
for (const base of [process.env.JSDOM_HOME, process.cwd()].filter(Boolean)) {
  try { jsdom = require(path.join(base, 'node_modules', 'jsdom')); break; } catch (err) { /* next */ }
}
if (!jsdom) { try { jsdom = require('jsdom'); } catch (err) { console.log('SKIP:jsdom is not installed'); process.exit(0); } }
const { JSDOM } = jsdom;
const spec = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const snippet = fs.readFileSync(process.argv[2], 'utf8');
const dom = new JSDOM(spec.html, {runScripts: 'dangerously', url: 'https://example.com/list'});
global.window = dom.window;
global.document = dom.window.document;
global.location = dom.window.location;
global.URL = dom.window.URL;
const first = eval(snippet);
if (spec.mutate) { eval(spec.mutate); }
const second = eval(snippet);
const markers = Array.from(document.querySelectorAll('[data-sov-host]'))
  .map((el) => el.getAttribute('data-sov-host'));
const hostMarker = (id) => {
  const host = document.getElementById(id);
  return host ? (host.getAttribute('data-sov-host') || '') : '';
};
const cut = document.querySelectorAll('[data-sov-cut]').length;
console.log(JSON.stringify({result: {first, second, markers, cut,
  a: hostMarker('a'), b: hostMarker('b')}}));
"""


@unittest.skipUnless(NODE, "node is not installed")
class TestExtractExecutes(unittest.TestCase):
    """The extraction snippet, executed against a real DOM in jsdom."""

    SPEC = {
        "record_selector": ".card",
        "fields": [
            {"name": "title", "selector": ".t"},
            {"name": "link", "selector": "a.link", "attr": "href"},
        ],
        "next_selector": 'a[rel="next"]',
        "max_items": 50,
        "max_field_chars": 200,
        "max_nodes": 5000,
        "max_shadow_depth": 8,
    }

    def run_extract(self, html: str, spec: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        return run_node(EXTRACT_HARNESS, build_extract_js(spec or self.SPEC), {"html": html})["result"]

    def test_a_deep_dom_reports_truncation(self):
        # 135 levels is past the light-DOM budget, and the walk has to say so
        # rather than return a short record that looks complete.
        html = (
            "<!doctype html><html><body><div class='card'><span class='t'>"
            + "<div>" * 135 + "Deep" + "</div>" * 135
            + "</span></div></body></html>"
        )
        result = self.run_extract(html)
        self.assertTrue(result["truncated"])

    def test_repeated_extraction_does_not_reuse_a_host_marker(self):
        html = (
            "<!doctype html><html><body>"
            "<div class='card'><span class='t'>A</span></div>"
            "<div id='a'></div><div id='b'></div>"
            "<script>"
            "const mk = (id, label) => { const root = document.getElementById(id)"
            ".attachShadow({mode:'open'}); root.innerHTML = '<a rel=\"next\" href=\"/p2\">' "
            "+ label + '</a>'; };"
            "mk('a', 'One');"
            "</script></body></html>"
        )
        # A keeps its marker, its link goes away, and B gets a link: the second
        # call must not hand B the marker A is still carrying.
        mutate = (
            "document.getElementById('a').shadowRoot.innerHTML = '<span>gone</span>';"
            "document.getElementById('b').attachShadow({mode:'open'}).innerHTML = "
            "'<a rel=\"next\" href=\"/p3\">Two</a>';"
        )
        out = run_node(
            EXTRACT_REPEAT_HARNESS,
            build_extract_js(self.SPEC),
            {"html": html, "mutate": mutate},
        )["result"]
        markers = out["markers"]
        self.assertEqual(len(markers), len(set(markers)), markers)
        self.assertEqual(len(markers), 1, markers)
        # A lost its marker with its link; B carries the only one, and the path
        # the snippet returned points into B.
        self.assertEqual(out["a"], "", "A kept a stale marker")
        self.assertEqual(out["b"], markers[0])
        self.assertEqual(out["second"]["next_shadow_path"], [f'[data-sov-host="{markers[0]}"]'])
        self.assertEqual(out["cut"], 0, "no data-sov-cut attribute may be left behind")

    def test_a_record_inside_an_open_shadow_root_is_extracted(self):
        html = (
            "<!doctype html><html><body><div id='host'></div>"
            "<script>document.getElementById('host').attachShadow({mode:'open'}).innerHTML = "
            "'<div class=\"card\"><span class=\"t\">Shadow</span></div>';</script>"
            "</body></html>"
        )
        result = self.run_extract(html)
        self.assertEqual([r["title"] for r in result["records"]], ["Shadow"])

    def test_badges_and_masks_are_not_extracted(self):
        html = (
            "<!doctype html><html><body><div class='card'><span class='t'>Title</span>"
            "<span class='__sovereign-som-badge'>9</span>"
            "<span class='__sovereign-som-mask'>MASK</span></div></body></html>"
        )
        result = self.run_extract(html)
        self.assertEqual(result["records"][0]["title"], "Title")
        self.assertNotIn("9", json.dumps(result["records"]))
        self.assertNotIn("MASK", json.dumps(result["records"]))

    def test_a_text_entry_value_is_never_extracted(self):
        html = (
            "<!doctype html><html><body><div class='card'>"
            "<input id='pw' type='password' value='hunter2-secret'>"
            "<textarea id='note'>hunter2-note</textarea>"
            "<select id='pick'><option>hunter2-option</option></select>"
            "<div id='edit' contenteditable='true'>hunter2-typed</div>"
            "<span class='t'>Visible</span></div></body></html>"
        )
        spec = dict(self.SPEC)
        spec["fields"] = [
            {"name": "title", "selector": ".t"},
            {"name": "pw", "selector": "#pw"},
            {"name": "note", "selector": "#note"},
            {"name": "pick", "selector": "#pick"},
            {"name": "edit", "selector": "#edit"},
        ]
        result = self.run_extract(html, spec)
        dumped = json.dumps(result["records"])
        self.assertNotIn("hunter2", dumped)
        # A textarea's initial content is its value, so it is not a label either.
        self.assertEqual(result["records"][0]["title"], "Visible")

    def test_a_javascript_href_is_dropped(self):
        html = (
            "<!doctype html><html><body><div class='card'><span class='t'>A</span>"
            "<a class='link' href='javascript:alert(1)'>x</a></div>"
            "<div class='card'><span class='t'>B</span>"
            "<a class='link' href='/safe'>y</a></div></body></html>"
        )
        result = self.run_extract(html)
        self.assertIsNone(result["records"][0]["link"])
        # The href is normalized against the document's base URL now, because the
        # scheme check has to run on the parsed URL: a raw string check lets
        # "java\tscript:" through, since new URL strips the tab.
        self.assertEqual(result["records"][1]["link"], "https://example.com/safe")

    def test_a_record_inside_a_same_origin_iframe_is_extracted(self):
        # The walk only covered the top document and its shadow roots, so a
        # listing rendered in a frame produced nothing at all.
        html = (
            "<!doctype html><html><body><div class='card'><span class='t'>Top</span></div>"
            "<iframe id='frame'></iframe>"
            "<script>const f = document.getElementById('frame');"
            "const d = f.contentDocument; d.body.innerHTML = "
            "\"<div class='card'><span class='t'>InFrame</span></div>\";</script>"
            "</body></html>"
        )
        result = self.run_extract(html)
        titles = [r["title"] for r in result["records"]]
        self.assertIn("Top", titles)
        self.assertIn("InFrame", titles)

    def test_a_good_next_link_keeps_its_selector(self):
        # hrefRefused was computed before nextHref, so every real link lost its
        # selector and only the javascript: case passed.
        html = (
            "<!doctype html><html><body><div class='card'><span class='t'>A</span></div>"
            "<a rel='next' href='/page/2'>Next</a></body></html>"
        )
        result = self.run_extract(html)
        self.assertEqual(result["next_href"], "https://example.com/page/2")
        self.assertEqual(result["next_selector"], '[data-sov-next="1"]')

    def test_text_survives_a_deep_plain_dom(self):
        # A card twelve levels down is ordinary; a cap of 8 returned its text empty.
        html = (
            "<!doctype html><html><body><div class='card'>"
            + "<div>" * 12 + "<span class='t'>Deep</span>" + "</div>" * 12
            + "</div></body></html>"
        )
        result = self.run_extract(html)
        self.assertEqual([r["title"] for r in result["records"]], ["Deep"])

    def test_a_refused_href_does_not_leave_a_next_selector(self):
        # The href was refused but the selector came back anyway, so the walk
        # pressed the link and ran the javascript: it had just rejected.
        html = (
            "<!doctype html><html><body><div class='card'><span class='t'>A</span></div>"
            "<a rel='next' href='javascript:alert(1)'>Next</a></body></html>"
        )
        result = self.run_extract(html)
        self.assertIsNone(result["next_href"])
        self.assertIsNone(result["next_selector"])

    def test_two_shadow_hosts_get_different_markers(self):
        html = (
            "<!doctype html><html><body><div id='a'></div><div id='b'></div>"
            "<script>"
            "document.getElementById('a').attachShadow({mode:'open'}).innerHTML = "
            "'<div role=\"dialog\"><p>cookies</p><button>Accept all</button></div>';"
            "document.getElementById('b').attachShadow({mode:'open'}).innerHTML = "
            "'<div role=\"dialog\"><p>cookies</p><button>Reject all</button></div>';"
            "</script></body></html>"
        )
        from core.browser.consent import build_consent_js
        result = run_node(CONSENT_HARNESS, build_consent_js(), {"html": html})["result"]
        paths = [b["shadow_path"][0] for b in result["buttons"]]
        self.assertEqual(len(paths), 2)
        self.assertNotEqual(paths[0], paths[1], "two hosts at the same depth must not share a marker")

    def test_the_next_control_is_found_inside_a_shadow_root(self):
        html = (
            "<!doctype html><html><body><div class='card'><span class='t'>A</span></div>"
            "<div id='host'></div>"
            "<script>document.getElementById('host').attachShadow({mode:'open'}).innerHTML = "
            "'<a rel=\"next\" href=\"/page/2\">Next</a>';</script>"
            "</body></html>"
        )
        result = self.run_extract(html)
        self.assertEqual(result["next_href"], "https://example.com/page/2")

    def test_a_parent_selector_does_not_leak_a_text_entry_value(self):
        # The selector names the card, not the field. Reading textContent on the
        # card took the textarea's value, the select's options and the
        # contenteditable text along with the visible title.
        html = (
            "<!doctype html><html><body><div class='card'><div class='wrap'>"
            "<span class='t'>Visible</span>"
            "<textarea>hunter2-note</textarea>"
            "<select><option>hunter2-option</option></select>"
            "<div contenteditable='true'>hunter2-typed</div>"
            "<span class='__sovereign-som-badge'>9</span>"
            "<input type='password' value='hunter2-secret'>"
            "</div></div></body></html>"
        )
        spec = dict(self.SPEC)
        spec["fields"] = [{"name": "whole", "selector": ".wrap"}]
        result = self.run_extract(html, spec)
        dumped = json.dumps(result["records"])
        self.assertNotIn("hunter2", dumped)
        self.assertNotIn("9", result["records"][0]["whole"])
        self.assertIn("Visible", result["records"][0]["whole"])

    def test_a_bare_contenteditable_attribute_is_treated_as_editable(self):
        # <div contenteditable> and contenteditable="" are editable in real HTML;
        # the old test used contenteditable="true" and never hit this.
        for attribute in ("contenteditable", "contenteditable=''", "contenteditable='TRUE'"):
            html = (
                "<!doctype html><html><body><div class='card'>"
                f"<div id='editor' {attribute}>hunter2-typed</div>"
                "<span class='t'>Visible</span></div></body></html>"
            )
            spec = dict(self.SPEC)
            spec["fields"] = [{"name": "editor", "selector": "#editor"}]
            result = self.run_extract(html, spec)
            self.assertNotIn("hunter2", json.dumps(result["records"]), attribute)

    def test_a_tab_inside_a_javascript_scheme_is_refused(self):
        # A regex on the raw string passes this; the parsed URL is javascript:.
        html = (
            "<!doctype html><html><body><div class='card'><span class='t'>A</span>"
            "<a class='link' href='java\tscript:alert(1)'>x</a></div></body></html>"
        )
        result = self.run_extract(html)
        self.assertIsNone(result["records"][0]["link"])

    def test_the_node_cap_truncates_instead_of_hanging(self):
        cards = "".join(f"<div class='card'><span class='t'>T{i}</span></div>" for i in range(200))
        spec = dict(self.SPEC)
        spec["max_nodes"] = 25
        result = self.run_extract(f"<!doctype html><html><body>{cards}</body></html>", spec)
        self.assertTrue(result["truncated"])
        self.assertLess(len(result["records"]), 200)

    def test_the_next_link_is_resolved_and_its_text_returned(self):
        html = (
            "<!doctype html><html><body><div class='card'><span class='t'>A</span></div>"
            "<a rel='next' href='/page/2'>Next</a></body></html>"
        )
        result = self.run_extract(html)
        self.assertEqual(result["next_href"], "https://example.com/page/2")
        self.assertEqual(result["next_text"], "Next")

    def test_a_javascript_next_link_is_not_followed(self):
        html = (
            "<!doctype html><html><body><div class='card'><span class='t'>A</span></div>"
            "<a rel='next' href='javascript:steal()'>Next</a></body></html>"
        )
        result = self.run_extract(html)
        self.assertIsNone(result["next_href"])


CONSENT_HARNESS = r"""
const fs = require('fs');
const path = require('path');
let jsdom = null;
for (const base of [process.env.JSDOM_HOME, process.cwd()].filter(Boolean)) {
  try { jsdom = require(path.join(base, 'node_modules', 'jsdom')); break; } catch (err) { /* next */ }
}
if (!jsdom) { try { jsdom = require('jsdom'); } catch (err) { console.log('SKIP:jsdom is not installed'); process.exit(0); } }
const { JSDOM } = jsdom;
const spec = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const snippet = fs.readFileSync(process.argv[2], 'utf8');
const dom = new JSDOM(spec.html, {runScripts: 'dangerously', url: 'https://example.com/'});
global.window = dom.window;
global.document = dom.window.document;
console.log(JSON.stringify({result: eval(snippet)}));
"""


@unittest.skipUnless(NODE, "node is not installed")
class TestConsentExecutes(unittest.TestCase):
    """The cookie-banner detector, executed against a real DOM in jsdom."""

    def detect(self, html: str) -> Dict[str, Any]:
        return run_node(CONSENT_HARNESS, build_consent_js(), {"html": html})["result"]

    def test_a_banner_is_found_and_reject_sorts_first(self):
        html = (
            "<!doctype html><html><body><div role='dialog' aria-label='Cookie consent'>"
            "<p>We use cookies</p><button>Accept all</button><button>Reject all</button>"
            "<button>Manage preferences</button></div></body></html>"
        )
        result = self.detect(html)
        self.assertTrue(result["found"])
        self.assertEqual(result["buttons"][0]["kind"], "reject")
        self.assertIn("accept", [b["kind"] for b in result["buttons"]])

    def test_a_banner_inside_an_open_shadow_root_is_found_in_arabic(self):
        html = (
            "<!doctype html><html><body><div id='host'></div>"
            "<script>document.getElementById('host').attachShadow({mode:'open'}).innerHTML = "
            "'<div role=\"dialog\"><p>ملفات تعريف الارتباط</p>"
            "<button>قبول الكل</button><button>رفض الكل</button></div>';</script>"
            "</body></html>"
        )
        result = self.detect(html)
        self.assertTrue(result["found"])
        self.assertEqual(result["buttons"][0]["kind"], "reject")
        self.assertTrue(result["buttons"][0]["in_shadow"])

    def test_a_banner_whose_surface_is_the_shadow_host_is_found(self):
        # The surface is the host element and the buttons are inside its shadow
        # root, which is how a custom-element banner is built. The climb out of the
        # root used parentElement only, so it stopped inside the shadow tree and
        # never reached the host that carries the class.
        html = (
            "<!doctype html><html><body>"
            "<div id='banner' class='cookie-consent' role='dialog'></div>"
            "<script>document.getElementById('banner').attachShadow({mode:'open'}).innerHTML = "
            "'<p>ملفات تعريف الارتباط</p><button>موافق</button><button>رفض</button>';</script>"
            "</body></html>"
        )
        result = self.detect(html)
        self.assertTrue(result["found"], result)
        self.assertEqual(result["buttons"][0]["kind"], "reject")
        self.assertTrue(result["buttons"][0]["in_shadow"])

    def test_a_button_outside_a_consent_surface_is_not_a_candidate(self):
        html = (
            "<!doctype html><html><body><div><button>Accept all</button></div>"
            "<div role='dialog'><p>Cookies</p><button>Reject all</button></div></body></html>"
        )
        result = self.detect(html)
        self.assertTrue(result["found"])
        self.assertEqual([b["kind"] for b in result["buttons"]], ["reject"])

    def test_a_destructive_button_in_a_fake_banner_is_not_a_consent_choice(self):
        html = (
            "<!doctype html><html><body><div role='dialog'><p>We use cookies</p>"
            "<button>Delete account</button><button>Reject all</button></div></body></html>"
        )
        result = self.detect(html)
        labels = [b["label"] for b in result["buttons"]]
        self.assertNotIn("delete account", labels)
        self.assertEqual(result["buttons"][0]["kind"], "reject")

    def test_a_negated_choice_is_not_a_choice(self):
        # indexOf matched "موافق" inside "غير موافق" and "agree" inside "disagree".
        html = (
            "<!doctype html><html><body><div role='dialog'><p>cookies</p>"
            "<button>غير موافق</button><button>disagree</button>"
            "<button>acceptable use</button></div></body></html>"
        )
        result = self.detect(html)
        self.assertFalse(result["found"], result["buttons"])

    def test_both_apostrophes_negate_and_a_near_miss_does_not(self):
        for label in ("don't accept", "don\u2019t accept"):
            with self.subTest(label=label):
                html = (
                    "<!doctype html><html><body><div role='dialog'><p>cookies</p>"
                    f"<button>{label}</button><button>Reject all</button></div></body></html>"
                )
                kinds = {b["label"]: b["kind"] for b in self.detect(html)["buttons"]}
                self.assertNotIn(label, kinds, "a negated button is not a candidate at all")
        html = (
            "<!doctype html><html><body><div role='dialog'><p>cookies</p>"
            "<button>donxt accept</button><button>Reject all</button></div></body></html>"
        )
        kinds = {b["label"]: b["kind"] for b in self.detect(html)["buttons"]}
        self.assertEqual(kinds.get("donxt accept"), "accept", "donxt is not a negation")

    def test_an_arabic_negation_and_a_settings_button_survive(self):
        # The negation pattern lost لا and had no left boundary, so "لا موافق" read
        # as accept and "تغيير الإعدادات" was swallowed as a negation of غير.
        html = (
            "<!doctype html><html><body><div role='dialog'><p>cookies</p>"
            "<button>لا موافق</button><button>تغيير الإعدادات</button>"
            "<button>رفض الكل</button></div></body></html>"
        )
        result = self.detect(html)
        kinds = {b["label"]: b["kind"] for b in result["buttons"]}
        self.assertNotEqual(kinds.get("لا موافق"), "accept")
        self.assertIn("تغيير الإعدادات", kinds, "a settings button must not vanish")
        self.assertIn("reject", kinds.values())

    def test_an_english_negation_is_not_a_choice(self):
        html = (
            "<!doctype html><html><body><div role='dialog'><p>cookies</p>"
            "<button>Do not accept</button><button>don't reject</button>"
            "</div></body></html>"
        )
        result = self.detect(html)
        self.assertFalse(result["found"], result["buttons"])

    def test_a_page_header_is_not_a_consent_surface(self):
        # role="banner" is the normal header on most sites, and role="region" is
        # any labelled section.
        html = (
            "<!doctype html><html><body><div role='banner'>"
            "<button>Accept all</button></div>"
            "<div role='region' aria-label='offers'><button>Reject all</button></div>"
            "</body></html>"
        )
        result = self.detect(html)
        self.assertFalse(result["found"], result["buttons"])

    def test_a_shadow_button_comes_back_with_its_host_path(self):
        html = (
            "<!doctype html><html><body><div id='host'></div>"
            "<script>document.getElementById('host').attachShadow({mode:'open'}).innerHTML = "
            "'<div role=\"dialog\"><p>cookies</p><button>Reject all</button></div>';</script>"
            "</body></html>"
        )
        result = self.detect(html)
        button = result["buttons"][0]
        self.assertTrue(button["in_shadow"])
        self.assertEqual(len(button["shadow_path"]), 1)
        self.assertTrue(button["shadow_path"][0].startswith('[data-sov-host="'))

    def test_a_long_label_is_returned_whole(self):
        # The classifier has to see the whole label: a destructive phrase appended
        # after the first 120 characters must not be cut off before it is read.
        filler = "x" * 200
        html = (
            "<!doctype html><html><body><div role='dialog'><p>cookies</p>"
            f"<button>Reject all {filler} Delete account</button></div></body></html>"
        )
        result = self.detect(html)
        self.assertGreater(len(result["buttons"][0]["label"]), 120)
        self.assertIn("delete account", result["buttons"][0]["label"])

    def test_every_candidate_carries_a_selector_to_click(self):
        html = (
            "<!doctype html><html><body><div role='dialog'><p>cookies</p>"
            "<button>Reject all</button></div></body></html>"
        )
        result = self.detect(html)
        self.assertTrue(result["buttons"][0]["selector"].startswith('[data-sov-consent="'))


class TestHitTestExecutes(unittest.TestCase):
    def hit(self, top: Dict[str, Any], x: float = 100, y: float = 100) -> Dict[str, Any]:
        return run_node(HIT_HARNESS, HIT_TEST_JS, {"top": top, "x": x, "y": y})

    def test_a_point_inside_a_same_origin_frame_reaches_the_button(self):
        result = self.hit(
            {
                "kind": "iframe",
                "rect": {"left": 10, "top": 20},
                "leaf": {"tag": "button", "text": "Pay now", "attrs": {"aria-label": "Pay now"}},
            }
        )
        self.assertTrue(result["result"]["found"])
        self.assertEqual(result["result"]["label"], "Pay now")
        self.assertFalse(result["result"]["is_cross_origin_frame"])

    def test_two_nested_iframes_accumulate_their_offsets(self):
        # Outer iframe at (100, 50), inner iframe at (30, 40) inside it. The inner
        # document must be asked about (200-100-30, 150-50-40) = (70, 60). The old
        # code reused the top-level point, so it asked about (100, 100) instead.
        result = self.hit(
            {
                "kind": "iframe",
                "rect": {"left": 100, "top": 50},
                "child": {
                    "kind": "iframe",
                    "rect": {"left": 30, "top": 40},
                    "leaf": {"tag": "button", "text": "Deep", "attrs": {"aria-label": "Deep"}},
                },
            },
            x=200,
            y=150,
        )
        self.assertEqual(result["result"]["label"], "Deep")
        self.assertEqual(result["seen"], [[200, 150], [100, 100], [70, 60]])

    def test_a_cross_origin_frame_is_reported_rather_than_read(self):
        result = self.hit({"kind": "iframe", "rect": {"left": 0, "top": 0}, "crossOrigin": True})
        self.assertTrue(result["result"]["is_cross_origin_frame"])
        self.assertEqual(result["result"]["tag"], "iframe")

    def test_the_depth_cap_fails_closed(self):
        node: Dict[str, Any] = {"leaf": {"tag": "button", "text": "Too deep", "attrs": {"aria-label": "Too deep"}}}
        for _ in range(7):
            node = {"kind": "iframe", "rect": {"left": 0, "top": 0}, "child": node}
        result = self.hit(node)
        self.assertTrue(result["result"]["is_cross_origin_frame"], "an unreadable depth must not be trusted")
        self.assertEqual(result["result"]["tag"], "iframe")

    def test_a_password_value_is_not_used_as_a_label(self):
        result = self.hit(
            {
                "kind": "iframe",
                "rect": {"left": 0, "top": 0},
                "leaf": {"tag": "input", "attrs": {"type": "password"}, "value": "hunter2-secret"},
            }
        )
        self.assertNotIn("hunter2", json.dumps(result["result"]))

    def test_a_bare_button_value_is_not_a_label(self):
        result = self.hit(
            {
                "kind": "iframe",
                "rect": {"left": 0, "top": 0},
                "leaf": {"tag": "button", "attrs": {"type": "submit"}, "value": "session-token"},
            }
        )
        self.assertNotIn("session-token", json.dumps(result["result"]))

    def test_a_point_inside_an_open_shadow_root_reaches_the_inner_element(self):
        result = self.hit(
            {
                "kind": "iframe",
                "rect": {"left": 0, "top": 0},
                "leaf": {"tag": "div", "shadowHit": {"tag": "button", "text": "Shadow button", "attrs": {"aria-label": "Shadow button"}}},
            }
        )
        self.assertEqual(result["result"]["label"], "Shadow button")

    def test_a_top_level_shadow_root_that_refuses_element_from_point_fails_closed(self):
        # The same guard on the first shadow hop, before any iframe is entered.
        result = self.hit({"tag": "div", "shadowThrows": True})
        self.assertTrue(result["result"]["is_cross_origin_frame"])

    def test_a_shadow_root_that_refuses_element_from_point_fails_closed(self):
        # Outside a try/catch this exception left the snippet and became hit = {}
        # in _hit_test, which is a fail-open answer.
        result = self.hit(
            {
                "kind": "iframe",
                "rect": {"left": 0, "top": 0},
                "leaf": {"tag": "div", "shadowThrows": True},
            }
        )
        self.assertTrue(result["result"]["is_cross_origin_frame"])

    def test_a_point_outside_the_frame_fails_closed(self):
        # The mock now answers only for a point inside the box, so a wrong offset
        # lands nowhere and the answer has to be "unreadable", not "nothing there".
        result = self.hit(
            {"kind": "iframe", "rect": {"left": 1000, "top": 1000}, "leaf": {"tag": "button", "text": "Pay"}},
            x=10,
            y=10,
        )
        self.assertTrue(result["result"]["is_cross_origin_frame"])
        self.assertEqual(result["result"]["tag"], "iframe")

    def test_a_submit_button_still_uses_its_value_as_its_label(self):
        result = self.hit(
            {
                "kind": "iframe",
                "rect": {"left": 0, "top": 0},
                "leaf": {"tag": "input", "attrs": {"type": "submit"}, "value": "Place order"},
            }
        )
        self.assertEqual(result["result"]["label"], "Place order")


# ---------------------------------------------------------------------------
# Focus: shadow roots, iframes, form membership, and the value leak
# ---------------------------------------------------------------------------
FOCUS_HARNESS = r"""
const fs = require('fs');
const spec = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const snippet = fs.readFileSync(process.argv[2], 'utf8');
function inside(x, y, rect) {
  const r = rect || {width: 400, height: 300};
  return x >= 0 && y >= 0 && x <= r.width && y <= r.height;
}
function rawNode(leaf, doc) {
  // Faithful to real HTML: a div has no .form at all, closest('form') answers
  // only inside a form, and every node in one document shares that document's
  // single body, so `el === el.ownerDocument.body` is a real comparison.
  const node = {
    tagName: leaf.tag || 'div',
    value: leaf.value === undefined ? '' : leaf.value,
    form: leaf.formTag ? {tagName: 'FORM'} : undefined,
    isContentEditable: Boolean(leaf.editable),
    innerText: leaf.text || '',
    textContent: leaf.text || '',
    ownerDocument: doc,
    rect: leaf.rect || {width: 400, height: 300},
    getAttribute: (name) => (leaf.attrs || {})[name] || '',
    closest: (selector) => (selector === 'form' && leaf.inForm ? {tagName: 'FORM'} : null),
    getRootNode: () => ({host: null}),
    shadowRoot: null,
    contentDocument: null
  };
  node.getBoundingClientRect = () => node.rect;
  return node;
}
function build(leaf, doc) {
  if (!leaf) return null;
  // Focusing the body means the document's own body node, not a copy of it.
  if (leaf.tag === 'body') return doc.body;
  const node = rawNode(leaf, doc);
  if (leaf.shadowActive) node.shadowRoot = {activeElement: build(leaf.shadowActive, doc)};
  if (leaf.shadowHit) {
    const inner = build(leaf.shadowHit, doc);
    node.shadowRoot = {
      activeElement: null,
      elementFromPoint: (x, y) => (inside(x, y, node.rect) ? inner : null)
    };
  }
  if (leaf.tag === 'iframe') {
    if (leaf.crossOrigin) {
      Object.defineProperty(node, 'contentDocument', {get() { throw new Error('cross-origin'); }});
    } else {
      node.contentDocument = makeDocument(leaf.innerActive);
    }
  }
  return node;
}
function makeDocument(activeLeaf) {
  const doc = {};
  doc.body = rawNode({tag: 'body'}, doc);
  doc.activeElement = activeLeaf ? build(activeLeaf, doc) : doc.body;
  return doc;
}
global.document = makeDocument(spec.active);
global.window = {};
console.log(JSON.stringify({result: eval(snippet)}));
"""


FOCUS_JSDOM_HARNESS = r"""
const fs = require('fs');
const path = require('path');
let jsdom = null;
for (const base of [process.env.JSDOM_HOME, process.cwd()].filter(Boolean)) {
  try { jsdom = require(path.join(base, 'node_modules', 'jsdom')); break; } catch (err) { /* next */ }
}
if (!jsdom) { try { jsdom = require('jsdom'); } catch (err) { console.log('SKIP:jsdom is not installed'); process.exit(0); } }
const { JSDOM } = jsdom;
const snippet = fs.readFileSync(process.argv[2], 'utf8');
const spec = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const dom = new JSDOM(spec.html, {runScripts: 'dangerously'});
global.window = dom.window;
global.document = dom.window.document;
document.querySelector(spec.focus).focus();
console.log(JSON.stringify({result: eval(snippet)}));
"""


@unittest.skipUnless(NODE, "node is not installed")
class TestNodeReallyRuns(unittest.TestCase):
    def test_node_and_jsdom_are_present_in_this_environment(self):
        # A skipped JavaScript test is not a passing one. If Node exists but jsdom
        # does not, the DOM-based tests below would skip silently, so this fails
        # instead of hiding it.
        self.assertIsNotNone(NODE, "node is not installed")
        # A directory proves nothing: require node to load jsdom and build a DOM
        # with it. Otherwise a JSDOM_HOME without node_modules/jsdom would let
        # every DOM-based test print SKIP and exit 0, which reads as green.
        probe = (
            "const path=require('path');let jsdom=null;"
            "for (const base of [process.env.JSDOM_HOME, process.cwd()].filter(Boolean)) {"
            "try{jsdom=require(path.join(base,'node_modules','jsdom'));break;}catch(e){} }"
            "if(!jsdom){try{jsdom=require('jsdom');}catch(e){}}"
            "if(!jsdom){console.log('NOJSDOM');process.exit(3);}"
            "const {JSDOM}=jsdom;const d=new JSDOM('<p id=x>ok</p>');"
            "console.log(d.window.document.querySelector('#x').textContent);"
        )
        env = dict(os.environ)
        if JSDOM_HOME:
            env["JSDOM_HOME"] = JSDOM_HOME
            env["NODE_PATH"] = os.pathsep.join(
                filter(None, [str(Path(JSDOM_HOME) / "node_modules"), env.get("NODE_PATH", "")])
            )
        proc = subprocess.run([NODE, "-e", probe], capture_output=True, text=True, timeout=120, env=env)
        self.assertEqual(
            proc.returncode, 0, f"jsdom does not load: {(proc.stderr or proc.stdout)[-600:]}"
        )
        self.assertEqual(proc.stdout.strip(), "ok", "jsdom built no DOM")

    def test_a_snippet_is_executed_and_returns_a_value(self):
        result = run_node(
            "const fs=require('fs'); const s=fs.readFileSync(process.argv[2],'utf8');"
            "console.log(JSON.stringify({value: eval(s)}));",
            "40 + 2",
            {},
        )
        self.assertEqual(result["value"], 42)


@unittest.skipUnless(NODE, "node is not installed")
class TestFocusExecutes(unittest.TestCase):
    def focus(self, active: Dict[str, Any]) -> Dict[str, Any]:
        return run_node(FOCUS_HARNESS, FOCUS_JS, {"active": active})

    def test_a_focused_password_field_never_reveals_its_value(self):
        result = self.focus({"tag": "input", "attrs": {"type": "password"}, "value": "hunter2-secret"})
        self.assertNotIn("hunter2", json.dumps(result["result"]))
        self.assertEqual(result["result"]["label"], "")

    def test_a_focused_button_value_is_not_a_label(self):
        result = self.focus({"tag": "button", "attrs": {"type": "submit"}, "value": "session-token"})
        self.assertNotIn("session-token", json.dumps(result["result"]))

    def test_a_focused_one_time_code_field_never_reveals_its_value(self):
        result = self.focus(
            {"tag": "input", "attrs": {"type": "text", "autocomplete": "one-time-code"}, "value": "482913"}
        )
        self.assertNotIn("482913", json.dumps(result["result"]))

    def test_focus_in_a_real_dom_inside_a_form(self):
        # jsdom can do this one for real: a contenteditable element inside a form,
        # focused through the DOM rather than described by a stub.
        html = (
            "<!doctype html><html><body><form id='f'>"
            "<div id='editor' contenteditable='true'>Reply</div></form></body></html>"
        )
        result = run_node(FOCUS_JSDOM_HARNESS, FOCUS_JS, {"html": html, "focus": "#editor"})
        self.assertTrue(result["result"]["found"])
        self.assertTrue(result["result"]["in_form"])

    def test_a_contenteditable_div_content_is_not_the_label(self):
        # A contenteditable element holds what the person typed, so its text is
        # not a label either. It used to be read straight into the label.
        result = self.focus({"tag": "div", "editable": True, "text": "hunter2-secret"})
        self.assertNotIn("hunter2", json.dumps(result["result"]))
        self.assertEqual(result["result"]["label"], "")

    def test_a_select_option_text_is_not_the_label(self):
        # textOf on a select is every option's text run together, which is not a
        # name for the control.
        result = self.focus({"tag": "select", "text": "hunter2-secret option two"})
        self.assertNotIn("hunter2", json.dumps(result["result"]))
        self.assertEqual(result["result"]["label"], "")

    def test_a_textarea_content_is_not_the_label(self):
        html = (
            "<!doctype html><html><body><form>"
            "<textarea id='note'>hunter2-secret</textarea></form></body></html>"
        )
        result = run_node(FOCUS_JSDOM_HARNESS, FOCUS_JS, {"html": html, "focus": "#note"})
        self.assertNotIn("hunter2", json.dumps(result["result"]))
        self.assertTrue(result["result"]["in_form"])

    def test_a_password_value_in_a_real_dom_is_not_the_label(self):
        html = "<!doctype html><html><body><form><input id='pw' type='password' value='hunter2-secret'></form></body></html>"
        result = run_node(FOCUS_JSDOM_HARNESS, FOCUS_JS, {"html": html, "focus": "#pw"})
        self.assertNotIn("hunter2", json.dumps(result["result"]))

    def test_a_focused_button_inside_a_shadow_root_is_found(self):
        result = self.focus(
            {
                "tag": "div",
                "shadowActive": {"tag": "button", "text": "Delete account", "inForm": True},
            }
        )
        self.assertTrue(result["result"]["found"])
        self.assertEqual(result["result"]["label"], "Delete account")
        self.assertTrue(result["result"]["in_form"])

    def test_focus_inside_a_same_origin_iframe_is_found(self):
        result = self.focus(
            {"tag": "iframe", "innerActive": {"tag": "button", "text": "Pay now", "inForm": False}}
        )
        self.assertEqual(result["result"]["label"], "Pay now")
        self.assertFalse(result["result"]["cross_origin"])

    def test_a_focused_cross_origin_iframe_is_flagged(self):
        result = self.focus({"tag": "iframe", "crossOrigin": True})
        self.assertTrue(result["result"]["cross_origin"])

    def test_an_editable_element_inside_a_form_counts_as_in_form(self):
        # A div[contenteditable] has no .form; only closest('form') finds the form.
        # Against the old Boolean(el.form) line this test fails.
        result = self.focus({"tag": "div", "editable": True, "inForm": True, "text": "Reply"})
        self.assertTrue(result["result"]["in_form"])

    def test_a_focused_body_is_not_a_control(self):
        # Focus on the body of a focused document used to return found: true with
        # that document's whole text as the label.
        result = self.focus({"tag": "body", "text": "Delete account Pay now"})
        self.assertFalse(result["result"]["found"])
        self.assertEqual(result["result"]["label"], "")

    def test_focus_descends_nested_iframes_and_fails_closed(self):
        # A same-origin frame whose focused element is a cross-origin frame: the
        # answer has to be "unreadable", not "calm".
        result = self.focus(
            {
                "tag": "iframe",
                "innerActive": {"tag": "iframe", "crossOrigin": True},
            }
        )
        self.assertTrue(result["result"]["cross_origin"])


if __name__ == "__main__":
    unittest.main()
