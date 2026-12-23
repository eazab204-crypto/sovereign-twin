"""The plan a workforce run is made of, and the roles it derives.

A fixed list of roles is a list somebody wrote before seeing the work. This is the
other way round: the request says what the change needs, the plan is a sequence of
steps that each name a capability, and the roster is whatever capabilities the
plan actually used. A change that needs one step runs one role.

The capability names are the vocabulary the engineering team already answers for,
so a step is dispatchable exactly when the tree can dispatch it, and the plan
cannot invent a role that does not exist.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

#: The capabilities a step may name, and what each one means in one line. This is
#: the whole vocabulary: a plan that names something else is refused here rather
#: than failing later at dispatch with a routing error nobody planned for.
CAPABILITIES: Dict[str, str] = {
    "code_inspect": "read the tree and the file the change touches",
    "code_edit": "write the change to the file",
    "code_verify": "run the project's own tests and report the verdict",
    "code_review": "read back what was written and say what the file now contains",
    "commit_prepare": "prepare the commit: message, patch and the evidence behind it",
}

#: The order the phases run in, when the plan includes them.
PHASES: Tuple[str, ...] = ("inspect", "edit", "verify", "review", "commit")

#: The capability each phase uses.
PHASE_CAPABILITY: Dict[str, str] = {
    "inspect": "code_inspect", "edit": "code_edit", "verify": "code_verify",
    "review": "code_review", "commit": "commit_prepare",
}


class PlanError(ValueError):
    """The plan is not one a workforce can run."""


@dataclass(frozen=True)
class Step:
    """One step: what it is for, which capability runs it, and what it needs first."""

    step_id: str
    capability: str
    summary: str
    depends_on: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.capability not in CAPABILITIES:
            raise PlanError(
                f"step {self.step_id!r} asks for {self.capability!r}, which is not one of "
                f"{sorted(CAPABILITIES)}")
        if not str(self.summary).strip():
            raise PlanError(f"step {self.step_id!r} has no summary, so nobody can read the plan")

    def as_dict(self) -> Dict[str, Any]:
        return {"step_id": self.step_id, "capability": self.capability,
                "summary": self.summary, "depends_on": list(self.depends_on)}


@dataclass(frozen=True)
class WorkRequest:
    """What is being asked for, in the terms the plan is built from."""

    objective: str
    path: str = ""
    change: Optional[str] = None
    verify: bool = True
    review: bool = True
    commit: bool = True

    def phases(self) -> Tuple[str, ...]:
        """The phases this request actually needs, in order.

        Reading is always worth doing; writing only when there is something to
        write; the rest only when the caller asked for it. This is where a narrow
        request becomes a narrow plan instead of a full pipeline with empty steps.
        """
        chosen: List[str] = ["inspect"]
        if self.change is not None:
            chosen.append("edit")
            if self.verify:
                chosen.append("verify")
            if self.review:
                chosen.append("review")
            if self.commit:
                chosen.append("commit")
        elif self.verify and self.path:
            # No change to write: still worth running the tests on what is there.
            chosen.append("verify")
        return tuple(chosen)


@dataclass(frozen=True)
class WorkPlan:
    """The steps, and the roles the steps imply."""

    objective: str
    steps: Tuple[Step, ...]
    request: Optional[WorkRequest] = None

    def __post_init__(self) -> None:
        if not self.steps:
            raise PlanError("a plan with no steps is not a plan")
        seen: Dict[str, Step] = {}
        for step in self.steps:
            if step.step_id in seen:
                raise PlanError(f"two steps share the id {step.step_id!r}")
            seen[step.step_id] = step
        for step in self.steps:
            for dependency in step.depends_on:
                if dependency not in seen:
                    raise PlanError(
                        f"step {step.step_id!r} depends on {dependency!r}, which is not in "
                        "the plan")

    @property
    def roster(self) -> Tuple[str, ...]:
        """The capabilities the plan used, in the order it first used them.

        This is the roster: not six names chosen in advance, but the roles this
        plan needs. A one-step plan has a one-role roster.
        """
        ordered: List[str] = []
        for step in self.steps:
            if step.capability not in ordered:
                ordered.append(step.capability)
        return tuple(ordered)

    def step(self, step_id: str) -> Step:
        for step in self.steps:
            if step.step_id == step_id:
                return step
        raise KeyError(step_id)

    def as_dict(self) -> Dict[str, Any]:
        return {"objective": self.objective, "steps": [step.as_dict() for step in self.steps],
                "roster": list(self.roster)}


def plan_for(request: WorkRequest) -> WorkPlan:
    """Turn a request into the steps it needs, and nothing more."""
    if not isinstance(request, WorkRequest):
        raise PlanError(f"a plan is built from a WorkRequest, not {type(request).__name__}")
    if not str(request.objective).strip():
        raise PlanError("a plan needs an objective; work with no stated goal is not plannable")
    phases = request.phases()
    if "edit" in phases and not str(request.path).strip():
        raise PlanError("a change names the file it changes")
    steps: List[Step] = []
    previous = ""
    for phase in phases:
        capability = PHASE_CAPABILITY[phase]
        step = Step(
            step_id=phase, capability=capability,
            summary=_summary(phase, request),
            depends_on=(previous,) if previous else ())
        steps.append(step)
        previous = phase
    return WorkPlan(objective=str(request.objective), steps=tuple(steps), request=request)


def _summary(phase: str, request: WorkRequest) -> str:
    path = str(request.path or "the project")
    return {
        "inspect": f"read {path} and the tree around it",
        "edit": f"write the change to {path}",
        "verify": "run the project's own tests",
        "review": f"read back {path} and say what it now contains",
        "commit": "prepare the commit with the evidence behind it",
    }[phase]


def roster_for(plan: WorkPlan) -> Tuple[str, ...]:
    """The roles a plan needs. Kept as a function so a caller does not read the list
    off the plan and then act on a stale copy."""
    return plan.roster
