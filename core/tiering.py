"""Which model answers this, decided from the task rather than from the mood.

A router that always reaches for the strongest model spends the owner's free
quota on "what time is it". A router that always reaches for the cheapest gives a
shallow answer to a question that needed work. This module scores the task from
signals it can see - length, how many steps it names, whether it asks for
judgement, how many tools and turns it has behind it - and returns a tier with
the reasons it chose it.

Deterministic and offline: no model call, no network. The reasons are returned
with the decision so a wrong tier can be argued with instead of felt.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Sequence

#: Phrases that mean the task has more than one step in it.
MULTI_STEP_MARKERS = ("then", "after that", "and then", "step by step", "first", "second",
                      "finally", "for each", "one by one", "and also")
#: Phrases that mean the task needs judgement rather than a lookup.
JUDGEMENT_MARKERS = ("why", "compare", "trade-off", "tradeoff", "design", "refactor",
                     "debug", "prove", "review", "critique", "plan", "architecture",
                     "should i", "which is better", "explain")
#: Phrases that mean a short answer is the whole answer.
TRIVIAL_MARKERS = ("what time", "what day", "how many", "yes or no", "translate",
                   "what is the capital", "define")

#: The tier boundaries on the 0..1 score.
LIGHT_ABOVE = 0.0
STANDARD_ABOVE = 0.35
DEEP_ABOVE = 0.7


@dataclass(frozen=True)
class Tier:
    """What one tier is allowed to spend, and how it should answer."""

    name: str
    max_output_tokens: int
    mode: str

    def as_dict(self) -> Dict[str, Any]:
        return {"tier": self.name, "max_output_tokens": self.max_output_tokens,
                "mode": self.mode}


TIERS = {
    # "balanced" is the router's own name for the cheap mode; a tier cannot invent
    # a mode the router does not know.
    "light": Tier("light", 512, "balanced"),
    "standard": Tier("standard", 1024, "precise"),
    "deep": Tier("deep", 2048, "precise"),
}


@dataclass(frozen=True)
class Verdict:
    """A tier, the score behind it, and the signals that produced the score."""

    tier: Tier
    score: float
    reasons: List[str] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {**self.tier.as_dict(), "score": round(self.score, 3),
                "reasons": list(self.reasons)}


def _hits(text: str, markers: Sequence[str]) -> List[str]:
    lowered = text.lower()
    return [marker for marker in markers if marker in lowered]


def estimate(prompt: str, *, context: str = "", history: Iterable[Any] = (),
             tool_count: int = 0) -> Verdict:
    """Score one task and pick its tier, with every signal named.

    The score is a sum of capped parts, so no single signal can decide alone:

      length      a long prompt is usually a task with conditions in it
      steps       markers that name more than one step
      judgement   markers that ask for a decision rather than a fact
      surface     many tools or many earlier turns mean more to hold in mind
      trivial     a phrase that makes a short answer the whole answer subtracts
    """
    text = str(prompt or "")
    lowered = text.lower()
    words = len(text.split())
    reasons: List[str] = []
    score = 0.0

    length_part = min(0.30, words / 400.0)
    if length_part:
        score += length_part
        reasons.append(f"length: {words} words (+{length_part:.2f})")

    steps = _hits(text, MULTI_STEP_MARKERS)
    if steps:
        step_part = min(0.25, 0.10 * len(steps))
        score += step_part
        reasons.append(f"steps: {', '.join(steps[:3])} (+{step_part:.2f})")

    judgement = _hits(text, JUDGEMENT_MARKERS)
    if judgement:
        judge_part = min(0.30, 0.12 * len(judgement))
        score += judge_part
        reasons.append(f"judgement: {', '.join(judgement[:3])} (+{judge_part:.2f})")

    surface = 0.0
    if tool_count > 8:
        surface += 0.10
        reasons.append(f"tools: {tool_count} available (+0.10)")
    turns = len(list(history or []))
    if turns > 4:
        surface += 0.10
        reasons.append(f"history: {turns} earlier turns (+0.10)")
    if context:
        context_part = min(0.10, len(context) / 4000.0)
        surface += context_part
        if context_part:
            reasons.append(f"context: {len(context)} chars (+{context_part:.2f})")
    score += surface

    trivial = _hits(lowered, TRIVIAL_MARKERS)
    if trivial and words < 25:
        score -= 0.25
        reasons.append(f"trivial: {', '.join(trivial[:2])} (-0.25)")

    score = max(0.0, min(1.0, score))
    if score >= DEEP_ABOVE:
        tier = TIERS["deep"]
    elif score >= STANDARD_ABOVE:
        tier = TIERS["standard"]
    else:
        tier = TIERS["light"]
    if not reasons:
        reasons.append("no signal: a short task with nothing in it to weigh")
    return Verdict(tier=tier, score=score, reasons=reasons)
