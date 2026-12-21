"""What a sub-agent may declare, and what it may hand back.

A manifest is the whole of a plugin's authority: which capabilities it answers
for, which tools and adapters it may call, how much damage its side effects can
do, and how large its answer may be. Everything in here is validation, because a
plugin that can talk its way past these checks has the run of the process.

Three rules are host rules, not plugin rules:

* the approval floor. A plugin that writes outside this machine, or destroys
  something, or calls a tool the host already knows needs a human, is gated -
  whatever its manifest says about itself. ``needs_approval`` is computed, never
  taken from the plugin's own claim;
* a payload is validated against the schema it declared, strictly, with no
  coercion. ``True`` is an ``int`` in Python, so a type check that uses
  ``isinstance`` alone lets a boolean through an integer field;
* nothing leaves a sub-agent unredacted. Output, warnings and the error string
  are redacted with the runtime's own redactor before they are stored, audited or
  returned.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field, replace
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from core.secrets import SecretRedactor

#: How much damage a plugin's own actions can do.
SIDE_EFFECTS: Tuple[str, ...] = ("read_only", "local_write", "external_write", "destructive")

#: The tiers the host always gates, whatever the plugin claims.
GATED_SIDE_EFFECTS: Tuple[str, ...] = ("external_write", "destructive")

#: Every status a result may carry.
STATUSES: Tuple[str, ...] = (
    "completed", "blocked", "needs_approval", "failed", "timeout", "unavailable",
)

#: The longest a plugin may run, in seconds.
MAX_TIMEOUT_S = 300.0

#: Keys that must never appear in a payload, at any depth. The same list the
#: saga context uses, so a secret is refused in one place and not the other.
CREDENTIAL_KEYS: Tuple[str, ...] = (
    "token", "secret", "password", "passwd", "api_key", "apikey", "access_token",
    "refresh_token", "private_key", "credential", "credentials", "authorization",
    "bearer", "session_key", "client_secret",
)


class ManifestError(ValueError):
    """A plugin declared something it may not declare."""


class ContractError(ValueError):
    """A payload does not match the contract it was validated against."""


class PermissionDenied(ContractError):
    """A plugin reached for a tool, adapter or path it was not granted."""


def _is_number(value: Any) -> bool:
    """A real number, and never a bool: ``isinstance(True, int)`` is True."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _finite(value: float) -> bool:
    return not (math.isnan(value) or math.isinf(value))


def credential_keys(value: Any, path: str = "", found: Optional[List[str]] = None) -> List[str]:
    """Every credential-shaped key anywhere in a payload, with where it sits."""
    found = [] if found is None else found
    if isinstance(value, Mapping):
        for key, item in value.items():
            name = str(key).strip().lower().replace("-", "_")
            here = f"{path}.{key}" if path else str(key)
            if any(name == forbidden or name.endswith("_" + forbidden)
                   for forbidden in CREDENTIAL_KEYS):
                found.append(here)
            credential_keys(item, here, found)
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            credential_keys(item, f"{path}[{index}]", found)
    return found


def _check_json_value(value: Any, path: str) -> None:
    """Refuse the values JSON cannot carry, at any depth."""
    if isinstance(value, float):
        if not _finite(value):
            raise ContractError(f"{path or 'the payload'} is {value!r}, which JSON cannot carry")
        return
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ContractError(f"{path or 'the payload'} has a key that is not a string:"
                                    f" {key!r}")
            _check_json_value(item, f"{path}.{key}" if path else str(key))
        return
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _check_json_value(item, f"{path}[{index}]")
        return
    if value is not None and not isinstance(value, (str, int, bool)):
        # Anything else reaches json.dumps as a TypeError from inside the
        # serializer, which is neither a refusal nor auditable. Say it here.
        raise ContractError(
            f"{path or 'the payload'} is {type(value).__name__}, which JSON cannot carry")


_TYPE_CHECKS = {
    "string": lambda value: isinstance(value, str),
    "integer": lambda value: isinstance(value, int) and not isinstance(value, bool),
    "number": lambda value: _is_number(value),
    "boolean": lambda value: isinstance(value, bool),
    "object": lambda value: isinstance(value, Mapping),
    "array": lambda value: isinstance(value, (list, tuple)),
    "null": lambda value: value is None,
}


def validate_payload(schema: Mapping[str, Any], value: Any, *, path: str = "payload") -> Any:
    """Validate ``value`` against ``schema``, strictly, and return it unchanged.

    Strict means: a required field must be there, a type must be the type it says
    (and ``True`` is not an integer), an enum must be one of its values, an object
    with ``additionalProperties: False`` may not carry an undeclared key, and a
    number must be finite.
    """
    if not isinstance(schema, Mapping):
        raise ContractError(f"{path}: the schema is not an object")
    _check_json_value(value, path)

    declared = schema.get("type")
    if declared is not None:
        types = declared if isinstance(declared, (list, tuple)) else [declared]
        checks = [_TYPE_CHECKS.get(str(name)) for name in types]
        if any(check is None for check in checks):
            raise ContractError(f"{path}: the schema names an unknown type {declared!r}")
        if not any(check(value) for check in checks):
            raise ContractError(
                f"{path} is {type(value).__name__}, and the schema says {declared!r}")

    enum = schema.get("enum")
    if enum is not None:
        # ``True == 1`` in Python, so a membership test alone lets a boolean match a
        # numeric enum. The type has to be the same as the candidate's.
        if not any(type(value) is type(candidate) and value == candidate
                   for candidate in list(enum)):
            raise ContractError(f"{path} is {value!r}, which is not one of {list(enum)!r}")

    if isinstance(value, Mapping):
        properties = schema.get("properties") or {}
        for name in schema.get("required") or ():
            if name not in value:
                raise ContractError(f"{path}.{name} is required and is missing")
        if schema.get("additionalProperties") is False:
            extra = [key for key in value if key not in properties]
            if extra:
                raise ContractError(
                    f"{path} carries keys the schema does not declare: {sorted(extra)}")
        for name, sub_schema in properties.items():
            if name in value:
                validate_payload(sub_schema, value[name], path=f"{path}.{name}")

    if isinstance(value, (list, tuple)):
        items = schema.get("items")
        if items is not None:
            for index, item in enumerate(value):
                validate_payload(items, item, path=f"{path}[{index}]")

    return value


def redact_payload(value: Any, redactor: Optional[SecretRedactor]) -> Any:
    """Every string in a payload, redacted. Structure is preserved."""
    if redactor is None:
        return value
    if isinstance(value, str):
        return redactor.redact(value)
    if isinstance(value, Mapping):
        # Keys are redacted too: a secret in a key reaches the log and the digest
        # exactly like a secret in a value.
        return {str(redactor.redact(str(key))): redact_payload(item, redactor)
                for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_payload(item, redactor) for item in value]
    return value


@dataclass(frozen=True)
class SubAgentManifest:
    """What one plugin is allowed to be.

    Frozen: a registry that hands out a manifest cannot have it edited underneath
    it, and ``needs_approval`` is computed here so a plugin cannot answer the
    question about itself.
    """

    name: str
    team: str
    version: str
    description: str
    capabilities: Tuple[str, ...]
    allowed_tools: Tuple[str, ...]
    allowed_adapters: Tuple[str, ...]
    side_effects: str
    input_schema: Mapping[str, Any]
    output_schema: Mapping[str, Any]
    requires_approval: bool = False
    timeout_s: float = 60.0
    max_output_bytes: int = 256 * 1024
    #: Tools this plugin calls that the host already knows need a human. The
    #: floor is computed from this, so naming one here is enough to gate it.
    approval_tools: Tuple[str, ...] = ()
    #: The domains a network-capable plugin may reach. Wildcards are refused.
    allowed_domains: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for label, value in (("name", self.name), ("team", self.team), ("version", self.version)):
            if not isinstance(value, str) or not value.strip():
                raise ManifestError(f"{label} must be a non-empty string")
        if "*" in self.name or any(ch.isspace() for ch in self.name):
            raise ManifestError(f"name {self.name!r} must be a single token, not a pattern")
        if self.side_effects not in SIDE_EFFECTS:
            raise ManifestError(
                f"{self.name}: side_effects {self.side_effects!r} is not one of {SIDE_EFFECTS}")
        if not isinstance(self.capabilities, tuple) or not self.capabilities:
            raise ManifestError(f"{self.name}: capabilities must be a non-empty tuple")
        for label, values in (("allowed_tools", self.allowed_tools),
                              ("allowed_adapters", self.allowed_adapters),
                              ("allowed_domains", self.allowed_domains),
                              ("approval_tools", self.approval_tools)):
            if not isinstance(values, tuple):
                # A list would be mutable: a manifest that can be edited after the
                # registry has checked it is a manifest the registry did not check.
                raise ManifestError(f"{self.name}: {label} must be a tuple, not "
                                    f"{type(values).__name__}")
        for group, values in (("capabilities", self.capabilities),
                              ("allowed_tools", self.allowed_tools),
                              ("allowed_adapters", self.allowed_adapters),
                              ("allowed_domains", self.allowed_domains),
                              ("approval_tools", self.approval_tools)):
            for item in values:
                if not isinstance(item, str) or not item.strip():
                    raise ManifestError(f"{self.name}: {group} holds a non-string entry")
                if "*" in item:
                    raise ManifestError(
                        f"{self.name}: {group} holds the wildcard {item!r}; a plugin declares "
                        "what it may use, it does not ask for everything")
        for domain in self.allowed_domains:
            # A domain entry is a host, not a URL and not a pattern. "." passed the
            # wildcard check and then matched nothing anybody meant.
            stripped = str(domain).strip().strip(".")
            # "." and "a..b" are the same defect: a label that is not there. One
            # guard for both, because two meant a mutation on either one survived.
            if not stripped or any(not label for label in stripped.split(".")):
                raise ManifestError(
                    f"{self.name}: allowed_domains holds {domain!r}, which is not a host: "
                    "every label has to be non-empty")
            if any(character.isspace() for character in str(domain)):
                raise ManifestError(
                    f"{self.name}: allowed_domains holds {domain!r}, which has whitespace in it")
            if "://" in str(domain) or "/" in str(domain):
                raise ManifestError(
                    f"{self.name}: allowed_domains holds {domain!r}; an entry is a host, not a "
                    "URL or a path")
            if any(character in str(domain) for character in "@:?#"):
                raise ManifestError(
                    f"{self.name}: allowed_domains holds {domain!r}; a host has no userinfo, "
                    "port, query or fragment")
        if not _is_number(self.timeout_s) or not _finite(float(self.timeout_s)):
            raise ManifestError(f"{self.name}: timeout_s must be a finite number")
        if not (0 < float(self.timeout_s) <= MAX_TIMEOUT_S):
            raise ManifestError(
                f"{self.name}: timeout_s must be > 0 and <= {MAX_TIMEOUT_S:g},"
                f" not {self.timeout_s!r}")
        if not isinstance(self.max_output_bytes, int) or isinstance(self.max_output_bytes, bool):
            raise ManifestError(f"{self.name}: max_output_bytes must be an integer")
        if int(self.max_output_bytes) <= 0:
            raise ManifestError(f"{self.name}: max_output_bytes must be positive")
        for label, schema in (("input_schema", self.input_schema),
                              ("output_schema", self.output_schema)):
            if not isinstance(schema, Mapping) or not schema:
                raise ManifestError(f"{self.name}: {label} must be a non-empty object")

    @property
    def needs_approval(self) -> bool:
        """The host's answer, not the plugin's.

        A plugin may ask for more gating than the floor requires. It may not ask
        for less: a claim of ``requires_approval=False`` on a plugin that writes
        externally, destroys something, or calls a tool the host gates is simply
        not believed.
        """
        return bool(
            self.requires_approval
            or self.side_effects in GATED_SIDE_EFFECTS
            or bool(self.approval_tools)
        )

    def as_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name, "team": self.team, "version": self.version,
            "description": self.description, "capabilities": list(self.capabilities),
            "allowed_tools": list(self.allowed_tools),
            "allowed_adapters": list(self.allowed_adapters),
            "allowed_domains": list(self.allowed_domains),
            "approval_tools": list(self.approval_tools),
            "side_effects": self.side_effects,
            "requires_approval": self.requires_approval,
            "needs_approval": self.needs_approval,
            "timeout_s": float(self.timeout_s),
            "max_output_bytes": int(self.max_output_bytes),
        }


#: What a worker has to be able to say when it reports back. The five are the
#: owner's own words for it: what it did, what it found, what it changed, what is
#: blocked, and what the caller needs to know.
WORKER_REPORT_FIELDS: Tuple[str, ...] = ("did", "found", "changed", "blocked", "needs")


def _report_lines(value: Any) -> List[str]:
    """One report field as lines, and nothing invented when it is empty."""
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        return [text] if text else []
    if isinstance(value, (list, tuple)):
        return [str(item).strip() for item in value if str(item).strip()]
    return [str(value).strip()]


@dataclass(frozen=True)
class WorkerReport:
    """What a worker reported, and what it left out.

    A worker that says nothing about a field is not treated as having done
    nothing: the field is listed in ``missing``, so the brain can say plainly that
    the report was thin instead of filling the gap with a guess.
    """

    did: List[str] = field(default_factory=list)
    found: List[str] = field(default_factory=list)
    changed: List[str] = field(default_factory=list)
    blocked: List[str] = field(default_factory=list)
    needs: List[str] = field(default_factory=list)
    missing: List[str] = field(default_factory=list)

    @classmethod
    def from_output(cls, output: Any, *, status: str = "", error: str = "") -> "WorkerReport":
        """Read a report out of a worker's own output, or say it did not give one."""
        data: Mapping[str, Any] = output if isinstance(output, Mapping) else {}
        nested = data.get("report")
        if isinstance(nested, Mapping):
            data = nested
        fields = {name: _report_lines(data.get(name)) for name in WORKER_REPORT_FIELDS}
        # A field that is present and empty is the worker saying "none of that",
        # which is different from a field it never mentioned. Only the second is
        # missing, and only the second is reported as missing.
        missing = [name for name in WORKER_REPORT_FIELDS if name not in data]
        report = cls(missing=missing, **fields)
        # A failure or a wait is a report even when the worker wrote nothing.
        if error and not report.needs:
            report = replace(report, needs=[error])
        if status and status != "completed" and not report.blocked:
            report = replace(report, blocked=[f"the worker finished as {status}"])
        return report

    @staticmethod
    def _real(items: List[str]) -> List[str]:
        """The items that say something: "none" is a worker saying there was nothing."""
        return [item for item in items if str(item).strip().lower() not in ("", "none")]

    @property
    def finished(self) -> bool:
        """Whether the work is done: nothing blocked, nothing needed, nothing missing.

        A report that never answered four of the five fields is not a finished
        report, however calmly it reads. Silence is not success.
        """
        return not self._real(self.blocked) and not self._real(self.needs) and not self.missing

    def as_dict(self) -> Dict[str, Any]:
        return {
            "did": list(self.did), "found": list(self.found), "changed": list(self.changed),
            "blocked": list(self.blocked), "needs": list(self.needs),
            "missing": list(self.missing), "finished": self.finished,
        }

    def summary(self) -> str:
        """The report as plain lines the brain can compose from."""
        labels = (("did", "did"), ("found", "found"), ("changed", "changed"),
                  ("blocked", "blocked"), ("needs", "needs from the caller"))
        lines = []
        for name, label in labels:
            for item in self._real(getattr(self, name)):
                lines.append(f"- {label}: {item}")
        if self.missing:
            lines.append("- the worker did not report: " + ", ".join(self.missing))
        if not self.finished:
            lines.append("- this work is NOT finished; say what is still open.")
        return "\n".join(lines)


@dataclass
class AgentResult:
    """What a plugin hands back, validated before anyone reads it."""

    ok: bool
    agent: str
    team: str
    status: str
    output: Dict[str, Any] = field(default_factory=dict)
    artifacts: List[Dict[str, Any]] = field(default_factory=list)
    untrusted: bool = True
    warnings: List[str] = field(default_factory=list)
    error: str = ""

    @property
    def report(self) -> WorkerReport:
        """The five things a caller needs, read from what the worker said."""
        return WorkerReport.from_output(self.output, status=self.status, error=self.error)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok, "agent": self.agent, "team": self.team, "status": self.status,
            "output": dict(self.output), "artifacts": list(self.artifacts),
            "untrusted": bool(self.untrusted), "warnings": list(self.warnings),
            "error": self.error, "report": self.report.as_dict(),
        }

    def serialized(self) -> str:
        return json.dumps(self.as_dict(), sort_keys=True, allow_nan=False)


def _check_artifacts(artifacts: Sequence[Mapping[str, Any]], root: Optional[Any]) -> List[Dict[str, Any]]:
    from pathlib import Path

    checked: List[Dict[str, Any]] = []
    for index, artifact in enumerate(artifacts):
        if not isinstance(artifact, Mapping):
            raise ContractError(f"artifact {index} is not an object")
        path = artifact.get("path")
        if not isinstance(path, str) or not path.strip():
            raise ContractError(f"artifact {index} has no path")
        candidate = Path(path)
        if candidate.is_absolute() or ".." in candidate.parts:
            raise ContractError(
                f"artifact {index} names {path!r}, which is absolute or climbs out of its root")
        digest = artifact.get("sha256")
        if not isinstance(digest, str) or len(digest) != 64 or any(
                char not in "0123456789abcdef" for char in digest.lower()):
            raise ContractError(f"artifact {index} carries no sha256 of 64 hex characters")
        size = artifact.get("byte_size")
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            raise ContractError(f"artifact {index} carries no byte_size")
        entry = {"path": str(candidate), "sha256": digest, "byte_size": int(size),
                 "untrusted": True}
        if root is not None:
            root_path = Path(root).resolve()
            resolved = (root_path / candidate).resolve()
            if root_path not in resolved.parents and resolved != root_path:
                raise ContractError(
                    f"artifact {index} resolves to {resolved}, outside {root_path}")
        checked.append(entry)
    return checked


def worker_report_for(manifest: SubAgentManifest, capability: str,
                      result: AgentResult) -> Dict[str, Any]:
    """The five fields a caller needs, from facts the runtime already holds.

    A team that answers in its own shape still answers in these five: what ran,
    what it said, what it wrote, and why it stopped if it did. Nothing here is
    invented - "none" means the team's own manifest or result says there was
    nothing, and the raw answer is carried in ``found`` exactly as the team
    returned it.
    """
    output = dict(result.output or {})
    if isinstance(output.get("report"), Mapping):
        return dict(output["report"])
    did = [f"{manifest.name} ran {capability}".strip()]
    found = []
    for key, value in output.items():
        if key == "report":
            continue
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False,
                                                               sort_keys=True, default=str)
        found.append(f"{key}: {text}"[:400])
    if not found:
        found = ["none"]
    changed = [str(item.get("path")) for item in (result.artifacts or [])
               if isinstance(item, Mapping) and item.get("path")]
    if not changed:
        side = tuple(manifest.side_effects or ())
        changed = ["none"] if "read_only" in side else [
            "the team declares side effects: " + ", ".join(side)]
    blocked = [] if result.status == "completed" else [
        f"the team finished as {result.status}"]
    needs = [result.error] if result.error else ([] if result.status == "completed" else ["none"])
    return {"did": did, "found": found, "changed": changed,
            "blocked": blocked or ["none"], "needs": needs or ["none"]}


def validate_output(manifest: SubAgentManifest, result: AgentResult, *,
                    redactor: Optional[SecretRedactor] = None,
                    artifact_root: Optional[Any] = None,
                    capability: str = "") -> AgentResult:
    """Validate a plugin's answer against its own manifest, and redact it.

    The order matters: validate what was declared, then refuse credential-shaped
    keys, then apply the byte cap to the serialized payload, then redact. A cap
    applied before redaction measures the secret, and a cap applied after it
    measures the redacted text - the second is what a caller receives.
    """
    if result.agent != manifest.name:
        raise ContractError(
            f"the result names the agent {result.agent!r}, not {manifest.name!r}")
    if result.team != manifest.team:
        raise ContractError(
            f"the result names the team {result.team!r}, not {manifest.team!r}")
    if result.status not in STATUSES:
        raise ContractError(f"status {result.status!r} is not one of {STATUSES}")
    if not isinstance(result.output, Mapping):
        raise ContractError(
            f"{manifest.name} returned {type(result.output).__name__} as its output, not an object")
    # Only a completed answer is held to the output schema. A plugin that is
    # unavailable or refused never produced the answer the schema describes, and
    # demanding it there turned "no browser adapter here" into "summary is
    # missing", which is a refusal about the wrong thing.
    if result.status == "completed":
        validate_payload(manifest.output_schema, dict(result.output), path="output")
    offending = credential_keys(result.output)
    if offending:
        raise ContractError(
            f"the output carries credential-shaped keys {sorted(set(offending))}; a sub-agent "
            "never puts a secret in its answer")
    # Before redaction: redaction walks a mapping and stringifies its keys, so a
    # non-string key would be coerced to "123" and then pass every later check.
    _check_json_value(result.output, "output")
    result.output = redact_payload(dict(result.output), redactor)
    result.warnings = [str(redact_payload(warning, redactor)) for warning in result.warnings]
    result.error = str(redact_payload(result.error, redactor))
    result.artifacts = _check_artifacts(result.artifacts, artifact_root)
    # The Wave-2 teams write one file and answer with it under "artifact". It was
    # never checked against the root, so a plugin could name a path anywhere and
    # have it read as a written artefact. Checked here, not replaced: the output
    # schema already validated the shape, and this is about where it points.
    singular = dict(result.output).get("artifact")
    if isinstance(singular, Mapping) and "path" in singular:
        _check_artifacts([singular], artifact_root)
    # Every team answers in the five fields a caller needs. Added after the output
    # schema has been checked, so a manifest is never asked to declare keys the
    # runtime adds, and before the size cap and redaction, so they are measured and
    # redacted like the rest of the answer.
    report = worker_report_for(manifest, str(capability or ""), result)
    result.output = dict(result.output, report=report)
    payload = result.serialized()
    if len(payload.encode("utf-8")) > int(manifest.max_output_bytes):
        raise ContractError(
            f"the output is {len(payload.encode('utf-8'))} bytes, over the "
            f"{int(manifest.max_output_bytes)} byte cap the manifest declares")
    return result
