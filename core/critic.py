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


#: Words in a goal that ask for judgement rather than a lookup. A task that asks
#: for one of these cannot be answered in a line, so a line is rejected.
JUDGEMENT_MARKERS = ("design", "review", "debug", "compare", "explain", "analyse",
                     "analyze", "plan", "prove", "trade-off", "tradeoff", "evaluate",
                     "assess", "architect", "critique", "why")
#: Words that ask for evidence. An answer to one of these needs a source.
SOURCE_MARKERS = ("source", "sources", "cite", "citation", "reference", "evidence",
                  "link", "url", "proof")
#: How long an answer to a judgement task has to be before it can be a real one.
JUDGEMENT_MIN_CHARS = 200


def goal_requirements(goal: str) -> Dict[str, Any]:
    """What the goal itself demands of an answer, read from the goal.

    The loop knows the goal and passes it; without this, the critic was handed a
    goal it never read and approved "Friday" for "design, review and debug the
    payment pipeline". These are the two demands a goal can make in plain words:
    it asks for judgement, or it asks for evidence.
    """
    lowered = str(goal or "").lower()
    judgement = [word for word in JUDGEMENT_MARKERS if word in lowered]
    sources = [word for word in SOURCE_MARKERS if word in lowered]
    requirements: Dict[str, Any] = {"reasons": []}
    if judgement:
        requirements["min_chars"] = JUDGEMENT_MIN_CHARS
        requirements["reasons"].append(f"the goal asks for judgement ({judgement[0]})")
    if sources:
        requirements["must_cite"] = True
        requirements["reasons"].append(f"the goal asks for evidence ({sources[0]})")
    return requirements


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
    # The goal decides what the answer has to carry, unless the caller said
    # otherwise. This is what makes the critic able to fail a wrong answer rather
    # than only an empty one.
    derived = goal_requirements(goal)
    if not min_chars:
        min_chars = int(derived.get("min_chars") or 0)
    if not must_cite:
        must_cite = bool(derived.get("must_cite"))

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
