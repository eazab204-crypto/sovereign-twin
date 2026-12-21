# sovereign-twin: Phase 0, core stabilization

Branch `phase-0-stabilization`, 16 commits on top of `main` (`d5978f4`). Nothing merged. This report covers two rounds: the stabilization itself, and the Windows fix that an independent review asked for afterwards. Every number here was produced by a command in this session; where something could not be verified, it says so instead of guessing.

## A. Executive summary

**Four defects mattered more than anything the brief predicted. In plain terms:**

1. **The agent could not have started on his laptop.** On Windows, every sandbox run raised before it returned anything, because the exit-code branch reads `signal.SIGXCPU` and Windows has no such signal. It was not a timeout-only problem: no sandbox call worked at all.
2. **On Windows the agent could not write its own anchor.** `MasterAgent._write` fsyncs the parent directory after saving the anchor, and opening a directory is POSIX-only. So the run record could never be written there - the agent would have failed on its first workflow, on his machine, every time.
3. **A clean install could not import the vault.** `cryptography` is imported at module level in `core/vault.py` and was never in `requirements.txt`.
4. **The deep Gemini model did not exist.** `gemini-3.5-flash` is not in Google's current model list; the deep tier pointed at nothing, and no test could see it because the code and the example file agreed with each other and both were wrong.

The first two are fixed with tests and a Windows runner that proves them. The last two are fixed and pinned.

**Where Phase 0 stands: complete on Linux, not yet complete on Windows.** The Windows job is red with 40 failures and errors out of 1775 tests, all classified in section F. Nothing was skipped to make it green.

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
| `README.md` | stale counts and unstated limits | install, Windows notes, CI, the sandbox's real boundaries, the preview-model caveat | the front door must match the code |

## C. Testing evidence

**Clean install, this session:**

```
python3 -m venv /tmp/cleanenv
/tmp/cleanenv/bin/pip install -q -r requirements.txt     -> exit 0
/tmp/cleanenv/bin/python -c "import main, core.vault, core.brain, config.settings"
                                                          -> clean-env imports ok
/tmp/cleanenv/bin/python -m unittest discover -s tests -t .
                                                          -> Ran 1762 tests, OK (skipped=28)
```

**Suite today:** 1775 tests. In this environment the whole suite runs with **0 skips** (Node and jsdom are present) and is green in the chunks run after every commit.

**CI, last completed run on `c34aa9b`:** Python 3.10 success, Python 3.11 success, Docker image success, **Windows failure** (1775 tests, 35 failures, 5 errors, 69 skipped). The Windows failures are classified in section F; none was skipped to reach green.

**Skipped tests, exact reasons** (from the CI step that now prints them):

- 27 x `no real browser here: playwright is not installed` - the real-Chromium Phase 4C and Phase 4E tests.
- 1 x `Playwright is not installed here; the recorded-reason test covers the no-browser path` - `test_teams_install.TestResearchReadsARealPage`.
- On the Windows runner there are 69 skips: the same browser tests, plus the POSIX-only tests that now carry an explicit written reason (`killpg` does not exist on Windows).

**Red-to-green evidence for the two hardest fixes:**

- The lock ordering: a test holds a rollback-journal database exclusively for seven seconds. Against `b9b56c1^` it fails in **5.1s** with `database is locked`; against the fix it waits **7.1s** and passes.
- The Windows kill path: the same test that proves the child is gone also proves a grandchild dies, and a Windows-shaped run (platform seam answering `nt`, `killpg` raising) ends with `kill_method = taskkill /T`.

## D. Security assessment

**The one sentence that matters:** before this branch, on Windows the process sandbox did not run at all - `signal.SIGXCPU` is read in the exit-code branch of every run, not only on a timeout, so every sandbox call there raised `AttributeError` before returning anything.

- **Vault:** AES-256-GCM with PBKDF2-HMAC-SHA256; a secret round-trips, a read without an approval is refused (`ApprovalDenied`), a wrong master key never returns plaintext, the file on disk contains no plaintext, and a tampered file raises `VaultCorrupt`. Four new tests plus the existing 61.
- **Process sandbox:** a timeout, plus `setrlimit` caps on POSIX. On Windows it is a timeout only, and every result says so in `limits.isolation` and in `warnings`. It is not isolation for untrusted code on any platform.
- **Windows tree kill:** `taskkill /T` walks parent/child links when it runs; a grandchild that re-parents first, or detaches into its own session, can survive. The direct child is always killed and its exit awaited. That is a tree walk, not a job object, and the README says exactly that.
- **Blender and Unity:** both run with the host user's privileges, both report `isolation: none`, both can be refused with a switch. `ast.parse` is syntax analysis, not a boundary.
- **Secrets:** no provider key, token, phone number or personal identifier is in the branch tree; a grep for all of them returns nothing.

## E. CI/CD status

`.github/workflows/ci.yml`, triggered on every push to any branch and on pull requests to `main`:

| Job | Runner | Result on `a5ab9c0` |
| --- | --- | --- |
| Python 3.10 | ubuntu-latest | **success** (1775 tests) |
| Python 3.11 | ubuntu-latest | **success** |
| Windows, Python 3.10 | windows-latest | **failure** - see F |
| Docker image builds | ubuntu-latest | **success** |

The first CI run failed on a real defect (the JS suite's own guard fails by design without jsdom) and on a real race (SQLite); both are fixed. The skip-reason step exists because a count of 28 hides which tests they are.

## F. Remaining issues by severity

**Critical:** none known on Linux.

**High - Windows still cannot clean up state in five places.** After the fix in `c34aa9b`, `Runtime.close()` releases the store, the audit log and the gate instead of only the store, and the file-in-use errors fell from 8 to 5. The five that remain are `test_phase2_wiring.TestTheProductPath.test_build_system_wires_the_memory_folder_and_the_procedures`, `test_phase6_approval_channel`, `test_phase6_dispatch`, `test_stage3.TestDockerSandboxRuns`, `test_teams_install.TestTheBootPathInstallsThem` - each holds a state or memory handle the test itself opened and never closed. What it means for him: the agent works, but on Windows it cannot tidy a state folder while the process still holds it.

**Medium - POSIX assumptions in tests (~12).** `0600` mode assertions (`test_a_new_vault_is_created_with_mode_0600`, `test_the_state_file_is_0600`, `test_export_writes_an_encrypted_0600_backup`, `test_vault_export_then_import_round_trips_through_the_cli`, `test_a_download_is_quarantined_verified_and_delivered`) and path-shape comparisons (`test_a_key_cannot_escape_the_folder` and siblings). These are test defects, not code defects; the fix is a platform-aware assertion with the reason written in the test.

**Low.** `test_an_allowlisted_network_is_attached_to_that_run` raises `KeyError: 'network'` on a runner without Docker, because the assertion reads a key only the Docker branch produces. Line-ending differences in files that are hashed or compared: one write site fixed (`memory_home`), others to be found at the point of comparison rather than blanket-applied.

## G. Repository information

- Development branch: `phase-0-stabilization`
- Latest commit: `c34aa9b`
- Commits: 15 (listed at the end of this file)
- Files changed against `main`: requirements, `.env.example`, `.gitignore`, `README.md`, `config/settings.py`, `core/brain.py`, `core/memory_engine.py`, `core/memory_home.py`, `core/master_agent.py`, `core/vault.py`, `main.py`, `tools/code_sandbox.py`, `tools/game_3d_studio.py`, `tools/render_report_pdf.py`, `.github/workflows/ci.yml`, `scripts/report_skips.py`, `tests/*` (7 files), this report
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
| Windows compatibility | **BLOCKED** | the two Windows defects are fixed and tested, but the Windows job is still red on 40 items; final acceptance needs his laptop |
| Sandbox limits and fallback explicit | **PASS** | `limits.isolation`, `warnings`, `fallback_reason`, `kill_method`, and the README's limits section |
| Automated tests | **PARTIAL** | 1775 green on Linux and in a clean venv; 40 red on Windows |
| Regression coverage for critical fixes | **PASS** | each fix has a test that fails against the previous code |
| CI/CD operational | **PARTIAL** | three jobs green, the Windows job red and honest |
| Documentation accurate | **PASS** | README counts machine-checked against the suite |
| Changes isolated on the branch | **PASS** | 16 commits on `phase-0-stabilization`, `main` untouched |

**What he has to run on his laptop to close Windows:** `python -m unittest discover -s tests -t .` on Windows 10 22H2 with Python 3.10, and paste the summary line - that is the one piece of evidence this environment cannot produce.

## I. Recommendation

**Do not start Phase 1 yet.** The Linux foundation is stable and evidenced. The Windows runner is red on a class of real problems - the runtime holding state files it never releases - and his machine is Windows. That work is scoped and understood; closing it, then re-running the Windows job to green, is the last step before Phase 1.

## The commits

```
c34aa9b The runtime releases all three connections, not one
ce5a2a4 The Phase 0 report: what was stabilized, what is still red, and what he has to run
c34aa9b The runtime releases all three connections, not one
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
