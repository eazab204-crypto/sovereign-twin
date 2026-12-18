# sovereign-twin: Phase 4C-2

Structured extraction, recovery, site memory, and the file guards. Branch
`feat/phase4-web-operator`, from `4a0e019` to `a6d243a`.

## Commit table

| Commit | What it is | Collected | Pass | Skip | Node file |
| --- | --- | --- | --- | --- | --- |
| `4a0e019` | the state 4C-2 started from | 634 | 624 | 10 | 31 |
| `8d4f2cb` | 4C-2.0 Arabic attached prefixes | 635 | 625 | 10 | 31 |
| `5f51b9a` | 4C-2.1 structured extraction and safe pagination | 653 | 643 | 10 | 38 |
| `cc7af99` | 4C-2.2 retry, recovery, breaker, readiness | 661 | 651 | 10 | 38 |
| `e60dcdd` | 4C-2.3 site memory and cookie consent | 679 | 669 | 10 | 43 |
| `a6d243a` | 4C-2.4 download and upload guards | 690 | 680 | 10 | 43 |

Final runners:

```
python -m unittest discover -s tests -t . -q
Ran 690 tests in 64.653s
OK (skipped=10)

python -m pytest -q
680 passed, 10 skipped, 1 warning, 20 subtests passed in 63.05s
```

The ten skips are the real-Chromium tests, which skip on a machine without a
browser. Nothing in this phase was exercised against a live browser; the
JavaScript claims are proven by execution in Node, with jsdom for the real-DOM
cases and a faithful stub for geometry.

## 4C-2.0 Arabic attached prefixes

`core/browser/policy.py` gets two named constants and the eleven Arabic
commitment patterns use one of them:

```python
AR_ATTACHED = r"(?:[وبفك]?(?:ال)?|لل)?"
AR_ARTICLE_ONLY = r"(?:ال)?"
```

`لل` is the ل of purpose doubled into the article's ل; the conjunction is
optional and separate from the article, which is what lets `وإلغاء` match (the
conjunction sits directly on the hamza form) while `بالتوقيع` needs both. `رد` is
two letters, so it keeps the article-only prefix: و + رد is ورد ("a rose") and ب +
رد is برد ("cold").

Proving tests: `test_arabic_attached_prefixes_are_destructive` (fourteen
prefixed labels, each asserted against the pattern that must fire; fails on
`4a0e019` with `None != 'book_ar' : للحجز`) and
`test_a_prefixed_short_root_still_does_not_fire`. The negatives that were
already clean are contract pins and are not presented as fixes.

## 4C-2.1 Structured extraction and safe pagination

`core/browser/extract.py` holds the in-page snippet, the schema validator and
the spec builder; `BrowserOperator.extract_records()` and
`extract_records_paginated()` are the operator surface. The names carry
`_records` because the operator already had `extract(mode=...)` from 4B, and a
first cut that shadowed it was caught by four existing tests.

The snippet walks open shadow roots depth-capped at 8 with a try/catch on every
hop, skips the SoM badge and mask classes, reads text and allowlisted attributes
only, refuses `javascript:`/`data:`/`vbscript:`/`file:` hrefs, and never reads a
text-entry control:

```js
const isTextEntry = (el) => {
  const tag = (el && el.tagName ? el.tagName : '').toLowerCase();
  ...
  if (tag === 'textarea' || tag === 'select' || editable) return true;
```

The validator refuses rather than repairs: `bool` is not an integer, `NaN` and
`Inf` are not numbers, `additionalProperties: false` is enforced, and a pattern
is capped at 200 characters with a 1000-character subject and a refusal of
nested quantifiers before anything compiles.

Pagination resolves every next hop through `guardrail.acheck(resolve=True)`,
refuses a different host, judges the landing URL, and navigates through
`navigate()` so the policy runs. A next control whose label classifies as a
commitment is refused before anything is clicked.

Proving tests: the schema test (fails when validation is replaced by
pass-through), the destructive-next test (fails with the label check removed),
the cross-host test (fails with the host comparison removed), and the
text-entry Node test (failed against the snippet before that guard existed).
Contract pins: badge/mask exclusion, `javascript:` href drop, node cap.

## 4C-2.2 Retry, recovery, breaker, readiness

`core/browser/recovery.py`: a validated `RecoveryConfig`, an error taxonomy, a
per-host breaker and a bounded DOM-stability wait. The rule that shapes it:

```python
if not repeatable or not retryable:
    raise
```

`navigate()` runs its goto with `repeatable=False`, because a navigation that
timed out may still have happened. Reads - `extract_records` and visual grounding
- are repeatable and carry telemetry.

Proving tests: transient read retried (attempts 3), policy refusal asked once
(fails when every error is treated as retryable), dispatched navigation not
repeated (fails with `repeatable=True`), circuit opens and fails fast, breaker
half-opens on a mutable clock, config refuses bool/NaN/Inf/negative/non-numeric,
readiness reports stable and gives up on a page that never settles.
No new in-page JavaScript was introduced here: the readiness wait samples the
existing `domHash`, which the 4C-1 Node tests already execute.

## 4C-2.3 Site memory and cookie consent

`core/browser/site_memory.py`: SQLite with WAL, `busy_timeout`, parameterised
SQL and one locked connection; keys are the exact host, so `a.com`,
`evil-a.com`, `sub.a.com` and `a.com.evil.com` are four records. Cookies are
encrypted with the vault envelope before they touch the file, and with no master
key both save and load raise - there is no plaintext path in the module to fall
back to. Expired cookies are dropped on write and on read, a TTL drops the
record, and a guardrail-blocked host raises rather than returning an empty list.
Templates hold only `pagination_selector`, `cookie_hint` and `schema_ref`, each
capped at 200 characters, the whole thing at 4 KB; `approval_token`, `password`,
`script` and any `javascript:` value are refused by name, and three consecutive
failures quarantine the hint.

`core/browser/consent.py` and `handle_cookie_banner`: the detector walks open
shadow roots, only treats a button as a candidate inside a real consent surface,
classifies labels reject/manage/accept in English and Arabic, and `choose()`
returns the narrowest option - accept-all only with an explicit opt-in. The page
body is deliberately not a surface; a test caught that without it a page merely
mentioning cookies turned every button into a choice.

Proving tests: the raw database and WAL bytes contain no plaintext cookie value;
a missing key fails closed; lookalike hosts get nothing; expired and TTL records
drop; a blocked host refuses; five bad templates refused; quarantine after three
failures; concurrent read/write; `choose()` prefers reject; the operator presses
the reject selector; a destructive button in a banner is refused. Node: banner
found with reject first, Arabic banner inside a shadow root, a button outside a
surface is not a candidate, a destructive button is not a choice, every
candidate carries its selector.
Measured by removing each guard: the destructive-label check, the template
allowlist and the narrow-choice order each fail their test when removed.

## 4C-2.4 Download and upload guards

`core/browser/transfers.py`: magic-byte sniffing, filename sanitisation, zip
inspection, atomic install and upload validation, wired into
`PlaywrightPageDriver.download` and `BrowserOperator._upload_target`.

```python
if kind in ("application/x-msdownload", "application/x-executable",
            "application/x-mach-binary", "text/x-shellscript"):
    raise TransferRefused(f"the bytes are {kind}, whatever the name says")
```

The upload side refuses symlinks, non-regular files, dangerous extensions and
the self-protection denylist (`.env*`, `.netrc`, `.npmrc`, `.pypirc`, `id_rsa*`,
`id_dsa`, `id_ecdsa`, `id_ed25519`, `credentials`, `secrets.json`, the
site-memory database files, `*.pem`, `*.key`, `*.p12`, `*.pfx`, `*.keystore`,
`*.db-wal`, anything under `.git`) even inside an allowed root. The root
allowlist itself stays with the delivery engine's `resolve_within`.

Proving tests: MZ named `report.pdf`, a shell script named `data.csv`, an
SVG-with-script named `logo.png`, an oversized download leaving an empty
destination, a zip bomb, a zip-slip entry, seven hostile file names, a symlinked
destination, four secret files refused inside the workspace, a symlinked upload
source, and an ordinary file still allowed. Measured: with the magic-byte branch
disabled the MZ and shebang tests fail. The rest guard new code, and their tests
are the first thing to exercise it.

## Deferred to 4C-3, stated rather than implied

- The download byte limit is post-hoc: Playwright hands over a finished file, so
  `max_bytes` bounds what is kept, not what is transferred. A streaming cap needs
  the driver to read the response body.
- `extract_records_paginated` has tests for `mode="next"` only; `mode="scroll"`
  and `mode="url"` are implemented and untested.
- Site memory is not yet consulted by the pagination walk or attached to the
  session handshake; a `pagination_selector` hint can be stored and read, but
  nothing uses it before a walk, and cookie restore is not wired into `page()`.
- The `check_download` extension allowlist is opt-in; the denylist and the magic
  check always apply.

## Flakes and environment

`tests/test_phase4a.py::TestSQLiteConcurrency::test_twenty_threads_read_and_write_without_a_lock_error`
failed once under full-suite pytest load during 4C-1 and passed 3/3 standalone
and on the next full run. It did not fail in any 4C-2 run. No fix was attempted
and `test_phase4a.py` was not touched.
