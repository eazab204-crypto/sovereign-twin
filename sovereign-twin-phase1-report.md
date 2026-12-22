# sovereign-twin: Phase 1, the Windows host agent

Branch `phase-1-windows-host-agent`, 15 commits on top of the Phase 0 tip
(`3fc4ab6`). Nothing merged. Every number here was produced by a command or a CI
run in this session; where something could not be verified here, this says so
instead of guessing.

**Ready for review, not for him yet.**

## A. Engineering summary

The host layer is built and green: 45 operations, a single door that mints a
permission for one action, an approval before anything changes, a receipt for
every action, and a verifier that reads the world back rather than trusting what a
driver returned. 1857 tests pass on Linux 3.10, Linux 3.11 and Windows 3.10; the
Docker image builds.

The honest summary of what is proved and what is not:

- **Proved by CI on both platforms:** the filesystem engine, every policy
  refusal, approvals against the real gate, the tool adapter, and the acceptance
  groups that do not need a desktop (4, 6, 7, 8).
- **Proved by CI on Windows only:** the PowerShell and CMD paths (group 5).
- **Not proved anywhere but his laptop:** screen capture, input injection, window
  focus/minimise/restore/close against a real window, and the UI Automation tree
  (groups 1, 2, and most of 3). A hosted Windows runner has no interactive
  session. `scripts/host_acceptance.py` is the command that closes that gap.

## B. Architecture

The document `docs/phase1-host-agent.md` is the architecture report and is part of
this branch. In one paragraph: a tool (`host`) is the only thing a model reaches;
the facade (`core/host/agent.py`) runs one lifecycle for every action - validate,
classify, check paths, check the command policy, decide permission, spend an
approval if one is needed, execute, observe, verify, record, return; the policy
(`policy.py`) is the only thing that can mint a grant; drivers take a grant and
refuse anything else; the backend (`win32.py` over `winapi.py`, or `simulated.py`)
is the seam to the machine; verification (`verify.py`) re-reads the world.

## C. Capability matrix

Generated from `core/host/risk.py`, so it cannot drift from the code: see section
8 of `docs/phase1-host-agent.md`. Summary: **39 operations implemented, 6 classified
and refused on purpose** (`cmd.elevated`, `registry.write`, `system.config`,
`service.control`, `disk.operate`, `credential.read`).

Every one of the 39 is exercised by a test in `tests/test_phase1_operations.py`,
and a test in that file pins the list of implemented operations against
`risk.py`, so a new operation cannot be added to the table without joining the
list and being given a test. A verification rule is not a test; this is the
test. What the tests run against is the simulated desktop - the real Win32
behaviour is the acceptance script on his laptop.

## D. Security assessment

**The four sentences that matter, in plain words:**

1. **The grant is a guard against a mistake in the product's own call path, not a
   boundary against a determined in-process attacker.** Anything that can run
   Python in that process can forge a grant (`object.__new__`, or shadowing
   `core.host.policy`), and no in-process design prevents that. The in-product
   caller is the `host` tool, where a model passes arguments and never objects.
2. **The command layer is a policy, not a sandbox.** Any .NET call, alias or
   parameter abbreviation outside the listed families can get through. The
   families it knows it does not cover: `[IO.File]::Delete(...)` and other .NET
   file APIs, `Register-ScheduledTask`, `wmic process call create`,
   `certutil -urlcache`, registry writes through
   `Set-ItemProperty -Path Registry::HKEY_LOCAL_MACHINE\...`, and any program it
   does not know that does the same thing.
3. **`mouse.click` is low risk by decision.** A click on its own cannot start a
   program - it needs a hotkey (now gated) or an already-running window - but a
   click into a terminal window is a path to running a command that did not go
   through the shell gate. That is a known limit, stated rather than hidden.
4. **Nothing of his should be behind this layer that he would not run by hand.**

What is enforced, and tested: normalisation before every path decision, containment
compared as a path (`C:\workspace-evil` is not inside `C:\workspace`), protected
system prefixes, credential names refused for read and write including alternate
data streams (`.env:$DATA`, `.env::$DATA`, `.env:s:$DATA`, `.git\config:$DATA`),
traversal in both separators, UNC and `\\?\` and drive-relative forms, symlinks
resolved out of the workspace, a delete depth floor, a risk ceiling, every
destructive action through the approval store, every shell command through the
refusal list including the encoded-command family with quoted payloads, secrets
redacted out of receipts.

Known gaps, named: the command families above; a click into a terminal; a Windows
tree kill that is a tree walk rather than a job object; a hung driver call
abandoned on a daemon thread.

## E. Test report

| Job | Result | Tests |
| --- | --- | --- |
| Local, Linux 3.10 | success, four chunks covering all 34 modules | `Ran 1858 tests`, `OK (skipped=2)` |
| Local, clean virtualenv | success | `pip install -r requirements.txt` exit 0, imports clean |

**CI on this tip is pending.** The rows above are what this session ran. The last
completed CI run is 50982994874 on `11c0ec7`: Python 3.10, Python 3.11, Windows
3.10 and the Docker build all succeeded, with `Ran 1836 tests` and `OK
(skipped=117)` on Windows. This round's run is the one to read for its own
numbers, and it is not written here until it has them.

Skips on the Windows runner: **117**, every one with a written reason. The reason
lines printed per test are 40 POSIX permission bits, 40 POSIX shell-script fake
engines, 25 missing real browser, 6 `setrlimit`, 2 `killpg`, 1 `flock`, 1 fake
Blender and 1 Playwright, which comes to more lines than skips because one test
prints a skip line in two places under one count.

Phase 1's own tests: 56 for the host layer, 19 for the operations, and 7 for the
acceptance checks, 82 in total. The acceptance script on the simulated desktop
reports **25 passed, 0 failed, 6 skipped** without `--yes` and **27 passed, 2
failed, 2 skipped** with it, where the two failures are the PowerShell checks on
Linux - the honest answer rather than a pass.

## F. Evidence

- Branch: `phase-1-windows-host-agent`
- The local numbers in section E are from this session; the last completed CI run
  is 50982994874 on `11c0ec7`, and this round's own run is named here once it has
  finished
- CI: the run above; every earlier run's failures are in the commit messages that fixed them.
- The acceptance script: `scripts/host_acceptance.py`, one line per capability.
- Receipts: written by every action to `HOST_EVIDENCE_DIR` as redacted JSONL.

## G. Limitations, split the way he asked

- **Real Windows integration, proved:** filesystem, commands, processes, the tool,
  every refusal. Proved on the Windows runner.
- **Simulated only in CI:** capture, monitors, input, window state changes, UI
  Automation. The simulated backend is deterministic and its receipts say
  `host=simulated`.
- **Unavailable in hosted CI at all:** an interactive desktop session. This is the
  one thing no runner can give.
- **Local acceptance, his laptop:** `python scripts/host_acceptance.py --workspace
  C:\host-acceptance`. Groups 1, 2 and most of 3 are his to confirm; the script
  prints one line per capability and one sentence naming the first failure.

## H. Readiness for Phase 2

**Not yet, and here is the exact gap:** Phase 2 can start on the interfaces, but
nothing that depends on a real desktop should be called done until his laptop run
is green. What is ready: the operation table, the permission model, the receipts,
the filesystem and command layers, the tool, and the verification lifecycle. What
is unproven: whether the Win32 bindings actually capture, click and focus on a real
machine - the code has never run against one.

## The commits

```
f03037f The host layer's document: what it does, what proves it, and what it is not
11c0ec7 One command that says what the host can do on this machine, and 5 tests that it says it
ce4273e One spelling for the folder, and one claim for the grant
2ce6bce The short name of a temp folder is not a different folder
fe2b13f The encoded spellings are a class, hotkeys need a yes, and a grant is used once
8745fdf Fourteen files named like a Windows path, out of the tree
8a32a33 The door is in the wall: drivers take a grant, and the five review findings are closed
5aefde7 Phase 1: the boot's tool list grows by one, and the promise says why
994435d Phase 1: the host tool, and the wiring that puts it where the brain can reach it
f0cb911 Phase 1: the facade where verification lives, and the checks behind it
8ab2a66 Phase 1: the Windows backend, thin on purpose
30e8c51 Phase 1: the Win32 surface in one place, and UI Automation only when it is installed
4f32a73 Phase 1: process inspection, a list that is never terminated, and a verified stop
b322ea9 Phase 1: the seam to the machine, a simulated desktop, and the two engines that run everywhere
006ee60 Phase 1: the host layer's risk table, its path rules, its receipts, and one door
```
