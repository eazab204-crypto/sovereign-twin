"""Binding a change to the evidence that proves it, and preparing a pull request.

The gap this closes: a prepared commit that says what changed, and a run that says
the tests passed, are two documents. Nothing stops them describing different work -
a run from before the last edit, a diff from a file that has since been rewritten -
and a reader has no way to tell from either one.

A verified commit is one value that covers both. Its id is a digest over the change
set (each file with its before and after digest), the diff that was read, the run
that backs it (the command, the exit code, and the digest of what it printed), the
review of each file, and the message. Change any of them and the id changes, so a
commit whose evidence moved is a different commit and cannot be passed off as the
old one.

The pull request is *prepared*, never opened. It is a payload with a branch, a base,
a title, a body and the commit it would carry, written under ``.workforce/pulls``,
and its own id covers the commit it names. Opening one is a person's decision about
somebody's repository, and nothing in this module can do it.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from core.workforce.record import RecordError, WorkRecord

#: What a pull request payload must carry before it is worth storing.
PR_FIELDS: Tuple[str, ...] = ("base", "head", "title", "body")


class CommitError(ValueError):
    """The change cannot be bound to its evidence."""


def _digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, default=str).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class VerifiedCommit:
    """A change, the run that backs it, and the reviews of every file in it."""

    message: str
    files: Tuple[Dict[str, Any], ...]
    run: Dict[str, Any]
    commit_id: str = ""

    @classmethod
    def build(cls, record: WorkRecord, message: str) -> "VerifiedCommit":
        """Assemble the bundle from the record, or refuse when it is not there.

        The refusal is the point: every check below is a way a commit could look
        verified while one of its files was never run or never read.
        """
        text = str(message or "").strip()
        if not text:
            raise CommitError("a verified commit carries a message")
        committed = record.latest("committed")
        if committed is None:
            raise CommitError("no commit has been prepared in this record")
        declared = committed.get("files") or []
        if not declared:
            raise CommitError("the prepared commit names no files")
        files: List[Dict[str, Any]] = []
        for item in declared:
            path = str((item or {}).get("path"))
            written = record.latest("written", path=path)
            reviewed = record.latest("reviewed", path=path)
            tested = record.latest("tested", path=path)
            if written is None:
                raise CommitError(f"{path!r} is in the commit and was never written")
            if tested is None:
                raise CommitError(f"{path!r} is in the commit and was never run")
            if reviewed is None:
                raise CommitError(f"{path!r} is in the commit and was never reviewed")
            if str(reviewed.get("sha256")) != str(written.get("sha256")):
                raise CommitError(
                    f"{path!r} was reviewed at {reviewed.get('sha256')!r} and written at "
                    f"{written.get('sha256')!r}")
            if tested.get("passed") is not True or tested.get("exit_code") != 0:
                raise CommitError(
                    f"{path!r} is backed by a run that did not pass "
                    f"(exit {tested.get('exit_code')})")
            files.append({
                "path": path,
                "sha256": written.get("sha256"),
                "before_sha256": written.get("before_sha256"),
                "diff": written.get("diff"),
                "reviewed_sha256": reviewed.get("sha256"),
                "reviewed_definitions": list(reviewed.get("definitions") or []),
            })
        run = _one_run(record, [item["path"] for item in files])
        body = {"message": text, "files": files, "run": run}
        return cls(message=text, files=tuple(files), run=run, commit_id=_digest(body))

    def as_dict(self) -> Dict[str, Any]:
        return {"commit_id": self.commit_id, "message": self.message,
                "files": [dict(item) for item in self.files], "run": dict(self.run)}

    def patch(self) -> str:
        """Every file's diff, in the order the commit names them."""
        return "".join(str(item.get("diff") or "") for item in self.files)

    def pull_request(self, *, base: str, head: str, title: str,
                     body: str = "") -> Dict[str, Any]:
        """The payload of a pull request that would carry this commit.

        Prepared, not opened. ``opened`` is False and there is no code path here
        that could set it: opening a pull request is a decision about somebody's
        repository, and it is theirs to make.
        """
        payload = {"base": str(base), "head": str(head), "title": str(title),
                   "body": str(body)}
        missing = [name for name in PR_FIELDS if not str(payload.get(name) or "").strip()]
        if missing:
            raise CommitError(f"a pull request payload needs {missing}")
        payload.update({
            "commit_id": self.commit_id,
            "message": self.message,
            "files": [item["path"] for item in self.files],
            "run": {"command": list(self.run.get("command") or []),
                    "exit_code": self.run.get("exit_code"),
                    "passed": self.run.get("passed")},
            "opened": False,
            "id": _digest({key: payload[key] for key in sorted(payload)}),
        })
        return payload


def _one_run(record: WorkRecord, paths: Sequence[str]) -> Dict[str, Any]:
    """The run that backs this commit: one run, naming every file, that passed."""
    if not paths:
        raise CommitError("a commit with no files has no run behind it")
    candidate: Optional[Dict[str, Any]] = None
    for transition in record.transitions:
        if transition.state != "tested":
            continue
        named = [str(transition.evidence.get("path"))]
        named.extend(str(item) for item in (transition.evidence.get("paths") or []))
        if all(path in named for path in paths):
            candidate = dict(transition.evidence)
    if candidate is None:
        raise CommitError(
            "no single run in this record covers every file in the commit, so nothing says "
            "the commit was tested as a whole")
    if candidate.get("passed") is not True:
        raise CommitError("the run behind this commit did not pass")
    return {
        "command": list(candidate.get("command") or []),
        "exit_code": candidate.get("exit_code"),
        "passed": bool(candidate.get("passed")),
        "duration_seconds": candidate.get("duration_seconds"),
        "paths": list(candidate.get("paths") or [candidate.get("path")]),
        "stdout_sha256": candidate.get("stdout_sha256"),
    }
