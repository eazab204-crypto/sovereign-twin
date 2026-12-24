"""What a fact is worth, said on the fact itself.

Unity projects are read three ways and this module refuses to blur them: a value that
came out of a file, a value that could not be read, a relationship worked out by joining
two files, and a value that a running Unity Editor confirmed. The first three are what
this package can produce on its own; the fourth only ever comes from a bridge response,
so nothing here may claim it.

The four names are the whole vocabulary, and :data:`PROVENANCES` is the closed set. A
caller that finds a fifth string in a fact has found a bug, not a nuance.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Tuple

#: Read out of a file that exists and parsed. The value is what the file says.
INSPECTED = "inspected"
#: The file was named and could not be read, or a reference points at something that is
#: not in the project. The detail says which.
FAILED = "failed-to-inspect"
#: Worked out by joining two files - a prefab instance's objects, a hierarchy rebuilt
#: from ``m_Father`` - rather than read from one place. True of the join, not of Unity.
INFERRED = "inferred"
#: A running Editor said so. Only a bridge response produces this.
VERIFIED = "verified-through-unity"

#: A running tool other than Unity said so - ``verified-through-blender`` and, in time,
#: whatever else drives its own process. The tool is named because a receipt that said
#: "verified" without saying by what would be worse than no receipt: the whole point of the
#: fourth state is that something executable answered.
VERIFIED_PREFIX = "verified-through-"

PROVENANCES: Tuple[str, ...] = (INSPECTED, FAILED, INFERRED, VERIFIED)


def is_provenance(name: str) -> bool:
    """True for the four states, and for a verification that names its tool."""
    return name in PROVENANCES or (name.startswith(VERIFIED_PREFIX)
                                   and len(name) > len(VERIFIED_PREFIX))

#: The three a static inspection can produce. Anything here claiming VERIFIED is a lie.
STATIC: Tuple[str, ...] = (INSPECTED, FAILED, INFERRED)


@dataclass(frozen=True)
class Fact:
    """One value, and what stands behind it."""

    value: Any
    provenance: str
    detail: str = ""

    def __post_init__(self) -> None:
        if not is_provenance(self.provenance):
            raise ValueError(f"unknown provenance {self.provenance!r}; "
                             f"one of {', '.join(PROVENANCES)} or "
                             f"{VERIFIED_PREFIX}<tool>")

    @property
    def known(self) -> bool:
        """True when the value is a fact about the project rather than a failure."""
        return (self.provenance in (INSPECTED, INFERRED, VERIFIED)
                or self.provenance.startswith(VERIFIED_PREFIX))

    @property
    def verified_by_a_tool(self) -> bool:
        return self.provenance.startswith(VERIFIED_PREFIX)

    @property
    def failed(self) -> bool:
        return self.provenance == FAILED

    def as_dict(self) -> dict:
        out = {"value": self.value, "provenance": self.provenance}
        if self.detail:
            out["detail"] = self.detail
        return out


def inspected(value: Any, detail: str = "") -> Fact:
    return Fact(value=value, provenance=INSPECTED, detail=detail)


def inferred(value: Any, detail: str = "") -> Fact:
    return Fact(value=value, provenance=INFERRED, detail=detail)


def failed(detail: str, value: Any = None) -> Fact:
    return Fact(value=value, provenance=FAILED, detail=detail)


def verified(value: Any, detail: str = "") -> Fact:
    """Only a bridge response may call this. Nothing in the static reader does."""
    return Fact(value=value, provenance=VERIFIED, detail=detail)


def verified_by(tool: str, value: Any, detail: str = "") -> Fact:
    """A fact a named tool answered. The tool's name is part of the claim."""
    if not tool:
        raise ValueError("a verification must name the tool that produced it")
    return Fact(value=value, provenance=f"{VERIFIED_PREFIX}{tool}", detail=detail)


def verified_in(facts: Iterable[Fact]) -> bool:
    """Whether any of these facts claims a running Editor confirmed it."""
    return any(fact.provenance == VERIFIED for fact in facts)
