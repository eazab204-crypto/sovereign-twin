"""Which role held which step, and what proves it moved.

The distinction this file exists for is the one that gets lost: proposed is not
written, written is not tested, tested is not reviewed, reviewed is not committed.
Each one is a separate state with its own evidence, and a state cannot be claimed
without the evidence its name requires:

* ``written`` needs the digest before and after, and the diff;
* ``tested`` needs a run - an exit code, the command that produced it, and whether
  it passed. A test claim with no run behind it is refused here, not argued about
  later;
* ``reviewed`` needs the digest that was read back, and it has to be the digest the
  write left, so a review of some other version of the file is not a review;
* ``committed`` needs the tested and reviewed states already in the record, and the
  patch that was prepared.

The record is append-only. A transition is written once, with its evidence and its
time; nothing is edited afterwards, so a reader can see the order things happened
in rather than the order somebody wanted them to have happened in.
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

#: The states a step moves through, in order.
STATES: Tuple[str, ...] = ("proposed", "written", "tested", "reviewed", "committed")

#: The states each capability's step passes through. A step is not a generic
#: container that happens to stop at a state: a verify step is tested and never
#: "written", and demanding that it pass through "written" first would make the
#: record describe work nobody did. What holds the sequence together across steps
#: is the cross-check below: a commit needs a write, a run and a review for its
#: path before it can be claimed.
PROGRESSION: Dict[str, Tuple[str, ...]] = {
    "code_inspect": ("proposed",),
    "code_plan": ("proposed",),
    "code_edit": ("proposed", "written"),
    "code_verify": ("proposed", "tested"),
    "code_review": ("proposed", "reviewed"),
    "commit_prepare": ("proposed", "committed"),
}

#: What the evidence for each state has to contain. The key is the state, the
#: value is the fields that state cannot be claimed without.
REQUIRED_EVIDENCE: Dict[str, Tuple[str, ...]] = {
    "proposed": ("step_id", "capability", "summary"),
    "written": ("path", "sha256", "before_sha256", "diff"),
    "tested": ("command", "exit_code", "passed"),
    "reviewed": ("path", "sha256"),
    "committed": ("commit_id", "message", "patch", "files"),
}


class RecordError(ValueError):
    """The record refused a transition."""


def _digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, default=str).encode("utf-8")).hexdigest()


@dataclass
class Transition:
    """One move, with the evidence that justified it."""

    step_id: str
    state: str
    role: str
    evidence: Dict[str, Any]
    at: float
    note: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {"step_id": self.step_id, "state": self.state, "role": self.role,
                "evidence": dict(self.evidence), "at": self.at, "note": self.note}


@dataclass
class WorkRecord:
    """The record of one run: its plan, its steps, and every move with its evidence."""

    objective: str = ""
    transitions: List[Transition] = field(default_factory=list)
    refusals: List[Dict[str, Any]] = field(default_factory=list)
    #: What the run sealed at the end: the verified commit's id, where its evidence
    #: bundle went, and the prepared pull request. Empty until a commit is sealed.
    sealed: Dict[str, Any] = field(default_factory=dict)
    clock: Callable[[], float] = field(default=time.time)

    # --------------------------------------------------------------- writing
    def propose(self, step: Any) -> Transition:
        """Put a step in the record as proposed, before any role touches it."""
        evidence = {"step_id": step.step_id, "capability": step.capability,
                    "summary": step.summary}
        return self._append(step.step_id, "proposed", role="plan", evidence=evidence)

    def advance(self, step_id: str, state: str, *, role: str,
                evidence: Mapping[str, Any], note: str = "") -> Transition:
        """Move a step to ``state``, if the evidence for that state is really there."""
        if state not in STATES:
            raise RecordError(f"{state!r} is not one of the states {list(STATES)}")
        if state == "proposed":
            raise RecordError("a step is proposed once, by the plan; it is not re-proposed")
        current = self.state_of(step_id)
        if current is None:
            raise RecordError(
                f"step {step_id!r} is not in this record, so it cannot be advanced")
        progression = self.progression_of(step_id)
        if state not in progression:
            raise RecordError(
                f"a {self.capability_of(step_id)!r} step reaches {list(progression[1:]) or 'no further state'}, "
                f"not {state}")
        expected = progression[progression.index(current) + 1] \
            if progression.index(current) + 1 < len(progression) else None
        if expected is None:
            raise RecordError(
                f"step {step_id!r} is already {current}, which is as far as it goes")
        if state != expected:
            # One state at a time, in order. "tested then written" and "committed
            # straight from proposed" are both a record that reads as if the work
            # happened, which is worse than a record that admits it did not.
            raise RecordError(
                f"step {step_id!r} is {current}; the next state it can reach is {expected}, "
                f"not {state}")
        cleaned = dict(evidence or {})
        missing = [key for key in REQUIRED_EVIDENCE[state] if key not in cleaned]
        if missing:
            raise RecordError(
                f"{state} for step {step_id!r} needs {missing}; a state is not claimed "
                "without the evidence its name requires")
        if state == "tested":
            self._check_the_run(step_id, cleaned)
        if state == "reviewed":
            self._check_the_review(step_id, cleaned)
        if state == "committed":
            self._check_the_commit(step_id, cleaned)
        return self._append(step_id, state, role=role, evidence=cleaned, note=note)

    def refuse(self, step_id: str, reason: str, *, role: str = "",
               evidence: Optional[Mapping[str, Any]] = None) -> None:
        """Record a step that could not move, and why. A refusal is a fact too.

        The evidence of what it saw goes with it: a refusal that only says "the
        tests failed" leaves the next attempt with nothing to read, which is how a
        failure gets retried instead of diagnosed.
        """
        self.refusals.append({"step_id": step_id, "role": role, "reason": str(reason),
                              "evidence": dict(evidence or {}), "at": self.clock()})

    # ------------------------------------------------------------- questions
    def capability_of(self, step_id: str) -> str:
        for transition in self.transitions:
            if transition.step_id == step_id and transition.state == "proposed":
                return str(transition.evidence.get("capability", ""))
        return ""

    def progression_of(self, step_id: str) -> Tuple[str, ...]:
        """The states this step can reach, from the capability the plan gave it."""
        return PROGRESSION.get(self.capability_of(step_id), ("proposed",))

    def state_of(self, step_id: str) -> Optional[str]:
        for transition in reversed(self.transitions):
            if transition.step_id == step_id:
                return transition.state
        return None

    def history(self, step_id: str) -> List[Transition]:
        return [item for item in self.transitions if item.step_id == step_id]

    def evidence_for(self, step_id: str, state: str) -> Optional[Dict[str, Any]]:
        for transition in self.transitions:
            if transition.step_id == step_id and transition.state == state:
                return dict(transition.evidence)
        return None

    def holder(self, step_id: str) -> str:
        """Which role last moved this step. The plan says what runs; this says who did."""
        for transition in reversed(self.transitions):
            if transition.step_id == step_id:
                return transition.role
        return ""

    def latest(self, state: str, *, path: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """The most recent evidence for a state, optionally for one path.

        The review and commit steps are their own steps, so the evidence they are
        checked against is the latest evidence of that kind for the file, not
        evidence filed under the same step id. Filing it per step would make the
        review of a change unable to find the change it reviewed.
        """
        for transition in reversed(self.transitions):
            if transition.state != state:
                continue
            if path is not None:
                named = [str(transition.evidence.get("path"))]
                named.extend(str(item) for item in (transition.evidence.get("paths") or []))
                if str(path) not in named:
                    continue
            return dict(transition.evidence)
        return None

    def done(self, step_id: str) -> bool:
        return self.state_of(step_id) == STATES[-1]

    def summary(self) -> List[Dict[str, Any]]:
        """One line per step: what state it reached, which role took it there."""
        seen: List[str] = []
        for transition in self.transitions:
            if transition.step_id not in seen:
                seen.append(transition.step_id)
        lines = []
        for step_id in seen:
            state = self.state_of(step_id)
            lines.append({"step_id": step_id, "state": state,
                          "capability": (self.history(step_id)[0].evidence or {}).get(
                              "capability", ""),
                          "held_by": self.holder(step_id),
                          "states": [item.state for item in self.history(step_id)]})
        return lines

    def as_dict(self) -> Dict[str, Any]:
        return {"objective": self.objective,
                "steps": self.summary(),
                "transitions": [item.as_dict() for item in self.transitions],
                "refusals": list(self.refusals), "sealed": dict(self.sealed)}

    def to_json(self) -> str:
        return json.dumps(self.as_dict(), sort_keys=True, indent=2, default=str)

    # --------------------------------------------------------------- private
    def _append(self, step_id: str, state: str, *, role: str,
                evidence: Dict[str, Any], note: str = "") -> Transition:
        transition = Transition(step_id=str(step_id), state=state, role=str(role),
                                evidence=dict(evidence), at=self.clock(), note=str(note))
        self.transitions.append(transition)
        return transition

    def _check_the_run(self, step_id: str, evidence: Mapping[str, Any]) -> None:
        exit_code = evidence.get("exit_code")
        if not isinstance(exit_code, int) or isinstance(exit_code, bool):
            raise RecordError(
                f"tested for step {step_id!r} carries exit_code {exit_code!r}; a run reports "
                "the exit code it had")
        if evidence.get("passed") is not True:
            # A red run is not a tested step. It is a step whose tests failed, and
            # the record says so instead of moving on.
            raise RecordError(
                f"tested for step {step_id!r} says the run did not pass (exit "
                f"{exit_code}); a red run is not a tested step")
        command = evidence.get("command")
        if not command:
            raise RecordError(
                f"tested for step {step_id!r} names no command, so nothing says what ran")

    def _check_the_review(self, step_id: str, evidence: Mapping[str, Any]) -> None:
        written = self.latest("written", path=evidence.get("path"))
        if written is None:
            raise RecordError(
                f"step {step_id!r} reviews {evidence.get('path')!r}, and no write in the "
                "record produced that file")
        if str(evidence.get("sha256")) != str(written.get("sha256")):
            raise RecordError(
                f"the review of step {step_id!r} read {evidence.get('sha256')!r}, and the "
                f"write left {written.get('sha256')!r}; a review of another version of the "
                "file is not a review of this change")

    def _check_the_commit(self, step_id: str, evidence: Mapping[str, Any]) -> None:
        """Every file in the commit needs its own write, run and review behind it.

        A commit covering three files where one of them was never reviewed is a
        commit that reads as reviewed. So the check is per file, and it names the
        file that is missing its evidence rather than saying "the change" is short.
        """
        files = evidence.get("files")
        if not isinstance(files, (list, tuple)) or not files:
            raise RecordError(
                f"committed for step {step_id!r} names no files; a prepared commit says what "
                "it contains")
        paths = [str((item or {}).get("path")) for item in files]
        for path in paths:
            for required in ("written", "tested", "reviewed"):
                if self.latest(required, path=path) is None:
                    raise RecordError(
                        f"step {step_id!r} cannot be committed: there is no {required} evidence "
                        f"for {path!r} behind it")
            reviewed = self.latest("reviewed", path=path) or {}
            written = self.latest("written", path=path) or {}
            if str(reviewed.get("sha256")) != str(written.get("sha256")):
                raise RecordError(
                    f"{path!r} was reviewed at {reviewed.get('sha256')!r} and written at "
                    f"{written.get('sha256')!r}; the commit would carry a version nobody read")
