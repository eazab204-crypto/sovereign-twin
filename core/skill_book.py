"""Skills as written procedures the brain reads before it starts a kind of job.

These are not the executable skills in ``skills/`` (those are code the system
grew). A procedure here is the written-down way a job was done with him: when it
applies, the steps in the order they worked, the traps that cost time the first
time, and how anyone can tell it is finished. The brain reads the matching one
before it hands work out, so the second time is the first time done properly
rather than improvised again.

One file per procedure, markdown, under ``procedures/``. It is written for a
person to read and correct, and for the planner to be handed verbatim.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _slug(text: str, *, limit: int = 60) -> str:
    cleaned = _SLUG_RE.sub("-", str(text or "").strip().lower()).strip("-")
    return (cleaned or "procedure")[:limit].strip("-") or "procedure"


def _tokens(text: str) -> List[str]:
    return [word for word in re.split(r"[^a-z0-9]+", str(text or "").lower())
            if len(word) > 2]


@dataclass
class Procedure:
    """One written way of doing a kind of job."""

    name: str
    when: str
    steps: List[str] = field(default_factory=list)
    traps: List[str] = field(default_factory=list)
    done: List[str] = field(default_factory=list)
    #: The tool actions the steps cannot be done without. The brain checks them
    #: against what actually ran, so a procedure is followed, not just read.
    needs: List[str] = field(default_factory=list)
    path: Optional[Path] = None
    source: str = ""

    @property
    def relative(self) -> str:
        return f"procedures/{self.path.name}" if self.path else ""

    def as_prompt(self) -> str:
        """The procedure as the planner reads it, with its file named."""
        lines = [f"Skill: {self.name} ({self.relative})", f"Use it when: {self.when}"]
        if self.steps:
            lines.append("Steps, in order:")
            lines.extend(f"  {index}. {step}" for index, step in enumerate(self.steps, 1))
        if self.traps:
            lines.append("Traps:")
            lines.extend(f"  - {trap}" for trap in self.traps)
        if self.done:
            lines.append("It is done when:")
            lines.extend(f"  - {item}" for item in self.done)
        if self.needs:
            lines.append("It is not done until these have actually run: "
                         + ", ".join(self.needs))
        return "\n".join(lines)

    def as_markdown(self) -> str:
        blocks = [
            "---",
            f"name: {self.name}",
            f"when: {self.when}",
            f"source: {self.source}",
            f"needs: {', '.join(self.needs)}",
            f"updated: {_utc_now()}",
            "---",
            "",
            "## Steps",
        ]
        blocks.extend(f"{index}. {step}" for index, step in enumerate(self.steps, 1))
        if self.traps:
            blocks.append("")
            blocks.append("## Traps")
            blocks.extend(f"- {trap}" for trap in self.traps)
        if self.done:
            blocks.append("")
            blocks.append("## Done when")
            blocks.extend(f"- {item}" for item in self.done)
        return "\n".join(blocks) + "\n"


class SkillBook:
    """The written procedures, and the one that applies to a message."""

    def __init__(self, root: Any) -> None:
        self.root = Path(root)

    # ------------------------------------------------------------- reading
    @staticmethod
    def _parse(path: Path) -> Optional[Procedure]:
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError:
            return None
        header: Dict[str, str] = {}
        body = raw
        if raw.startswith("---"):
            parts = raw.split("---", 2)
            if len(parts) >= 3:
                for line in parts[1].splitlines():
                    if ":" in line:
                        name, _, value = line.partition(":")
                        header[name.strip().lower()] = value.strip()
                body = parts[2]
        name = header.get("name") or path.stem.replace("-", " ")
        when = header.get("when", "")
        steps: List[str] = []
        traps: List[str] = []
        done: List[str] = []
        section = ""
        for line in body.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith("#"):
                heading = stripped.lstrip("#").strip().lower()
                if heading.startswith("step"):
                    section = "steps"
                elif heading.startswith("trap"):
                    section = "traps"
                elif heading.startswith("done"):
                    section = "done"
                else:
                    section = ""
                continue
            text = re.sub(r"^(?:\d+[.)]|[-*])\s*", "", stripped).strip()
            if not text:
                continue
            if section == "steps":
                steps.append(text)
            elif section == "traps":
                traps.append(text)
            elif section == "done":
                done.append(text)
        if not steps:
            return None
        needs = [item.strip() for item in header.get("needs", "").split(",") if item.strip()]
        return Procedure(name=name, when=when, steps=steps, traps=traps, done=done,
                         needs=needs, path=path, source=header.get("source", ""))

    def all(self) -> List[Procedure]:
        if not self.root.is_dir():
            return []
        procedures = []
        for path in sorted(self.root.glob("*.md")):
            parsed = self._parse(path)
            if parsed is not None:
                procedures.append(parsed)
        return procedures

    def match(self, message: str) -> Optional[Procedure]:
        """The procedure that applies to this message, or None.

        A skill is only used when the message actually matches it: two shared
        words with its name or its "use it when" line, and never on a message
        that shares nothing. Handing the planner an unrelated procedure is worse
        than handing it none, because it will follow steps for the wrong job.
        """
        words = set(_tokens(message))
        if not words:
            return None
        best: Optional[Procedure] = None
        best_score = 0
        for procedure in self.all():
            target = set(_tokens(procedure.name)) | set(_tokens(procedure.when))
            score = len(words & target)
            if score > best_score:
                best, best_score = procedure, score
        return best if best_score >= 2 else None

    def format_for_prompt(self, message: str) -> str:
        """The matching procedure, ready for the planner, or an empty string."""
        procedure = self.match(message)
        return procedure.as_prompt() if procedure else ""

    # ------------------------------------------------------------- writing
    def save(self, name: str, *, when: str, steps: Iterable[str],
             traps: Iterable[str] = (), done: Iterable[str] = (),
             needs: Iterable[str] = (), source: str = "") -> Procedure:
        """Write one procedure down, replacing a file of the same name."""
        name = str(name or "").strip()
        if not name:
            raise ValueError("save: a procedure needs a name")
        cleaned_steps = [str(step).strip() for step in steps if str(step).strip()]
        if not cleaned_steps:
            raise ValueError("save: a procedure needs at least one step")
        procedure = Procedure(
            name=name,
            when=str(when or "").strip(),
            steps=cleaned_steps,
            traps=[str(trap).strip() for trap in traps if str(trap).strip()],
            done=[str(item).strip() for item in done if str(item).strip()],
            needs=[str(item).strip() for item in needs if str(item).strip()],
            source=str(source or "").strip(),
        )
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / f"{_slug(name)}.md"
        procedure.path = path
        path.write_text(procedure.as_markdown(), encoding="utf-8")
        return procedure
