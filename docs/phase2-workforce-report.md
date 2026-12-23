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
| the derivation | `core/workforce/derive.py` | the corrected expression derived from the failure's own values, or a refusal with the reason |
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
    tests.test_workforce_diagnose tests.test_workforce_derive tests.test_workforce_commit \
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
| the whole suite | 54 test modules, run in five chunks over every module in the tree: 523 OK (3 skips), 325 OK, 903 OK, 322 OK, 321 OK - 2394 tests |
| `python3 scripts/phase1_numbers.py --check` | OK |
| `python3 scripts/workforce_demo.py` | completes; the run ends with a prepared commit and `opened: false` |
| `python3 scripts/workforce_criteria_demo.py` | 9 PASS, 1 UNVERIFIED (criterion 10, see below) |

CI, the four jobs (Windows / Python 3.10 / Python 3.11 / Docker image builds):

| Run | Commit | Result |
| --- | --- | --- |
| [51451604295](https://github.com/eazab204-crypto/sovereign-twin/actions/runs/51451604295) | `6b7d488` | **success**, four jobs. Windows: `VERDICT: 37/37 checks passed, 0 failed, 0 skipped`, suite `Ran 2394 tests in 215.525s` / `OK (skipped=129)`. This is the run for the last commit that changed code or tests; the commit that carries this document differs from it only by this citation |
| [51445331643](https://github.com/eazab204-crypto/sovereign-twin/actions/runs/51445331643) | `b868c5f` | **success**, four jobs. Windows: `VERDICT: 37/37 checks passed, 0 failed, 0 skipped`, suite `Ran 2384 tests in 213.977s` / `OK (skipped=129)` |
| [51440540566](https://github.com/eazab204-crypto/sovereign-twin/actions/runs/51440540566) | `468670e` | success, four jobs |
| [51437998512](https://github.com/eazab204-crypto/sovereign-twin/actions/runs/51437998512) | `d5b8dab` | success, four jobs |
| [51435523774](https://github.com/eazab204-crypto/sovereign-twin/actions/runs/51435523774) | `41ece06` | **failure**, Windows: `test_an_absolute_path_is_refused`, fixed in `d5b8dab` |
| [51443470482](https://github.com/eazab204-crypto/sovereign-twin/actions/runs/51443470482) | `4b73131` | **failure**, Python 3.11: `test_the_failing_line_and_the_definition_are_both_named`, fixed in `f2d6128` |
| [51448110375](https://github.com/eazab204-crypto/sovereign-twin/actions/runs/51448110375) | `e722791` | **failure**, both Python legs: `test_a_run_that_stops_before_a_commit_seals_nothing` asserted the behaviour the derivation replaced, fixed in `8194ca2` |
| [51450005635](https://github.com/eazab204-crypto/sovereign-twin/actions/runs/51450005635) | `8194ca2` | **failure**, Windows: the derived text keeps the file's own CRLF line endings, and the test compared it to LF, fixed in `6b7d488` |

Four of those red runs are in this table on purpose. Each was a real defect the tree
found in itself, each is fixed, and each fix is covered by a test that fails without
it: a rooted path is absolute on Windows too; Python 3.10 and 3.11 spell a test id
differently; a test asserted the old stop-the-run behaviour that the derivation
replaced; and the derived text keeps the file's own line endings, which on Windows are
CRLF.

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
      evidence: fixture defect (a test fixture, not real code): the assertion at
                tests/check_calc.py:8 called 'add', defined at calc.py:4; the test
                expected 5 and the code produced 6; the correction was DERIVED from
                those values: a + b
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

Nothing in that run is handed over. The file, the line, the function, the two values
and the corrected expression all come from the failure and the project's own syntax
tree: the assertion called `add`, the map says `add` is defined at `calc.py:4`, the
test expected 5 and the code produced 6, and `a + b` is the combination of the two
parameters that produces 5 for the arguments 2 and 3. The demo's repair callable is
reached only if the derivation refuses, and it hands nothing over.

## 7. Acceptance criteria

The project every row was demonstrated on is `fixtures/workforce-demo`: **a test
fixture written for this repository, not Esmail's code**, copied to a temporary
directory before anything touches it.

| # | Criterion | Status | Evidence |
| --- | --- | --- | --- |
| 1 | Inspect and understand a real software repository | **passed** | `core/code_map.py` over the project: 4 modules, 7 symbols, 4 calls, 2 unresolved; `test_workforce_review.py` reads call sites through it |
| 2 | Analyse a concrete development request | **passed** | `plan_for(WorkRequest(...))` turns "make add add" on `calc.py` into 5 steps; `test_workforce_plan_record.py` |
| 3 | Produce a coherent implementation plan | **passed** | the plan and its dependencies are printed and asserted: `inspect -> edit -> verify -> review -> commit` |
| 4 | Execute real code modifications | **passed** | real file written, digest before/after and a unified diff; `test_workforce_engineering.py` |
| 5 | Run the project's relevant tests | **passed** | the project's own command as a real process; exit code is the verdict |
| 6 | Diagnose and correct a deliberately introduced defect | **passed** | located from a real traceback (`tests/check_calc.py:8` called `add`, defined at `calc.py:4`; the test expected 5, the code produced 6) and **the correction derived from those values**: expression `a + b`, from `core/workforce/derive.py`. See the class it covers and the class it refuses, below the table. **Test fixture, not real code.** |
| 7 | Verify the correction through actual test execution | **passed** | second real run: exit 0, `passed=True`, recorded as the `tested` state |
| 8 | Review and summarise the resulting changes | **passed** | digest, definitions, call sites per definition, and a regression that stops the run (`test_workforce_review.py`) |
| 9 | Maintain safe Git operations and preserve existing user work | **passed** | three refusals against a real repository: a dirty file, an existing branch, a file that moved after its review (`test_workforce_gitguard.py`) |
| 10 | Existing Phase 0 and Phase 1 regression tests remain green | **passed, by CI** | run 51445331643: four jobs success, Windows `37/37` and `Ran 2384 tests` / `OK (skipped=129)` |

### What the derivation covers, and what it refuses

It covers one shape: an assertion comparing a call to an expected value, over a
function whose body is a single return of a simple expression, called with literal
arguments. For that shape the expression is not guessed - the parameters are combined
with the arithmetic operators, each candidate is evaluated over the values the call
actually used, and a candidate that produces the expected value is the correction.

It refuses, with the reason printed, when:
- the body is not one return of one expression (a second statement, a branch, a loop);
- a call argument is not a literal, so evaluating anything would mean running the
  project's code;
- no combination of the parameters produces the expected value;
- **more than one combination does** - "one of these two" is not a diagnosis, so none
  is applied;
- the failing line names no function the code map can resolve, or the assertion
  carries no expected value.

Refusing those is part of the capability, not a gap in it. A defect outside that class
stops the run with the failure in the record, which is the honest outcome for a system
with no model in it.

Criterion 10 is marked **UNVERIFIED** by the demo script and **passed** here, and the
difference is stated rather than smoothed over: the script does not run the Phase 0/1
suites, and the evidence for that criterion is the CI run above, which does.

## 8. Known limitations and unresolved issues

1. **No model in the loop, by the owner's decision.** Every role is deterministic: the
   plan comes from the request, the diagnosis from the traceback and the syntax tree,
   the correction from the arithmetic the failure determines, the review from the code
   map. That is enough for the class of defect the derivation covers (section 7) and
   not enough for anything else: a defect outside it stops the run rather than being
   guessed at.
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
**Superseded by the hardening pass.** This report describes Phase 2 as it stood at
`6b7d488`. The branch then went through a final hardening and acceptance pass, and that
pass is the current state of the phase: `docs/phase2-final-hardening-report.md` carries
the verdict, the findings and their fixes, and the CI run for the tip.

- At the time of this report: last code/test commit `6b7d488`
  (`6b7d488500807e2e0d1233c8cdcea2593fee6a84`), green on all four CI jobs - run
  51451604295.
- After this report: `99f66e3` (four hardening fixes, 32 new regression tests),
  `95088c1` and `37144b8` (the hardening report and its citation), with run 51456072446
  at `95088c1` green on all four jobs - Windows `VERDICT: 37/37`, suite
  `Ran 2416 tests in 217.682s` / `OK (skipped=129)`.
- The phase's acceptance state is the one in the hardening report, not the "pending"
  state this section was written in.

Commits, oldest first: `96c28f1`, `7b613d7`, `41ece06`, `d5b8dab`, `884330a`,
`60496f3`, `468670e`, `6828f96`, `4b73131`, `f966d02`, `f2d6128`, `b868c5f`,
`2fd303e`, `e722791`, `8194ca2`, `6b7d488`, plus the numbers commits that regenerate
the documents' figures.
