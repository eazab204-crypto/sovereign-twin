"""Cross-verification as a mechanism, not an instruction in a prompt.

A single research pass concatenates what several pages said and asks a model to
notice where they disagree. When it does not notice, nothing catches it, and a
conflict becomes a confident sentence. This module does the part that should not
be delegated to prose: it pulls the factual claims out of each page, groups the
ones that are about the same thing, and says plainly which are corroborated by
independent sources, which contradict each other, and which rest on one page.

Deterministic, offline, no model. The model is then used for what it is good at -
writing the report from material whose status is already known.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import urlparse

#: Words that carry no subject, so they never decide what a claim is about.
STOPWORDS = {"the", "a", "an", "of", "to", "in", "on", "for", "and", "or", "is", "are",
             "was", "were", "be", "been", "by", "with", "at", "as", "that", "this",
             "it", "its", "from", "than", "then", "but", "not", "no", "per", "about"}

_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+|\n+")
_NUMBER_RE = re.compile(r"(?<![\w.])([+-]?\d[\d,]*(?:\.\d+)?)\s*(%|percent|million|billion|"
                        r"thousand|k|m|bn|usd|eur|gbp|egp|\$|€|£)?", re.IGNORECASE)
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9_'\-]+")
_ENTITY_RE = re.compile(r"\b([A-Z][a-zA-Z0-9]+(?:\s+[A-Z][a-zA-Z0-9]+)+)\b")


@dataclass(frozen=True)
class Claim:
    """One factual statement, normalised enough to compare with another."""

    text: str
    key: str
    value: str
    unit: str
    source_url: str
    domain: str
    entities: Tuple[str, ...] = ()

    def as_dict(self) -> Dict[str, Any]:
        return {"text": self.text, "key": self.key, "value": self.value,
                "unit": self.unit, "source_url": self.source_url,
                "domain": self.domain, "entities": list(self.entities)}


@dataclass
class ClaimGroup:
    """Every claim about the same thing, and what their sources add up to."""

    key: str
    claims: List[Claim] = field(default_factory=list)

    @property
    def values(self) -> Dict[str, List[str]]:
        found: Dict[str, List[str]] = {}
        for claim in self.claims:
            found.setdefault(f"{claim.value}{claim.unit}", []).append(claim.domain)
        return found

    @property
    def domains(self) -> List[str]:
        return sorted({claim.domain for claim in self.claims})

    @property
    def status(self) -> str:
        """supported | conflicting | single_source, decided by independent domains."""
        values = {f"{claim.value}{claim.unit}" for claim in self.claims}
        if len(values) > 1:
            return "conflicting"
        # Two pages on one site are one publisher, not two witnesses.
        return "supported" if len(self.domains) > 1 else "single_source"

    def as_dict(self) -> Dict[str, Any]:
        return {"key": self.key, "status": self.status, "domains": self.domains,
                "values": self.values,
                "claims": [claim.as_dict() for claim in self.claims]}


def domain_of(url: str) -> str:
    """The publisher: the registrable part of the host, so subdomains agree."""
    try:
        host = (urlparse(str(url or "")).hostname or "").lower()
    except ValueError:
        return ""
    labels = [label for label in host.split(".") if label]
    if len(labels) >= 2:
        return ".".join(labels[-2:])
    return host


def _normalise_number(raw: str, unit: str) -> Tuple[str, str]:
    value = raw.replace(",", "")
    unit = (unit or "").lower()
    if unit in ("percent",):
        unit = "%"
    if unit in ("thousand",):
        unit = "k"
    if unit in ("million",):
        unit = "m"
    if unit in ("billion", "bn"):
        unit = "bn"
    try:
        number = float(value)
        if number == int(number):
            value = str(int(number))
        else:
            value = f"{number:g}"
    except ValueError:
        pass
    return value, unit


def _subject_key(sentence: str, unit: str) -> str:
    words = [word.lower() for word in _WORD_RE.findall(sentence)]
    content = [word for word in words if word not in STOPWORDS and not word.isdigit()]
    key = " ".join(content[:4]) or "claim"
    return f"{key}|{unit}" if unit else key


def extract_claims(text: str, *, url: str = "", max_claims: int = 40) -> List[Claim]:
    """Every sentence in one page that states something comparable.

    A sentence qualifies when it carries a number or a multi-word name: those are
    the statements a second source can agree or disagree with. Prose that states
    no value is left for the model to summarise, and is never presented as a
    verified claim.
    """
    domain = domain_of(url)
    claims: List[Claim] = []
    for sentence in _SENTENCE_RE.split(str(text or "")):
        clean = " ".join(sentence.split())
        if len(clean) < 12:
            continue
        numbers = list(_NUMBER_RE.finditer(clean))
        entities = tuple(dict.fromkeys(_ENTITY_RE.findall(clean)))
        if not numbers and not entities:
            continue
        if numbers:
            for match in numbers[:2]:
                value, unit = _normalise_number(match.group(1), match.group(2) or "")
                claims.append(Claim(text=clean[:300], key=_subject_key(clean, unit),
                                    value=value, unit=unit, source_url=url,
                                    domain=domain, entities=entities))
        else:
            claims.append(Claim(text=clean[:300], key=_subject_key(clean, ""), value="",
                                unit="", source_url=url, domain=domain, entities=entities))
        if len(claims) >= max_claims:
            break
    return claims


def cross_check(claims: Sequence[Claim]) -> List[ClaimGroup]:
    """Group claims by subject, keeping the order the sources were read in."""
    groups: Dict[str, ClaimGroup] = {}
    for claim in claims:
        groups.setdefault(claim.key, ClaimGroup(key=claim.key)).claims.append(claim)
    return list(groups.values())


def unresolved_entities(groups: Iterable[ClaimGroup], *, limit: int = 2) -> List[str]:
    """Names that the first hop raised and did not settle - what hop two is for."""
    found: List[str] = []
    for group in groups:
        if group.status == "supported":
            continue
        for claim in group.claims:
            for entity in claim.entities:
                if entity not in found:
                    found.append(entity)
    return found[:limit]


def follow_up_query(entity: str, question: str) -> str:
    """A second-hop query: the unresolved name, plus what the question was about."""
    head = " ".join(word for word in _WORD_RE.findall(str(question or ""))
                    if word.lower() not in STOPWORDS)[:120]
    return f"{entity} {head}".strip()


def render_claims(groups: Sequence[ClaimGroup]) -> str:
    """The claim table a report may be written from, conflicts shown not smoothed."""
    if not groups:
        return "No comparable claims were found in the sources."
    lines = ["Claims found, with what the sources add up to:"]
    for group in groups:
        subject = group.key.split("|")[0]
        if group.status == "conflicting":
            pairs = "; ".join(f"{value} ({', '.join(sorted(set(domains)))})"
                              for value, domains in sorted(group.values.items()))
            lines.append(f"- CONFLICTING: {subject} - {pairs}")
        elif group.status == "supported":
            value = next(iter(group.values))
            lines.append(f"- supported by {len(group.domains)} sources: {subject} = {value} "
                         f"({', '.join(group.domains)})")
        else:
            value = next(iter(group.values)) if group.values else ""
            lines.append(f"- single source ({group.domains[0] if group.domains else '?'}): "
                         f"{subject} = {value} - not corroborated")
    return "\n".join(lines)


#: Language that admits a conflict or a gap. A report about a conflicting claim
#: has to contain one of these near the value it mentions.
CONFLICT_LANGUAGE = ("conflict", "differ", "disagree", "however", "whereas", "on the other",
                     "but ", "inconsistent", "mixed")
SINGLE_SOURCE_LANGUAGE = ("single source", "one source", "not corroborated", "unconfirmed",
                          "only one", "uncorroborated", "cannot be verified")


def prose_findings(report: str, groups: Sequence[ClaimGroup]) -> List[Dict[str, str]]:
    """Where the written report claims more than the claim table supports.

    Two failures are worth catching, and both are the same failure in different
    clothes: smoothing a disagreement into one number, and presenting a claim one
    page made as if two had agreed on it. The check is textual and deterministic -
    it does not judge the prose, it checks whether the prose acknowledged what the
    code found.
    """
    text = str(report or "")
    lowered = text.lower()
    findings: List[Dict[str, str]] = []
    for group in groups:
        if group.status == "conflicting":
            mentioned = [value for value in group.values if value.split("usd")[0] in text
                         or value in text]
            if len(mentioned) <= 1 and not any(word in lowered for word in CONFLICT_LANGUAGE):
                findings.append({
                    "key": group.key, "status": group.status,
                    "problem": "the report states one value for a claim the sources disagree on",
                    "values": ", ".join(sorted(group.values)),
                })
        elif group.status == "single_source":
            # Only when the report actually says this thing. A report that never
            # mentions an uncorroborated claim cannot be overstating it, and
            # rejecting it for that would train the reader to ignore the warning.
            # Only a claim that states a value can be overstated. A sentence with
            # no number in it is context, and flagging it for not carrying a
            # caveat trains the reader to ignore the caveat when it matters.
            real_values = [value for value in group.values if value]
            mentioned = any(value in text for value in real_values)
            if mentioned and not any(word in lowered for word in SINGLE_SOURCE_LANGUAGE):
                findings.append({
                    "key": group.key, "status": group.status,
                    "problem": "the report presents a single-source claim as settled",
                    "values": ", ".join(sorted(group.values)),
                })
    return findings


def verified_report(report: str, groups: Sequence[ClaimGroup]) -> Dict[str, Any]:
    """The report, unless it claims more than the table supports.

    When the prose and the table disagree the table wins: the report becomes the
    table itself plus a line saying why, because a document that quietly resolved a
    contradiction is worse than one that shows it.
    """
    findings = prose_findings(report, groups)
    table = render_claims(groups)
    if not findings:
        return {"report": str(report or "").strip(), "claims": table,
                "rejected": False, "findings": []}
    lines = ["The written report was withheld because it claimed more than the sources "
             "support:", ""]
    lines += [f"- {finding['problem']}: {finding['key']} ({finding['values']})"
              for finding in findings]
    lines += ["", table]
    return {"report": "\n".join(lines), "claims": table, "rejected": True,
            "findings": findings}
