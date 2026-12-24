# Phase 2 — final hardening and acceptance

Branch: `phase-2-workforce`. Every finding below was checked against the code before it
was touched, and every result below was produced by running the command named beside
it.

## A. Executive verdict

**READY FOR ACCEPTANCE**, with the non-blocking limitations in section E.

The four review findings were all real, all four are fixed, each fix has a regression
test that fails without it, and the whole suite passes on all four CI legs including
Windows.

## B. Findings resolution table

| # | Finding | Severity | Root cause | Files changed | Correction | Regression test | Result | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| A1 | A reviewed file that disappears before sealing can slip past the integrity check | High | `refuse_a_moved_file` only compared when **both** digests were present; a deleted file gives `Project.sha256() == None`, so the comparison was skipped | `core/workforce/gitguard.py` | A missing current digest is a refusal: "was reviewed at X and is not there now". Nothing in this phase treats absence as an expected state | `test_a_reviewed_file_that_disappeared_is_refused`, `test_a_file_that_disappears_before_sealing_stops_the_commit` | pass | **fixed** |
| A2 | A failed `git status` (or any failed inspection) is read as a clean tree | High | `GitState.read` treated `code != 0` as "no repository", and a failed `status` produced an empty dirty list | `core/workforce/gitguard.py` | `GitState` now carries `ok` and `reason` and separates three states: no repository (nothing to protect, a run may proceed), state read, and state **not** read. The third refuses every guard with the diagnostic text | `test_a_git_status_failure_is_not_a_clean_tree`, `test_a_git_that_cannot_be_asked_is_not_a_repository_with_nothing_to_protect`, `test_a_folder_with_no_repository_is_still_allowed` | pass | **fixed** |
| B | Plan dependencies are not enforced at execution time | High | The plan builder checked ids and that a dependency existed, but not that it ran earlier; the runner never checked dependencies or prerequisite success | `core/workforce/plan.py`, `core/workforce/runner.py` | The builder refuses a dependency at or after its step (a cycle by another name). The runner validates the plan it is handed, refuses a step whose prerequisite has not completed, and counts a step as completed only when it reached the last state its capability has - a red verify is not completed. A repair's verify supersedes the failed one for dependents, without rewriting the record of the failure | `TestThePlanIsValidatedBeforeItRuns` (5 tests), plus the existing run tests | pass | **fixed** |
| C | Arithmetic in the derivation can escape or run away | Medium | `a / b`, `a % b`, `a // b` and `a ** b` were evaluated with Python semantics: `ZeroDivisionError` could escape the candidate loop, and an exponent had no bound | `core/workforce/derive.py` | Division by zero, an exponent past 64, a base past 10^6 and a result past the digit bound each raise a controlled `DerivationError`; the candidate loop treats that as that candidate being wrong and carries on. Valid derivations are unchanged | `TestArithmeticCannotEscape` (6 tests) | pass | **fixed** |
| D | The execution boundary was implied rather than stated | Medium | The docstrings described guards without saying what they do **not** provide, which invites "sandbox" to be read into them | `core/workforce/command.py` | The module docstring states exactly what is and is not isolated, and `isolation()` returns the facts as data computed from the running platform; `CommandResult` carries them with every run | `TestTheBoundaryIsDeclaredAndTrue` (4 tests) | pass | **fixed** |

Nothing on the review list was already fixed before this pass, and nothing was found to
be a misreading of the code. One related behaviour was already correct and is now
covered by a test: a folder that is not a repository at all is still allowed, because
there is no committed work to protect - the new distinction is between that and a
repository whose state could not be read.

## C. Validation evidence

Commands, all run on this branch at `99f66e3` (Linux, Python 3.10.12):

```
python3 -m unittest tests.test_workforce_gitguard tests.test_workforce_plan_record \
    tests.test_workforce_derive tests.test_workforce_engineering tests.test_workforce_commit \
    tests.test_workforce_diagnose tests.test_workforce_review     # 135 tests, OK
python3 -m unittest <the tree's 54 test modules, in five chunks>   # 523 OK (3 skips), 325 OK, 903 OK, 322 OK, 343 OK
python3 scripts/phase1_numbers.py --check                          # OK
python3 scripts/workforce_demo.py                                  # completes
python3 scripts/workforce_criteria_demo.py                         # 9 PASS, 1 UNVERIFIED (criterion 10 = CI)
```

- Tests in the tree: **2542**. That number is the count of `def test_` lines in
  `tests/test_*.py`, which is the figure the documents' numbers guard is written
  against. It is not the number of tests that run, and the three figures are different
  on purpose:
  - **2542** declared `def test_` lines in the tree;
  - **43** of them are in `tests/test_phase1_uia_windows.py`, the native acceptance
    module that discovery does not collect: it runs as its own step on the Windows job
    and reports `VERDICT: 37/37`;
  - **9** more are `def test_` lines inside the fixture source strings the workforce
    tests build their temporary projects from (`test_workforce_plan_record.py` 3,
    `test_workforce_review.py` 2, and one each in `test_workforce_derive.py`,
    `test_workforce_diagnose.py`, `test_workforce_engineering.py`,
    `test_workforce_gitguard.py`). They are text in a fixture, not tests of this
    repository;
  - so discovery executes **2490**. It executed **2416** at `95088c1`, which is
    exactly what the Windows job ran: `Ran 2416 tests in 217.682s` / `OK (skipped=129)`.
    The two extra are the regression tests added in `be6d4ac` for the audit connections
    a dispatch and a refused store were leaving open, found by the 3.12 leg; none was
    removed or weakened. The 129 skips are the documented platform and
    optional-dependency skips.
- Failures: none. Skips: 3 on Linux, plus the documented platform skips inside the
  native modules.
- Platform and Python: Linux x86-64, Python 3.10.12, and the CI legs below.
- CI: the workflow is unchanged. **Run 51456072446 at `95088c1` - success, all four
  jobs** (Windows, Python 3.10, Python 3.11, Docker image builds). Windows job
  159009482243: `VERDICT: 37/37 checks passed, 0 failed, 0 skipped`, suite
  `Ran 2416 tests in 217.682s` / `OK (skipped=129)`.
  https://github.com/eazab204-crypto/sovereign-twin/actions/runs/51456072446
- The run before it, 51452888382 at `fb252f1`, was also green on all four jobs, and the
  run for the fixes commit (`99f66e3`) was cancelled by the push that followed it - not
  a failure. The fixes themselves are inside `95088c1`'s run.

**Validation that could not be performed here:** native Windows execution. This
machine is Linux. The Windows evidence is the CI job only, and nothing in this report
claims the owner's machine ran anything.

## D. Security limitations - what the execution environment does and does not isolate

Stated as the code now states it (`core/workforce/command.py`, `isolation()`):

| Property | Phase 2 today |
| --- | --- |
| Shell injection | **Protected**: a process is started from an argv list, never through a shell; `;`, `|`, `>` inside an argument are characters in that argument |
| Argument handling | The argv comes from the project's `.workforce.json` and is validated: no shell as `argv[0]`, no single-element shell line, no substitution or newline in an argument |
| Environment | Scrubbed to an allowlist, with anything whose name looks like a credential dropped |
| Wall-clock timeout | Yes, on both platforms, and the whole process tree is ended, not only the child |
| Output | Capped, with the number of characters dropped reported |
| OS resource limits | **POSIX only**: `setrlimit` caps on address space, CPU time and file size. **Windows has none** |
| Filesystem isolation | **None.** The child runs with this process's rights and can read and write anything this process can. Containment is the role's job (`Project` refuses paths outside the root); it is not enforced by the OS |
| Network isolation | **None.** Nothing blocks a socket; a project's test command can reach the network |
| Privilege separation | **None.** No user, container or job object |

This is a bounded runner for a project's own test command, not a sandbox. The workforce
does not claim production-grade isolation anywhere, and the tests assert the two
properties that must never be claimed falsely (`filesystem_isolated`,
`network_isolated`) are reported as false.

## E. Final change summary

**Files modified:** `core/workforce/gitguard.py`, `core/workforce/plan.py`,
`core/workforce/runner.py`, `core/workforce/derive.py`, `core/workforce/command.py`.

**Tests added:** `tests/test_workforce_gitguard.py` (+7), `tests/test_workforce_plan_record.py`
(+5), `tests/test_workforce_derive.py` (+6), `tests/test_workforce_engineering.py` (+4).
135 tests across the seven workforce modules, from 103.

**Documentation:** this report. The README's per-file test counts and the numbers guard
were regenerated by `scripts/phase1_numbers.py --write`.

**API changes, all additive:** `GitState` gained `ok` and `reason`; `CommandResult`
gained `isolation`; `core/workforce/command.py` gained `isolation()`. Existing callers
are unaffected, and every existing test still passes unchanged except where a test
asserted behaviour this pass deliberately changed (the plan-completion rule), which is
covered in the commit message.

**Non-blocking limitations, reported and not fixed in this pass:**

1. Windows has no OS resource limits for a child process; the timeout is the only bound
   there. Fixing it means a job object, which is a subsystem this pass was told not to
   build.
2. No filesystem or network isolation (section D). By design for this phase.
3. The derivation covers one narrow class of defect and refuses the rest (see
   `docs/phase2-workforce-report.md`, section 7).
4. The review resolves names through the code map; it does not judge whether a call
   site's arguments still make sense, and it says `cannot_tell` when it cannot.
5. One repair attempt per run.
6. A commit is prepared, never made; no pull request is opened.
7. "No repository here" is recognised from git's own message text; a git build that
   words it differently would be classified as "state unknown", which fails closed
   (refuses) rather than open.

## F. Acceptance recommendation

Phase 2 is sufficiently reliable to proceed to real project work **under the boundaries
above**: a project the workforce is pointed at declares its own test command, the run is
gated by the owner's approval, every step's evidence is checked before the record moves,
and the git guards fail closed. It is not a sandbox, it does not isolate the network or
the filesystem, and on Windows a child is bounded by time and output size only.

The honest summary for the specialist: the four findings are closed, the suite is green
on four legs, and the remaining limitations are the shape of the system rather than
defects in it.
