# Phase 2: the software engineering workforce

**This is the workforce phase.** It is not the earlier phase that
`sovereign-twin-phase2-report.md` describes, which was memory and skills and lives on
its own branch. That report keeps its own numbering; nothing here renames it.

Branch: `phase-2-workforce`, cut from `83e61cb` (main, after Phase 0 and Phase 1 were
merged and green).

---

## 1. What was built

A role that can change code and prove the change, and a run that records who did what
and what proved it. Concretely, on top of the Phase 0/1 tree and consuming it rather
than replacing it:

| Piece | Where | What it does |
| --- | --- | --- |
| the project | `core/workforce/project.py` | one root, one declared test command, writes that cannot leave the root |
| the command | `core/workforce/command.py` | the project's own test command, as a process, never through a shell |
| the guards | `core/proc.py` | scrubbed environment, resource caps, tree kill, output cap - one copy, shared with the sandbox |
| the write tier | `core/agents/teams/engineering.py` | `write`, `run`, `review`, `commit` on the team that already inspected |
| the plan | `core/workforce/plan.py` | steps that name capabilities, and the roster those steps imply |
| the record | `core/workforce/record.py` | proposed, written, tested, reviewed, committed, each with its evidence |
| the run | `core/workforce/runner.py` | dispatches each step through the existing bridge, under a budget |
| the diagnosis | `core/workforce/diagnose.py` | a failure read down to a file, a line and the function that line called |
| the commit | `core/workforce/commit.py` | a change bound to the run behind it, and a pull request prepared but not opened |
| the git guards | `core/workforce/gitguard.py` | refusals that keep a run from destroying work already there |

Nothing here is a second copy of Phase 0/1 work. A step is a dispatch through
`SubAgentBridge`, so routing, the manifest schema check, the host's computed approval
floor and the hash-chained audit happen exactly where they already happened. The code
map the review reads is `core/code_map.py`, which was in the tree. The sandbox's
child-process guards were moved to `core/proc.py` and both callers use them.

## 2. Architecture

```
objective + change set
        |
    plan_for()  ------------------> WorkPlan: steps, each naming a capability,
        |                                      and the roster it implies
        v
  WorkforceRunner
        |  per step: budget check -> git guard -> dispatch -> evidence
        v
  SubAgentBridge  (existing)  -> registry -> manifest -> approval gate -> audit log
        |                                       |
        |                                       +--> EngineeringAgent
        |                                              read / write / run / review / commit
        v
   WorkRecord: proposed -> written -> tested -> reviewed -> committed
        |                 (each transition refuses without its evidence)
        v
  VerifiedCommit: change set + run + reviews -> one digest
        |
        +--> .workforce/commits/<id>.json     evidence bundle
        +--> .workforce/pulls/<id>.json       pull request payload, opened: false
```

## 3. Roles and workflow

The roster is not a fixed list. A request becomes a plan, the plan's steps name
capabilities, and the roster is whatever capabilities the plan used. A read-only
request plans one step and runs one role; a two-file change plans
`inspect, edit-1, edit-2, verify, review-1, review-2, commit`.

| Capability | Role | What it does | What it does not do |
| --- | --- | --- | --- |
| `code_inspect` | engineering | reads a file or a tree inside the project root | write, or leave the root |
| `code_edit` | engineering | writes one file, atomic, digest before/after, diff | follow a symlink, write an executable, exceed the cap |
| `code_verify` | engineering | runs the project's own command | choose the command, or invent a verdict from the text |
| `code_review` | engineering | digest, definitions, call sites, regressions | judge whether the change is good |
| `commit_prepare` | engineering | message + patch + digests, stored in the project | run git, or push anything |

The workflow for one change: the plan is proposed into the record, each step is
dispatched, the evidence of each step is checked before the record moves, a red run is
diagnosed and may be repaired once, a review that finds a regression stops the run, and
a commit is sealed only when every file has a write, a run and a review behind it.

## 4. Setup and usage

Nothing new to install. The workforce uses the standard library and the tree's own
modules.

```
python3 scripts/workforce_demo.py              # the narrow slice, printed step by step
python3 scripts/workforce_criteria_demo.py     # the ten acceptance criteria
python3 -m unittest tests.test_workforce_engineering tests.test_workforce_plan_record \
    tests.test_workforce_diagnose tests.test_workforce_commit \
    tests.test_workforce_review tests.test_workforce_gitguard
```

A project the workforce may run against declares the command that proves its work, at
its root:

```json
{"test_command": ["python3", "-m", "unittest", "-q", "tests.check_calc"]}
```

A project with no `.workforce.json` is not run against at all.

## 5. Test results and CI evidence

All numbers below were produced by running the commands, not by reading the code.

| Evidence | Result |
| --- | --- |
| tests in the tree | 2435 (43 of them native acceptance tests that discovery does not collect; discovery collects 2392) |
| `python3 -m unittest discover` | run in four chunks on this branch: 536 OK (3 skips), 691 OK, 655 OK, 460 OK |
| `python3 scripts/phase1_numbers.py --check` | OK |
| `python3 scripts/workforce_demo.py` | completes; the run ends with a prepared commit and `opened: false` |
| `python3 scripts/workforce_criteria_demo.py` | 9 PASS, 1 UNVERIFIED (criterion 10, see below) |

CI, the four jobs (Windows / Python 3.10 / Python 3.11 / Docker image builds):

| Run | Commit | Result |
| --- | --- | --- |
| [51445331643](https://github.com/eazab204-crypto/sovereign-twin/actions/runs/51445331643) | `b868c5f` | **success**, four jobs. Windows: `VERDICT: 37/37 checks passed, 0 failed, 0 skipped`, suite `Ran 2384 tests in 213.977s` / `OK (skipped=129)` |
| [51440540566](https://github.com/eazab204-crypto/sovereign-twin/actions/runs/51440540566) | `468670e` | success, four jobs |
| [51437998512](https://github.com/eazab204-crypto/sovereign-twin/actions/runs/51437998512) | `d5b8dab` | success, four jobs |
| [51435523774](https://github.com/eazab204-crypto/sovereign-twin/actions/runs/51435523774) | `41ece06` | **failure**, Windows: `test_an_absolute_path_is_refused`, fixed in `d5b8dab` |
| [51443470482](https://github.com/eazab204-crypto/sovereign-twin/actions/runs/51443470482) | `4b73131` | **failure**, Python 3.11: `test_the_failing_line_and_the_definition_are_both_named`, fixed in `f2d6128` |

Two of those red runs are in this table on purpose. Both were real defects the tree
found in itself, both are fixed, and both fixes are covered by a test that fails
without them: a rooted path is absolute on Windows too, and Python 3.10 and 3.11 spell
a test id differently.

## 6. End-to-end demonstration evidence

`python3 scripts/workforce_criteria_demo.py`, verbatim from a run on this branch:

```
 1  PASS       inspect and understand a real software repository
      evidence: CodeMap.build over the project: 4 modules, 7 symbols, 4 calls
 2  PASS       analyse a concrete development request
      evidence: request 'make add add' on calc.py became 5 steps
 3  PASS       produce a coherent implementation plan
      evidence: plan: inspect -> edit -> verify -> review -> commit; roster
                ['code_inspect', 'code_edit', 'code_verify', 'code_review', 'commit_prepare']
 4  PASS       execute real code modifications
      evidence: calc.py written: d2f722713139 -> edc5cd532ff9; diff 13 lines
 5  PASS       run the project's relevant tests
      evidence: 1 passing run(s) recorded; the first attempt was red: True
 6  PASS       diagnose and correct a deliberately introduced defect
      evidence: fixture defect (this is a test fixture, not real code): assertion at
                tests/check_calc.py:8 called 'add', defined at calc.py:4; expected 6, found 5
 7  PASS       verify the correction through actual test execution
      evidence: second run of the project's own command: exit 0, passed=True
 8  PASS       review and summarise the resulting changes
      evidence: reviewed calc.py at 2504ef958975; references [('add', 1), ('multiply', 1)]
 9  PASS       maintain safe Git operations and preserve existing user work
      evidence: 3 refusals: a dirty file, an existing branch, a file that moved after review
10  UNVERIFIED  existing Phase 0 and Phase 1 regression tests remain green
```

The project in that demonstration is `fixtures/workforce-demo`: **a test fixture
written for this repository, not Esmail's code.** It is copied to a temporary
directory before anything touches it, and nothing in this phase has run against any of
his repositories.

The repair's *source text* in the demo comes from the fixture's corrected copy. What is
derived from the failure is where it goes and why: the traceback, the assertion's two
values, the name the failing line called, and the definition that name resolves to in
the project's syntax tree. A model would write that text; the pipeline would not
change. **The demo therefore demonstrates the pipeline, not machine diagnosis.**

## 7. Acceptance criteria

| # | Criterion | Status | Evidence |
| --- | --- | --- | --- |
| 1 | Inspect and understand a real software repository | **passed** | `core/code_map.py` over the project: 4 modules, 7 symbols, 4 calls, 2 unresolved; `test_workforce_review.py` reads call sites through it |
| 2 | Analyse a concrete development request | **passed** | `plan_for(WorkRequest(...))` turns "make add add" on `calc.py` into 5 steps; `test_workforce_plan_record.py` |
| 3 | Produce a coherent implementation plan | **passed** | the plan and its dependencies are printed and asserted: `inspect -> edit -> verify -> review -> commit` |
| 4 | Execute real code modifications | **passed** | real file written, digest before/after and a unified diff; `test_workforce_engineering.py` |
| 5 | Run the project's relevant tests | **passed** | the project's own command as a real process; exit code is the verdict |
| 6 | Diagnose and correct a deliberately introduced defect | **passed** | fixture defect located from a real traceback: `tests/check_calc.py:8` called `add`, defined at `calc.py:4`, expected 6, found 5. **Test fixture, not real code.** |
| 7 | Verify the correction through actual test execution | **passed** | second real run: exit 0, `passed=True`, recorded as the `tested` state |
| 8 | Review and summarise the resulting changes | **passed** | digest, definitions, call sites per definition, and a regression that stops the run (`test_workforce_review.py`) |
| 9 | Maintain safe Git operations and preserve existing user work | **passed** | three refusals against a real repository: a dirty file, an existing branch, a file that moved after its review (`test_workforce_gitguard.py`) |
| 10 | Existing Phase 0 and Phase 1 regression tests remain green | **passed, by CI** | run 51445331643: four jobs success, Windows `37/37` and `Ran 2384 tests` / `OK (skipped=129)` |

Criterion 10 is marked **UNVERIFIED** by the demo script and **passed** here, and the
difference is stated rather than smoothed over: the script does not run the Phase 0/1
suites, and the evidence for that criterion is the CI run above, which does.

## 8. Known limitations and unresolved issues

1. **No model in the loop.** Every role is deterministic: the plan is derived from the
   request, the diagnosis from the traceback and the syntax tree, the review from the
   code map. The one place a model would sit - writing the corrected text - is a
   fixture stand-in in the demo. A real run needs a model there, and that is not built.
2. **The review resolves names, not meaning.** It reports which call sites reach a
   definition and which removed names are still called. It does not decide whether a
   call site's arguments still make sense, and it says so in `cannot_tell` when the map
   cannot resolve a call.
3. **One repair attempt.** The budget allows one; a second failure stops the run with
   the failure in the record. Nothing tries two different repairs.
4. **A commit is prepared, never made.** No git command runs from a role; the patch,
   the message and the evidence bundle are files inside the project. Applying them is a
   person's step, and the branch/PR guards assume that.
5. **No pull request is opened.** The payload is written with `opened: false` and there
   is no code path that could open one.
6. **The demonstration is one fixture, one or two files.** No multi-module defect that
   spans three files, no large repository, no test suite that takes minutes.
7. **Criterion 6's defect is deliberately introduced, in a fixture.** It is not a real
   bug found in a real project, and the report says so wherever it is cited.
8. **Windows is covered by CI, not by this report's local runs.** The local runs are
   Linux; the Windows evidence is the CI job.

## 9. Branch and final commit

- Branch: `phase-2-workforce`
- Cut from: `83e61cb` (main)
- Final commit: the commit that carries this document; its parent is `2fd303e`, and the
  branch tip is named in the hand-off message that delivered this report.

Commits, oldest first: `96c28f1`, `7b613d7`, `41ece06`, `d5b8dab`, `884330a`,
`60496f3`, `468670e`, `6828f96`, `4b73131`, `f966d02`, `f2d6128`, `b868c5f`,
`2fd303e`, plus the numbers commits that regenerate the documents' figures.
