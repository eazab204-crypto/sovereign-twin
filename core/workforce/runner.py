"""Running a plan: each step goes to the role that answers for its capability.

The runner does not decide what is allowed. Every step is dispatched through the
existing :class:`~core.agents.orchestrator.SubAgentBridge`, so routing, the
contract's schema check, the host's approval floor and the hash-chained audit all
happen where they already happened for every other team. What the runner adds is
the record: which role held which step, and the evidence each state was reached on.

A step that cannot move stops the run. A red test run is not a tested step, and a
gate that says no is not a step that ran, so the record says which of those
happened and the run ends there rather than carrying on to a commit that nothing
behind it supports.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from core.workforce.plan import Step, WorkPlan
from core.workforce.project import Project
from core.workforce.record import RecordError, WorkRecord

#: What a step of each capability is asked to do, before the step's own inputs.
ACTION_FOR_CAPABILITY: Dict[str, str] = {
    "code_inspect": "read", "code_edit": "write", "code_verify": "run",
    "code_review": "review", "commit_prepare": "commit",
}


@dataclass
class RunOutcome:
    """What a run ended with: the record, and the first thing that stopped it."""

    record: WorkRecord
    stopped_at: str = ""
    stopped_because: str = ""
    completed: bool = False

    def as_dict(self) -> Dict[str, Any]:
        return {"completed": self.completed, "stopped_at": self.stopped_at,
                "stopped_because": self.stopped_because,
                "record": self.record.as_dict()}


class WorkforceRunner:
    """One run of one plan against one project."""

    def __init__(self, *, bridge: Any, project: Project, record: Optional[WorkRecord] = None,
                 repair: Optional[Callable[[Mapping[str, Any]], Optional[str]]] = None,
                 commit_message: str = "", max_repairs: int = 1,
                 clock: Callable[[], float] = time.time) -> None:
        self.bridge = bridge
        self.project = project
        self.record = record if record is not None else WorkRecord(clock=clock)
        #: Called with the failing run's evidence when the tests come back red. It
        #: returns the corrected file content, or None when it cannot say what the
        #: fix is - in which case the run stops with the failure in the record
        #: rather than pretending the next attempt would be different.
        self.repair = repair
        self.commit_message = commit_message
        self.max_repairs = int(max_repairs)
        self.clock = clock
        self._contents: Dict[str, str] = {}
        self._path = ""

    # ------------------------------------------------------------------- run
    def run(self, plan: WorkPlan) -> RunOutcome:
        if not isinstance(plan, WorkPlan):
            raise TypeError(f"a run is driven by a WorkPlan, not {type(plan).__name__}")
        self.record.objective = plan.objective
        request = plan.request
        pairs = request.change_set() if request is not None else ()
        self._contents = {path: content for path, content in pairs}
        self._path = pairs[0][0] if pairs else (str(request.path) if request is not None else "")
        self._paths = [path for path, _ in pairs]
        repairs = 0
        for step in plan.steps:
            outcome = self._run_step(step)
            if outcome is not None:
                return outcome
            if step.capability == "code_verify":
                stopped = self._after_verify(plan, step, repairs)
                if stopped is not None:
                    return stopped
                repairs += 1
        return RunOutcome(record=self.record, completed=True)

    def _run_step(self, step: Step) -> Optional[RunOutcome]:
        """Run one step and move it as far as its evidence allows."""
        if self.record.state_of(step.step_id) is None:
            self.record.propose(step)
        inputs = self._inputs(step)
        if inputs is None:
            self.record.refuse(step.step_id, "this step has nothing to act on",
                               role=step.capability)
            return RunOutcome(record=self.record, stopped_at=step.step_id,
                              stopped_because="this step has nothing to act on")
        result = self.bridge.run(step.capability, inputs, workspace_root=self.project.root)
        status = str(getattr(result, "status", ""))
        if status == "needs_approval":
            reason = "the host gated this step and the owner has not approved it"
            self.record.refuse(step.step_id, reason, role=step.capability)
            return RunOutcome(record=self.record, stopped_at=step.step_id,
                              stopped_because=reason)
        if not getattr(result, "ok", False):
            reason = str(getattr(result, "error", "") or f"the step finished as {status}")
            self.record.refuse(step.step_id, reason, role=step.capability)
            return RunOutcome(record=self.record, stopped_at=step.step_id,
                              stopped_because=reason)
        output = dict(getattr(result, "output", {}) or {})
        try:
            self._record_evidence(step, output)
        except RecordError as exc:
            self.record.refuse(step.step_id, str(exc), role=step.capability)
            return RunOutcome(record=self.record, stopped_at=step.step_id,
                              stopped_because=str(exc))
        if step.capability == "code_verify" and output.get("passed") is not True:
            # The run happened and said no. The record keeps the refusal with the
            # run's own evidence, so the failure that follows is readable - and the
            # decision about what to do next belongs to the caller, which may have a
            # repair to try before it stops the run.
            run = dict(output.get("run") or {})
            self.record.refuse(
                step.step_id,
                f"the project's tests failed: exit {run.get('exit_code')}",
                role=step.capability, evidence=run)
        return None

    # --------------------------------------------------------------- evidence
    def _record_evidence(self, step: Step, output: Mapping[str, Any]) -> None:
        capability = step.capability
        if capability == "code_edit":
            written = dict(output.get("written") or {})
            self.record.advance(step.step_id, "written", role=capability, evidence={
                "path": written.get("path"), "sha256": written.get("sha256"),
                "before_sha256": written.get("before_sha256"),
                "diff": written.get("diff"), "created": written.get("created")})
            self._contents.pop(str(written.get("path")), None)
            return
        if capability == "code_verify":
            run = dict(output.get("run") or {})
            evidence = {"command": list(run.get("command") or []),
                        "exit_code": run.get("exit_code"),
                        "passed": bool(output.get("passed")),
                        "duration_seconds": run.get("duration_seconds"),
                        "timed_out": run.get("timed_out"),
                        # A single run proves the project after every edit, so its
                        # evidence is filed against each file it was run for: that
                        # is what makes the per-file commit check honest.
                        "path": self._changed_path(),
                        "paths": list(self._paths or [self._changed_path()])}
            if output.get("passed") is True:
                self.record.advance(step.step_id, "tested", role=capability, evidence=evidence)
            return
        if capability == "code_review":
            reviewed = dict(output.get("reviewed") or {})
            self.record.advance(step.step_id, "reviewed", role=capability, evidence={
                "path": reviewed.get("path"), "sha256": reviewed.get("sha256"),
                "definitions": list(reviewed.get("definitions") or [])})
            return
        if capability == "commit_prepare":
            commit = dict(output.get("commit") or {})
            self.record.advance(step.step_id, "committed", role=capability, evidence={
                "commit_id": commit.get("commit_id"), "message": commit.get("message"),
                "patch": commit.get("patch"), "files": list(commit.get("files") or []),
                "path": commit.get("path"), "sha256": commit.get("sha256")})
            return
        # An inspect step has no state of its own beyond being proposed and run;
        # what it found is the project's tree, which the next step reads directly.
        return

    def _after_verify(self, plan: WorkPlan, step: Step,
                      repairs: int) -> Optional[RunOutcome]:
        """Decide what a red or green verify means for the rest of the run."""
        state = self.record.state_of(step.step_id)
        if state == "tested":
            return None
        failure = None
        for refusal in reversed(self.record.refusals):
            if refusal.get("step_id") == step.step_id:
                failure = refusal
                break
        if self.repair is None or repairs >= self.max_repairs or failure is None:
            return RunOutcome(record=self.record, stopped_at=step.step_id,
                              stopped_because=(failure or {}).get("reason")
                              or "the run could not be continued")
        corrected = self.repair({"step_id": step.step_id,
                                 "reason": failure.get("reason"),
                                 "run": dict(failure.get("evidence") or {})})
        # A repair may say which file it fixes - a stack trace names one - or it
        # may answer for the file the failed step was working on.
        repair_path = self._changed_path()
        if isinstance(corrected, (tuple, list)) and len(corrected) == 2:
            repair_path, corrected = str(corrected[0]), corrected[1]
        if not isinstance(corrected, str) or not corrected.strip():
            return RunOutcome(record=self.record, stopped_at=step.step_id,
                              stopped_because="the failure was read and no fix could be named")
        attempt = f"repair-{repairs + 1}"
        edit = Step(step_id=attempt, capability="code_edit",
                    summary=f"write the corrected change to {repair_path}",
                    depends_on=(step.step_id,), path=repair_path)
        verify = Step(step_id=f"{attempt}-verify", capability="code_verify",
                      summary="run the project's own tests again", depends_on=(attempt,))
        self.record.propose(edit)
        self.record.propose(verify)
        self._contents[repair_path] = corrected
        if repair_path not in self._paths:
            self._paths.append(repair_path)
        for follow in (edit, verify):
            outcome = self._run_step(follow)
            if outcome is not None:
                return outcome
        if self.record.state_of(verify.step_id) != "tested":
            return RunOutcome(record=self.record, stopped_at=verify.step_id,
                              stopped_because="the corrected change still fails the tests")
        # The rest of the plan runs after the repair, against the repaired file.
        return None

    # ----------------------------------------------------------------- inputs
    def _inputs(self, step: Step) -> Optional[Dict[str, Any]]:
        action = ACTION_FOR_CAPABILITY.get(step.capability)
        if action is None:
            return None
        if step.capability == "code_verify":
            return {"action": "run"}
        if step.capability == "commit_prepare":
            paths = [path for path in self._paths if path]
            if not paths:
                return None
            return {"action": "commit", "paths": paths,
                    "message": self.commit_message or f"change {', '.join(paths)}"}
        path = step.path or self._changed_path()
        if not path:
            return None
        if step.capability == "code_inspect":
            return {"action": "read", "path": path}
        if step.capability == "code_edit":
            content = self._contents.get(path)
            if content is None:
                return None
            return {"action": "write", "path": path, "content": content}
        if step.capability == "code_review":
            return {"action": "review", "path": path}
        return None

    def _changed_path(self) -> str:
        """The file this run changes, from the plan's request and nowhere else."""
        return self._path

    def _last_run_evidence(self) -> Dict[str, Any]:
        for transition in reversed(self.record.transitions):
            if transition.state == "tested":
                return dict(transition.evidence)
        return {}

    # The path the run changes comes from the plan's request; kept as a property so
    # a repair step and the steps after it all read the same file.
    @property
    def path(self) -> str:
        return self._changed_path()
