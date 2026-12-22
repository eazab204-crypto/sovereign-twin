# sovereign-twin: Phase 0, core stabilization

Branch `phase-0-stabilization`, 27 commits on top of `main` (`d5978f4`). Nothing merged. This report covers two rounds: the stabilization itself, and the Windows fix that an independent review asked for afterwards. Every number here was produced by a command in this session; where something could not be verified, it says so instead of guessing.

## A. Executive summary

**Four defects mattered more than anything the brief predicted. In plain terms:**

1. **The agent could not have started on his laptop.** On Windows, every sandbox run raised before it returned anything, because the exit-code branch reads `signal.SIGXCPU` and Windows has no such signal. It was not a timeout-only problem: no sandbox call worked at all.
2. **On Windows the agent could not write its own anchor.** `MasterAgent._write` fsyncs the parent directory after saving the anchor, and opening a directory is POSIX-only. So the run record could never be written there - the agent would have failed on its first workflow, on his machine, every time.
3. **A clean install could not import the vault.** `cryptography` is imported at module level in `core/vault.py` and was never in `requirements.txt`.
4. **The deep Gemini model did not exist.** `gemini-3.5-flash` is not in Google's current model list; the deep tier pointed at nothing, and no test could see it because the code and the example file agreed with each other and both were wrong.

The first two are fixed with tests and a Windows runner that proves them. The last two are fixed and pinned.

**Where Phase 0 stands: green on both platforms.** The Windows runner is green at 1776 tests, 0 failures and 117 skips, every skip carrying a written reason; Linux 3.10, Linux 3.11, the Docker build and a clean virtualenv are green too. Nothing was skipped to make any of them pass.

## B. Changes implemented

| File | Problem | Solution | Why |
| --- | --- | --- | --- |
| `requirements.txt` | `cryptography` imported at module level, never installed; `arabic_reshaper` and `python-bidi` missing too | all three declared with pins | a clean install could not import the vault |
| `.env.example` | provider default and all five model names disagreed with the code; four variables the code reads were undocumented | corrected, plus `MODEL_MISFIRE_RETRIES`, `BROWSER_DOWNLOAD_DIR`, `GMAIL_API_URL`, `GMAIL_TOKEN_URL`, `TELEGRAM_API_URL` | configuration has one source of truth |
| `config/settings.py` | `gemini_deep_model` pointed at a model Google does not list | `gemini-3.1-pro-preview`, with the source URL and the date in a comment | a dead default fails before the user sees an answer |
| `tools/render_report_pdf.py` | executed at import, raising `SystemExit` | `main()` behind a `__main__` guard | importing a module must not run it |
| `core/vault.py` | a tampered file raised `UnicodeDecodeError`, not the vault's own error | `VaultCorrupt` for any unreadable envelope | a caller can tell "wrong key" from "wrong file" |
| `tools/code_sandbox.py` | `os.getpgid`/`os.killpg` on Windows raised out of the timeout handler and left the child running; `signal.SIGXCPU` raised on every run; `preexec_fn`/`CREATE_NEW_PROCESS_GROUP` are platform-specific | platform-aware tree termination (`killpg` on POSIX, `taskkill /T` on Windows), `kill_method` in the result, guarded constants | a timeout must end the process, and say how |
| `core/memory_engine.py` | a fresh database opened by many threads could raise "database is locked"; nothing released the file | connection-level 30s wait, a narrow counted retry around open+schema only, `__del__` closes | the race is real on a loaded runner; Windows cannot delete an open file |
| `core/memory_home.py` | text-mode writes produced CRLF on Windows | `newline="\n"` | a memory file must be the same bytes everywhere |
| `core/master_agent.py` | `os.open(directory)` for the anchor fsync raised on Windows | POSIX-only | the anchor could not be written there at all |
| `tools/game_3d_studio.py` | Unity batch runs claimed no isolation and crashed on a `Path` in `" ".join()`; Blender said nothing about isolation | both report `isolation: none`, both honour an `*_ALLOW_UNSANDBOXED_SCRIPTS` switch, argv is strings | `ast.parse` is not a sandbox |
| `.github/workflows/ci.yml` | no CI at all | Linux 3.10/3.11, Windows 3.10, Docker build, jsdom pinned, timeouts, a skip-reason step | evidence, not a badge |
| `tests/*` | fixtures carried the owner's city, university, name and email; several POSIX assumptions | neutral fixtures; platform-aware process checks | a public repository must not carry his details |
| `main.py` | `wire_teams` opened its own `DurableApprovalGate` on `saga.db` and nothing closed it; the first `close()` the system got kept the system alive in a reference cycle | `build_system` returns a `close()` that also runs whatever was wired later, with the closers held in their own list so nothing points back at the dict | a state folder cannot be removed on Windows while a handle is open in it, and a dict in a cycle is freed by the collector rather than by the caller |
| `tests/*` (Windows tail) | eight failures on the Windows runner, and each one was the test rather than the code: a `close()` registered after the temp folder's own cleanup, a fixture whose line endings the platform rewrote, a temp path compared in its 8.3 short form, mode bits asserted where Windows has none | fixed with the reason written in the test, plus `Runtime.open_handles()` so the three-handle fix has a guard | a test that fails on the platform he uses teaches him to distrust the suite |
| `README.md` | stale counts and unstated limits | install, Windows notes, CI, the sandbox's real boundaries, the preview-model caveat | the front door must match the code |

## C. Testing evidence

**Clean install, this session:**

```
python3 -m venv /tmp/cleanenv
/tmp/cleanenv/bin/pip install -q -r requirements.txt     -> exit 0
/tmp/cleanenv/bin/python -c "import main, core.vault, core.brain, config.settings"
                                                          -> clean-env imports ok
/tmp/cleanenv/bin/python -m unittest <every test module, in three chunks>
                                                          -> Ran 1776 tests, OK (skipped=28)
```

The chunks are 347, 803 and 626 tests; the split is only because one command cannot hold the whole suite in this environment.

**Suite today:** 1776 tests. In this environment the whole suite runs with **0 skips** (Node and jsdom are present) and is green in the chunks run after every commit.

**CI, run 50932918224 on `3fc4ab6`:** Python 3.10 success, Python 3.11 success, Docker image success, **Windows success** (`Ran 1776 tests in 132.317s`, `OK (skipped=117)`). The Windows count went 143 -> 43 -> 40 -> 15 -> 10 -> 9 -> 8 -> 5 -> 0 across this branch; the 5 was a regression I introduced and fixed one commit later, described in F.

**Skipped tests, exact reasons** (from the CI step that now prints them):

- 27 x `no real browser here: playwright is not installed` - the real-Chromium Phase 4C and Phase 4E tests.
- 1 x `Playwright is not installed here; the recorded-reason test covers the no-browser path` - `test_teams_install.TestResearchReadsARealPage`.
- On the Windows runner there are 117 skips, and every one says why: 40 x `POSIX permission bits do not exist on Windows: access is decided by ACLs`, 40 x `the fake engine here is a POSIX shell script: it cannot be executed on Windows`, 27 x the missing real browser, 6 x `setrlimit is POSIX-only`, 2 x `killpg does not exist on Windows`, 1 x `flock does not exist on Windows`, 1 x the fake Blender, 1 x Playwright.

**Red-to-green evidence for the two hardest fixes:**

- The lock ordering: a test holds a rollback-journal database exclusively for seven seconds. Against `b9b56c1^` it fails in **5.1s** with `database is locked`; against the fix it waits **7.1s** and passes.
- The Windows kill path: the same test that proves the child is gone also proves a grandchild dies, and a Windows-shaped run (platform seam answering `nt`, `killpg` raising) ends with `kill_method = taskkill /T`.
- The four `WinError 32` cases: a probe that wraps `TemporaryDirectory.cleanup` and lists every open file descriptor under the folder named the owner - `saga.db`, `saga.db-shm`, `saga.db-wal`, the gate `wire_teams` opened and nothing closed. After the fix all four report nothing open at cleanup.
- The reference cycle: with the system captured in its own `close()`, the memory object survives `del` until `gc.collect()`; with the closers held in their own list it is freed by refcount alone. That was measured, not reasoned about, after five Windows tests failed on the version that captured the dict.
- `Runtime.open_handles()`: asks each connection whether it is still live, because a closed sqlite3 connection stays on its owner. The new test fails against a `close()` that closes only the store (`['audit'] != []`) and passes against the current one.

## D. Security assessment

**The one sentence that matters:** before this branch, on Windows the process sandbox did not run at all - `signal.SIGXCPU` is read in the exit-code branch of every run, not only on a timeout, so every sandbox call there raised `AttributeError` before returning anything.

- **Vault:** AES-256-GCM with PBKDF2-HMAC-SHA256; a secret round-trips, a read without an approval is refused (`ApprovalDenied`), a wrong master key never returns plaintext, the file on disk contains no plaintext, and a tampered file raises `VaultCorrupt`. Four new tests plus the existing 61.
- **Process sandbox:** a timeout, plus `setrlimit` caps on POSIX. On Windows it is a timeout only, and every result says so in `limits.isolation` and in `warnings`. It is not isolation for untrusted code on any platform.
- **Windows tree kill:** `taskkill /T` walks parent/child links when it runs; a grandchild that re-parents first, or detaches into its own session, can survive. The direct child is always killed and its exit awaited. That is a tree walk, not a job object, and the README says exactly that.
- **Blender and Unity:** both run with the host user's privileges, both report `isolation: none`, both can be refused with a switch. `ast.parse` is syntax analysis, not a boundary.
- **Secrets:** no provider key, token, phone number or personal identifier is in the branch tree; a grep for all of them returns nothing.

## E. CI/CD status

`.github/workflows/ci.yml`, triggered on every push to any branch and on pull requests to `main`:

| Job | Runner | Result on `3fc4ab6` |
| --- | --- | --- |
| Python 3.10 | ubuntu-latest | **success** (1776 tests) |
| Python 3.11 | ubuntu-latest | **success** |
| Windows, Python 3.10 | windows-latest | **success** (1776 tests, 117 skipped, every reason printed) |
| Docker image builds | ubuntu-latest | **success** |

Run: https://github.com/eazab204-crypto/sovereign-twin/actions/runs/50932918224

The first CI run failed on a real defect (the JS suite's own guard fails by design without jsdom) and on a real race (SQLite); both are fixed. The skip-reason step exists because a count of 28 hides which tests they are.

## F. Remaining issues by severity

**Critical:** none known on either platform.

**High:** none. The four `WinError 32` cases were one owner, not four: the `DurableApprovalGate` that `wire_teams` opens on `saga.db` and nothing closed. A probe that lists the open descriptors under the temp folder named it exactly, which is why no fifth `close()` was added on spec. The Windows count is at zero on `3fc4ab6`.

**One regression on the way, for the record.** The first version of that fix closed the system with a function that captured the system, so the dict referenced itself and was freed by the cyclic collector rather than by the caller. Five boot tests that never close a system had been passing on that collection; on Windows the temp folder went first, and `fc0497f` shows 5 `WinError 32`s that `8671b02` did not have. Fixed in `f810586`, and those five tests now close their own system instead of leaning on the collector.

**Low - one behaviour difference, left alone on purpose.** A deck authored in another Windows editor keeps a stray `\r` inside any card that spans lines, and that `\r` reaches the JSON export and the card text; the product's own round-trip is unaffected because it writes LF itself. Normalising CRLF on read changes what a card's text is, so it is a product decision for Phase 1, not a stabilization one.

**One test waits now instead of asserting instantly.** `test_a_grandchild_dies_with_it` failed once in a clean virtualenv on a loaded machine: the group kill is delivered asynchronously, and the test asked whether the grandchild was gone the instant the call returned. It now waits up to 3 seconds. What it proves is unchanged - the process still has to be gone, and the POSIX test that asserts the group kill was the call still guards the mechanism.

**Known limits that are documented rather than fixed** (README, section "Limits"): the process sandbox is not isolation for untrusted code on any platform; on Windows it is a timeout only and every result says so; the Windows tree kill is a tree walk, not a job object; Blender and Unity run with the host user's privileges and report `isolation: none`.

## G. Repository information

- Development branch: `phase-0-stabilization`
- Latest commit: `3fc4ab6`
- Commits: 27 (listed at the end of this file)
- Files changed against `main`: requirements, `.env.example`, `.gitignore`, `README.md`, `config/settings.py`, `core/brain.py`, `core/memory_engine.py`, `core/memory_home.py`, `core/master_agent.py`, `core/vault.py`, `main.py`, `tools/code_sandbox.py`, `tools/game_3d_studio.py`, `tools/render_report_pdf.py`, `.github/workflows/ci.yml`, `scripts/report_skips.py`, `tests/*` (19 files), this report
- Pull request: none created
- `main`: untouched

## H. Acceptance checklist

| Criterion | State | Evidence |
| --- | --- | --- |
| Clean installation | **PASS** | fresh venv, `pip install -r requirements.txt` exit 0 |
| Configuration consistent | **PASS** | two tests compare `.env.example` to the code and to every env reader |
| Core startup | **PASS** | every shipped module imports; `main.py --check` runs clean |
| Credential vault | **PASS** | round-trip, refusal without approval, wrong key, tamper, no plaintext on disk |
| No critical credential-handling regression | **PASS** | vault tests plus a redactor that strips secrets before anything is written |
| Windows compatibility | **PASS** | the Windows runner is green on `3fc4ab6` - 1776 tests, 0 failures, 117 skips each with a written reason; the two Windows code defects have tests, and the tree-kill path is proved by a Windows-shaped run |
| Sandbox limits and fallback explicit | **PASS** | `limits.isolation`, `warnings`, `fallback_reason`, `kill_method`, and the README's limits section |
| Automated tests | **PASS** | 1776 green on Linux 3.10, Linux 3.11, Windows 3.10 and in a clean virtualenv |
| Regression coverage for critical fixes | **PASS** | each fix has a test that fails against the previous code |
| CI/CD operational | **PASS** | four jobs green on `3fc4ab6`, and the skip-reason step prints why every skip is a skip |
| Documentation accurate | **PASS** | README counts machine-checked against the suite |
| Changes isolated on the branch | **PASS** | 27 commits on `phase-0-stabilization`, `main` untouched, no pull request |

**What he has to run on his laptop:** `python -m unittest discover -s tests -t .` on Windows 10 22H2 with Python 3.10, and paste the summary line. The runner is the evidence that the code works on Windows; his own machine is the evidence that it works on *his* machine, and it is the one thing this environment cannot produce.

## I. Recommendation

**Phase 1 can start.** The Linux foundation is stable and evidenced, and the Windows class that was the last blocker - a runtime that holds state files it never releases - is closed on the runner that finds it. Three things are worth carrying forward rather than forgetting:

1. **Keep the Windows job in CI on every push.** It found eight defects and seven test assumptions in this phase that Linux could not see, and it found a regression I introduced within one commit of introducing it.
2. **The process sandbox is still not a boundary.** Phase 1 should not put anything of his behind it that he would not run by hand.
3. **One product decision is waiting:** whether a card's text should normalise CRLF on read (section F). It is small, and it is his to make.

## The commits

```
f810586 The system's close does not keep the system alive
fc0497f The README counts the test the runtime test added
9e98ccb The gate the CLI wires lets go of its file, and four Windows assumptions are named
8671b02 Two more paths and a token file that are data, not filesystem paths
099fea2 The report at 9, not 40
54a2ab0 The approval channel test cleans up after itself too
0b1b339 The system releases what it opened, and the tests let go of it
0daaa9e Paths reported as data are POSIX on every platform
26e3f03 Node output is decoded as UTF-8, and two POSIX-only tests say so on the test
29cdefa The working tree is LF everywhere, and paths in data are POSIX
1e139e9 The report at the tip it describes
c34aa9b The runtime releases all three connections, not one
ce5a2a4 The Phase 0 report: what was stabilized, what is still red, and what he has to run
f641e19 A memory file is the same bytes on Windows as on Linux
a5ab9c0 The database file is released when the engine goes away
16823a1 A directory cannot be opened on Windows: the anchor never wrote there
1e0bae7 A narrow, counted retry around opening a fresh database
fa5946c SIGXCPU does not exist on Windows either: reading it raised out of every run
0ad05aa The Phase 0 tests run on Windows too, and the skip report names failures
15e99ee Every skipped test and its reason, on the record in CI
ee6619d Windows can end a process: the timeout path no longer calls Unix-only APIs
a612a15 His city out of the fixtures, and the review's nits
236f5a3 A test that goes red against the old lock ordering, and the preview model said out loud
6a0c250 The dead model identifier, and a run that says it had no caps
b9b56c1 The database waits instead of raising: the timeout belongs on the connection
ba8d975 CI runs the JavaScript suite for real: Node 20 and jsdom installed
c6064e5 Phase 0: a reproducible foundation
```
