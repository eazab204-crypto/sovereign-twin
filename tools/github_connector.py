"""GitHub REST API v3 connector.

Everything the agent can do to a repository lives here: read the tree and files,
search code, branch, commit, open and merge pull requests, file and comment on
issues, and drive Actions workflows.

Three rules hold across every action:

* **The allowlist is the boundary.** A mutating call is refused unless its owner
  is in ``GITHUB_ALLOWED_OWNERS``. An empty list means no repository may be
  written to at all, which is the safe default for a fresh checkout.
* **The token never leaves.** It is sent in the request header and scrubbed from
  every result, error and log line.
* **Rate limits are reported, not guessed at.** ``X-RateLimit-Remaining`` and a
  ``403``/``429`` become a clear message with the reset time instead of a
  generic failure.

No token, or a token GitHub rejects, raises a ``ToolError`` that says exactly
what to set. It never takes the surrounding system down.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from tools.base_tool import BaseTool, ToolError

READ_ACTIONS = (
    "get_repo",
    "list_tree",
    "read_file",
    "search_code",
    "list_pull_requests",
    "list_issues",
    "get_workflow_runs",
)
WRITE_ACTIONS = (
    "create_branch",
    "upsert_file",
    "create_pull_request",
    "merge_pull_request",
    "comment_pr",
    "create_issue",
    "comment_issue",
    "trigger_workflow",
)
ACTIONS = READ_ACTIONS + WRITE_ACTIONS

API_VERSION = "2022-11-28"


class GitHubConnectorTool(BaseTool):
    """Read and change GitHub repositories, within an allowlist."""

    name = "github"
    description = (
        "Work with GitHub repositories: read files and trees, search code, create "
        "branches and commits, open, comment on and merge pull requests, file and "
        "comment on issues, and trigger or inspect Actions workflows. Mutations are "
        "limited to the owners in GITHUB_ALLOWED_OWNERS."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(ACTIONS)},
            "repo": {
                "type": "string",
                "description": "owner/name. Defaults to GITHUB_DEFAULT_REPO.",
            },
            "path": {"type": "string", "description": "File or folder path in the repository."},
            "ref": {"type": "string", "description": "Branch, tag or commit SHA."},
            "branch": {"type": "string", "description": "Branch to write to or open from."},
            "base": {"type": "string", "description": "Base branch for a pull request."},
            "query": {"type": "string", "description": "Search query (search_code)."},
            "title": {"type": "string"},
            "body": {"type": "string"},
            "content": {"type": "string", "description": "Full new file content (upsert_file)."},
            "message": {"type": "string", "description": "Commit message (upsert_file)."},
            "number": {"type": "integer", "description": "Pull request or issue number."},
            "labels": {"type": "array", "items": {"type": "string"}},
            "state": {"type": "string", "description": "open, closed or all."},
            "merge_method": {"type": "string", "description": "merge, squash or rebase."},
            "workflow_id": {"type": "string", "description": "Workflow file name or numeric id."},
            "inputs": {"type": "object", "description": "Workflow dispatch inputs."},
            "limit": {"type": "integer", "description": "Maximum items to return (default 20)."},
        },
        "required": ["action"],
    }

    def __init__(self, settings: Any, transport: Any = None) -> None:
        super().__init__()
        self.settings = settings
        self.token = str(getattr(settings, "github_token", "") or "")
        self.api_url = str(getattr(settings, "github_api_url", "https://api.github.com")).rstrip("/")
        self.allowed_owners = [
            str(owner).lower()
            for owner in (getattr(settings, "github_allowed_owners", None) or [])
        ]
        self.default_repo = str(getattr(settings, "github_default_repo", "") or "")
        self.timeout = float(getattr(settings, "github_timeout", 30.0))
        #: Injectable for tests; default is urllib.
        self.transport = transport or self._urllib_transport

    # ---------------------------------------------------------- guardrails
    def scrub(self, text: Any) -> str:
        """Remove the token from anything that could be shown or logged."""
        value = str(text)
        if self.token and self.token in value:
            value = value.replace(self.token, "***")
        return value

    def require_token(self) -> str:
        if not self.token:
            raise ToolError(
                "github: GITHUB_TOKEN is not set. Create a fine-grained token with the "
                "repository scopes you need and put it in .env as GITHUB_TOKEN."
            )
        return self.token

    def resolve_repo(self, repo: Optional[str]) -> Tuple[str, str]:
        raw = str(repo or self.default_repo or "").strip()
        if not raw:
            raise ToolError(
                "github: pass 'repo' as owner/name, or set GITHUB_DEFAULT_REPO in .env"
            )
        if "/" not in raw:
            raise ToolError(f"github: {raw!r} is not owner/name")
        owner, name = raw.split("/", 1)
        owner, name = owner.strip(), name.strip()
        if not owner or not name:
            raise ToolError(f"github: {raw!r} is not owner/name")
        return owner, name

    def check_owner(self, owner: str, action: str) -> None:
        """Mutations only ever land in an allowlisted owner."""
        if not self.allowed_owners:
            raise ToolError(
                f"github: refusing {action}: GITHUB_ALLOWED_OWNERS is empty, so no "
                "repository may be modified. Add the owner to allow writes."
            )
        if owner.lower() not in self.allowed_owners:
            raise ToolError(
                f"github: refusing {action} on {owner!r}: it is not in "
                f"GITHUB_ALLOWED_OWNERS ({', '.join(self.allowed_owners)})."
            )

    # ------------------------------------------------------------- transport
    def _urllib_transport(
        self, method: str, url: str, headers: Dict[str, str], payload: Optional[bytes]
    ) -> Dict[str, Any]:
        request = urllib.request.Request(url, data=payload, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = response.read()
                status = response.status
                header_map = dict(response.headers.items())
        except urllib.error.HTTPError as exc:
            body = exc.read()
            status = exc.code
            header_map = dict(exc.headers.items()) if exc.headers else {}
        except (urllib.error.URLError, OSError) as exc:
            raise ToolError(f"github: cannot reach {self.api_url}: {exc}") from exc
        text = body.decode("utf-8", errors="replace")
        try:
            parsed = json.loads(text) if text else {}
        except json.JSONDecodeError:
            parsed = {"raw": text[:2000]}
        return {"status": status, "headers": header_map, "json": parsed, "text": text}

    def rate_limit(self, headers: Dict[str, str]) -> Dict[str, Any]:
        lowered = {key.lower(): value for key, value in (headers or {}).items()}
        info: Dict[str, Any] = {}
        for key, name in (
            ("x-ratelimit-remaining", "remaining"),
            ("x-ratelimit-limit", "limit"),
            ("x-ratelimit-reset", "reset"),
            ("x-ratelimit-used", "used"),
        ):
            if key in lowered:
                value = lowered[key]
                try:
                    info[name] = int(value)
                except (TypeError, ValueError):
                    info[name] = value
        return info

    def request(
        self,
        method: str,
        path: str,
        payload: Optional[Dict[str, Any]] = None,
        params: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        token = self.require_token()
        url = f"{self.api_url}{path}"
        if params:
            clean = {k: v for k, v in params.items() if v not in (None, "")}
            if clean:
                url += "?" + urllib.parse.urlencode(clean)
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": API_VERSION,
            "User-Agent": "sovereign-twin",
            "Authorization": f"Bearer {token}",
        }
        body = None
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"

        response = self.transport(method, url, headers, body)
        status = int(response.get("status") or 0)
        data = response.get("json")
        rate = self.rate_limit(response.get("headers") or {})

        if status in (403, 429) and rate.get("remaining") in (0, "0"):
            raise ToolError(
                "github: rate limit exhausted "
                f"({rate.get('remaining')} of {rate.get('limit')} left, resets at "
                f"epoch {rate.get('reset')}). Wait for the reset or use another token."
            )
        if status == 401:
            raise ToolError(
                "github: the token was rejected (401). Check GITHUB_TOKEN is valid and "
                "not expired."
            )
        if status == 403:
            message = self.scrub(self._message(data)) or "forbidden"
            raise ToolError(
                f"github: 403 from GitHub: {message}. The token may lack that scope."
            )
        if status == 404:
            message = self.scrub(self._message(data)) or "not found"
            raise ToolError(f"github: 404 for {path}: {message}")
        if status == 422:
            message = self.scrub(self._message(data)) or "validation failed"
            raise ToolError(f"github: GitHub rejected the request: {message}")
        if status >= 400:
            raise ToolError(
                f"github: HTTP {status} for {method} {path}: {self.scrub(self._message(data))}"
            )
        return {"status": status, "data": data, "rate_limit": rate}

    @staticmethod
    def _message(data: Any) -> str:
        if isinstance(data, dict):
            text = data.get("message")
            errors = data.get("errors")
            if errors:
                text = f"{text}: {errors}" if text else str(errors)
            return str(text or "")
        return str(data or "")

    # --------------------------------------------------------------- execute
    async def execute(self, **kwargs: Any) -> Dict[str, Any]:
        action = str(kwargs.get("action") or "").strip().lower()
        if action not in ACTIONS:
            raise ToolError(
                f"github: unknown action {action!r}; use one of {', '.join(ACTIONS)}"
            )
        handler = getattr(self, f"_do_{action}", None)
        if handler is None:
            raise ToolError(f"github: action {action!r} is not implemented")
        return handler(**kwargs)

    # ----------------------------------------------------------------- reads
    def _do_get_repo(self, **kwargs: Any) -> Dict[str, Any]:
        owner, name = self.resolve_repo(kwargs.get("repo"))
        result = self.request("GET", f"/repos/{owner}/{name}")
        data = result["data"] if isinstance(result["data"], dict) else {}
        return {
            "ok": True,
            "action": "get_repo",
            "repo": data.get("full_name") or f"{owner}/{name}",
            "private": data.get("private"),
            "default_branch": data.get("default_branch"),
            "description": data.get("description"),
            "stars": data.get("stargazers_count"),
            "url": data.get("html_url"),
            "permissions": data.get("permissions"),
            "rate_limit": result["rate_limit"],
        }

    def _do_list_tree(self, **kwargs: Any) -> Dict[str, Any]:
        owner, name = self.resolve_repo(kwargs.get("repo"))
        ref = str(kwargs.get("ref") or "").strip()
        limit = max(1, min(int(kwargs.get("limit") or 200), 1000))
        if not ref:
            repo = self.request("GET", f"/repos/{owner}/{name}")
            repo_data = repo["data"] if isinstance(repo["data"], dict) else {}
            ref = repo_data.get("default_branch") or "main"
        result = self.request(
            "GET", f"/repos/{owner}/{name}/git/trees/{urllib.parse.quote(ref)}",
            params={"recursive": "1"},
        )
        payload = result["data"] if isinstance(result["data"], dict) else {}
        entries = payload.get("tree") or []
        prefix = str(kwargs.get("path") or "").strip().strip("/")
        if prefix:
            entries = [e for e in entries if str(e.get("path", "")).startswith(prefix)]
        truncated = bool(payload.get("truncated"))
        return {
            "ok": True,
            "action": "list_tree",
            "ref": ref,
            "count": len(entries[:limit]),
            "total": len(entries),
            "truncated": truncated,
            "entries": [
                {"path": e.get("path"), "type": e.get("type"), "size": e.get("size")}
                for e in entries[:limit]
            ],
            "rate_limit": result["rate_limit"],
        }

    def _do_read_file(self, **kwargs: Any) -> Dict[str, Any]:
        owner, name = self.resolve_repo(kwargs.get("repo"))
        path = str(kwargs.get("path") or "").strip().lstrip("/")
        if not path:
            raise ToolError("github: read_file needs 'path'")
        result = self.request(
            "GET", f"/repos/{owner}/{name}/contents/{path}",
            params={"ref": kwargs.get("ref")},
        )
        data = result["data"] if isinstance(result["data"], dict) else {}
        if isinstance(result["data"], list):
            raise ToolError(f"github: {path!r} is a directory; use list_tree")
        encoded = str(data.get("content") or "")
        try:
            decoded = base64.b64decode(encoded).decode("utf-8", errors="replace")
        except (binascii.Error, ValueError):
            decoded = ""
        limit = int(kwargs.get("limit") or 20000)
        return {
            "ok": True,
            "action": "read_file",
            "path": data.get("path") or path,
            "sha": data.get("sha"),
            "size": data.get("size"),
            "encoding": data.get("encoding"),
            "truncated": len(decoded) > limit,
            "content": decoded[:limit],
            "rate_limit": result["rate_limit"],
        }

    def _do_search_code(self, **kwargs: Any) -> Dict[str, Any]:
        query = str(kwargs.get("query") or "").strip()
        if not query:
            raise ToolError("github: search_code needs 'query'")
        if kwargs.get("repo") or self.default_repo:
            owner, name = self.resolve_repo(kwargs.get("repo"))
            if "repo:" not in query:
                query = f"{query} repo:{owner}/{name}"
        limit = max(1, min(int(kwargs.get("limit") or 20), 100))
        result = self.request(
            "GET", "/search/code", params={"q": query, "per_page": limit}
        )
        data = result["data"] if isinstance(result["data"], dict) else {}
        return {
            "ok": True,
            "action": "search_code",
            "query": query,
            "total": data.get("total_count"),
            "items": [
                {
                    "name": item.get("name"),
                    "path": item.get("path"),
                    "repo": (item.get("repository") or {}).get("full_name"),
                    "url": item.get("html_url"),
                }
                for item in (data.get("items") or [])[:limit]
            ],
            "rate_limit": result["rate_limit"],
        }

    def _do_list_pull_requests(self, **kwargs: Any) -> Dict[str, Any]:
        owner, name = self.resolve_repo(kwargs.get("repo"))
        limit = max(1, min(int(kwargs.get("limit") or 20), 100))
        result = self.request(
            "GET", f"/repos/{owner}/{name}/pulls",
            params={"state": kwargs.get("state") or "open", "per_page": limit,
                    "base": kwargs.get("base")},
        )
        return {
            "ok": True,
            "action": "list_pull_requests",
            "count": len(result["data"]) if isinstance(result["data"], list) else 0,
            "pull_requests": [
                {
                    "number": pr.get("number"),
                    "title": pr.get("title"),
                    "state": pr.get("state"),
                    "head": (pr.get("head") or {}).get("ref"),
                    "base": (pr.get("base") or {}).get("ref"),
                    "url": pr.get("html_url"),
                    "mergeable_state": pr.get("mergeable_state"),
                }
                for pr in (result["data"] if isinstance(result["data"], list) else [])[:limit]
            ],
            "rate_limit": result["rate_limit"],
        }

    def _do_list_issues(self, **kwargs: Any) -> Dict[str, Any]:
        owner, name = self.resolve_repo(kwargs.get("repo"))
        limit = max(1, min(int(kwargs.get("limit") or 20), 100))
        labels = kwargs.get("labels")
        if isinstance(labels, (list, tuple)):
            labels = ",".join(str(item) for item in labels)
        result = self.request(
            "GET", f"/repos/{owner}/{name}/issues",
            params={"state": kwargs.get("state") or "open", "per_page": limit,
                    "labels": labels},
        )
        raw_items = result["data"] if isinstance(result["data"], list) else []
        items = [item for item in raw_items if "pull_request" not in item]
        return {
            "ok": True,
            "action": "list_issues",
            "count": len(items),
            "issues": [
                {
                    "number": item.get("number"),
                    "title": item.get("title"),
                    "state": item.get("state"),
                    "labels": [label.get("name") for label in item.get("labels") or []],
                    "url": item.get("html_url"),
                }
                for item in items[:limit]
            ],
            "rate_limit": result["rate_limit"],
        }

    def _do_get_workflow_runs(self, **kwargs: Any) -> Dict[str, Any]:
        owner, name = self.resolve_repo(kwargs.get("repo"))
        limit = max(1, min(int(kwargs.get("limit") or 10), 100))
        result = self.request(
            "GET", f"/repos/{owner}/{name}/actions/runs",
            params={"branch": kwargs.get("branch"), "per_page": limit,
                    "status": kwargs.get("state")},
        )
        data = result["data"] if isinstance(result["data"], dict) else {}
        return {
            "ok": True,
            "action": "get_workflow_runs",
            "total": data.get("total_count"),
            "runs": [
                {
                    "id": run.get("id"),
                    "name": run.get("name"),
                    "status": run.get("status"),
                    "conclusion": run.get("conclusion"),
                    "head_branch": run.get("head_branch"),
                    "event": run.get("event"),
                    "url": run.get("html_url"),
                }
                for run in (data.get("workflow_runs") or [])[:limit]
            ],
            "rate_limit": result["rate_limit"],
        }

    # ---------------------------------------------------------------- writes
    def _do_create_branch(self, **kwargs: Any) -> Dict[str, Any]:
        owner, name = self.resolve_repo(kwargs.get("repo"))
        self.check_owner(owner, "create_branch")
        branch = str(kwargs.get("branch") or "").strip()
        if not branch:
            raise ToolError("github: create_branch needs 'branch'")
        base = str(kwargs.get("base") or "").strip()
        if not base:
            repo = self.request("GET", f"/repos/{owner}/{name}")
            repo_data = repo["data"] if isinstance(repo["data"], dict) else {}
            base = repo_data.get("default_branch") or "main"
        ref = self.request("GET", f"/repos/{owner}/{name}/git/ref/heads/{base}")
        sha = ((ref["data"] or {}).get("object") or {}).get("sha")
        if not sha:
            raise ToolError(f"github: could not resolve {base!r} to a commit")
        result = self.request(
            "POST", f"/repos/{owner}/{name}/git/refs",
            payload={"ref": f"refs/heads/{branch}", "sha": sha},
        )
        return {
            "ok": True,
            "action": "create_branch",
            "branch": branch,
            "from": base,
            "sha": sha,
            "ref": (result["data"] or {}).get("ref"),
            "rate_limit": result["rate_limit"],
        }

    def _do_upsert_file(self, **kwargs: Any) -> Dict[str, Any]:
        owner, name = self.resolve_repo(kwargs.get("repo"))
        self.check_owner(owner, "upsert_file")
        path = str(kwargs.get("path") or "").strip().lstrip("/")
        if not path:
            raise ToolError("github: upsert_file needs 'path'")
        content = kwargs.get("content")
        if not isinstance(content, str):
            raise ToolError("github: upsert_file needs 'content' as a string")
        message = str(kwargs.get("message") or f"update {path}")
        branch = kwargs.get("branch")

        existing_sha = None
        try:
            current = self.request(
                "GET", f"/repos/{owner}/{name}/contents/{path}",
                params={"ref": branch},
            )
            current_data = current["data"] if isinstance(current["data"], dict) else {}
            existing_sha = current_data.get("sha")
        except ToolError as exc:
            if "404" not in str(exc):
                raise
        payload: Dict[str, Any] = {
            "message": message,
            "content": base64.b64encode(content.encode("utf-8")).decode("ascii"),
        }
        if branch:
            payload["branch"] = branch
        if existing_sha:
            payload["sha"] = existing_sha
        result = self.request(
            "PUT", f"/repos/{owner}/{name}/contents/{path}", payload=payload
        )
        data = result["data"] if isinstance(result["data"], dict) else {}
        content_obj = data.get("content") if isinstance(data.get("content"), dict) else {}
        commit_obj = data.get("commit") if isinstance(data.get("commit"), dict) else {}
        return {
            "ok": True,
            "action": "upsert_file",
            "path": path,
            "created": existing_sha is None,
            "sha": content_obj.get("sha"),
            "commit": commit_obj.get("sha"),
            "bytes": len(content.encode("utf-8")),
            "rate_limit": result["rate_limit"],
        }

    def _do_create_pull_request(self, **kwargs: Any) -> Dict[str, Any]:
        owner, name = self.resolve_repo(kwargs.get("repo"))
        self.check_owner(owner, "create_pull_request")
        title = str(kwargs.get("title") or "").strip()
        head = str(kwargs.get("branch") or "").strip()
        base = str(kwargs.get("base") or "").strip()
        if not title or not head or not base:
            raise ToolError("github: create_pull_request needs 'title', 'branch' and 'base'")
        result = self.request(
            "POST", f"/repos/{owner}/{name}/pulls",
            payload={
                "title": title,
                "head": head,
                "base": base,
                "body": str(kwargs.get("body") or ""),
            },
        )
        data = result["data"] if isinstance(result["data"], dict) else {}
        return {
            "ok": True,
            "action": "create_pull_request",
            "number": data.get("number"),
            "url": data.get("html_url"),
            "state": data.get("state"),
            "rate_limit": result["rate_limit"],
        }

    def _do_merge_pull_request(self, **kwargs: Any) -> Dict[str, Any]:
        owner, name = self.resolve_repo(kwargs.get("repo"))
        self.check_owner(owner, "merge_pull_request")
        number = kwargs.get("number")
        if not number:
            raise ToolError("github: merge_pull_request needs 'number'")
        method = str(kwargs.get("merge_method") or "merge").lower()
        if method not in ("merge", "squash", "rebase"):
            raise ToolError("github: merge_method must be merge, squash or rebase")
        result = self.request(
            "PUT", f"/repos/{owner}/{name}/pulls/{int(number)}/merge",
            payload={"merge_method": method},
        )
        data = result["data"] if isinstance(result["data"], dict) else {}
        return {
            "ok": bool(data.get("merged")),
            "action": "merge_pull_request",
            "number": int(number),
            "merged": data.get("merged"),
            "sha": data.get("sha"),
            "message": data.get("message"),
            "rate_limit": result["rate_limit"],
        }

    def _comment(self, owner: str, name: str, number: Any, body: Any, action: str) -> Dict[str, Any]:
        self.check_owner(owner, action)
        text = str(body or "").strip()
        if not text:
            raise ToolError(f"github: {action} needs 'body'")
        if not number:
            raise ToolError(f"github: {action} needs 'number'")
        result = self.request(
            "POST", f"/repos/{owner}/{name}/issues/{int(number)}/comments",
            payload={"body": text},
        )
        data = result["data"] if isinstance(result["data"], dict) else {}
        return {
            "ok": True,
            "action": action,
            "number": int(number),
            "comment_id": data.get("id"),
            "url": data.get("html_url"),
            "rate_limit": result["rate_limit"],
        }

    def _do_comment_pr(self, **kwargs: Any) -> Dict[str, Any]:
        owner, name = self.resolve_repo(kwargs.get("repo"))
        return self._comment(owner, name, kwargs.get("number"), kwargs.get("body"), "comment_pr")

    def _do_comment_issue(self, **kwargs: Any) -> Dict[str, Any]:
        owner, name = self.resolve_repo(kwargs.get("repo"))
        return self._comment(
            owner, name, kwargs.get("number"), kwargs.get("body"), "comment_issue"
        )

    def _do_create_issue(self, **kwargs: Any) -> Dict[str, Any]:
        owner, name = self.resolve_repo(kwargs.get("repo"))
        self.check_owner(owner, "create_issue")
        title = str(kwargs.get("title") or "").strip()
        if not title:
            raise ToolError("github: create_issue needs 'title'")
        labels = kwargs.get("labels") or []
        result = self.request(
            "POST", f"/repos/{owner}/{name}/issues",
            payload={
                "title": title,
                "body": str(kwargs.get("body") or ""),
                "labels": [str(label) for label in labels],
            },
        )
        data = result["data"] if isinstance(result["data"], dict) else {}
        return {
            "ok": True,
            "action": "create_issue",
            "number": data.get("number"),
            "url": data.get("html_url"),
            "rate_limit": result["rate_limit"],
        }

    def _do_trigger_workflow(self, **kwargs: Any) -> Dict[str, Any]:
        owner, name = self.resolve_repo(kwargs.get("repo"))
        self.check_owner(owner, "trigger_workflow")
        workflow = str(kwargs.get("workflow_id") or "").strip()
        ref = str(kwargs.get("branch") or kwargs.get("ref") or "").strip()
        if not workflow or not ref:
            raise ToolError("github: trigger_workflow needs 'workflow_id' and 'branch'")
        inputs = kwargs.get("inputs") or {}
        if not isinstance(inputs, dict):
            raise ToolError("github: 'inputs' must be an object")
        result = self.request(
            "POST",
            f"/repos/{owner}/{name}/actions/workflows/{urllib.parse.quote(workflow)}/dispatches",
            payload={"ref": ref, "inputs": inputs},
        )
        return {
            "ok": result["status"] in (200, 204),
            "action": "trigger_workflow",
            "workflow": workflow,
            "ref": ref,
            "status": result["status"],
            "rate_limit": result["rate_limit"],
        }
