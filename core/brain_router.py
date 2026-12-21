"""One brain, many providers.

``BrainRouter`` speaks directly to Gemini, Groq, OpenRouter and any local
OpenAI-compatible server (Ollama / llama.cpp) over plain ``httpx``. No SDK, no
framework. It exposes:

* ``complete`` / ``acomplete``      raw text, with the automatic fallback chain.
* ``plan_tool_call`` / ``aplan_tool_call``  structured JSON tool calling.
* ``repair_code`` / ``arepair_code``        the self-correction prompt.
* ``decide_skill_promotion``        ask whether a working script is worth keeping.

The chain is the point: if the primary provider answers 429, times out or
returns garbage, the router moves to the next configured provider instead of
failing the task.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

import httpx

from config.settings import Settings
from core.secrets import SecretRedactor

GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models"
GROQ_ENDPOINT = "https://api.groq.com/openai/v1/chat/completions"
OPENROUTER_ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"

#: HTTP statuses that mean "this provider cannot serve right now, move on".
FALLBACK_STATUS_CODES = frozenset({408, 409, 425, 429, 500, 502, 503, 504, 529})

#: Creativity dial. ``creative`` is for brainstorming, design and analogies;
#: ``precise`` is for code, tool calls and anything that must be reproducible.
MODE_TEMPERATURES = {"creative": 0.85, "balanced": 0.4, "precise": 0.15}

#: The model's own misfire, not a bad request: Groq answers ``400 tool_use_failed``
#: ("Tool choice is none, but model called a tool") when a model emits a native
#: tool call although no tools were offered. Asking the same provider again is
#: what fixes it; moving down the chain only reaches a model that is not there.
MISFIRE_MARKERS = ("tool_use_failed", "tool choice is none", "failed_generation")


class BrainError(RuntimeError):
    """Base class for routing failures."""


class NoProviderConfigured(BrainError):
    """No API key and no local server: there is nothing to talk to."""


def _model_misfired(exc: BaseException) -> bool:
    """True when the failure is the model's own bad output, worth one more ask."""
    text = str(exc).lower()
    return any(marker in text for marker in MISFIRE_MARKERS)


def _ran_out_of_thinking_room(exc: BaseException) -> bool:
    """True when the model reasoned until the token budget ran out."""
    return "spent its budget reasoning" in str(exc)


class ModelNotFound(BrainError):
    """A provider answered 404: the configured model name does not exist."""


class AllProvidersFailed(BrainError):
    """Every provider in the chain failed; ``errors`` says how each one did."""

    def __init__(self, message: str, errors: Optional[List[str]] = None) -> None:
        super().__init__(message)
        self.errors = list(errors or [])


# --------------------------------------------------------------------------
# JSON extraction: models love to wrap JSON in prose and markdown fences.
# --------------------------------------------------------------------------
_FENCE_RE = re.compile(r"```(?:json|JSON|python|py)?\s*\n?(.*?)```", re.DOTALL)


def strip_code_fences(text: str) -> str:
    """Return the first fenced block if there is one, else the whole text."""
    if not text:
        return ""
    match = _FENCE_RE.search(text)
    if match:
        return match.group(1).strip()
    return text.strip()


def _balanced_slice(text: str, start: int) -> Optional[str]:
    """From ``start`` (a brace or bracket), return the balanced JSON slice."""
    opening = text[start]
    closing = "}" if opening == "{" else "]"
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == opening:
            depth += 1
        elif char == closing:
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    return None


def extract_json(text: str) -> Any:
    """Extract the first JSON value from arbitrary model output.

    Handles bare JSON, fenced JSON, JSON embedded in prose, and single-quoted
    near-JSON. Raises ``ValueError`` when nothing parseable is found.
    """
    if text is None:
        raise ValueError("extract_json: nothing to parse")
    candidates: List[str] = []

    raw = str(text).strip()
    if raw:
        candidates.append(raw)

    for match in _FENCE_RE.finditer(raw):
        candidates.append(match.group(1).strip())

    for candidate in list(candidates):
        for index, char in enumerate(candidate):
            if char in "{[":
                slice_ = _balanced_slice(candidate, index)
                if slice_:
                    candidates.append(slice_)
                break

    seen = set()
    for candidate in candidates:
        if not candidate or candidate in seen:
            continue
        seen.add(candidate)
        for attempt in (candidate, candidate.rstrip(".;,")):
            try:
                return json.loads(attempt)
            except (TypeError, ValueError):
                pass
        # Last resort: Python literal (single quotes, True/False/None).
        try:
            import ast

            return ast.literal_eval(candidate)
        except (SyntaxError, ValueError):
            continue

    raise ValueError("extract_json: no JSON value found in the model output")


# --------------------------------------------------------------------------
# Provider description
# --------------------------------------------------------------------------
@dataclass
class ProviderSpec:
    """One provider endpoint the router can call."""

    name: str
    kind: str  # "gemini" | "openai"  (OpenAI-compatible covers groq/openrouter/local)
    model: str
    api_key: str = ""
    base_url: str = ""
    extra_headers: Dict[str, str] = field(default_factory=dict)

    def label(self) -> str:
        return f"{self.name}:{self.model}"


PLANNING_SYSTEM_PROMPT = """You are the planning core of sovereign-twin, an autonomous agent.
You decide, one step at a time, whether to call a tool or to answer.

Reply with exactly one JSON object and nothing else.

To call a tool:
{"type": "tool_call", "thought": "<one short line>", "tool": "<tool name>", "arguments": {<json>}}

To answer:
{"type": "final", "thought": "<one short line>", "content": "<the answer for the owner>"}

Rules:
- Use the code_sandbox tool for anything that needs computing, files or verification.
- Write complete, runnable Python; print the result you want to see.
- Never invent tool output. Answer with what the report found, and say what is missing.
"""


class BrainRouter:
    """Multi-provider LLM router with automatic fallback and JSON tool calling."""

    def __init__(
        self,
        settings: Settings,
        providers: Optional[Iterable[ProviderSpec]] = None,
        redactor: Optional[SecretRedactor] = None,
        tier_models: Optional[Dict[str, str]] = None,
    ) -> None:
        self.settings = settings
        #: Every outbound payload passes through this before it leaves the
        #: process, so a credential in a prompt or an observation cannot reach a
        #: provider, a log or a transcript.
        self.redactor = redactor
        self.providers: List[ProviderSpec] = (
            list(providers) if providers is not None else self._build_providers()
        )
        #: Which model answers which tier, e.g. {"light": "gemini-flash", "deep":
        #: "gemini-pro"}. A tier with no model here falls back to the chain order,
        #: so a machine with one model still works and simply does not tier.
        #: A machine that configures no tier models explicitly still gets tiers if
        #: its settings name the two models, which is what the CLI passes through.
        self.tier_models: Dict[str, str] = dict(tier_models or {})
        if not self.tier_models and settings is not None:
            light = str(getattr(settings, "gemini_light_model", "") or "")
            deep = str(getattr(settings, "gemini_deep_model", "") or "")
            self.tier_models = {name: model for name, model in
                                (("light", light), ("standard", light), ("deep", deep))
                                if model}
        # A tier names a model, and a model the chain does not carry cannot be
        # asked. Each tier model is added as a spec of the same kind and key as the
        # first provider, so "deep" really is a different model rather than a
        # different budget for the same one.
        #: The tier's own spec, kept beside the chain rather than appended to it:
        #: `providers` is the configured fallback chain and a pinned test asserts
        #: exactly that list, so adding to it would silently change what the chain
        #: means. A tier model the chain does not carry gets a spec of the same kind
        #: and key as the first provider.
        self.tier_specs: Dict[str, ProviderSpec] = {}
        if self.tier_models and self.providers:
            template = self.providers[0]
            known = {spec.model for spec in self.providers}
            for model in dict.fromkeys(self.tier_models.values()):
                if model and model not in known:
                    self.tier_specs[model] = ProviderSpec(
                        name=template.name, kind=template.kind, model=model,
                        api_key=template.api_key, base_url=template.base_url,
                        extra_headers=dict(template.extra_headers))
        self.last_errors: List[str] = []
        self.last_provider: Optional[str] = None

    # ------------------------------------------------------------ providers
    def order_for_tier(self, tier: Optional[str]) -> List[ProviderSpec]:
        """The providers to try for a tier, the tier's model first.

        Nothing is removed: a tier whose model fails or is not configured falls
        through to the rest of the chain, because a smaller answer is better than
        no answer. What the tier buys is *which* model is asked first.
        """
        wanted = self.tier_models.get(str(tier or ""))
        if not wanted:
            return list(self.providers)
        preferred = [spec for spec in self.providers if spec.model == wanted]
        if not preferred and wanted in self.tier_specs:
            preferred = [self.tier_specs[wanted]]
        rest = [spec for spec in self.providers if spec.model != wanted]
        return preferred + rest

    def _build_providers(self) -> List[ProviderSpec]:
        specs: List[ProviderSpec] = []
        for name in self.settings.provider_chain():
            if name == "gemini":
                specs.append(
                    ProviderSpec(
                        name="gemini",
                        kind="gemini",
                        model=self.settings.gemini_model,
                        api_key=self.settings.gemini_api_key,
                    )
                )
            elif name == "groq":
                specs.append(
                    ProviderSpec(
                        name="groq",
                        kind="openai",
                        model=self.settings.groq_model,
                        api_key=self.settings.groq_api_key,
                        base_url=GROQ_ENDPOINT,
                    )
                )
            elif name == "openrouter":
                specs.append(
                    ProviderSpec(
                        name="openrouter",
                        kind="openai",
                        model=self.settings.openrouter_model,
                        api_key=self.settings.openrouter_api_key,
                        base_url=OPENROUTER_ENDPOINT,
                        extra_headers={
                            "HTTP-Referer": "https://github.com/eazab204-crypto/sovereign-twin",
                            "X-Title": "sovereign-twin",
                        },
                    )
                )
            elif name == "local":
                base = (self.settings.local_llm_url or "").rstrip("/")
                if base and not base.endswith("/chat/completions"):
                    base = base + ("/chat/completions" if base.endswith("/v1") else "/v1/chat/completions")
                specs.append(
                    ProviderSpec(
                        name="local",
                        kind="openai",
                        model=self.settings.local_llm_model,
                        api_key="",
                        base_url=base,
                    )
                )
        return specs

    @property
    def available_providers(self) -> List[str]:
        return [spec.label() for spec in self.providers]

    def require_provider(self) -> None:
        if not self.providers:
            raise NoProviderConfigured(
                "No brain configured. Set one of GEMINI_API_KEY, GROQ_API_KEY, "
                "OPENROUTER_API_KEY, or point LOCAL_LLM_URL at a running Ollama/"
                "llama.cpp server in .env."
            )

    # ------------------------------------------------------------- payloads
    def _build_messages(
        self,
        prompt: str,
        system: Optional[str] = None,
        history: Optional[Iterable[Dict[str, str]]] = None,
    ) -> List[Dict[str, str]]:
        messages: List[Dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        for turn in history or []:
            role = str(turn.get("role") or "user")
            if role not in ("user", "assistant", "system"):
                role = "user"
            messages.append({"role": role, "content": str(turn.get("content") or "")})
        messages.append({"role": "user", "content": prompt})
        if self.redactor is not None:
            messages = self.redactor.redact_obj(messages)
        return messages

    @staticmethod
    def _gemini_payload(
        spec: ProviderSpec,
        messages: List[Dict[str, str]],
        temperature: float,
        max_output_tokens: int,
    ) -> Dict[str, Any]:
        system_parts = [m["content"] for m in messages if m["role"] == "system"]
        contents: List[Dict[str, Any]] = []
        for message in messages:
            if message["role"] == "system":
                continue
            role = "model" if message["role"] == "assistant" else "user"
            contents.append({"role": role, "parts": [{"text": message["content"]}]})
        payload: Dict[str, Any] = {
            "contents": contents,
            "generationConfig": {
                "temperature": float(temperature),
                "maxOutputTokens": int(max_output_tokens),
            },
        }
        if system_parts:
            payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
        return payload

    @staticmethod
    def _gemini_url(spec: ProviderSpec) -> str:
        return f"{GEMINI_ENDPOINT}/{spec.model}:generateContent"

    @staticmethod
    def _openai_payload(
        spec: ProviderSpec,
        messages: List[Dict[str, str]],
        temperature: float,
        max_output_tokens: int,
    ) -> Dict[str, Any]:
        return {
            "model": spec.model,
            "messages": messages,
            "temperature": float(temperature),
            "max_tokens": int(max_output_tokens),
        }

    @staticmethod
    def _headers(spec: ProviderSpec) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if spec.kind == "gemini":
            if spec.api_key:
                headers["x-goog-api-key"] = spec.api_key
        elif spec.api_key:
            headers["Authorization"] = f"Bearer {spec.api_key}"
        headers.update(spec.extra_headers)
        return headers

    @staticmethod
    def _parse_gemini(data: Dict[str, Any]) -> str:
        candidates = data.get("candidates") or []
        if not candidates:
            feedback = data.get("promptFeedback") or {}
            reason = feedback.get("blockReason") or "no candidates returned"
            raise BrainError(f"gemini returned nothing usable ({reason})")
        parts = ((candidates[0] or {}).get("content") or {}).get("parts") or []
        text = "".join(part.get("text", "") for part in parts if isinstance(part, dict))
        if not text.strip():
            finish = (candidates[0] or {}).get("finishReason") or "empty"
            raise BrainError(f"gemini returned empty text (finishReason={finish})")
        return text

    @staticmethod
    def _parse_openai(data: Dict[str, Any]) -> str:
        choices = data.get("choices") or []
        if not choices:
            raise BrainError("provider returned no choices")
        choice = choices[0] or {}
        message = choice.get("message") or {}
        text = message.get("content")
        if isinstance(text, list):  # some gateways return content parts
            text = "".join(
                part.get("text", "") for part in text if isinstance(part, dict)
            )
        if not text or not str(text).strip():
            # A reasoning model (gpt-oss on Groq) spends the same token budget on
            # its thinking. When the budget runs out the content is empty and the
            # reasoning is all that came back: the answer needs a bigger budget,
            # not a different provider.
            if str(message.get("reasoning") or "").strip() or choice.get("finish_reason") == "length":
                raise BrainError(
                    "provider returned empty content: the model spent its budget "
                    f"reasoning (finish_reason={choice.get('finish_reason')})"
                )
            raise BrainError("provider returned empty content")
        return str(text)

    # ---------------------------------------------------------- transport
    def _post_sync(
        self,
        spec: ProviderSpec,
        messages: List[Dict[str, str]],
        temperature: float,
        max_output_tokens: int,
    ) -> str:
        timeout = httpx.Timeout(self.settings.request_timeout)
        with httpx.Client(timeout=timeout) as client:
            if spec.kind == "gemini":
                response = client.post(
                    self._gemini_url(spec),
                    headers=self._headers(spec),
                    json=self._gemini_payload(spec, messages, temperature, max_output_tokens),
                )
            else:
                if not spec.base_url:
                    raise BrainError(f"{spec.name}: no base_url configured")
                response = client.post(
                    spec.base_url,
                    headers=self._headers(spec),
                    json=self._openai_payload(spec, messages, temperature, max_output_tokens),
                )
        if response.status_code >= 400:
            body = response.text[:400].replace("\n", " ")
            if response.status_code == 404:
                raise ModelNotFound(
                    f"{spec.name} has no model {spec.model!r} (HTTP 404): {body}")
            raise BrainError(f"HTTP {response.status_code}: {body}")
        data = response.json()
        return self._parse_gemini(data) if spec.kind == "gemini" else self._parse_openai(data)

    async def _post_async(
        self,
        spec: ProviderSpec,
        messages: List[Dict[str, str]],
        temperature: float,
        max_output_tokens: int,
    ) -> str:
        timeout = httpx.Timeout(self.settings.request_timeout)
        async with httpx.AsyncClient(timeout=timeout) as client:
            if spec.kind == "gemini":
                response = await client.post(
                    self._gemini_url(spec),
                    headers=self._headers(spec),
                    json=self._gemini_payload(spec, messages, temperature, max_output_tokens),
                )
            else:
                if not spec.base_url:
                    raise BrainError(f"{spec.name}: no base_url configured")
                response = await client.post(
                    spec.base_url,
                    headers=self._headers(spec),
                    json=self._openai_payload(spec, messages, temperature, max_output_tokens),
                )
        if response.status_code >= 400:
            body = response.text[:400].replace("\n", " ")
            if response.status_code == 404:
                raise ModelNotFound(
                    f"{spec.name} has no model {spec.model!r} (HTTP 404): {body}")
            raise BrainError(f"HTTP {response.status_code}: {body}")
        data = response.json()
        return self._parse_gemini(data) if spec.kind == "gemini" else self._parse_openai(data)

    @staticmethod
    def _raise_if_every_model_is_dead(dead: List[str], errors: List[str]) -> None:
        """A dead model name on a fresh clone must shout, not look like an outage."""
        if dead and len(dead) == len(errors):
            raise ModelNotFound(
                "no configured model name exists any more - fix the model name in "
                "settings (.env: GROQ_MODEL / GEMINI_MODEL / OPENROUTER_MODEL):\n"
                + "\n".join(errors)
            )

    def _misfire_attempts(self) -> int:
        """One ask, plus the retries a model's own bad output earns."""
        return 1 + max(0, int(getattr(self.settings, "model_misfire_retries", 2)))

    @staticmethod
    def _describe(exc: Exception) -> str:
        if isinstance(exc, httpx.TimeoutException):
            return "timeout"
        if isinstance(exc, httpx.HTTPError):
            return f"transport error: {exc}"
        return f"{type(exc).__name__}: {exc}"

    # ------------------------------------------------------------- modes
    @staticmethod
    def resolve_temperature(mode: Optional[str], temperature: float) -> float:
        """Translate a mode name into a temperature, or keep the explicit one."""
        if mode is None:
            return float(temperature)
        key = str(mode).strip().lower()
        if key not in MODE_TEMPERATURES:
            raise ValueError(
                f"unknown mode {mode!r}; use one of {', '.join(sorted(MODE_TEMPERATURES))}"
            )
        return MODE_TEMPERATURES[key]

    # ------------------------------------------------------------ fallback
    def complete(
        self,
        prompt: str,
        system: Optional[str] = None,
        history: Optional[Iterable[Dict[str, str]]] = None,
        temperature: float = 0.2,
        max_output_tokens: int = 2048,
        mode: Optional[str] = None,
        tier: Optional[str] = None,
    ) -> str:
        """Synchronous completion, walking the fallback chain."""
        temperature = self.resolve_temperature(mode, temperature)
        self.require_provider()
        messages = self._build_messages(prompt, system, history)
        errors: List[str] = []
        dead: List[str] = []
        for spec in self.order_for_tier(tier):
            budget = int(max_output_tokens)
            for attempt in range(self._misfire_attempts()):
                try:
                    text = self._post_sync(spec, messages, temperature, budget)
                    self.last_provider = spec.label()
                    self.last_errors = errors
                    return text
                except Exception as exc:  # noqa: BLE001 - any failure means "try next"
                    if _ran_out_of_thinking_room(exc) and budget < 8192:
                        budget = min(8192, budget * 2)
                        continue
                    if _model_misfired(exc) and attempt + 1 < self._misfire_attempts():
                        continue
                    errors.append(f"{spec.label()} -> {self._describe(exc)}")
                    if isinstance(exc, ModelNotFound):
                        dead.append(spec.label())
                    break
        self.last_errors = errors
        self._raise_if_every_model_is_dead(dead, errors)
        raise AllProvidersFailed(
            "every provider in the chain failed:\n" + "\n".join(errors), errors
        )

    async def acomplete(
        self,
        prompt: str,
        system: Optional[str] = None,
        history: Optional[Iterable[Dict[str, str]]] = None,
        temperature: float = 0.2,
        max_output_tokens: int = 2048,
        mode: Optional[str] = None,
        tier: Optional[str] = None,
    ) -> str:
        """Asynchronous completion, walking the chain from the tier's model."""
        temperature = self.resolve_temperature(mode, temperature)
        self.require_provider()
        messages = self._build_messages(prompt, system, history)
        errors: List[str] = []
        dead: List[str] = []
        for spec in self.order_for_tier(tier):
            budget = int(max_output_tokens)
            for attempt in range(self._misfire_attempts()):
                try:
                    text = await self._post_async(spec, messages, temperature, budget)
                    self.last_provider = spec.label()
                    self.last_errors = errors
                    return text
                except Exception as exc:  # noqa: BLE001 - any failure means "try next"
                    if _ran_out_of_thinking_room(exc) and budget < 8192:
                        budget = min(8192, budget * 2)
                        continue
                    if _model_misfired(exc) and attempt + 1 < self._misfire_attempts():
                        continue
                    errors.append(f"{spec.label()} -> {self._describe(exc)}")
                    if isinstance(exc, ModelNotFound):
                        dead.append(spec.label())
                    break
        self.last_errors = errors
        self._raise_if_every_model_is_dead(dead, errors)
        raise AllProvidersFailed(
            "every provider in the chain failed:\n" + "\n".join(errors), errors
        )

    # ------------------------------------------------------- tool calling
    def _tool_menu(self, tools: Iterable[Dict[str, Any]]) -> str:
        rendered: List[str] = []
        for tool in tools or []:
            rendered.append(json.dumps(tool, ensure_ascii=False, sort_keys=False))
        return "\n".join(rendered) if rendered else "(no tools registered)"

    @staticmethod
    def _normalise_decision(parsed: Any) -> Dict[str, Any]:
        if not isinstance(parsed, dict):
            return {"type": "final", "content": str(parsed)}
        kind = str(parsed.get("type") or "").lower()
        tool = parsed.get("tool") or parsed.get("tool_name") or parsed.get("action")
        arguments = parsed.get("arguments")
        if arguments is None:
            arguments = parsed.get("args") or parsed.get("parameters") or {}
        if kind in ("tool_call", "tool", "call", "action") or (tool and not parsed.get("content")):
            if not tool:
                return {"type": "final", "content": json.dumps(parsed, ensure_ascii=False)}
            if isinstance(arguments, str):
                try:
                    arguments = extract_json(arguments)
                except ValueError:
                    arguments = {}
            if not isinstance(arguments, dict):
                arguments = {}
            return {
                "type": "tool_call",
                "tool": str(tool),
                "arguments": arguments,
                "thought": str(parsed.get("thought") or ""),
            }
        content = parsed.get("content")
        if content is None:
            content = parsed.get("answer") or parsed.get("final") or json.dumps(
                parsed, ensure_ascii=False
            )
        return {
            "type": "final",
            "content": str(content),
            "thought": str(parsed.get("thought") or ""),
        }

    def _planning_prompt(
        self,
        goal: str,
        context: str,
        tools: Iterable[Dict[str, Any]],
        observations: Optional[Iterable[str]] = None,
    ) -> str:
        blocks = [f"GOAL:\n{goal}"]
        if context:
            blocks.append(f"MEMORY:\n{context}")
        blocks.append(f"AVAILABLE TOOLS:\n{self._tool_menu(tools)}")
        seen = [obs for obs in (observations or []) if obs]
        if seen:
            blocks.append("WHAT HAS HAPPENED SO FAR:\n" + "\n".join(f"- {o}" for o in seen))
        blocks.append("Reply with the single JSON object now.")
        return "\n\n".join(blocks)

    def plan_tool_call(
        self,
        goal: str,
        context: str = "",
        tools: Optional[Iterable[Dict[str, Any]]] = None,
        observations: Optional[Iterable[str]] = None,
        history: Optional[Iterable[Dict[str, str]]] = None,
        mode: Optional[str] = "precise",
    ) -> Dict[str, Any]:
        """Ask the brain for the next step: a tool call or a final answer."""
        prompt = self._planning_prompt(goal, context, tools or [], observations)
        raw = self.complete(
            prompt,
            system=PLANNING_SYSTEM_PROMPT,
            history=history,
            temperature=0.1,
            max_output_tokens=2048,
            mode=mode,
        )
        try:
            return self._normalise_decision(extract_json(raw))
        except ValueError:
            return {"type": "final", "content": raw.strip()}

    async def aplan_tool_call(
        self,
        goal: str,
        context: str = "",
        tools: Optional[Iterable[Dict[str, Any]]] = None,
        observations: Optional[Iterable[str]] = None,
        history: Optional[Iterable[Dict[str, str]]] = None,
        mode: Optional[str] = "precise",
        tier: Optional[str] = None,
        max_output_tokens: int = 2048,
    ) -> Dict[str, Any]:
        """Async twin of :meth:`plan_tool_call`, at the tier the task earned."""
        prompt = self._planning_prompt(goal, context, tools or [], observations)
        raw = await self.acomplete(
            prompt,
            system=PLANNING_SYSTEM_PROMPT,
            history=history,
            temperature=0.1,
            max_output_tokens=int(max_output_tokens),
            mode=mode,
            tier=tier,
        )
        try:
            return self._normalise_decision(extract_json(raw))
        except ValueError:
            return {"type": "final", "content": raw.strip()}

    # ------------------------------------------------------- code repair
    @staticmethod
    def _repair_prompt(
        task: str,
        code: str,
        stderr: str,
        past_fixes: Optional[Iterable[Dict[str, Any]]] = None,
    ) -> str:
        blocks = [
            f"TASK:\n{task}",
            f"THE SCRIPT THAT FAILED:\n```python\n{code}\n```",
            f"ITS ERROR:\n```\n{(stderr or '').strip()[:3000]}\n```",
        ]
        useful = [item for item in (past_fixes or []) if item.get("fix")]
        if useful:
            rendered = "\n\n".join(
                f"past error: {(item.get('stderr') or '').strip()[:400]}\n"
                f"past fix:\n```python\n{item['fix'][:1500]}\n```"
                for item in useful
            )
            blocks.append(f"FIXES THAT WORKED BEFORE (reuse the idea if it fits):\n{rendered}")
        blocks.append(
            "Return the complete corrected Python script in one ```python block and "
            "nothing else. Keep it self-contained, print the result, and do not add "
            "placeholders or TODOs."
        )
        return "\n\n".join(blocks)

    def repair_code(
        self,
        task: str,
        code: str,
        stderr: str,
        past_fixes: Optional[Iterable[Dict[str, Any]]] = None,
        mode: Optional[str] = "precise",
    ) -> str:
        """Ask the brain for a corrected script (sync)."""
        prompt = self._repair_prompt(task, code, stderr, past_fixes)
        raw = self.complete(
            prompt,
            system="You are a senior Python engineer who fixes broken scripts.",
            temperature=0.1,
            max_output_tokens=3000,
            mode=mode,
        )
        return strip_code_fences(raw)

    async def arepair_code(
        self,
        task: str,
        code: str,
        stderr: str,
        past_fixes: Optional[Iterable[Dict[str, Any]]] = None,
        mode: Optional[str] = "precise",
    ) -> str:
        """Ask the brain for a corrected script (async)."""
        prompt = self._repair_prompt(task, code, stderr, past_fixes)
        raw = await self.acomplete(
            prompt,
            system="You are a senior Python engineer who fixes broken scripts.",
            temperature=0.1,
            max_output_tokens=3000,
            mode=mode,
        )
        return strip_code_fences(raw)

    # ---------------------------------------------------- skill promotion
    def decide_skill_promotion(
        self,
        task: str,
        code: str,
        stdout: str = "",
    ) -> Dict[str, Any]:
        """Ask whether a script that just worked deserves to become a skill."""
        prompt = (
            f"TASK:\n{task}\n\n"
            f"THE SCRIPT THAT WORKED:\n```python\n{code}\n```\n\n"
            f"ITS OUTPUT:\n```\n{(stdout or '').strip()[:1500]}\n```\n\n"
            "Should this become a reusable skill? Reply with JSON only:\n"
            '{"promote": true|false, "skill_name": "snake_case_name", '
            '"description": "one line", "parameters_schema": '
            '{"type": "object", "properties": {}, "required": []}, '
            '"reason": "one line"}\n'
            "Promote only if it is generic enough to run again with different inputs. "
            "The script must define run(**kwargs) and return a dict."
        )
        try:
            raw = self.complete(
                prompt,
                system="You are the skill curator of an autonomous agent.",
                temperature=0.0,
                max_output_tokens=700,
            )
            parsed = extract_json(raw)
        except (BrainError, ValueError) as exc:
            return {"promote": False, "reason": f"curator unavailable: {exc}"}
        if not isinstance(parsed, dict):
            return {"promote": False, "reason": "curator returned no object"}
        decision: Dict[str, Any] = {
            "promote": bool(parsed.get("promote")),
            "skill_name": str(parsed.get("skill_name") or "").strip(),
            "description": str(parsed.get("description") or "").strip(),
            "parameters_schema": parsed.get("parameters_schema") or {},
            "reason": str(parsed.get("reason") or "").strip(),
        }
        if not isinstance(decision["parameters_schema"], dict):
            decision["parameters_schema"] = {}
        return decision

    # ---------------------------------------------------------- utilities
    def structured_call(
        self,
        prompt: str,
        system: Optional[str] = None,
        temperature: float = 0.0,
        max_output_tokens: int = 1024,
        mode: Optional[str] = None,
    ) -> Any:
        """One call whose whole purpose is a JSON object."""
        raw = self.complete(
            prompt,
            system=system,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            mode=mode,
        )
        return extract_json(raw)

    def health(self) -> Dict[str, Any]:
        """What the router would try, in order, without spending a call."""
        return {
            "providers": self.available_providers,
            "primary": self.providers[0].label() if self.providers else None,
            "configured": bool(self.providers),
            "modes": dict(MODE_TEMPERATURES),
        }
