"""The research team: read the web through the operator that already exists.

Nothing here re-implements fetching. The plugin asks the browser adapter it was
given for a page, and reports what the operator said - including whether the walk
it did was complete. ``no_next``, ``next_selector_missing`` and ``next_unusable``
are all *not* completion, and this plugin never turns one of them into ``True``.
"""
from __future__ import annotations

from typing import Any, Dict

from core.agents.contract import AgentResult, SubAgentManifest

MANIFEST = SubAgentManifest(
    name="research",
    team="research",
    version="1.0.0",
    description="reads pages through the browser operator and reports what it found",
    capabilities=("web_research", "fetch_page"),
    allowed_tools=(),
    allowed_adapters=("browser",),
    allowed_domains=(),
    side_effects="read_only",
    requires_approval=False,
    timeout_s=120.0,
    max_output_bytes=256 * 1024,
    input_schema={
        "type": "object",
        "properties": {"url": {"type": "string"}, "task": {"type": "string"}},
        "required": ["url"],
        "additionalProperties": False,
    },
    output_schema={
        "type": "object",
        "properties": {
            "summary": {"type": "string"},
            "url": {"type": "string"},
            "pagination_status": {"type": "string"},
            "complete": {"type": "boolean"},
            "artifact_path": {"type": "string"},
        },
        "required": ["summary", "url", "pagination_status", "complete"],
        "additionalProperties": False,
    },
)

#: The only statuses that mean the operator proved the walk finished.
PROVEN_COMPLETE = ("completed",)


class ResearchAgent:
    manifest = MANIFEST

    def run(self, context: Any, inputs: Dict[str, Any]) -> AgentResult:
        url = str(inputs["url"])
        domains = tuple(getattr(context, "allowed_domains", ()) or ())
        if domains:
            from urllib.parse import urlparse

            host = (urlparse(url).hostname or "").lower()
            if not any(host == domain.lower() or host.endswith("." + domain.lower())
                       for domain in domains):
                return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                                   status="failed", output={}, untrusted=True,
                                   error=f"{host or url!r} is not one of the domains this "
                                         f"manifest allows: {list(domains)}")
        try:
            browser = context.adapter("browser")
        except Exception as exc:  # noqa: BLE001 - a missing adapter is reported, not raised
            # A dependency that is not there is "unavailable", the same word the
            # other four teams use. Raising here reached the bridge as a failure,
            # which reads as "the research was tried and went wrong".
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="unavailable", output={}, untrusted=True,
                               error=f"no browser adapter here: {exc}")
        try:
            page = browser.fetch(url, workflow_id=str(getattr(context, "workflow_id", "") or ""))
        except Exception as exc:  # noqa: BLE001 - a failed fetch is a result, not a crash
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed", output={}, untrusted=True,
                               error=f"{type(exc).__name__}: {exc}")
        payload = dict(page.get("result") or page or {})
        status = str(payload.get("pagination_status") or "unknown")
        # The operator's own verdict is preferred; when it is absent, the status
        # decides, and no status other than a proven completion may say True.
        complete = bool(payload.get("complete")) and status in PROVEN_COMPLETE
        return AgentResult(
            ok=True, agent=MANIFEST.name, team=MANIFEST.team, status="completed",
            output={
                "summary": str(payload.get("summary") or ""),
                "url": url,
                "pagination_status": status,
                "complete": complete,
                "artifact_path": str(payload.get("artifact_path") or ""),
            },
            untrusted=True,  # everything a web page said
            warnings=[] if complete else [
                f"the walk is not proven complete: pagination_status={status}"],
        )
