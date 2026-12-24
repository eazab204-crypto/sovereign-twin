# Phase 3: the Unity Autonomous Development Workforce

Branch `phase-3-unity-workforce`. This document states what has been proven, by which run,
and what has not. Every row of the table is either backed by a run below it or names the
dependency that is missing.

## The ten acceptance criteria

| # | Criterion | State | Evidence, or the missing dependency |
|---|---|---|---|
| 1 | Phase 0, 1 and 2 regression tests remain green | **verified** | CI run `51586162930` on `f3f38e5`, the branch tip: success. Docker image builds, Python 3.10, 3.11 and 3.12, and Windows Python 3.10 all success. The Windows 3.12 smoke leg is skipped on a branch push by design and runs on `main`; that skip is not counted as a pass. |
| 2 | Unity project inspection works on a real Unity project | **verified** | The Editor's own `project.info` in run `51578883005`: `"assets": 750`, `"build_scenes": [{"enabled": true, "path": "Assets/Scenes/Main.unity"}]`, `"unity_version": "2022.3.22f1"`. The host reader covers the same project with 40 tests. The project is the fixture, not a large third-party project. |
| 3 | Scene and GameObject inspection produces meaningful structured results | **verified** | `scene.inspect` in the same run: 3 roots, `Main Camera [Transform, Camera, AudioListener]`, `Ground [Transform, BoxCollider]`, `Player [Transform, PlayerController, Rigidbody, CapsuleCollider]`, `Player/Model [Transform]`, each with tag, active flag and local position. |
| 4 | The workforce can create or modify a real C# script | **verified** | Run `51583663189`, step `The same flow on a C# script, compiled by Unity`: `change inspected written to Assets/Scripts/PlayerController.cs; the compile and the test run are what prove it`, then `test verified-through-unity 2 of 2 passed`, `complete: True`. The proof is Unity compiling the edited script and passing its tests; a project that does not compile writes no results file. |
| 5 | The workforce can perform a real Unity Editor operation | **verified** | `project.info`, `scene.inspect` and `prefab.inspect` answered by the Editor inside the GameCI image, in run `51578883005`, with `implementation: unity-editor` and `provenance: verified-through-unity`. |
| 6 | Unity compilation is executed and its actual result captured | **verified** | The Editor compiles the project before `-runTests` runs, and the results file it writes records the outcome: `test verified-through-unity 2 of 2 passed`. A run whose scripts do not compile writes no results file, which is reported as a failure. |
| 7 | A deliberate, reproducible Unity project defect is diagnosed and corrected | **verified** | Run `51583663189`, step `The failure is corrected and the correction revalidated`: `test failed-to-inspect 1 test(s) failed: TheDefaultSpeedIsFive`, then `repair corrected: True` and `attempt: restore speed to 5 -> inspected / verified-through-unity`. The correction restores the field the change overwrote; it never edits the test, and `repair.py` refuses any candidate that would. |
| 8 | The correction is revalidated successfully | **verified** | Same run: after the correction, Unity's own run reports `2 of 2 passed`, and the original failure is kept in the report rather than replaced by the fix. |
| 9 | Relevant automated tests execute and report their real results | **verified** | Unity's `-runTests` writes a results file, parsed on the host: `2 of 2 passed` for the accepted change, `1 test(s) failed: TheDefaultSpeedIsFive` for the rejected one. A missing, empty or unparseable file is a failure carrying the text it could not read. |
| 10 | A practical end-to-end demonstration proves the integrated workflow | **verified** | Run `51578883005`, two objectives against copies of the fixture: the mass change ends `complete: True` with `prove verified-through-unity the Editor reads m_Mass as 3` and `test verified-through-unity 2 of 2 passed`; the speed change ends `complete: False` with `prove verified-through-unity the Editor reads speed as 9` and `test failed-to-inspect 1 test(s) failed: TheDefaultSpeedIsFive`, and the step reports `expected a regression and the flow reported one: True`. |

## What the demonstration actually ran

From run `51578883005`, job `159418446382`, step `One objective, end to end`:

```
objective: give the player three times its mass
  understand   inspected              the project model, read from disk
  roles        inspected              8 specialist roles examined the project
  plan         inspected              1 place(s) hold m_Mass; each will be set to 3
  change       inspected              written; the digest and the diff below are the evidence
    -  m_Mass: 1
    +  m_Mass: 3
  prove        verified-through-unity the Editor reads m_Mass as 3
  test         verified-through-unity 2 of 2 passed
complete: True
```

and step `The same flow on a change the project's tests reject`:

```
objective: raise the default speed to 9
  plan         inspected              1 place(s) hold speed; each will be set to 9
  change       inspected              written; the digest and the diff below are the evidence
    -  speed: 5
    +  speed: 9
  prove        verified-through-unity the Editor reads speed as 9
  test         failed-to-inspect      1 test(s) failed: TheDefaultSpeedIsFive
complete: False
  blocked: test: 1 test(s) failed: TheDefaultSpeedIsFive
expected a regression and the flow reported one: True
```

## The repair, from the log

Run `51583663189`, job `159431739355`, step `The failure is corrected and the correction revalidated`:

```
objective: raise the default speed to 9
  change       inspected              written; the digest and the diff below are the evidence
  prove        verified-through-unity the Editor reads speed as 9
  test         failed-to-inspect      1 test(s) failed: TheDefaultSpeedIsFive
complete: False
  blocked: test: 1 test(s) failed: TheDefaultSpeedIsFive
repair corrected: True
  attempt: restore speed to 5 -> inspected / verified-through-unity
    2 of 2 passed
the flow reported a failure and the repair corrected it: True
```

## Known limitations

- PlayMode tests and build verification are not implemented. Nothing here claims them.
- The fixture is one small project. Nothing here claims a large third-party project.
- The activation is a Unity Personal seat, assigned once and cached in the workflow; a run
  that cannot activate fails with the licensing client's own words rather than skipping.
- The stand-in speaks the same contract and says it is a stand-in in every response, so a
  receipt from it can never be read as a real Editor run.
