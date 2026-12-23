"""The engineering team: read a workspace, write a change, run the project's tests.

Two tiers, kept apart on purpose. Reading a tree or a file is ``read_only`` and
runs under the workspace root the caller named. Writing a file and running the
project's own test command are ``local_write`` and gated: the host computes that
floor from this manifest, so a caller cannot ask for the write tier without the
owner's approval being part of the dispatch.

What this team still never does: it does not start a shell, it does not reach the
network, and it does not choose the command that proves the work. The command is
declared by the project itself in ``.workforce.json`` at its root - a project
with no such file cannot be run against at all, which is the safe answer for a
tree nobody has described.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Mapping

from core.agents.contract import AgentResult, SubAgentManifest
from core.workforce.command import CommandError, run_command_sync
from core.workforce.project import Project, ProjectError

MANIFEST = SubAgentManifest(
    name="engineering",
    team="engineering",
    version="1.0.0",
    description="inspects a workspace and proposes changes inside it",
    capabilities=("code_inspect", "code_plan", "code_edit", "code_verify", "code_review",
                  "commit_prepare"),
    allowed_tools=(),
    allowed_adapters=(),
    side_effects="local_write",
    requires_approval=True,
    timeout_s=120.0,
    max_output_bytes=512 * 1024,
    input_schema={
        "type": "object",
        "properties": {
            "action": {"enum": ["tree", "read", "plan", "write", "run", "review", "commit"]},
            "path": {"type": "string"},
            "content": {"type": "string"},
            "max_entries": {"type": "integer"},
            "timeout": {"type": "number"},
            "message": {"type": "string"},
            "paths": {"type": "array", "items": {"type": "string"}},
            "removed": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["action"],
        "additionalProperties": False,
    },
    output_schema={
        "type": "object",
        "properties": {
            "action": {"type": "string"},
            "entries": {"type": "array", "items": {"type": "string"}},
            "content": {"type": "string"},
            "plan": {"type": "array", "items": {"type": "string"}},
            "written": {"type": "object"},
            "run": {"type": "object"},
            "passed": {"type": "boolean"},
            "reviewed": {"type": "object"},
            "commit": {"type": "object"},
        },
        "required": ["action"],
        "additionalProperties": False,
    },
)

#: How many directory entries one tree read may return.
DEFAULT_ENTRIES = 200

#: Where a project says how its work is proved. A file rather than a manifest
#: field, because the command belongs to the project and the project changes
#: without this team's manifest changing with it.
PROJECT_FILE = ".workforce.json"

#: How long one test run may take before its tree is ended.
DEFAULT_RUN_TIMEOUT = 120.0

#: How much of a diff, or of a failing run, is handed back in one answer.
DIFF_CAP = 20_000


class EngineeringAgent:
    manifest = MANIFEST

    def run(self, context: Any, inputs: Dict[str, Any]) -> AgentResult:
        action = str(inputs.get("action") or "tree")
        if action == "plan":
            # A plan is a proposal, not an edit: no path is touched.
            steps = [f"inspect {inputs.get('path') or 'the workspace'}",
                     "write the change behind an approval",
                     "run the offline suite"]
            return AgentResult(ok=True, agent=MANIFEST.name, team=MANIFEST.team,
                               status="completed", output={"action": "plan", "plan": steps},
                               untrusted=False)
        root = context.workspace_root
        if root is None:
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="unavailable", output={"action": action},
                               untrusted=False,
                               error="no workspace_root was given, so there is nothing to inspect")
        if action == "tree":
            # ``or`` would turn an explicit 0 into the default.
            limit = int(inputs["max_entries"]) if inputs.get("max_entries") is not None \
                else DEFAULT_ENTRIES
            if isinstance(inputs.get("max_entries"), bool):
                return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                                   status="failed", output={"action": "tree"},
                                   error="max_entries is an integer, not a boolean")
            if limit < 0:
                return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                                   status="failed", output={"action": "tree"},
                                   error=f"max_entries cannot be negative, not {limit}")
            entries: List[str] = []
            for path in sorted(root.rglob("*")):
                relative = path.relative_to(root)
                if any(part.startswith(".") for part in relative.parts):
                    continue
                if len(entries) >= limit:
                    break
                # as_posix: the entry is data another step compares, so it reads
                # the same on Windows as on Linux.
                entries.append(relative.as_posix())
            return AgentResult(ok=True, agent=MANIFEST.name, team=MANIFEST.team,
                               status="completed", output={"action": "tree", "entries": entries},
                               untrusted=False)
        if action in ("write", "run", "review", "commit"):
            return self._mutate(context, action, inputs)
        try:
            target = context.path(str(inputs.get("path") or ""), root="workspace")
        except Exception as exc:  # noqa: BLE001 - a path escape is a refusal, not a crash
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed", output={"action": "read"}, error=str(exc))
        if not target.is_file():
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed", output={"action": "read"},
                               error=f"{inputs.get('path')!r} is not a file in the workspace")
        # Read what is going to be returned, not the whole file and then a slice
        # of it: a 2 GB log would be read into memory to hand back 100 KB.
        import codecs

        with target.open("rb") as handle:
            chunk = handle.read(200_000)
        # The incremental decoder buffers a partial multi-byte sequence instead of
        # failing on it, and ``final`` is True only when the read ended before the
        # cap: a character cut in half at exactly the cap is then reported as one
        # replacement character rather than as a decode error.
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        text = decoder.decode(chunk, final=len(chunk) < 200_000)
        return AgentResult(ok=True, agent=MANIFEST.name, team=MANIFEST.team, status="completed",
                           output={"action": "read", "content": text[:100_000]},
                           untrusted=False)

    # ------------------------------------------------------- the write tier
    def _project(self, context: Any) -> Project:
        """The project the caller named, with the command the project declares.

        Every refusal here is one line of the same rule: a role works on a project
        that has described itself. No root, no declaration file, or a declaration
        that is not an argv list all end the same way - the write tier does not run.
        """
        root = context.workspace_root
        if root is None:
            raise ProjectError("no workspace_root was given, so there is no project to change")
        declaration = Path(root) / PROJECT_FILE
        if not declaration.is_file():
            raise ProjectError(
                f"{PROJECT_FILE} is not in {Path(root).name or root}; the project has not "
                "declared the command that proves its work, so this role does not run one")
        try:
            data = json.loads(declaration.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ProjectError(f"{PROJECT_FILE} is not readable JSON: {exc}") from exc
        if not isinstance(data, Mapping):
            raise ProjectError(f"{PROJECT_FILE} is not an object")
        return Project.open(root, data.get("test_command") or ())

    def _mutate(self, context: Any, action: str, inputs: Dict[str, Any]) -> AgentResult:
        """Write a file, or run the project's own tests, and report what happened."""
        try:
            project = self._project(context)
        except ProjectError as exc:
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed", output={"action": action},
                               untrusted=False, error=str(exc))
        if action == "write":
            path = str(inputs.get("path") or "")
            content = inputs.get("content")
            if not path:
                return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                                   status="failed", output={"action": action},
                                   untrusted=False,
                                   error="a write names the file it writes: 'path' is empty")
            if not isinstance(content, str):
                return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                                   status="failed", output={"action": action},
                                   untrusted=False,
                                   error="a write carries its text in 'content'")
            try:
                written = project.write_text(path, content)
            except ProjectError as exc:
                return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                                   status="failed", output={"action": action},
                                   untrusted=False, error=str(exc))
            diff = str(written.get("diff") or "")
            if len(diff) > DIFF_CAP:
                written = dict(written, diff=diff[:DIFF_CAP],
                               diff_truncated=True)
            return AgentResult(ok=True, agent=MANIFEST.name, team=MANIFEST.team,
                               status="completed", output={"action": "write",
                                                           "written": written},
                               untrusted=False)
        if action == "review":
            return self._review(project, inputs)
        if action == "commit":
            return self._commit(project, inputs)
        # action == "run"
        timeout = inputs.get("timeout")
        try:
            outcome = run_command_sync(project, timeout=float(timeout)
                                       if timeout is not None else DEFAULT_RUN_TIMEOUT)
        except (CommandError, ProjectError) as exc:
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed", output={"action": "run"},
                               untrusted=False, error=str(exc))
        # The run happened, so the action completed, whether the project's tests
        # passed or not: ``ok`` says the role could do what it was asked, and
        # ``passed`` is the project's own verdict. Folding the two together is how
        # a failing test run gets reported as a failed dispatch, and then a caller
        # retries the dispatch instead of reading the failure.
        return AgentResult(ok=True, agent=MANIFEST.name, team=MANIFEST.team,
                           status="completed",
                           output={"action": "run", "run": outcome.as_dict(),
                                   "passed": outcome.passed},
                           untrusted=False)


    # --------------------------------------------------- reading back a change
    def _review(self, project: Project, inputs: Dict[str, Any]) -> AgentResult:
        """Read back what was written, and say what the rest of the project makes of it.

        Three things, and each one is a fact rather than an opinion:

        * the digest on disk, so the review is tied to the exact version of the file;
        * the definitions the file now declares, parsed from the syntax tree;
        * what the change does to the rest of the project, from the project's own
          map: every definition in this file with the call sites that reach it, and -
          for each name the change removed - whether anything still calls it. A name
          that is gone and still called is a regression, not a style note.

        What it still does not do: judge whether the change is good, or decide that a
        call site "still holds" beyond the name being defined. When the map cannot
        resolve a call it says so in ``cannot_tell`` instead of counting it as fine.
        """
        path = str(inputs.get("path") or "")
        if not path:
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed", output={"action": "review"},
                               untrusted=False, error="a review names the file it reviews")
        try:
            target = project.resolve(path)
        except ProjectError as exc:
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed", output={"action": "review"},
                               untrusted=False, error=str(exc))
        if not target.is_file():
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed", output={"action": "review"},
                               untrusted=False,
                               error=f"{path!r} is not a file in the project")
        digest = project.sha256(path)
        text = project.read_text(path)
        definitions: List[str] = []
        names: List[str] = []
        if target.suffix.lower() == ".py":
            import ast

            try:
                tree = ast.parse(text)
            except SyntaxError as exc:
                # A file that does not parse is exactly what a review has to catch,
                # so it is reported as a finding rather than as a crash.
                return AgentResult(
                    ok=False, agent=MANIFEST.name, team=MANIFEST.team, status="failed",
                    output={"action": "review",
                            "reviewed": {"path": path, "sha256": digest,
                                         "syntax_error": str(exc)}},
                    untrusted=False, error=f"{path} does not parse: {exc}")
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    definitions.append(f"{type(node).__name__} {node.name}")
                    names.append(node.name)

        references, regressions, cannot_tell = self._references(project, path, names,
                                                                inputs.get("removed") or [])
        return AgentResult(ok=True, agent=MANIFEST.name, team=MANIFEST.team,
                           status="completed",
                           output={"action": "review",
                                   "reviewed": {"path": project.relative(target),
                                                "sha256": digest,
                                                "byte_size": len(text.encode("utf-8")),
                                                "definitions": sorted(definitions),
                                                "references": references,
                                                "regressions": regressions,
                                                "cannot_tell": cannot_tell}},
                           untrusted=False)

    def _references(self, project: Project, path: str, names: List[str],
                    removed: List[str]):
        """What reaches the definitions in this file, and what a removal would break.

        The map is built from the project as it stands now, after the change: that is
        the tree the next reader will see, and a review of a tree that no longer
        exists is a review of nothing.
        """
        from core.code_map import CodeMap

        try:
            code_map = CodeMap.build(project.root)
        except Exception as exc:  # noqa: BLE001 - no map means an honest "cannot tell"
            return [], [], [f"the project's map could not be built: {type(exc).__name__}"]

        references: List[Dict[str, Any]] = []
        regressions: List[Dict[str, Any]] = []
        cannot_tell: List[str] = []
        for name in names:
            callers = [call for call in code_map.callers(name) if call.module != path]
            references.append({"name": name,
                               "callers": len(callers),
                               "files": sorted({call.module for call in callers})})
        for name in [str(item) for item in removed if str(item).strip()]:
            if not name:
                continue
            still_defined = bool(code_map.define(name))
            callers = [call for call in code_map.callers(name) if call.module != path]
            unresolved = [call for call in callers if call.resolved is None]
            if callers and unresolved:
                cannot_tell.append(
                    f"{len(unresolved)} of {len(callers)} call sites for {name!r} could not "
                    "be resolved by the map, so whether they still hold is not known")
            if callers and not still_defined:
                regressions.append({
                    "name": name,
                    "reason": f"{name!r} is no longer defined in {path} and "
                              f"{len(callers)} call site(s) still reach it",
                    "callers": [{"module": call.module, "line": call.line,
                                 "caller": call.caller} for call in callers[:10]],
                })
        return references, regressions, cannot_tell

    # ------------------------------------------------------- preparing a commit
    def _commit(self, project: Project, inputs: Dict[str, Any]) -> AgentResult:
        """Prepare a commit inside the project: a message and a patch, nothing else.

        No git command runs here and nothing is pushed. The patch is written under
        ``.workforce/commits`` so it can be read, diffed and applied by whoever
        holds the repository, and the id is the digest of the patch and message -
        two different prepared commits cannot share one.
        """
        message = str(inputs.get("message") or "").strip()
        declared = inputs.get("paths")
        if declared is not None and not isinstance(declared, (list, tuple)):
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed", output={"action": "commit"},
                               untrusted=False, error="'paths' is a list of files")
        paths = [str(item) for item in (declared or [])] or [str(inputs.get("path") or "").strip()]
        paths = [item for item in paths if item]
        if not message:
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed", output={"action": "commit"},
                               untrusted=False, error="a prepared commit carries a message")
        if not paths:
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed", output={"action": "commit"},
                               untrusted=False,
                               error="a prepared commit names the files it changes")
        files: List[Dict[str, Any]] = []
        patch_parts: List[str] = []
        for path in paths:
            try:
                text = project.read_text(path)
            except ProjectError as exc:
                return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                                   status="failed", output={"action": "commit"},
                                   untrusted=False, error=str(exc))
            digest = project.sha256(path)
            files.append({"path": path, "sha256": digest,
                          "byte_size": len(text.encode("utf-8"))})
            patch_parts.append(f"--- a/{path}\n+++ b/{path}\n" + "".join(
                line + "\n" for line in text.splitlines()))
        patch = "".join(patch_parts)
        record = {"message": message, "files": files}
        commit_id = hashlib.sha256(
            json.dumps(record, sort_keys=True).encode("utf-8")).hexdigest()
        body = "\n".join([f"- {item['path']}  {item['sha256']}" for item in files])
        written = None
        try:
            written = project.write_text(
                f".workforce/commits/{commit_id[:12]}.md",
                f"# Prepared commit {commit_id[:12]}\n\n{message}\n\n{body}\n\n"
                f"```diff\n{patch}```\n")
        except ProjectError as exc:
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed", output={"action": "commit"},
                               untrusted=False,
                               error=f"the patch could not be stored: {exc}")
        return AgentResult(ok=True, agent=MANIFEST.name, team=MANIFEST.team,
                           status="completed",
                           output={"action": "commit",
                                   "commit": {"commit_id": commit_id, "message": message,
                                              "path": files[0]["path"],
                                              "sha256": files[0]["sha256"],
                                              "files": files,
                                              "patch": patch[:DIFF_CAP],
                                              "stored_at": written.get("path")}},
                           untrusted=False)
