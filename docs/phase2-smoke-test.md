# Smoke test on your own machine

Exact commands, one per line, for a Windows laptop with Python 3.12 and git only at
`C:\Program Files\Git\cmd\git.exe`. Paste them one at a time; none of them chains with
`&`, `&&` or `;`, because PowerShell mangles a pasted `&`.

The workforce uses the standard library and the tree's own modules, so there is no
Python dependency step. There is one prerequisite for the whole suite in section 5: Node
and jsdom, because some of the tests execute the in-page JavaScript in Node. Section 4b
installs it.

## 1. Where you are, and which Python

```
cd C:\path\to\sovereign-twin
py --version
```

Expect `Python 3.12.10` or similar.

3.12 is also covered by CI now: the Linux matrix runs 3.10, 3.11 and 3.12, and the
`smoke` job (started by hand with `workflow_dispatch`) runs these same steps on
`windows-latest` with 3.12. So this run on your laptop is a check on your machine, not
the only 3.12 evidence the project has.

## 2. Which branch and commit

```
"C:\Program Files\Git\cmd\git.exe" status --short
"C:\Program Files\Git\cmd\git.exe" log --oneline -1
```

Expect a clean tree and the commit named in the hand-off. If `status` lists files you did
not change, stop and say so before running anything else: the workforce will refuse to
write over uncommitted changes, and you should know why before it does.

## 3. The two demos

```
py scripts\workforce_demo.py
py scripts\workforce_criteria_demo.py
```

The first prints the plan, the steps and which role held each one, the derived
correction, the prepared commit and `run completed: True`. The second prints ten rows;
expect `PASS` on rows 1 to 9 and `UNVERIFIED` on row 10, whose evidence is CI.

Both copy `fixtures/workforce-demo` to a temporary directory and work there. They write
only inside that copy, under its own `.workforce\` folder, and they delete it when they
finish. Nothing in your working tree is touched. If a demo stops with a refusal, the
message says what it refused and why - that is the system working, not a crash.

## 4. The workforce tests

```
py -m unittest tests.test_workforce_engineering tests.test_workforce_plan_record tests.test_workforce_diagnose tests.test_workforce_derive tests.test_workforce_commit tests.test_workforce_review tests.test_workforce_gitguard
```

Expect `Ran 135 tests` and `OK`. These are the tests for everything this phase added.

## 4b. Node and jsdom, for the JavaScript tests

```
node --version
npm install --no-save jsdom@25
```

`npm install` writes into `node_modules` in the tree and installs nothing globally. It
needs network access, and it is the only step here that does. Without it the suite does
not skip those tests, it fails one of them
(`tests.test_phase4c_02_js.TestNodeReallyRuns`), which is why it comes before section 5
rather than being left to chance.

## 4c. comtypes, for the native checks

```
py -m pip install "comtypes>=1.4,<2"
```

Without it the native module prints one skip line and no verdict:
`SKIP uia acceptance: comtypes is not installed`. With it, on a machine that has a
desktop, it prints `VERDICT: 37/37 checks passed, 0 failed, 0 skipped`.

## 5. The whole suite

```
py -m unittest discover -s tests -t .
```

Expect `OK (skipped=...)` with the skips named. The count is 2418 executed; the tree
declares 2470 `def test_` lines, of which 43 are the native acceptance module that this
discovery does not collect and 9 are lines inside fixture strings. If you are on a commit
before `be6d4ac` you will also see 21 teardown errors on 3.12 on Windows before that
line; section 6 says what they were and what fixed them. `docs/phase2-final-hardening-report.md`
section C explains the three figures.

On Windows the native acceptance module is worth running on its own, because it is the
part that touches real windows:

```
py -m unittest tests.test_phase1_uia_windows -v
```

Expect `37/37` checks passed in the native classes, or the documented skips with their
reasons if the desktop is not available to that shell.

## 6. If something fails only on 3.12

Report it with the failing test's name and the traceback. Do not patch around it in the
same session: a 3.12-only failure is either a real incompatibility worth fixing
deliberately or a platform assumption worth correcting on purpose, and neither should be
rushed to make a smoke test go green.

The dependency question is settled, and in 3.12's favour. `google-re2==1.1.20251105`
ships a cp312 wheel for Linux and for Windows, and both install: the CI run at `b0bed92`
downloaded `google_re2-1.1.20251105-1-cp312-cp312-manylinux_2_28_x86_64.whl` on the 3.12
Linux leg and `google_re2-1.1.20251105-1-cp312-cp312-win_amd64.whl` in the 3.12 Windows
smoke job. The pin is not a 3.12 obstacle, and no shim is involved.

What 3.12 on Windows showed, on every commit before `be6d4ac`, was 21 tests failing in
teardown rather than in their assertions:

```
PermissionError: [WinError 32] The process cannot access the file because it is being
used by another process: '...\Temp\tmpXXXXXXXX\saga.db'
```

The traceback is inside `tempfile`'s cleanup, after the test body has passed. The same
tests passed on 3.10 on the same runner image, so what differed was when a sqlite
connection was released, not what the code did. The connections were real leaks, in the
product rather than in the tests: one per dispatch, opened in
`tools/dispatch_team_tool.py` and never closed, and one opened in `core/saga.py` before
the gate check, which a refused construction left behind. Linux cannot show either,
because unlinking a file that is still open is allowed there, so no test on the Linux
legs could fail on it.

`be6d4ac` closes both, and the two regression tests it adds pin them. On that commit or
later, expect `OK` with no teardown errors on your machine. On an earlier commit, the
21 errors are the leak, not your setup.

## The same steps, run by a machine

`.github/workflows/ci.yml` has a `smoke` job that runs exactly the commands in sections
2 to 5 on `windows-latest` with Python 3.12. It runs on every push to `main`, so the
evidence for a commit sits in that commit's own run, and it can also be started by hand:

```
gh workflow run ci.yml --ref main
```

or from the Actions tab, "Run workflow". It fails loudly when a step does not do what
this document says it does, so the two cannot drift apart.

## What this does not prove

It does not prove the system is isolated: the runner starts a real process with your
rights, with no filesystem or network isolation, and on Windows with no OS resource
limits - the timeout is the bound. `docs/phase2-final-hardening-report.md` section D
states exactly what is and is not isolated.
