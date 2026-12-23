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
    """One step: what it is for, which capability runs it, and what it needs first.

    ``path`` is the file this step works on. A plan that changes several files has
    one edit step and one review step per file, so the record can prove each file
    separately instead of proving "the change" and leaving the files to trust.
    """

    step_id: str
    capability: str
    summary: str
    depends_on: Tuple[str, ...] = ()
    path: str = ""

    def __post_init__(self) -> None:
        if self.capability not in CAPABILITIES:
            raise PlanError(
                f"step {self.step_id!r} asks for {self.capability!r}, which is not one of "
                f"{sorted(CAPABILITIES)}")
        if not str(self.summary).strip():
            raise PlanError(f"step {self.step_id!r} has no summary, so nobody can read the plan")

    def as_dict(self) -> Dict[str, Any]:
        return {"step_id": self.step_id, "capability": self.capability,
                "summary": self.summary, "depends_on": list(self.depends_on),
                "path": self.path}


@dataclass(frozen=True)
class WorkRequest:
    """What is being asked for, in the terms the plan is built from.

    ``changes`` is the change set: one (path, new content) pair per file. ``path``
    and ``change`` stay as the one-file spelling of the same thing, so a caller
    with one file does not have to build a tuple of one.
    """

    objective: str
    path: str = ""
    change: Optional[str] = None
    verify: bool = True
    review: bool = True
    commit: bool = True
    changes: Tuple[Tuple[str, str], ...] = ()

    def change_set(self) -> Tuple[Tuple[str, str], ...]:
        """Every file this request changes, as (path, content) pairs."""
        pairs: List[Tuple[str, str]] = []
        if self.changes:
            pairs.extend((str(path), str(content)) for path, content in self.changes)
        elif self.change is not None:
            if not str(self.path).strip():
                raise PlanError("a change names the file it changes")
            pairs.append((str(self.path), str(self.change)))
        seen: List[str] = []
        for path, _ in pairs:
            if not path.strip():
                raise PlanError("the change set holds a file with no name")
            if path in seen:
                raise PlanError(f"the change set names {path!r} twice")
            seen.append(path)
        return tuple(pairs)

    def paths(self) -> Tuple[str, ...]:
        return tuple(path for path, _ in self.change_set())

    def phases(self) -> Tuple[str, ...]:
        """The phases this request actually needs, in order. Kept for callers that
        ask what the request is made of without building the plan.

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
        # A cycle is refused here rather than discovered by the runner as a step that
        # never becomes runnable. The order of this tuple is what makes the check
        # possible: every dependency must appear before the step that needs it.
        position = {step.step_id: index for index, step in enumerate(self.steps)}
        for step in self.steps:
            for dependency in step.depends_on:
                if position[dependency] >= position[step.step_id]:
                    raise PlanError(
                        f"step {step.step_id!r} depends on {dependency!r}, which comes at or "
                        "after it; a plan whose dependencies run backwards (or in a cycle) is "
                        "not executable")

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
    """Turn a request into the steps it needs, and nothing more.

    A change set of several files plans one edit and one review per file, a single
    verify after all of them, and a single commit. The verify is single on purpose:
    a project's tests run against the project, and running them once per file would
    report the same run several times as if it were evidence for each file.
    """
    if not isinstance(request, WorkRequest):
        raise PlanError(f"a plan is built from a WorkRequest, not {type(request).__name__}")
    if not str(request.objective).strip():
        raise PlanError("a plan needs an objective; work with no stated goal is not plannable")
    pairs = request.change_set()
    if pairs and not request.verify and not request.review and not request.commit:
        pass
    steps: List[Step] = []
    first_path = pairs[0][0] if pairs else str(request.path or "")

    def add(step_id: str, capability: str, summary: str, *, depends_on: Tuple[str, ...] = (),
            path: str = "") -> Step:
        step = Step(step_id=step_id, capability=capability, summary=summary,
                    depends_on=depends_on, path=path)
        steps.append(step)
        return step

    add("inspect", "code_inspect", _summary("inspect", request), path=first_path)
    if pairs:
        edits: List[str] = []
        for index, (path, _) in enumerate(pairs, start=1):
            step_id = "edit" if len(pairs) == 1 else f"edit-{index}"
            add(step_id, "code_edit", f"write the change to {path}", depends_on=("inspect",),
                path=path)
            edits.append(step_id)
        previous: Tuple[str, ...] = tuple(edits)
        if request.verify:
            add("verify", "code_verify", _summary("verify", request), depends_on=previous)
            previous = ("verify",)
        if request.review:
            reviews: List[str] = []
            for index, (path, _) in enumerate(pairs, start=1):
                step_id = "review" if len(pairs) == 1 else f"review-{index}"
                add(step_id, "code_review", f"read back {path} and say what it now contains",
                    depends_on=previous, path=path)
                reviews.append(step_id)
            previous = tuple(reviews)
        if request.commit:
            add("commit", "commit_prepare", _summary("commit", request), depends_on=previous)
    elif request.verify and str(request.path).strip():
        add("verify", "code_verify", _summary("verify", request), depends_on=("inspect",))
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
