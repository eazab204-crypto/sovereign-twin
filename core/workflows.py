"""Phase 4D-3: the three canonical workflows, as saga specs.

Each workflow is a ``SagaSpec`` whose steps call the adapters in
``core/connectors.py``. The shapes are fixed and each one encodes a decision:

* a **read** step is idempotent and may be retried;
* a **prepare** step is idempotent and may not;
* a **write that must not be duplicated** is not idempotent and carries
  ``max_retries=0``, so a crash halts the saga in ``NEEDS_MANUAL_REVIEW`` instead
  of creating a second draft;
* the step that actually leaves the machine is a **pivot** (``compensate=None``)
  and requires an approval whose binding folds in a digest of the payload.

That last point is the one worth stating plainly: the saga's context is written
once, at creation, and never changes, so ``binding_for`` can only see the
request as it was made. The digest is therefore over the canonical request
fields (recipient and body, owner/repo/target and body, chat and summary), which
is exactly what an approval is for - an approval granted for one body cannot be
spent on another, because the two produce different digests.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, Mapping, Optional

from core.approval import ActionBinding
from core.connectors import ConnectorTransientError
from core.saga import SagaSpec, SagaStep


def nothing_to_undo(context: Mapping[str, Any], result: Mapping[str, Any]) -> Dict[str, Any]:
    """The compensator for a step that changed nothing outside this process.

    A step with no compensator is a pivot in this state machine, and a read is
    not a point of no return: without this, a failed send after two reads
    reported ``FAILED_AFTER_PIVOT`` for a saga that had not left the machine.
    """
    return {"read_only": True}


def transient_only(exc: BaseException) -> bool:
    """Retry only what the connector called transient.

    A permanent error is the request's own fault and a second attempt cannot fix
    it; an ambiguous write must never be retried automatically at all, because
    the first one may have landed.
    """
    return isinstance(exc, ConnectorTransientError)


def canonical_sha256(payload: Mapping[str, Any]) -> str:
    """A digest over exactly the fields an approval is for."""
    body = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def workflow_stage_dir(root: Any, workflow_id: str) -> Path:
    """A per-workflow directory inside the delivery root, or a refusal.

    The id is caller-supplied, so it is resolved and then checked: a workflow id
    of ``../../etc`` must not become a path outside the root, and the check runs
    on the resolved path rather than on the string.
    """
    if root in (None, "", "."):
        raise ValueError(
            "a stage root is required: staging under the process's working directory"
            " puts downloads where nobody chose them")
    base = Path(root).resolve()
    candidate = (base / str(workflow_id)).resolve()
    if candidate == base or base not in candidate.parents:
        raise ValueError(f"workflow {workflow_id!r} would stage outside {base}")
    return candidate


def cleanup_workflow_stage_dir(context: Mapping[str, Any], result: Mapping[str, Any]) -> Dict[str, Any]:
    """Remove only the workflow's own staging directory, and only inside the root."""
    root = context.get("stage_root")
    workflow_id = context.get("workflow_id") or result.get("workflow_id")
    if not root or not workflow_id:
        return {"cleaned": False, "reason": "no stage root or workflow id"}
    directory = workflow_stage_dir(root, str(workflow_id))
    if directory.exists():
        shutil.rmtree(directory)
    return {"cleaned": True, "path": str(directory)}


def remove_staged_artifact(context: Mapping[str, Any], result: Mapping[str, Any]) -> Dict[str, Any]:
    """Unlink the staged artifact, after proving it is inside the delivery root."""
    root = context.get("stage_root")
    staged = result.get("staged_path")
    if not root or not staged:
        return {"removed": False, "reason": "nothing was staged"}
    if root in (None, "", "."):
        raise ValueError("a stage root is required to remove a staged artifact")
    base = Path(root).resolve()
    path = Path(str(staged)).resolve()
    if base not in path.parents:
        raise ValueError(f"refusing to unlink {path}: it is outside {base}")
    if path.exists():
        path.unlink()
    return {"removed": True, "path": str(path)}


# ------------------------------------------------------------------ workflow 1
def browser_research_and_deliver(*, browser: Any, delivery: Any, telegram: Any,
                                 stage_root: Any) -> SagaSpec:
    """Fetch a page, stage its artifact, send a summary to the owner."""

    def fetch(context: Dict[str, Any]) -> Dict[str, Any]:
        url = str(context["url"])
        page = browser.fetch(url, workflow_id=str(context["workflow_id"]))
        payload = page["result"]
        artifact = artifact_path_for(context)
        path = Path(artifact)
        data = path.read_bytes() if path.exists() else b""
        # The step after this one never sees this dict: a saga stores a result
        # against its own step and does not merge it into the context. So the
        # summary is written where the next step can derive it, the same way the
        # artifact path is derived, and what is sent is the bytes on that disk.
        summary = str(payload.get("summary") or "")
        summary_path = summary_path_for(context)
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        summary_path.write_text(summary, encoding="utf-8")
        return {
            "initial_url": url,
            "redirect_chain": list(payload.get("redirect_chain") or []),
            # "no_next" is not "complete": the field exists so a caller can never
            # mistake a selector that stopped for a page that ended.
            "pagination_status": str(payload.get("pagination_status") or "unknown"),
            # The operator's own verdict, carried rather than re-derived: only a
            # stop the site signalled is completion, and a caller that needs the
            # whole list has to check this rather than the status string.
            "complete": bool(payload.get("complete")),
            "summary": summary,
            "artifact_path": artifact,
            "artifact_sha256": hashlib.sha256(data).hexdigest() if data else "",
            "artifact_bytes": len(data),
        }

    def artifact_path_for(context: Dict[str, Any]) -> str:
        """Where this workflow's artifact lives: derived, not remembered.

        A step only ever sees the context the saga was created with - results are
        stored per step, not merged - so the path has to be computable from the
        context alone, and computing it keeps every write inside the stage root.
        """
        return str(workflow_stage_dir(context.get("stage_root"),
                                      str(context.get("workflow_id", ""))) / "artifact.bin")

    def summary_path_for(context: Dict[str, Any]) -> Path:
        """Where this workflow's fetched summary is written, derived not remembered."""
        return Path(artifact_path_for(context)).with_name("summary.txt")

    def stage(context: Dict[str, Any]) -> Dict[str, Any]:
        staged = delivery.stage(artifact_path_for(context))
        return {"staged_path": staged.get("path", ""), "staged_ok": bool(staged.get("ok"))}

    def send(context: Dict[str, Any]) -> Dict[str, Any]:
        path = summary_path_for(context)
        if not path.exists():
            # Nothing was fetched, so there is nothing to send and no honest
            # message to invent: the step fails and the saga says so.
            raise ValueError(
                f"no fetched summary at {path}: the fetch step did not write one")
        text = path.read_text(encoding="utf-8")
        return telegram.send_message(context["chat_id"], text)

    def _fetched_summary(context: Dict[str, Any]) -> str:
        """The summary as it sits on disk, or an empty string if it is not there.

        The approval is granted for the text that will be sent, so the binding has
        to hash the same bytes the send step will read.
        """
        path = summary_path_for(context)
        try:
            return path.read_text(encoding="utf-8")
        except OSError:
            return ""

    def binding_for(context: Dict[str, Any]) -> ActionBinding:
        return ActionBinding(
            operation="telegram.send",
            target=str(context.get("chat_id", "")),
            path=f"{context.get('workflow_id', '')}:{canonical_sha256({'summary': _fetched_summary(context)})}",
        )

    return SagaSpec("browser_research_and_deliver", (
        SagaStep(name="browser_fetch_and_extract", execute=fetch, idempotent=True,
                 retryable=transient_only, max_retries=2,
                 compensate=cleanup_workflow_stage_dir),
        SagaStep(name="stage_delivery_artifact", execute=stage, idempotent=True,
                 retryable=transient_only, max_retries=1,
                 compensate=remove_staged_artifact),
        SagaStep(name="telegram_send_summary", execute=send, compensate=None,
                 idempotent=False, max_retries=0, requires_approval=True,
                 binding_for=binding_for, halts_on_raise=True),
    ))


# ------------------------------------------------------------------ workflow 2
def github_write_action(*, github: Any) -> SagaSpec:
    """Read context, canonicalise the write, then comment/issue/PR behind an approval."""

    def read(context: Dict[str, Any]) -> Dict[str, Any]:
        result = github.request("GET", str(context["read_path"]))
        return {"context_summary": result.get("result", {}), "head_sha": str(
            (result.get("result") or {}).get("head_sha", ""))}

    def prepare(context: Dict[str, Any]) -> Dict[str, Any]:
        return {"payload_sha256": canonical_sha256({
            "kind": context.get("action_kind"),
            "body": context.get("body"),
            "target": context.get("target_ref"),
            "method": context.get("http_method", "POST"),
            "write_path": context.get("write_path", ""),
        })}

    def apply(context: Dict[str, Any]) -> Dict[str, Any]:
        return github.request(str(context.get("http_method", "POST")),
                              str(context["write_path"]),
                              payload={"body": context.get("body")})

    def binding_for(context: Dict[str, Any]) -> ActionBinding:
        return ActionBinding(
            operation=f"github.{context.get('action_kind', 'comment')}",
            target=str(context.get("repo", "")),
            path=(f"{context.get('target_ref', '')}:" + canonical_sha256({
                "kind": context.get("action_kind"),
                "body": context.get("body"),
                "target": context.get("target_ref"),
                # The method and the path are part of the action: without them an
                # approval to comment could be spent on a delete of another path
                # that happens to carry the same body.
                "method": context.get("http_method", "POST"),
                "write_path": context.get("write_path", ""),
            })),
        )

    return SagaSpec("github_write_action", (
        SagaStep(name="github_read_context", execute=read, idempotent=True,
                 retryable=transient_only, max_retries=2, compensate=nothing_to_undo),
        SagaStep(name="prepare_github_payload", execute=prepare, idempotent=True,
                 max_retries=0, compensate=lambda context, result: {"discarded": True}),
        SagaStep(name="github_apply_write", execute=apply, compensate=None,
                 idempotent=False, max_retries=0, requires_approval=True,
                 binding_for=binding_for, halts_on_raise=True),
    ))


# ------------------------------------------------------------------ workflow 3
def gmail_draft_and_send(*, gmail: Any) -> SagaSpec:
    """Read the thread, create the draft, then send it behind an approval."""

    def read(context: Dict[str, Any]) -> Dict[str, Any]:
        detail = gmail.client.api(
            "GET", f"/gmail/v1/users/me/threads/{context.get('thread_id', '')}")
        return {"thread_id": str(context.get("thread_id", "")),
                "subject_sha256": canonical_sha256({"subject": context.get("subject", "")}),
                "read_ok": True, "detail_keys": sorted((detail.get("data") or {}).keys())}

    def draft_id_path(context: Dict[str, Any]) -> Path:
        """Where this workflow records the id of the draft it created.

        A step never sees the previous step's result - the engine hands each one a
        fresh copy of the creation context - so the id has to be written somewhere
        the next step can derive. The path is a function of the context alone: the
        workflow id when the caller supplied one, the thread and the message always.
        That makes a resume in another process find the same file, and it keeps two
        sagas with different bodies apart when a caller built the context by hand
        and left the workflow id out. The digest is the directory name, so nothing
        caller-supplied becomes a path component.
        """
        key = hashlib.sha256(canonical_sha256({
            "workflow_id": str(context.get("workflow_id", "")),
            "thread_id": str(context.get("thread_id", "")),
            "raw": str(context.get("raw_message", "")),
        }).encode("utf-8")).hexdigest()
        return Path(tempfile.gettempdir()) / "sovereign-twin-gmail" / key / "draft_id"

    def create_draft(context: Dict[str, Any]) -> Dict[str, Any]:
        # Not idempotent and no retries: a crash here must halt for a person
        # rather than create a second draft behind the first.
        created = gmail.create_draft(str(context.get("raw_message", "")))
        draft_id = str(((created.get("result") or {}).get("data") or {}).get("id", ""))
        if not draft_id:
            raise ValueError(
                "the draft was created without an id, so the send step could not "
                "commit it and would send a fresh message instead")
        path = draft_id_path(context)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(draft_id, encoding="utf-8")
        return {"draft_id": draft_id, "draft_id_path": str(path),
                "payload_sha256": canonical_sha256({"raw": context.get("raw_message", "")})}

    def delete_draft(context: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, Any]:
        draft_id = str(result.get("draft_id") or "")
        if not draft_id:
            return {"deleted": False, "reason": "no draft id in the step result"}
        gmail.delete_draft(draft_id)
        path = draft_id_path(context)
        if path.exists():
            path.unlink()
        return {"deleted": True, "draft_id": draft_id}

    def send(context: Dict[str, Any]) -> Dict[str, Any]:
        """Commit the draft the previous step created, and nothing else.

        Sending the raw message again would be a second message and would leave
        the draft behind, so the id is read from where the draft step wrote it and
        the send is refused when it is not there: a fresh message that nobody
        drafted is worse than a step that stops.
        """
        path = draft_id_path(context)
        try:
            draft_id = path.read_text(encoding="utf-8").strip()
        except OSError:
            draft_id = ""
        if not draft_id:
            raise ValueError(
                f"no draft id at {path}: this step commits the draft the previous "
                "step created, and there is none to commit")
        sent = gmail.commit_draft(draft_id)
        if path.exists():
            path.unlink()
        return sent

    def binding_for(context: Dict[str, Any]) -> ActionBinding:
        return ActionBinding(
            operation="gmail.send",
            target=str(context.get("recipient", "")),
            path=f"{context.get('thread_id', '')}:{canonical_sha256({'raw': context.get('raw_message', '')})}",
        )

    return SagaSpec("gmail_draft_and_send", (
        SagaStep(name="gmail_read_thread", execute=read, idempotent=True,
                 retryable=transient_only, max_retries=2, compensate=nothing_to_undo),
        # halts_on_raise: the POST may already have created the draft when the
        # raise happens, and a raise cannot un-create it. Without the flag the step
        # is marked FAILED, the saga compensates the read before it, and the draft
        # step's own delete_draft compensator never runs - a draft left in the
        # mailbox while the saga reports COMPENSATED.
        SagaStep(name="gmail_create_draft", execute=create_draft, idempotent=False,
                 max_retries=0, compensate=delete_draft, halts_on_raise=True),
        SagaStep(name="gmail_send_draft", execute=send, compensate=None,
                 idempotent=False, max_retries=0, requires_approval=True,
                 binding_for=binding_for, halts_on_raise=True),
    ))


def build_workflows(*, browser: Any = None, delivery: Any = None, telegram: Any = None,
                    github: Any = None, gmail: Any = None,
                    stage_root: Any = None) -> Dict[str, SagaSpec]:
    """Every workflow this runtime can run, by name, for ``SpecRegistry``."""
    workflows: Dict[str, SagaSpec] = {}
    if browser is not None and delivery is not None and telegram is not None:
        if stage_root in (None, "", "."):
            raise ValueError(
                "browser_research_and_deliver needs an explicit stage_root: the"
                " process's working directory is not a delivery root")
        workflows["browser_research_and_deliver"] = browser_research_and_deliver(
            browser=browser, delivery=delivery, telegram=telegram, stage_root=stage_root)
    if github is not None:
        workflows["github_write_action"] = github_write_action(github=github)
    if gmail is not None:
        workflows["gmail_draft_and_send"] = gmail_draft_and_send(gmail=gmail)
    if not workflows:
        raise ValueError("no adapters were given, so no workflow can be built")
    return workflows
