# Smoke test on your own machine

Exact commands, one per line, for a Windows laptop with Python 3.12 and git only at
`C:\Program Files\Git\cmd\git.exe`. Paste them one at a time; none of them chains with
`&`, `&&` or `;`, because PowerShell mangles a pasted `&`.

Nothing here installs anything. The workforce uses the standard library and the tree's
own modules, so there is no dependency step.

## 1. Where you are, and which Python

```
cd C:\path\to\sovereign-twin
py --version
```

Expect `Python 3.12.10` or similar. The CI covers 3.10 and 3.11; this run is the 3.12
check, and it is the only 3.12 evidence the project will have.

## 2. Which branch and commit

```
"C:\Program Files\Git\cmd\git.exe" status --short
"C:\Program Files\Git\cmd\git.exe" log --oneline -1
```

Expect a clean tree and `37144b8 Workforce phase hardening: the report cites the finished
run for the fixes` (or the tip named in the hand-off). If `status` lists files you did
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

## 5. The whole suite

```
py -m unittest discover -s tests -t .
```

Expect `OK (skipped=...)` with the skips named. The count is 2416 executed; the tree
declares 2468 `def test_` lines, of which 43 are the native acceptance module that this
discovery does not collect and 9 are lines inside fixture strings. `docs/phase2-final-hardening-report.md`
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

## What this does not prove

It does not prove the system is isolated: the runner starts a real process with your
rights, with no filesystem or network isolation, and on Windows with no OS resource
limits - the timeout is the bound. `docs/phase2-final-hardening-report.md` section D
states exactly what is and is not isolated.
