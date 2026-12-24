"""Correcting a failure, without ever making the failure go away by cheating.

The brief is specific about what a correction may not be: no deleted tests, no weakened
assertions, no unrelated edits, and no unbounded flailing. So this module does three things
and refuses a fourth:

* it takes the failure evidence it was given and keeps it, unchanged, in the outcome;
* it tries the candidate corrections it was handed, one at a time, up to a bound;
* it re-runs the project's own tests after each one, and stops at the first that passes;
* it refuses any candidate that edits a test file, because that is the one edit that always
  makes a red run green and never fixes anything.

When nothing works, the outcome says so and carries every attempt - the failure evidence,
what was tried, and what each attempt produced.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from core.unity.provenance import (FAILED, VERIFIED, Fact, failed, inspected, verified)

#: How many corrections one failure may be given. A repair that needs more than this is a
#: change of approach, and pretending otherwise spends the budget on guesses.
DEFAULT_MAX_ATTEMPTS = 2

#: Paths a correction may not touch. A failing test is evidence, not an obstacle.
TEST_MARKERS = ("/Tests/", "\\Tests\\", "Tests.cs", "Test.cs")


class RefusedCorrection(ValueError):
    """The correction would have edited a test. Refused before it is applied."""


@dataclass
class Attempt:
    """One correction, what it changed, and what the tests said afterwards."""

    description: str
    change: Fact
    run: Optional[Fact] = None
    ok: bool = False

    def as_dict(self) -> Dict[str, Any]:
        return {"description": self.description, "change": self.change.as_dict(),
                "run": self.run.as_dict() if self.run is not None else None, "ok": self.ok}


@dataclass
class RepairOutcome:
    """Whether the failure was corrected, and everything that happened either way."""

    original_failure: Fact
    attempts: List[Attempt] = field(default_factory=list)
    corrected: bool = False

    @property
    def unresolved(self) -> bool:
        return not self.corrected

    def as_dict(self) -> Dict[str, Any]:
        return {"corrected": self.corrected,
                "original_failure": self.original_failure.as_dict(),
                "attempts": [attempt.as_dict() for attempt in self.attempts]}


def _touches_a_test(path: str) -> bool:
    return any(marker in str(path) for marker in TEST_MARKERS)


def repair(*, original_failure: Fact,
           candidates: Sequence[Tuple[str, Callable[[], Fact]]],
           test_runner: Callable[[], Mapping[str, Any]],
           max_attempts: int = DEFAULT_MAX_ATTEMPTS,
           paths: Sequence[str] = ()) -> RepairOutcome:
    """Try each correction in order until the project's own tests pass again.

    ``candidates`` is a sequence of ``(description, apply)`` pairs; ``apply`` performs the
    correction and returns the fact describing what it changed. ``paths`` names the files the
    corrections will touch, so a candidate aimed at a test file is refused before anything is
    written.
    """
    outcome = RepairOutcome(original_failure=original_failure)
    for path in paths:
        if _touches_a_test(path):
            raise RefusedCorrection(
                f"a correction may not edit {path}: a failing test is the evidence, and "
                "editing it would make the run green without fixing anything")
    for description, apply in list(candidates)[:max_attempts]:
        change = apply()
        attempt = Attempt(description=description, change=change)
        if change.provenance == FAILED:
            attempt.run = failed("the correction could not be applied, so nothing was re-run")
            outcome.attempts.append(attempt)
            continue
        result = test_runner()
        run_result = result.get("run") if isinstance(result, Mapping) else None
        attempt.run = (run_result.fact() if run_result is not None
                       else failed("the test runner returned nothing to read"))
        attempt.ok = attempt.run.provenance == VERIFIED
        outcome.attempts.append(attempt)
        if attempt.ok:
            outcome.corrected = True
            break
    return outcome


def revert_edit(project: Any, edit: Any) -> Callable[[], Fact]:
    """The candidate that undoes one change: put the field back the way it was.

    This is the correction a regression usually needs. The workforce made a change, the
    project's own test rejected it, and the honest fix is to restore what the project said
    before - not to edit the test that disagreed.
    """
    def apply() -> Fact:
        path = Path(project.root) / edit.path
        if not path.is_file():
            return failed(f"there is no {edit.path} to restore")
        text = path.read_text(encoding="utf-8")
        current = f"{edit.field}: {edit.after}"
        original = f"{edit.field}: {edit.before}"
        if current not in text:
            return failed(f"{edit.path} no longer holds {current}, so there is nothing to "
                          "restore")
        path.write_text(text.replace(current, original, 1), encoding="utf-8")
        return inspected({"path": edit.path, "field": edit.field, "restored": edit.before},
                         detail=f"{edit.field} restored to {edit.before} in {edit.path}")
    return apply
