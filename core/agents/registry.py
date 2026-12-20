"""The one list of plugins this process will run, and the rules for joining it.

A registry that accepts anything is a registry that will accept a plugin asking
for ``*``. Every refusal here is a rule the host keeps, not a preference:
duplicates, a key that disagrees with the manifest, a wildcard permission, a
timeout or byte cap outside its range, and a plugin whose manifest claims it does
not need approval when the host's floor says it does.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from core.agents.contract import (
    GATED_SIDE_EFFECTS,
    ManifestError,
    SubAgentManifest,
)


class SubAgentRegistry:
    """The plugins this runtime will route to, keyed by their canonical name."""

    def __init__(self) -> None:
        self._agents: Dict[str, Any] = {}

    # ------------------------------------------------------------------ write
    def register(self, agent: Any, *, name: Optional[str] = None) -> None:
        """Register one plugin under its own name, or refuse and say why."""
        manifest = getattr(agent, "manifest", None)
        if not isinstance(manifest, SubAgentManifest):
            raise ManifestError(
                f"{type(agent).__name__} has no SubAgentManifest, so nothing about it can be "
                "checked")
        key = manifest.name if name is None else str(name)
        if key != manifest.name:
            raise ManifestError(
                f"the registration key {key!r} is not the manifest's name {manifest.name!r}; "
                "a plugin is registered under the name it declares")
        if key in self._agents:
            raise ManifestError(f"{key!r} is already registered")
        # A manifest cannot talk its way past the floor: if the host says this
        # plugin needs approval and the manifest says it does not, the manifest is
        # the thing that is wrong.
        if manifest.side_effects in GATED_SIDE_EFFECTS and not manifest.requires_approval:
            raise ManifestError(
                f"{key}: side_effects is {manifest.side_effects!r} and requires_approval is "
                "False; the host gates that tier and a plugin cannot lower the floor")
        if manifest.approval_tools and not manifest.requires_approval:
            raise ManifestError(
                f"{key}: it calls approval-gated tools and claims requires_approval=False")
        self._agents[key] = agent

    # ------------------------------------------------------------------- read
    def get(self, name: str) -> Any:
        key = str(name)
        if key not in self._agents:
            raise KeyError(f"no sub-agent named {key!r}; this runtime knows {self.names()}")
        return self._agents[key]

    def names(self) -> List[str]:
        return sorted(self._agents)

    def manifests(self) -> List[SubAgentManifest]:
        return [self._agents[name].manifest for name in self.names()]

    def capabilities(self) -> Dict[str, List[str]]:
        """Every capability, and the agents that claim it."""
        found: Dict[str, List[str]] = {}
        for manifest in self.manifests():
            for capability in manifest.capabilities:
                found.setdefault(capability, []).append(manifest.name)
        return {name: sorted(agents) for name, agents in sorted(found.items())}

    def __len__(self) -> int:
        return len(self._agents)

    def __contains__(self, name: object) -> bool:
        return str(name) in self._agents
