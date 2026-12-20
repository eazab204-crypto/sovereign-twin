"""What a running plugin can reach: a scoped context and nothing else.

A plugin is code this process did not write, running in this process. The context
it is handed is the whole of its reach: the tools and adapters its manifest
declared, two directories somebody named explicitly, and no vault, no approval
token, and no path of its own choosing.

Three properties are worth stating because each one is a way this goes wrong:

* **the capability proxy is the boundary, not a convenience.** An undeclared tool
  raises a typed error and writes a redacted audit event. A plugin cannot widen
  its own reach by holding a reference to the raw registry, because it is never
  given one;
* **containment is resolved, not string-matched.** ``..`` is refused before it is
  resolved, and a symlink that points outside the root is refused after it is
  resolved - a check that does only the first misses the second;
* **taint is sticky.** Text from a web page stays untrusted through every handoff
  unless a step produces something that is not derived from it, and no amount of
  untrusted text changes which tools a later step may use.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from core.agents.contract import (
    AgentResult,
    PermissionDenied,
    SubAgentManifest,
)


def named_root(roots: Any, label: str) -> Any:
    """One rule for looking a named root up, used by the context and the bridge.

    A caller may key its roots by team ("education") or by flag ("education_root"),
    and the two used to be read differently in the two places that look: the
    context saw only the first, the bridge's artifact check both. One rule now, so
    a root that is found for one is found for the other.
    """
    if not isinstance(roots, Mapping):
        return None
    return roots.get(str(label)) or roots.get(f"{label}_root")


class AgentContext:
    """The scoped world one invocation sees.

    ``tools`` and ``adapters`` are the host's real objects, keyed by the names a
    manifest declares. They are never exposed directly: ``tool()`` and
    ``adapter()`` are the only ways in, and each one checks the manifest first.
    """

    def __init__(self, manifest: SubAgentManifest, *,
                 tools: Optional[Mapping[str, Any]] = None,
                 adapters: Optional[Mapping[str, Any]] = None,
                 stage_root: Optional[Any] = None,
                 workspace_root: Optional[Any] = None,
                 redactor: Any = None,
                 audit: Any = None,
                 untrusted: bool = False,
                 inputs: Optional[Mapping[str, Any]] = None,
                 workflow_id: str = "",
                 capability: str = "",
                 extra_roots: Optional[Mapping[str, Any]] = None) -> None:
        self.manifest = manifest
        # The manifest's declared domains travel with the context: a manifest that
        # names them and a plugin that never sees them is a permission nobody
        # enforces.
        self.allowed_domains = tuple(getattr(manifest, "allowed_domains", ()) or ())
        self._tools = dict(tools or {})
        self._adapters = dict(adapters or {})
        self.redactor = redactor
        self.audit = audit
        self.untrusted = bool(untrusted)
        self.inputs = dict(inputs or {})
        # The workflow a dispatch belongs to, as its own attribute: the payload is
        # validated against a schema that refuses extra keys, so a workflow id
        # cannot ride inside ``inputs``.
        self.workflow_id = str(workflow_id or "")
        # The capability this dispatch was routed as: a plugin can check that the
        # work it was asked for belongs to the name it is being run under.
        self.capability = str(capability or "")
        self.stage_root = self._root(stage_root, "stage_root")
        self.workspace_root = self._root(workspace_root, "workspace_root")
        # Named roots for teams that own one (education, office, marketing,
        # business). Each is resolved once, and none of them defaults to the
        # working directory: a root that was not given is simply absent.
        self.extra_roots: Dict[str, Path] = {}
        for label, value in dict(extra_roots or {}).items():
            resolved = self._root(value, f"{label}_root")
            if resolved is not None:
                self.extra_roots[str(label)] = resolved

    # ------------------------------------------------------------------ roots
    @staticmethod
    def _root(value: Any, label: str) -> Optional[Path]:
        """An explicit root, resolved once, and never the working directory.

        A root that was not given stays ``None``: a plugin that needs one gets an
        error when it asks for a path, rather than a directory this code invented.
        """
        if value is None:
            return None
        path = Path(value)
        if not str(path).strip():
            raise PermissionDenied(f"{label} is empty, so nothing can be contained in it")
        return path.resolve()

    def root(self, label: str) -> Path:
        chosen = ({"stage": self.stage_root, "workspace": self.workspace_root}.get(label)
                  or named_root(self.extra_roots, label))
        if chosen is None:
            raise PermissionDenied(
                f"this agent has no {label}_root; a directory is passed in explicitly and is "
                "never assumed to be the working directory")
        return chosen

    # ------------------------------------------------------------- capability
    def tool(self, name: str) -> Any:
        return self._capability("tool", str(name), self._tools,
                                self.manifest.allowed_tools)

    def adapter(self, name: str) -> Any:
        return self._capability("adapter", str(name), self._adapters,
                                self.manifest.allowed_adapters)

    def _capability(self, kind: str, name: str, available: Mapping[str, Any],
                    allowed: Sequence[str]) -> Any:
        if name not in allowed:
            self._audit(f"subagent_{kind}_denied", decision="deny", subject=name,
                        detail=f"{self.manifest.name} reached for a {kind} it does not declare")
            raise PermissionDenied(
                f"{self.manifest.name} may not use the {kind} {name!r}; it declares "
                f"{sorted(allowed)}")
        if name not in available:
            self._audit(f"subagent_{kind}_missing", decision="deny", subject=name,
                        detail=f"{self.manifest.name} declared a {kind} this runtime does not hold")
            raise PermissionDenied(
                f"{self.manifest.name} declares the {kind} {name!r}, and this runtime has no "
                f"such {kind}")
        return available[name]

    # ----------------------------------------------------------------- paths
    def path(self, relative: Any, *, root: str = "stage") -> Path:
        """A path inside one of the two roots, or a refusal.

        Absolute paths are refused before anything is resolved, and a symlink that
        leads outside the root is refused after. Both checks, because either one
        alone leaves the other open.
        """
        candidate = Path(str(relative))
        if candidate.is_absolute():
            self._audit("subagent_path_denied", decision="deny", subject=str(candidate),
                        detail="an absolute path was refused")
            raise PermissionDenied(f"{candidate} is absolute; a sub-agent names a path inside "
                                   "its root")
        if ".." in candidate.parts:
            self._audit("subagent_path_denied", decision="deny", subject=str(candidate),
                        detail="a path with .. was refused before it was resolved")
            raise PermissionDenied(f"{candidate} climbs out of its root with ..")
        base = self.root(root)
        resolved = (base / candidate).resolve()
        if resolved != base and base not in resolved.parents:
            self._audit("subagent_path_denied", decision="deny", subject=str(candidate),
                        detail="a path resolved outside its root, which is what a symlink does")
            raise PermissionDenied(
                f"{candidate} resolves to {resolved}, which is outside {base}")
        return resolved

    # ----------------------------------------------------------------- taint
    def taint_from(self, *sources: Any) -> bool:
        """Whether anything upstream is untrusted, carried forward.

        An ``AgentResult`` that says ``untrusted`` makes this context untrusted, and
        so does a plain mapping with ``untrusted`` true. Taint never clears on its
        own: only a step whose output is explicitly a status record - not derived
        from the untrusted text - may set it false, and that decision belongs to
        the step, not to this method.
        """
        for source in sources:
            if isinstance(source, AgentResult) and source.untrusted:
                return True
            if isinstance(source, Mapping) and source.get("untrusted") is True:
                return True
        return self.untrusted

    # ----------------------------------------------------------------- audit
    def _audit(self, event: str, *, decision: str, subject: str, detail: str) -> None:
        if self.audit is None:
            return
        redact = getattr(self.redactor, "redact", None)
        clean = (lambda text: str(redact(text))) if callable(redact) else str
        try:
            self.audit.append(event, decision=decision, subject=clean(subject),
                              detail=clean(detail))
        except Exception:  # noqa: BLE001 - an audit that fails must not grant access
            pass

    def as_dict(self) -> Dict[str, Any]:
        """A redacted description of this context, for a log line or a report."""
        redact = getattr(self.redactor, "redact", None)
        clean = (lambda text: str(redact(text))) if callable(redact) else str
        return {
            "agent": self.manifest.name,
            "team": self.manifest.team,
            "tools": sorted(self.manifest.allowed_tools),
            "adapters": sorted(self.manifest.allowed_adapters),
            "allowed_domains": sorted(self.allowed_domains),
            "capability": self.capability,
            "extra_roots": {label: clean(str(path))
                            for label, path in sorted(self.extra_roots.items())},
            "stage_root": clean(str(self.stage_root)) if self.stage_root else None,
            "workspace_root": clean(str(self.workspace_root)) if self.workspace_root else None,
            "untrusted": bool(self.untrusted),
        }


def contain_artifact(context: AgentContext, relative: Any, *, root: str = "stage",
                     sha256: str = "", byte_size: int = 0) -> Dict[str, Any]:
    """One artifact entry, contained and hashed, ready to go into a result."""
    import hashlib

    path = context.path(relative, root=root)
    if not path.is_file():
        raise PermissionDenied(f"{relative} is not a file inside {root}_root")
    digest = sha256
    if not digest:
        hasher = hashlib.sha256()
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(65536), b""):
                hasher.update(block)
        digest = hasher.hexdigest()
    size = int(byte_size) or path.stat().st_size
    return {"path": str(Path(relative)), "sha256": digest, "byte_size": size,
            "untrusted": True}
