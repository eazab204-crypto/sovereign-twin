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
import hashlib
import json
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from core.workforce.commit import CommitError, VerifiedCommit
from core.workforce.derive import DerivationError, derive_correction
from core.workforce.diagnose import Diagnosis, diagnose_run
from core.workforce.gitguard import (GitRefusal, GitState, refuse_a_dirty_target,
                                     refuse_an_existing_branch, refuse_a_moved_file)
from core.workforce.plan import Step, WorkPlan
from core.workforce.project import Project
from core.workforce.record import RecordError, WorkRecord

#: What a step of each capability is asked to do, before the step's own inputs.
def _sha256(text: str) -> str:
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


ACTION_FOR_CAPABILITY: Dict[str, str] = {
    "code_inspect": "read", "code_edit": "write", "code_verify": "run",
    "code_review": "review", "commit_prepare": "commit",
}


#: What one run may spend. A loop that cannot name its own ceiling is a loop that
#: ends when somebody notices, and on a laptop that is an incident rather than a
#: bug report. Every number here is a default a caller can lower or raise; the
#: point is that there is one and the record says when it ran out.
@dataclass(frozen=True)
class RunBudget:
    max_steps: int = 24
    max_seconds: float = 900.0
    max_repairs: int = 1
    max_verify_runs: int = 4

    def __post_init__(self) -> None:
        if int(self.max_steps) <= 0:
            raise ValueError("a run budget needs at least one step")
        if float(self.max_seconds) <= 0:
            raise ValueError("a run budget needs a positive wall-clock ceiling")
        if int(self.max_repairs) < 0 or int(self.max_verify_runs) <= 0:
            raise ValueError("repairs cannot be negative and a run needs one test run")

    def as_dict(self) -> Dict[str, Any]:
        return {"max_steps": int(self.max_steps), "max_seconds": float(self.max_seconds),
                "max_repairs": int(self.max_repairs),
                "max_verify_runs": int(self.max_verify_runs)}


@dataclass
class RunOutcome:
    """What a run ended with: the record, and the first thing that stopped it."""

    record: WorkRecord
    stopped_at: str = ""
    stopped_because: str = ""
    completed: bool = False
    spent: Dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        return {"completed": self.completed, "stopped_at": self.stopped_at,
                "stopped_because": self.stopped_because, "spent": dict(self.spent),
                "record": self.record.as_dict()}


class WorkforceRunner:
    """One run of one plan against one project."""

    def __init__(self, *, bridge: Any, project: Project, record: Optional[WorkRecord] = None,
                 repair: Optional[Callable[[Mapping[str, Any]], Optional[str]]] = None,
                 commit_message: str = "", budget: Optional[RunBudget] = None,
                 code_map: Any = None, pull_request: Optional[Dict[str, str]] = None,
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
        self.budget = budget if budget is not None else RunBudget()
        #: The project's own syntax tree, used to turn a failing line into the file
        #: that defines what it called. Built once, from the project, on first use.
        self._code_map = code_map
        #: The pull request to prepare, when the caller wants one: base, head, title,
        #: body. Preparing it is all this does - opening it is a person's decision.
        self.pull_request = dict(pull_request or {})
        self.max_repairs = int(self.budget.max_repairs)
        self.clock = clock
        self._contents: Dict[str, str] = {}
        self._path = ""

    # ------------------------------------------------------------------- run
    def run(self, plan: WorkPlan) -> RunOutcome:
        if not isinstance(plan, WorkPlan):
            raise TypeError(f"a run is driven by a WorkPlan, not {type(plan).__name__}")
        # The runner does not trust the plan builder to have produced a sane plan. It
        # checks the one it was handed: ids, dependencies that exist, and no dependency
        # that runs at or after the step that needs it.
        self._validate(plan)
        self.record.objective = plan.objective
        self._started = self.clock()
        self._steps_run = 0
        self._verify_runs = 0
        self._completed: List[str] = []
        #: A step whose own attempt failed but whose repair later proved the change.
        #: The dependency is satisfied by the repair, and the record still shows the
        #: original attempt as the refusal it was.
        self._superseded: Dict[str, str] = {}
        # Read once, from the project, before anything is written: a guard that asks
        # git after the edit is a guard that reports the damage.
        self._git = GitState.read(self.project)
        request = plan.request
        pairs = request.change_set() if request is not None else ()
        self._contents = {path: content for path, content in pairs}
        self._path = pairs[0][0] if pairs else (str(request.path) if request is not None else "")
        self._paths = [path for path, _ in pairs]
        repairs = 0
        for step in plan.steps:
            over = self._over_budget(step.step_id)
            if over is not None:
                return over
            blocked = self._blocked_by(step)
            if blocked is not None:
                reason = (f"step {step.step_id!r} needs {blocked!r} to have completed, and it "
                          "has not")
                self.record.refuse(step.step_id, reason, role="plan")
                return RunOutcome(record=self.record, stopped_at=step.step_id,
                                  stopped_because=reason, spent=self.spent())
            guard = self._guard(step)
            if guard is not None:
                return guard
            outcome = self._run_step(step)
            if outcome is not None:
                return outcome
            # A step counts as completed only when it reached the last state its
            # capability has. A red verify has not: it is recorded as a refusal, and a
            # step that depends on it must not run on the strength of it having tried.
            if self._reached_its_end(step):
                self._completed.append(step.step_id)
            if step.capability == "code_verify":
                stopped = self._after_verify(plan, step, repairs)
                if stopped is not None:
                    return stopped
                repairs += 1
        sealed = self._seal()
        if sealed is not None:
            return sealed
        return RunOutcome(record=self.record, completed=True, spent=self.spent())

    def _validate(self, plan: WorkPlan) -> None:
        """Refuse a plan that cannot be executed as written."""
        seen: Dict[str, int] = {}
        for index, step in enumerate(plan.steps):
            if step.step_id in seen:
                raise ValueError(f"two steps share the id {step.step_id!r}")
            seen[step.step_id] = index
        for step in plan.steps:
            for dependency in step.depends_on:
                if dependency not in seen:
                    raise ValueError(
                        f"step {step.step_id!r} depends on {dependency!r}, which is not in "
                        "the plan")
                if seen[dependency] >= seen[step.step_id]:
                    raise ValueError(
                        f"step {step.step_id!r} depends on {dependency!r}, which comes at or "
                        "after it; this plan is a cycle or runs backwards")

    def _reached_its_end(self, step: Step) -> bool:
        """Whether a step got all the way to the last state its capability has."""
        from core.workforce.record import PROGRESSION

        progression = PROGRESSION.get(step.capability, ("proposed",))
        return self.record.state_of(step.step_id) == progression[-1]

    def _blocked_by(self, step: Step) -> Optional[str]:
        """The prerequisite of this step that has not completed, if there is one."""
        for dependency in step.depends_on:
            if dependency in self._completed or dependency in self._superseded:
                continue
            return dependency
        return None

    def _over_budget(self, step_id: str) -> Optional[RunOutcome]:
        """The ceiling, checked before a step rather than after it.

        Checked before, so a run that is out of budget does not spend one more
        dispatch finding out, and so the step that did not run is named in the
        record as the one the budget stopped.
        """
        spent = self.spent()
        reason = ""
        if self._steps_run >= int(self.budget.max_steps):
            reason = (f"the run budget is {int(self.budget.max_steps)} steps and it has "
                      "spent them")
        elif spent["seconds"] > float(self.budget.max_seconds):
            reason = (f"the run budget is {float(self.budget.max_seconds):g} seconds and it "
                      f"has spent {spent['seconds']:.1f}")
        elif (step_id and self._verify_runs >= int(self.budget.max_verify_runs)
              and step_id.endswith("verify")):
            reason = (f"the run budget allows {int(self.budget.max_verify_runs)} test runs and "
                      "it has spent them")
        if not reason:
            return None
        self.record.refuse(step_id, reason, role="budget")
        return RunOutcome(record=self.record, stopped_at=step_id, stopped_because=reason,
                          spent=spent)

    def spent(self) -> Dict[str, Any]:
        """What the run has used so far, in the terms the budget is written in."""
        return {"steps": self._steps_run, "verify_runs": self._verify_runs,
                "seconds": max(0.0, self.clock() - self._started),
                "budget": self.budget.as_dict()}

    def _run_step(self, step: Step) -> Optional[RunOutcome]:
        """Run one step and move it as far as its evidence allows."""
        self._steps_run += 1
        if step.capability == "code_verify":
            self._verify_runs += 1
        if self.record.state_of(step.step_id) is None:
            self.record.propose(step)
        inputs = self._inputs(step)
        if inputs is None:
            self.record.refuse(step.step_id, "this step has nothing to act on",
                               role=step.capability)
            return RunOutcome(record=self.record, stopped_at=step.step_id,
                              stopped_because="this step has nothing to act on",
                              spent=self.spent())
        result = self.bridge.run(step.capability, inputs, workspace_root=self.project.root)
        status = str(getattr(result, "status", ""))
        if status == "needs_approval":
            reason = "the host gated this step and the owner has not approved it"
            self.record.refuse(step.step_id, reason, role=step.capability)
            return RunOutcome(record=self.record, stopped_at=step.step_id,
                              stopped_because=reason, spent=self.spent())
        if not getattr(result, "ok", False):
            reason = str(getattr(result, "error", "") or f"the step finished as {status}")
            self.record.refuse(step.step_id, reason, role=step.capability)
            return RunOutcome(record=self.record, stopped_at=step.step_id,
                              stopped_because=reason)
        output = dict(getattr(result, "output", {}) or {})
        if step.capability == "code_review":
            reviewed = dict(output.get("reviewed") or {})
            regressions = list(reviewed.get("regressions") or [])
            if regressions:
                # A review that found a call site the change breaks is not a step
                # that passed with a note. It stops the run, and the reason names the
                # sites, because a commit prepared over a broken call is worse than
                # no commit at all.
                reason = "; ".join(str(item.get("reason")) for item in regressions)[:600]
                self.record.refuse(step.step_id,
                                   f"the review found a regression: {reason}",
                                   role="code_review", evidence=reviewed)
                return RunOutcome(record=self.record, stopped_at=step.step_id,
                                  stopped_because=f"the review found a regression: {reason}",
                                  spent=self.spent())
        try:
            self._record_evidence(step, output)
        except RecordError as exc:
            self.record.refuse(step.step_id, str(exc), role=step.capability)
            return RunOutcome(record=self.record, stopped_at=step.step_id,
                              stopped_because=str(exc), spent=self.spent())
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
                        # The digest of what the run printed, so a commit binds the
                        # output it was justified by and not only its exit code.
                        "stdout_sha256": _sha256(
                            f"{run.get('stdout', '')}{run.get('stderr', '')}"),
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
                "definitions": list(reviewed.get("definitions") or []),
                # What the review read in the rest of the project travels with the
                # evidence: a review that reported a reference count and did not keep
                # it is a review nobody can check afterwards.
                "references": list(reviewed.get("references") or []),
                "regressions": list(reviewed.get("regressions") or []),
                "cannot_tell": list(reviewed.get("cannot_tell") or [])})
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
        # Not "no repair callable" - the derivation is the first way a correction is
        # found, and a run with no callable at all can still correct a defect.
        if repairs >= self.max_repairs or failure is None:
            return RunOutcome(record=self.record, stopped_at=step.step_id,
                              stopped_because=(failure or {}).get("reason")
                              or "the run could not be continued", spent=self.spent())
        run = dict(failure.get("evidence") or {})
        diagnosis = diagnose_run(run, self.project, code_map=self._map())
        self.record.refuse(step.step_id, f"the failure was read: {diagnosis.summary()}",
                           role="diagnosis", evidence=diagnosis.as_dict())

        # First the correction the failure itself determines, then the caller's repair.
        # The derived one comes first because it is the system's own work: the file, the
        # expression and the value all come from the failure and the syntax tree.
        correction = None
        derivation_reason = ""
        try:
            correction = derive_correction(self.project, diagnosis.as_dict())
        except DerivationError as exc:
            derivation_reason = str(exc)
        if correction is not None:
            self.record.refuse(step.step_id,
                               f"the correction was derived: {correction.expression}",
                               role="derive", evidence=correction.as_dict())
            repair_path, corrected = correction.path, correction.content
        else:
            if self.repair is None:
                return RunOutcome(record=self.record, stopped_at=step.step_id,
                                  stopped_because=(f"the failure was read and no correction "
                                                   f"could be derived: {derivation_reason}"),
                                  spent=self.spent())
            corrected = self.repair({"step_id": step.step_id,
                                     "reason": failure.get("reason"),
                                     "run": run,
                                     "diagnosis": diagnosis.as_dict()})
            repair_path = self._changed_path()
            if isinstance(corrected, (tuple, list)) and len(corrected) == 2:
                repair_path, corrected = str(corrected[0]), corrected[1]
            if not isinstance(corrected, str) or not corrected.strip():
                return RunOutcome(record=self.record, stopped_at=step.step_id,
                                  stopped_because=("the failure was read and no fix could be "
                                                   "named"), spent=self.spent())
        attempt = f"repair-{repairs + 1}"
        edit = Step(step_id=attempt, capability="code_edit",
                    summary=f"write the corrected change to {repair_path}",
                    depends_on=(step.step_id,), path=repair_path)
        verify = Step(step_id=f"{attempt}-verify", capability="code_verify",
                      summary="run the project's own tests again", depends_on=(attempt,))
        # The steps are proposed by the run itself when it reaches them; proposing
        # them here as well put two "proposed" entries in the record for one step.
        self._contents[repair_path] = corrected
        if repair_path not in self._paths:
            self._paths.append(repair_path)
        # A correction for a different file than the failure points at is not a
        # diagnosis, it is a guess that happened to compile. The traceback and the
        # syntax tree said where the defect is; a fix elsewhere is refused.
        if diagnosis.located and repair_path != diagnosis.blame_file:
            reason = (f"the failure points at {diagnosis.blame_file} and the fix names "
                      f"{repair_path}, so it is not a fix for this failure")
            self.record.refuse(step.step_id, reason, role="diagnosis",
                               evidence=diagnosis.as_dict())
            return RunOutcome(record=self.record, stopped_at=step.step_id,
                              stopped_because=reason, spent=self.spent())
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
            over = self._over_budget(follow.step_id)
            if over is not None:
                return over
            outcome = self._run_step(follow)
            if outcome is not None:
                return outcome
            if self._reached_its_end(follow):
                self._completed.append(follow.step_id)
        if self.record.state_of(verify.step_id) != "tested":
            return RunOutcome(record=self.record, stopped_at=verify.step_id,
                              stopped_because="the corrected change still fails the tests",
                              spent=self.spent())
        # The repair's run is what proves the change now, so the steps that depended on
        # the failed verify may proceed - on the repair, not on the failure.
        self._superseded[step.step_id] = verify.step_id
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
            return {"action": "review", "path": path,
                    "removed": self._removed_for(path)}
        return None

    def _guard(self, step: Step) -> Optional[RunOutcome]:
        """The work that is already there, before a step is allowed to touch it."""
        if step.capability != "code_edit" or not step.path:
            return None
        try:
            refuse_a_dirty_target(self._git, step.path)
        except GitRefusal as exc:
            self.record.refuse(step.step_id, str(exc), role="git",
                               evidence=self._git.as_dict())
            return RunOutcome(record=self.record, stopped_at=step.step_id,
                              stopped_because=str(exc), spent=self.spent())
        return None

    def _seal(self) -> Optional[RunOutcome]:
        """Bind the change to its evidence, and prepare the pull request.

        Only after a commit step: a plan that stops at a review has no commit to
        seal, and sealing one would be inventing the last step of the plan.
        """
        if self.record.state_of("commit") != "committed":
            return None
        committed = self.record.evidence_for("commit", "committed") or {}
        message = str(committed.get("message") or self.commit_message or "workforce change")
        try:
            verified = VerifiedCommit.build(self.record, message)
        except CommitError as exc:
            self.record.refuse("commit", str(exc), role="commit_prepare")
            return RunOutcome(record=self.record, stopped_at="commit",
                              stopped_because=str(exc), spent=self.spent())
        # The file may have moved since the review read it - another process, another
        # run. A commit over a version nobody read is refused here, not noticed later.
        for item in verified.files:
            try:
                refuse_a_moved_file(self._git, str(item.get("path")),
                                    item.get("reviewed_sha256"),
                                    self.project.sha256(str(item.get("path"))))
            except GitRefusal as exc:
                self.record.refuse("commit", str(exc), role="git",
                                   evidence=self._git.as_dict())
                return RunOutcome(record=self.record, stopped_at="commit",
                                  stopped_because=str(exc), spent=self.spent())
        bundle = verified.as_dict()
        stored = None
        try:
            stored = self.project.write_text(
                f".workforce/commits/{verified.commit_id[:12]}.json",
                json.dumps(bundle, indent=2, sort_keys=True) + "\n")
        except Exception as exc:  # noqa: BLE001 - a bundle that cannot be stored stops the run
            self.record.refuse("commit", f"the evidence bundle could not be stored: {exc}",
                               role="commit_prepare")
            return RunOutcome(record=self.record, stopped_at="commit",
                              stopped_because=f"the evidence bundle could not be stored: {exc}",
                              spent=self.spent())
        self.record.sealed = {"commit_id": verified.commit_id,
                              "bundle": stored.get("path")}
        if self.pull_request:
            try:
                refuse_an_existing_branch(self._git, self.pull_request.get("head", ""))
            except GitRefusal as exc:
                self.record.refuse("commit", str(exc), role="git",
                                   evidence=self._git.as_dict())
                return RunOutcome(record=self.record, stopped_at="commit",
                                  stopped_because=str(exc), spent=self.spent())
            try:
                payload = verified.pull_request(**{key: self.pull_request.get(key, "")
                                                   for key in ("base", "head", "title",
                                                               "body")})
                written = self.project.write_text(
                    f".workforce/pulls/{payload['id'][:12]}.json",
                    json.dumps(payload, indent=2, sort_keys=True) + "\n")
            except (CommitError, Exception) as exc:  # noqa: BLE001 - reported, not swallowed
                self.record.refuse("commit", f"the pull request could not be prepared: {exc}",
                                   role="commit_prepare")
                return RunOutcome(record=self.record, stopped_at="commit",
                                  stopped_because=(
                                      f"the pull request could not be prepared: {exc}"),
                                  spent=self.spent())
            self.record.sealed["pull_request"] = written.get("path")
            self.record.sealed["pull_request_id"] = payload["id"]
            self.record.sealed["pull_request_opened"] = False
        return None

    def _removed_for(self, path: str) -> List[str]:
        """The names this change deleted from ``path``, read from the diff it wrote.

        The reviewer is told what the change removed, because the diff is the only
        place that says so: the file on disk no longer contains the name, and a map
        of the tree as it stands cannot tell that it ever did.
        """
        import re

        written = self.record.latest("written", path=path) or {}
        names: List[str] = []
        for line in str(written.get("diff") or "").splitlines():
            if not line.startswith("-") or line.startswith("---"):
                continue
            found = re.match(r"^-\s*(?:async\s+)?(?:def|class)\s+([A-Za-z_]\w*)", line)
            if found and found.group(1) not in names:
                names.append(found.group(1))
        return names

    def _map(self) -> Any:
        """The project's syntax tree, built once and reused for every diagnosis."""
        if self._code_map is None:
            from core.code_map import CodeMap

            try:
                self._code_map = CodeMap.build(self.project.root)
            except Exception:  # noqa: BLE001 - no map is a worse diagnosis, not a crash
                self._code_map = False
        return self._code_map or None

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
