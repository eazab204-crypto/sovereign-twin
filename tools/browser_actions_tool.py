"""The browser as a tool the planner can actually drive.

Before this, the planner could reach the browser through one verb: `fetch`, one
page, text only. Everything the operator already does - click, type, press,
select, download, upload, and the approval gate in front of the destructive ones
- existed and was unreachable from a goal. That is the gap this closes.

One browser, one session, shared with the research team: the client underneath
is the same lazy `BrowserTool`, so a goal that reads a page and then fills a form
does not start a second browser.

A critical action (submitting a form, uploading a file, anything that looks
destructive) is refused by the browser's own policy until the owner approves it.
That refusal comes back as a result with the question in it, not as an exception:
the model gets `needs_approval` and the reference, and the action runs on the
retry that carries the token.
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict

from tools.base_tool import BaseTool, ToolError

#: The tool's action names, and the operator action each one runs. The broker
#: matches a pending question by the operator's name, because that is what the
#: policy recorded when it asked. `search` has its own operator action and its
#: own policy action: it is the one that can be free inside a site the owner
#: named, and `type_text` + Enter must stay the gated one.
POLICY_ACTION = {"open": "navigate", "observe": "observe", "read": "observe", "click": "click",
                 "type": "type_text", "press": "press_key", "select": "select_option",
                 "download": "download", "upload": "upload_file", "search": "search"}

#: What a caller may ask the browser to do, and what each one needs.
ACTIONS = ("open", "observe", "read", "click", "type", "press", "select", "download",
           "upload", "search")


class BrowserActionsTool(BaseTool):
    name = "browser"
    description = (
        "Drive a real browser on a real site: open a page, read what it says, click, "
        "type into a field, press a key, choose from a dropdown, search inside "
        "the site, download a file, or upload one. Opening a site, reading it, "
        "following its links and searching with its own search box need no "
        "approval: the request to work in that site is the permission. Anything "
        "that changes something on the site (submitting a form, uploading a "
        "file, pressing a button, logging in, buying, deleting) or that leaves "
        "the site needs the owner's approval first. Downloading needs the file "
        "link itself: open the page first, then pass the link's selector or its "
        "mark id from the observation. A download with neither has nothing to "
        "fetch and fails."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(ACTIONS)},
            "url": {"type": "string"},
            "mark_id": {"type": "integer"},
            "selector": {"type": "string"},
            "text": {"type": "string"},
            "key": {"type": "string"},
            "value": {"type": "string"},
            "label": {"type": "string"},
            "file_path": {"type": "string"},
            "press_enter": {"type": "boolean"},
            "approval_token": {"type": "string"},
            "reference": {"type": "string"},
        },
        "required": ["action"],
        "additionalProperties": False,
    }

    def __init__(self, client: Any, *, text_limit: int = 4000) -> None:
        super().__init__()
        self.client = client
        self.text_limit = int(text_limit)

    def begin_run(self, run_id: str) -> None:
        """Tell the browser a new run started, so the site it is about resets."""
        begin = getattr(self.client, "begin_run", None)
        if callable(begin):
            begin(run_id)

    # ------------------------------------------------------------- execute
    async def execute(self, **kwargs: Any) -> Dict[str, Any]:
        action = str(kwargs.get("action") or "").strip()
        if action not in ACTIONS:
            raise ToolError(f"browser: unknown action {action!r}; choose one of {list(ACTIONS)}")
        token = kwargs.get("approval_token") or None
        reference = str(kwargs.get("reference") or "").strip()
        if token is None:
            # The caller is retrying the question it was handed. The grant lives
            # in the gate, never in the model, and only that question's yes can be
            # spent - observing the page in between must not collect it.
            take = getattr(self.client, "take_approved_token", None)
            if callable(take):
                try:
                    token = take(reference, action=POLICY_ACTION.get(action, action),
                                 path=str(kwargs.get("selector") or ""),
                                 target=str(getattr(self.client, "last_url", "") or ""))
                except Exception:  # noqa: BLE001 - no answer is no token
                    token = None
        try:
            result = await asyncio.to_thread(self._run, action, token, kwargs)
        except Exception as exc:  # noqa: BLE001 - every refusal is a result
            return self._refusal(action, exc)
        return self._shape(action, result)

    # --------------------------------------------------------------- calls
    def _run(self, action: str, token: Any, kwargs: Dict[str, Any]) -> Dict[str, Any]:
        if action == "open":
            url = str(kwargs.get("url") or "").strip()
            if not url:
                raise ToolError("browser: open needs a url")
            self.client.call("navigate", url=url, approval_token=token)
            # Opening a page is how the owner names the site: everything after
            # this is work inside it, until something tries to leave. A client
            # that cannot hold a scope still opens the page; the real one does.
            set_scope = getattr(self.client, "set_scope", None)
            if callable(set_scope):
                set_scope(url)
            return self.client.call("observe", include_screenshot=False)
        if action == "observe":
            return self.client.call("observe", include_screenshot=False)
        if action == "read":
            # What the page actually says, in its own words. `observe` answers with
            # the page's shape - the url, the title, the controls - which is what a
            # click needs and not what "tell me what it says" needs.
            extracted = self.client.call("extract", mode="text") or {}
            text = str(extracted.get("content") or "")
            return {"ok": True, "action": "read", "text": text[: self.text_limit],
                    "url": str(extracted.get("url") or ""),
                    "truncated": len(text) > self.text_limit}
        if action == "search":
            # A search *inside* the site: the site's own box, not a search engine.
            text = str(kwargs.get("text") or "").strip()
            if not text:
                raise ToolError("browser: search needs the text to search for")
            # The site's own box, as its own action: the request to search a site
            # is the permission to search it, and the policy still refuses when
            # the element is not a search box.
            self.client.call("search_site", text=text, selector=kwargs.get("selector"),
                             mark_id=kwargs.get("mark_id"), approval_token=token)
            return self.client.call("observe", include_screenshot=False)
        if action == "type":
            text = str(kwargs.get("text") or "")
            return self.client.call("type_text", text=text, selector=kwargs.get("selector"),
                                    mark_id=kwargs.get("mark_id"),
                                    press_enter=bool(kwargs.get("press_enter")),
                                    approval_token=token)
        if action == "click":
            return self.client.call("click", selector=kwargs.get("selector"),
                                    mark_id=kwargs.get("mark_id"), approval_token=token)
        if action == "press":
            key = str(kwargs.get("key") or "").strip()
            if not key:
                raise ToolError("browser: press needs a key")
            return self.client.call("press_key", key=key, selector=kwargs.get("selector"),
                                    mark_id=kwargs.get("mark_id"), approval_token=token)
        if action == "select":
            return self.client.call("select_option", value=kwargs.get("value"),
                                    label=kwargs.get("label"),
                                    selector=kwargs.get("selector"),
                                    mark_id=kwargs.get("mark_id"), approval_token=token)
        if action == "download":
            return self.client.call("download", selector=kwargs.get("selector"),
                                    mark_id=kwargs.get("mark_id"), approval_token=token)
        if action == "upload":
            path = str(kwargs.get("file_path") or "").strip()
            if not path:
                raise ToolError("browser: upload needs a file_path")
            return self.client.call("upload_file", file_path=path, selector=kwargs.get("selector"),
                                    mark_id=kwargs.get("mark_id"), approval_token=token)
        raise ToolError(f"browser: {action!r} is not an action this tool performs")

    # -------------------------------------------------------------- shapes
    def _shape(self, action: str, result: Any) -> Dict[str, Any]:
        payload = dict(result or {})
        payload.setdefault("ok", True)
        payload["action"] = action
        text = str(payload.get("text") or "")
        if text:
            payload["text"] = text[: self.text_limit]
            payload["truncated"] = len(text) > self.text_limit
        return payload

    def _refusal(self, action: str, exc: BaseException) -> Dict[str, Any]:
        """An approval question, a policy refusal or a dead browser - as a result."""
        name = type(exc).__name__
        challenge = getattr(exc, "challenge", None)
        if name == "ApprovalRequiredError" or challenge:
            broker = getattr(self.client, "broker", None)
            reference = str(getattr(broker, "last_reference", "") or "") if broker else ""
            if reference:
                hint = ("the owner has been asked through the approval channel; run this "
                        "same action again with reference "
                        f"{reference} once they say yes - the approval is spent from the "
                        "gate, so no token is needed here")
            else:
                hint = ("refused: this action needs the owner's approval and no approval "
                        "channel is wired in this process, so it cannot be approved here")
            return {
                "ok": False,
                "action": action,
                "status": "needs_approval",
                "challenge": challenge,
                "reference": reference,
                "asked": bool(reference),
                "note": ("waiting for the owner's approval: run this same action again "
                         "once he says yes" if reference else
                         "this action was refused and cannot be approved in this process"),
                "error": str(exc),
                "hint": hint,
            }
        return {"ok": False, "action": action, "status": "failed",
                "error": f"{name}: {exc}"}
