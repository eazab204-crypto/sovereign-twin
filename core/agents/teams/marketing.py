"""The marketing team: briefs, UTM links, calendars and a copy linter.

No creative generation and no invented performance: a brief is validated and
written down, a UTM link is assembled from the caller's own parts with its other
query parameters preserved, a calendar is checked against its own window and
limits, and the linter only reports what it can point at. The handoff agent turns
a marketing draft into the exact shape the comms plugin accepts, and never calls a
connector itself.
"""
from __future__ import annotations

import json
import re
from datetime import date
from typing import Any, Dict, List, Mapping, Tuple
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from core.agents.contract import AgentResult, ContractError, SubAgentManifest
from core.agents.teams._common import (
    make_operation_resolver,
    parse_decimal,
    parse_iso_date,
    read_capped_utf8,
    write_contained_file,
)
from core.agents.teams.research import _url_allowed

#: Anchored with \A and \Z: with ^ and $, re.match accepts "USD\n", because $ also
#: matches before a trailing newline.
CURRENCY = re.compile(r"\A[A-Z]{3}\Z")
SLUG = re.compile(r"^[a-z0-9_-]+$")
SECRET_PATTERNS = (re.compile(r"sk-[A-Za-z0-9]{8,}"), re.compile(r"ghp_[A-Za-z0-9]{8,}"),
                   re.compile(r"AKIA[0-9A-Z]{12,}"))
#: Documented, deliberately short: phrases that make a claim a lawyer would want
#: to see evidence for. They are warnings, never silent edits.
RISKY_CLAIMS = ("guaranteed profit", "guaranteed returns", "risk-free", "cure",
                "clinically proven", "100% safe", "no risk")
REQUIRED_WHEN_SPONSORED = ("#ad",)

MANIFEST = SubAgentManifest(
    name="marketing",
    team="marketing",
    version="1.0.0",
    description="campaign briefs, UTM links, content calendars and a deterministic copy linter",
    capabilities=("campaign_brief", "utm_build", "content_calendar", "copy_check"),
    allowed_tools=(),
    allowed_adapters=(),
    side_effects="local_write",
    requires_approval=True,
    timeout_s=120.0,
    max_output_bytes=512 * 1024,
    input_schema={
        "type": "object",
        "properties": {
            "action": {"type": "string"},
            "campaign_name": {"type": "string"},
            "objective": {"type": "string"},
            "audience": {"type": "string"},
            "channels": {"type": "array", "items": {"type": "string"}},
            "budget": {"type": "string"},
            "currency": {"type": "string"},
            "start_date": {"type": "string"},
            "end_date": {"type": "string"},
            "cta_url": {"type": "string"},
            "key_messages": {"type": "array", "items": {"type": "string"}},
            "base_url": {"type": "string"},
            "utm_source": {"type": "string"},
            "utm_medium": {"type": "string"},
            "utm_campaign": {"type": "string"},
            "utm_term": {"type": "string"},
            "utm_content": {"type": "string"},
            "entries": {"type": "array", "items": {"type": "object"}},
            "channel_limits": {"type": "object"},
            "copy": {"type": "string"},
            "source_path": {"type": "string"},
            "max_chars": {"type": "integer"},
            "required_terms": {"type": "array", "items": {"type": "string"}},
            "banned_phrases": {"type": "array", "items": {"type": "string"}},
            "sponsored": {"type": "boolean"},
            "output_path": {"type": "string"},
            "overwrite": {"type": "boolean"},
        },
        "required": ["action"],
        "additionalProperties": False,
    },
    output_schema={
        "type": "object",
        "properties": {
            "action": {"type": "string"},
            "brief": {"type": "object"},
            "url": {"type": "string"},
            "entries": {"type": "array", "items": {"type": "object"}},
            "count": {"type": "integer"},
            "warnings": {"type": "array", "items": {"type": "string"}},
            "length": {"type": "integer"},
            "artifact": {"type": "object"},
        },
        "required": ["action"],
        "additionalProperties": False,
    },
)

OPERATION_CAPABILITIES: Dict[str, str] = {
    "campaign_brief": "campaign_brief",
    "utm_build": "utm_build",
    "content_calendar": "content_calendar",
    "copy_check": "copy_check",
}

resolve_marketing_capability = make_operation_resolver(OPERATION_CAPABILITIES,
                                                       field_label="action")


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ContractError(f"{field} has to be a non-empty string")
    return value.strip()


def _strict_url(url: Any, field: str, domains: Tuple[str, ...] = ()) -> str:
    """An http(s) URL with no userinfo, no whitespace and no CRLF, on an allowed host."""
    if not isinstance(url, str) or not url.strip():
        raise ContractError(f"{field} has to be a non-empty string")
    # The raw value, before any stripping: urlsplit removes tabs and newlines
    # silently, so a URL with a line break in it has to be refused here.
    if any(character in url for character in ("\r", "\n", "\t")):
        raise ContractError(f"{field} has a line break or a tab in it")
    text = url.strip()
    if any(character.isspace() for character in text):
        raise ContractError(f"{field} has whitespace in it")
    parts = urlsplit(text)
    if parts.scheme.lower() not in ("http", "https"):
        raise ContractError(f"{field} has to be http or https, not {parts.scheme or 'none'!r}")
    if parts.username or parts.password or "@" in parts.netloc:
        raise ContractError(f"{field} carries userinfo, which a link this plugin builds never does")
    if not (parts.hostname or "").strip():
        raise ContractError(f"{field} has no host")
    if domains and not _url_allowed(text, domains):
        raise ContractError(f"{field} is not on one of the domains this manifest allows: "
                            f"{list(domains)}")
    return text


def _campaign_brief(context: Any, inputs: Mapping[str, Any]) -> Dict[str, Any]:
    name = _text(inputs.get("campaign_name"), "campaign_name")
    objective = _text(inputs.get("objective"), "objective")
    audience = _text(inputs.get("audience"), "audience")
    channels = inputs.get("channels")
    if not isinstance(channels, list) or not channels:
        raise ContractError("channels has to be a non-empty list")
    cleaned: List[str] = []
    for channel in channels:
        value = _text(channel, "channel")
        if value in cleaned:
            raise ContractError(f"channel {value!r} is listed twice")
        cleaned.append(value)
    budget = parse_decimal(inputs.get("budget"), "budget")
    currency = inputs.get("currency")
    if not isinstance(currency, str) or not CURRENCY.match(currency):
        raise ContractError(f"currency has to be three uppercase letters, not {currency!r}")
    start = parse_iso_date(inputs.get("start_date"), "start_date")
    end = parse_iso_date(inputs.get("end_date"), "end_date")
    if end < start:
        raise ContractError(f"end_date {end} is before start_date {start}")
    domains = tuple(getattr(context, "allowed_domains", ()) or ())
    cta = _strict_url(inputs.get("cta_url"), "cta_url", domains)
    messages = inputs.get("key_messages")
    if not isinstance(messages, list) or not messages:
        raise ContractError("key_messages has to be a non-empty list")
    brief = {"campaign_name": name, "objective": objective, "audience": audience,
             "channels": cleaned, "budget": str(budget), "currency": currency,
             "start_date": start.isoformat(), "end_date": end.isoformat(), "cta_url": cta,
             "key_messages": [_text(message, "key_message") for message in messages]}
    result: Dict[str, Any] = {"action": "campaign_brief", "brief": brief}
    output_path = str(inputs.get("output_path") or "")
    if output_path:
        if output_path.lower().endswith(".json"):
            data = json.dumps(brief, indent=2, sort_keys=True).encode("utf-8")
        elif output_path.lower().endswith(".md"):
            lines = [f"# {name}", "", f"- Objective: {objective}", f"- Audience: {audience}",
                     f"- Channels: {', '.join(cleaned)}",
                     f"- Budget: {budget} {currency}",
                     f"- Window: {start} to {end}", f"- CTA: {cta}", "", "## Key messages", ""]
            lines += [f"- {message}" for message in brief["key_messages"]]
            data = ("\n".join(lines) + "\n").encode("utf-8")
        else:
            raise ContractError(f"{output_path!r} has to end with .json or .md")
        result["artifact"] = write_contained_file(
            context, output_path, data, root_label="marketing",
            allowed_extensions=(".json", ".md"),
            overwrite=bool(inputs.get("overwrite", False)))
    return result


def _utm_build(context: Any, inputs: Mapping[str, Any]) -> Dict[str, Any]:
    domains = tuple(getattr(context, "allowed_domains", ()) or ())
    base = _strict_url(inputs.get("base_url"), "base_url", domains)
    params = {"utm_source": _slug(inputs.get("utm_source"), "utm_source"),
              "utm_medium": _slug(inputs.get("utm_medium"), "utm_medium"),
              "utm_campaign": _slug(inputs.get("utm_campaign"), "utm_campaign")}
    for optional in ("utm_term", "utm_content"):
        if inputs.get(optional) is not None:
            params[optional] = _slug(inputs.get(optional), optional)
    parts = urlsplit(base)
    kept = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
            if not key.lower().startswith("utm_")]
    query = urlencode(kept + sorted(params.items()))
    return {"action": "utm_build",
            "url": urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))}


def _slug(value: Any, field: str) -> str:
    text = _text(value, field).lower()
    if not SLUG.match(text):
        raise ContractError(f"{field} has to be lowercase letters, digits, _ or -, not {value!r}")
    return text


def _content_calendar(context: Any, inputs: Mapping[str, Any]) -> Dict[str, Any]:
    start = parse_iso_date(inputs.get("start_date"), "start_date")
    end = parse_iso_date(inputs.get("end_date"), "end_date")
    if end < start:
        raise ContractError(f"end_date {end} is before start_date {start}")
    entries = inputs.get("entries")
    if not isinstance(entries, list) or not entries:
        raise ContractError("entries has to be a non-empty list")
    limits = inputs.get("channel_limits") or {}
    if not isinstance(limits, Mapping):
        raise ContractError("channel_limits has to be an object")
    # Normalised the way a duplicate title already is: "Email" and "email" are the
    # same channel, so two keys that normalise to the same name are a collision
    # rather than two limits on one channel.
    normalised: Dict[str, int] = {}
    for channel, limit in limits.items():
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
            raise ContractError(f"channel_limits[{channel!r}] has to be an integer >= 0")
        key = str(channel).strip().lower()
        if key in normalised:
            raise ContractError(f"channel_limits names {key!r} twice: {sorted(limits)}")
        normalised[key] = limit
    seen = set()
    cleaned: List[Dict[str, Any]] = []
    counts: Dict[str, int] = {}
    for index, entry in enumerate(entries):
        if not isinstance(entry, Mapping):
            raise ContractError(f"entry {index} is not an object")
        when = parse_iso_date(entry.get("date"), f"entries[{index}].date")
        if when < start or when > end:
            raise ContractError(f"entry {index} is dated {when}, outside {start}..{end}")
        channel = _text(entry.get("channel"), f"entries[{index}].channel")
        title = _text(entry.get("title"), f"entries[{index}].title")
        copy = _text(entry.get("copy"), f"entries[{index}].copy")
        key = (when, channel, title.lower())
        if key in seen:
            raise ContractError(f"entry {index} repeats {title!r} on {channel} on {when}")
        seen.add(key)
        # Counted under the normalised name: a limit on "Email" that ignores an
        # entry posted to "EMAIL" is not a limit.
        counted = channel.lower()
        counts[counted] = counts.get(counted, 0) + 1
        cap = normalised.get(counted)
        if cap is not None and counts[counted] > cap:
            raise ContractError(f"channel {channel!r} is over its limit of {cap}")
        item: Dict[str, Any] = {"date": when.isoformat(), "channel": channel, "title": title,
                                "copy": copy}
        if entry.get("asset_path") is not None:
            asset = context.path(str(entry["asset_path"]), root="marketing")
            if not asset.is_file():
                raise ContractError(f"entries[{index}].asset_path is not a file in marketing_root")
            item["asset_path"] = str(entry["asset_path"])
        cleaned.append(item)
    cleaned.sort(key=lambda item: (item["date"], item["channel"], item["title"]))
    return {"action": "content_calendar", "entries": cleaned, "count": len(cleaned)}


def _copy_check(context: Any, inputs: Mapping[str, Any]) -> Dict[str, Any]:
    text = inputs.get("copy")
    untrusted = False
    if text is None:
        path = str(inputs.get("source_path") or "")
        if not path:
            raise ContractError("copy_check needs copy or a source_path")
        text, truncated = read_capped_utf8(context.path(path, root="marketing"))
        if truncated:
            raise ContractError(f"{path} exceeds the read cap; a clean lint over half a file "
                                "is not a clean lint")
        untrusted = True
    if not isinstance(text, str):
        raise ContractError("copy has to be a string")
    warnings: List[str] = []
    max_chars = inputs.get("max_chars")
    if max_chars is not None:
        if isinstance(max_chars, bool) or not isinstance(max_chars, int) or max_chars < 0:
            raise ContractError(f"max_chars has to be an integer >= 0, not {max_chars!r}")
        if len(text) > max_chars:
            warnings.append(f"copy is {len(text)} characters, over the {max_chars} limit")
    terms = [str(term) for term in list(inputs.get("required_terms") or [])]
    if inputs.get("sponsored"):
        # A sponsored post needs its disclosure whatever else the caller asked
        # for: a custom term list used to switch the #ad check off entirely.
        for required in REQUIRED_WHEN_SPONSORED:
            if required not in terms:
                terms.append(required)
    for term in terms:
        if str(term) not in text:
            warnings.append(f"required term {term!r} is missing")
    for phrase in list(inputs.get("banned_phrases") or []):
        if str(phrase).lower() in text.lower():
            warnings.append(f"banned phrase {phrase!r} is present")
    lowered = text.lower()
    for phrase in RISKY_CLAIMS:
        if phrase in lowered:
            warnings.append(f"risky claim {phrase!r} needs evidence before it ships")
    for pattern in SECRET_PATTERNS:
        if pattern.search(text):
            warnings.append(f"a value shaped like a credential ({pattern.pattern}) is in the copy")
    return {"action": "copy_check", "warnings": warnings, "length": len(text),
            "untrusted": untrusted}


class MarketingAgent:
    manifest = MANIFEST

    def run(self, context: Any, inputs: Dict[str, Any]) -> AgentResult:
        action = str(inputs.get("action") or "")
        try:
            resolve_marketing_capability(
                action, requested=getattr(context, "capability", "") or None,
                allowed=context.manifest.capabilities)
            if action == "campaign_brief":
                output = _campaign_brief(context, inputs)
            elif action == "utm_build":
                output = _utm_build(context, inputs)
            elif action == "content_calendar":
                output = _content_calendar(context, inputs)
            else:
                output = _copy_check(context, inputs)
        except ContractError as exc:
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed", output={"action": action}, error=str(exc))
        except Exception as exc:  # noqa: BLE001 - a missing root is a result
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="unavailable", output={"action": action},
                               error=f"{type(exc).__name__}: {exc}")
        output.setdefault("action", action)
        return AgentResult(ok=True, agent=MANIFEST.name, team=MANIFEST.team,
                           status="completed", output=output,
                           untrusted=bool(output.pop("untrusted", False)))


HANDOFF = SubAgentManifest(
    name="marketing_handoff",
    team="marketing",
    version="1.0.0",
    description="turns a marketing draft into the exact shape the comms plugin accepts",
    capabilities=("marketing_handoff",),
    allowed_tools=(),
    allowed_adapters=(),
    side_effects="local_write",
    requires_approval=True,
    timeout_s=120.0,
    max_output_bytes=256 * 1024,
    input_schema={
        "type": "object",
        "properties": {
            "operation": {"type": "string",
                          "enum": ["create_draft", "send_email", "post_github", "send_telegram"]},
            "target": {"type": "string"},
            "payload": {"type": "object"},
            "body_path": {"type": "string"},
        },
        "required": ["operation", "target"],
        "additionalProperties": False,
    },
    output_schema={
        "type": "object",
        "properties": {
            "operation": {"type": "string",
                          "enum": ["create_draft", "send_email", "post_github", "send_telegram"]},
            "target": {"type": "string"},
            "payload": {"type": "object"},
        },
        "required": ["operation", "target", "payload"],
        "additionalProperties": False,
    },
)

#: What the comms plugin needs in a payload for each operation it can be handed.
HANDOFF_REQUIRED = {"post_github": ("path",), "send_email": ("raw",),
                    "create_draft": ("raw",), "send_telegram": ("text",)}


class MarketingHandoffAgent:
    manifest = HANDOFF

    def run(self, context: Any, inputs: Dict[str, Any]) -> AgentResult:
        from core.agents.teams.comms import resolve_comms_capability

        operation = str(inputs.get("operation") or "")
        target = str(inputs.get("target") or "").strip()
        # A copy: the caller's payload is never mutated by a handoff.
        payload = dict(inputs.get("payload") or {})
        untrusted = False
        try:
            # The manifest's own enum, checked here as well as at build time: an
            # operation this handoff does not forward is refused rather than looked
            # up, so a caller cannot reach a comms operation the schema never named.
            declared = tuple(HANDOFF.input_schema["properties"]["operation"]["enum"])
            if operation not in declared:
                raise ContractError(
                    f"{operation!r} is not an operation this handoff forwards; it forwards "
                    + ", ".join(declared))
            resolve_comms_capability(operation)
            if not target:
                raise ContractError("the handoff needs a target")
            if inputs.get("body_path") is not None:
                body, truncated = read_capped_utf8(context.path(str(inputs["body_path"]),
                                                                root="marketing"))
                if truncated:
                    raise ContractError(
                        f"{inputs['body_path']!r} exceeds the read cap; refusing to forward "
                        "half a body to comms")
                if operation in ("send_email", "create_draft"):
                    if "raw" in payload:
                        raise ContractError("body_path and payload['raw'] cannot both be given")
                    payload["raw"] = body
                elif operation == "send_telegram":
                    if "text" in payload:
                        raise ContractError("body_path and payload['text'] cannot both be given")
                    payload["text"] = body
                else:
                    # comms' github call hands payload["payload"] straight to the
                    # adapter as the request body, so the body goes there. Putting it
                    # in payload["text"] looked right and was silently ignored.
                    inner = payload.get("payload", {})
                    if not isinstance(inner, Mapping):
                        raise ContractError("payload['payload'] has to be an object for a "
                                            "GitHub write")
                    inner = dict(inner)
                    if "body" in inner:
                        raise ContractError("body_path and payload['payload']['body'] cannot "
                                            "both be given")
                    inner["body"] = body
                    payload["payload"] = inner
                untrusted = True
            for field in HANDOFF_REQUIRED[operation]:
                if not str(payload.get(field) or "").strip():
                    raise ContractError(f"{operation!r} needs payload[{field!r}]")
        # PermissionDenied is a ContractError, so one clause covers both.
        except ContractError as exc:
            return AgentResult(ok=False, agent=HANDOFF.name, team=HANDOFF.team,
                               status="failed", output={}, error=str(exc))
        except Exception as exc:  # noqa: BLE001 - a missing root is a result
            return AgentResult(ok=False, agent=HANDOFF.name, team=HANDOFF.team,
                               status="unavailable", output={},
                               error=f"{type(exc).__name__}: {exc}")
        return AgentResult(ok=True, agent=HANDOFF.name, team=HANDOFF.team, status="completed",
                           output={"operation": operation, "target": target, "payload": payload},
                           untrusted=untrusted)
