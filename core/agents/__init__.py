"""Specialized sub-agents: a contract, a registry, a sandbox and a router.

Nothing here is a new runtime. A sub-agent is a plugin that runs inside the
Phase 4 durability and security layer - the same state lock, the same hash
chained audit, the same approval gate, the same redactor - and the pieces in this
package are the parts that decide what a plugin may declare and what it may
touch.
"""
from core.agents.contract import (  # noqa: F401
    AgentResult,
    ContractError,
    ManifestError,
    PermissionDenied,
    SIDE_EFFECTS,
    STATUSES,
    SubAgentManifest,
    redact_payload,
    validate_output,
    validate_payload,
)
