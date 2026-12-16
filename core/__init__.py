"""The sovereign-twin core: routing, memory, skills, taste, orchestration.

The orchestrator is imported lazily (PEP 562) because it pulls in every tool,
and the tools import the creative director from this package. Keeping that
import off the package's import path is what keeps the dependency graph acyclic.
"""

from typing import Any

from core.brain_router import (
    MODE_TEMPERATURES,
    AllProvidersFailed,
    BrainError,
    BrainRouter,
    NoProviderConfigured,
    extract_json,
)
from core.creative_director import CreativeDirector, PALETTES, STYLE_PRESETS
from core.memory_engine import MemoryEngine
from core.skill_evolver import SkillEvolver, SkillValidationError

__all__ = [
    "AllProvidersFailed",
    "BrainError",
    "BrainRouter",
    "CreativeDirector",
    "MODE_TEMPERATURES",
    "MemoryEngine",
    "NoProviderConfigured",
    "OrchestratorError",
    "PALETTES",
    "STYLE_PRESETS",
    "SkillEvolver",
    "SkillValidationError",
    "SovereignOrchestrator",
    "extract_json",
]

_LAZY = ("SovereignOrchestrator", "OrchestratorError")


def __getattr__(name: str) -> Any:
    if name in _LAZY:
        from core.orchestrator import OrchestratorError, SovereignOrchestrator

        return {
            "SovereignOrchestrator": SovereignOrchestrator,
            "OrchestratorError": OrchestratorError,
        }[name]
    raise AttributeError(f"module 'core' has no attribute {name!r}")
