"""A critic that can say no, and a revision loop with a floor and a ceiling.

A critic that always approves is worse than none: it produces confidence with no
content, and the report looks reviewed. So every check here is one a real answer
can fail - an empty answer, a placeholder, a promise instead of a result, a
missing piece the caller asked for, a claim with no source when sources were
required - and the loop is bounded so a task that cannot satisfy the critic
returns what it has, says so, and stops.

Deterministic and offline. This is the cheap half of self-review: it catches the
failures that are visible in the text. A model critic can sit on top of it later
without changing this contract.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence

#: Text that means the answer is a promise, a refusal, or a placeholder.
PLACEHOLDERS = ("as an ai language model", "i cannot help with that", "i can't help with that",
                "todo", "tbd", "lorem ipsum", "<insert", "your code here", "not implemented")
_URL_RE = re.compile(r"https?://[^\s)\]\"']+", re.IGNORECASE)


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {"check": self.name, "ok": self.ok, "detail": self.detail}


@dataclass(frozen=True)
class Critique:
    ok: bool
    checks: List[Check] = field(default_factory=list)

    @property
    def problems(self) -> List[str]:
        return [check.detail or check.name for check in self.checks if not check.ok]

    def as_dict(self) -> Dict[str, Any]:
        return {"ok": self.ok, "checks": [check.as_dict() for check in self.checks],
                "problems": self.problems}


def critique_answer(
    answer: str,
    *,
    goal: str = "",
    required: Sequence[str] = (),
    forbidden: Sequence[str] = (),
    min_chars: int = 0,
    must_cite: bool = False,
    max_repeated_lines: float = 0.6,
) -> Critique:
    """Every check the answer has to pass, each one reported whether it passed."""
    text = str(answer or "")
    stripped = text.strip()
    checks: List[Check] = []

    checks.append(Check("not empty", bool(stripped),
                        "" if stripped else "the answer is empty"))
    if min_chars:
        checks.append(Check("long enough", len(stripped) >= int(min_chars),
                            "" if len(stripped) >= int(min_chars)
                            else f"the answer is {len(stripped)} characters, "
                                 f"the task needs {int(min_chars)}"))
    lowered = stripped.lower()
    found = [phrase for phrase in PLACEHOLDERS if phrase in lowered]
    checks.append(Check("no placeholder", not found,
                        "" if not found else f"the answer still contains {found[0]!r}"))
    missing = [piece for piece in required if str(piece) not in text]
    checks.append(Check("has what was asked for", not missing,
                        "" if not missing else f"missing: {', '.join(map(str, missing[:3]))}"))
    present = [piece for piece in forbidden if str(piece) in text]
    checks.append(Check("has nothing forbidden", not present,
                        "" if not present else f"contains {present[0]!r}"))
    if must_cite:
        urls = _URL_RE.findall(text)
        checks.append(Check("cites a source", bool(urls),
                            "" if urls else "the answer makes claims with no source link"))
    lines = [line.strip() for line in stripped.splitlines() if line.strip()]
    if len(lines) > 3:
        share = max(lines.count(line) for line in set(lines)) / len(lines)
        checks.append(Check("not repeated filler", share <= max_repeated_lines,
                            "" if share <= max_repeated_lines
                            else f"{share:.0%} of the answer is one repeated line"))
    return Critique(ok=all(check.ok for check in checks), checks=checks)


def revise(
    produce: Callable[[Optional[Critique]], str],
    *,
    rounds: int = 1,
    critique: Callable[[str], Critique] = critique_answer,
    goal: str = "",
) -> Dict[str, Any]:
    """Produce, critique, and revise at most ``rounds`` times.

    ``produce`` is called once with no critique and then once per revision with
    the critique that failed, so a producer can act on the specific problem
    instead of being asked to "try again". The bound is a bound: a producer that
    never satisfies the critic is called ``rounds + 1`` times and the result says
    plainly that it did not pass, because a loop that cannot fail is a loop that
    cannot be trusted.
    """
    limit = max(0, int(rounds))
    answer = produce(None)
    verdict = critique(answer)
    attempts = 0
    while not verdict.ok and attempts < limit:
        attempts += 1
        answer = produce(verdict)
        verdict = critique(answer)
    return {"answer": answer, "critique": verdict, "rounds": attempts,
            "passed": verdict.ok}
