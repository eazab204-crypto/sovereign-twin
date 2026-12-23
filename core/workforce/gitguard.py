"""What a workforce run must not do to work that is already there.

Criterion 9 is about safe git operations that preserve existing work, and the
demonstration of it is a refusal with a reason, not a happy path. Three things can
be destroyed by a run that means well:

* an edit written over a file that has changes nobody has committed yet - the
  work was there first, and the run does not get to decide it is finished;
* a branch that already exists being written to as though it were new;
* a commit prepared over a file whose contents moved after the review that approved
  it, so the commit would carry a version nobody read.

Each check reads the repository's own state through git and says what it found. When
there is no repository at all - a fixture, a folder somebody copied - it says that
too, rather than assuming the answer that lets the run continue.
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.workforce.project import Project


class GitRefusal(RuntimeError):
    """The run would have destroyed work that is already there."""


def _git(project: Project, *args: str, timeout: float = 20.0) -> Tuple[int, str]:
    """Run one read-only git command in the project, and return its output.

    Read-only by construction: the only subcommands this module asks for are ones
    that change nothing. A guard that has to write to the repository to find out
    whether writing is safe is not a guard.
    """
    try:
        finished = subprocess.run(["git", *args], cwd=str(project.root), timeout=timeout,
                                  capture_output=True, text=True, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, f"{type(exc).__name__}: {exc}"
    return finished.returncode, (finished.stdout or "") + (finished.stderr or "")


@dataclass(frozen=True)
class GitState:
    """What git says about the project, read once and then answered from."""

    is_repo: bool
    head_sha: str = ""
    branch: str = ""
    dirty: Tuple[str, ...] = ()
    branches: Tuple[str, ...] = ()
    reason: str = ""

    @classmethod
    def read(cls, project: Project) -> "GitState":
        code, out = _git(project, "rev-parse", "--is-inside-work-tree")
        if code != 0 or out.strip() != "true":
            return cls(is_repo=False, reason=(
                "there is no git repository here, so nothing this run does can be checked "
                "against committed work"))
        _, head = _git(project, "rev-parse", "HEAD")
        _, branch = _git(project, "rev-parse", "--abbrev-ref", "HEAD")
        code, status = _git(project, "status", "--porcelain")
        dirty: List[str] = []
        if code == 0:
            for line in status.splitlines():
                if not line.strip():
                    continue
                path = line[3:].strip()
                if " -> " in path:  # a rename shows both sides
                    path = path.split(" -> ", 1)[1]
                dirty.append(path.strip().strip('"'))
        _, listed = _git(project, "branch", "--format=%(refname:short)")
        branches = [item.strip() for item in listed.splitlines() if item.strip()]
        return cls(is_repo=True, head_sha=head.strip(), branch=branch.strip(),
                   dirty=tuple(dirty), branches=tuple(branches))

    def as_dict(self) -> Dict[str, Any]:
        return {"is_repo": self.is_repo, "head_sha": self.head_sha, "branch": self.branch,
                "dirty": list(self.dirty), "branches": list(self.branches),
                "reason": self.reason}


def refuse_a_dirty_target(state: GitState, path: str) -> None:
    """Refuse to write over a file with changes nobody has committed."""
    if not state.is_repo:
        return
    for dirty in state.dirty:
        if dirty == path or dirty.startswith(path.rstrip("/") + "/"):
            raise GitRefusal(
                f"{path!r} has changes that are not committed yet; this run will not write "
                "over work that is already there")


def refuse_an_existing_branch(state: GitState, branch: str) -> None:
    """Refuse to treat an existing branch as a new one."""
    wanted = str(branch or "").strip()
    if not state.is_repo or not wanted:
        return
    if wanted in state.branches:
        raise GitRefusal(
            f"the branch {wanted!r} already exists; preparing a change against it as though "
            "it were new would rewrite work that is already there")


def refuse_a_moved_file(state: GitState, path: str, reviewed_sha256: Optional[str],
                        current_sha256: Optional[str]) -> None:
    """Refuse a commit over a file that changed after it was reviewed."""
    if reviewed_sha256 and current_sha256 and reviewed_sha256 != current_sha256:
        raise GitRefusal(
            f"{path!r} changed after it was reviewed: the review read "
            f"{reviewed_sha256[:12]} and the file is {current_sha256[:12]}; a commit would "
            "carry a version nobody read")
