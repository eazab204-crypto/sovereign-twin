# Phase 2: the software engineering workforce

This is the workforce phase. It is not the earlier phase that `sovereign-twin-phase2-report.md`
describes, which was memory and skills; that report keeps its own numbering and its own
branch, and nothing here renames it.

## What the phase is for

A team that can read a repository and propose a change is not a workforce. The change has
to be written, the project's own tests have to run, a failure has to be read and answered,
the result has to be looked at, and a commit has to be prepared - and at every one of those
steps the record has to say which role held the step and what proved it.

## The pieces, and what each one is not

| Piece | Where | What it does | What it does not do |
| --- | --- | --- | --- |
| the project | `core/workforce/project.py` | one root, one declared test command, writes that cannot leave the root | follow a symlink, write an executable, run a shell |
| the command | `core/workforce/command.py` | runs the project's own test command as a process | choose the command, or invent a verdict from the text |
| the guards | `core/proc.py` | scrubbed environment, resource caps, tree kill, output cap | run anything itself |
| the write tier | `core/agents/teams/engineering.py` | `write`, `run`, `review`, `commit` on the team that already inspects | start a shell, reach the network, or claim the approval floor |
| the plan | `core/workforce/plan.py` | steps that name capabilities, and the roster those steps imply | hold a fixed list of roles |
| the record | `core/workforce/record.py` | proposed, written, tested, reviewed, committed, each with its evidence | let a state be claimed without the evidence its name requires |
| the run | `core/workforce/runner.py` | dispatches each step through the existing bridge | decide that an action is allowed |

## The evidence rule

A step moves only on evidence:

* `written` needs the digest before and after, and the diff;
* `tested` needs the run: the command, the exit code, and `passed: true`. A red run is
  recorded as a refusal with the run's own output, never as a tested step;
* `reviewed` needs the digest that was read back, and it has to be the digest the write
  left;
* `committed` needs the write, the run and the review for that path already in the record.

## The demo

`python3 scripts/workforce_demo.py` copies `tests/fixtures/workforce-demo` to a temporary
directory and runs the whole thing on the copy: a deliberately wrong fix, the project's own
tests failing for real, the failure read, the corrected fix, the tests passing, the file
read back, and a commit prepared inside the project. The fixture is a fixture - this
repository's own test project, not anybody's real code - and it is copied before anything
runs, so the tree is never modified.

The repair step in the demo is a stand-in for a model: it takes the corrected file from the
fixture, after checking the failure it was handed names a failing test. What the demo
proves is the pipeline, not the intelligence in the middle of it.

## Reused, not rebuilt

The registry, the sub-agent contract and its approval floor, the bridge with its
hash-chained audit, the sandbox's child-process guards, and the GitHub connector were all
here before this phase. The workforce consumes them: every step is a dispatch, so routing,
schema validation, the gate and the audit happen where they already happened.
