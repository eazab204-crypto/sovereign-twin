"""One tool the planner can use to reach the ten teams.

Before this, the only way to run a team was `agents run` on the command line:
the planner could read a repo and write a file, but it could not ask the team
that already knows how. This is that joint, and it deliberately adds no second
path - it calls the same :class:`SubAgentBridge` the CLI calls, so routing,
contract validation, the approval floor, the audit entry and the run line in
memory all happen exactly where they already happened.

Three rules are enforced here rather than trusted to the caller:

* a dispatch budget, so a team that starts a goal that dispatches cannot recurse;
* an approval is never granted here. A team that needs one comes back as
  ``needs_approval`` with the question delivered to the owner, and the caller's
  turn ends - a human's tap must not be a synchronous dependency of a loop;
* a team's output stays untrusted. It is another process's words, not the
  runtime's, and it must not arrive looking like a trusted observation.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from tools.base_tool import BaseTool, ToolError

#: How many team dispatches one run may make. Three is enough for a plan that
#: needs a read, a transform and a write, and small enough that a misrouting
#: loop is refused rather than discovered at the quota.
DISPATCH_BUDGET = 3


class DispatchTeamTool(BaseTool):
    name = "dispatch_team"
    description = (
        "Ask one of the installed teams to do its job - list them, then run one "
        "with its capability and inputs. A team that needs approval comes back as "
        "needs_approval with the question sent to the owner; the turn ends there "
        "and resumes when the answer arrives."
    )
    parameters_schema: Dict[str, Any] = {
        "type": "object",
        "properties": {
            "action": {"enum": ["list", "run"]},
            "team": {"type": "string", "description": "the team's manifest name"},
            "capability": {"type": "string", "description": "which capability to use"},
            "inputs": {"type": "object", "description": "the plugin's own inputs"},
            "approval_token": {"type": "string",
                               "description": "only when the owner already answered"},
        },
        "required": ["action"],
        "additionalProperties": False,
    }

    def __init__(self, *, registry: Any = None, runtime: Any = None, memory: Any = None,
                 channel: Any = None, gate: Any = None,
                 roots: Optional[Dict[str, Any]] = None,
                 budget: int = DISPATCH_BUDGET) -> None:
        super().__init__()
        self.registry = registry
        self.runtime = runtime
        #: The gate the approval is issued on. Passed in rather than read off the
        #: runtime because the planner's runtime is the chat runtime, and the gate
        #: that matters lives on the state file the workflows share.
        self.gate = gate
        self.memory = memory
        self.channel = channel
        self.roots = dict(roots or {})
        self.budget = int(budget)
        #: Per session, not per process: a daemon serving two chats must not let one
        #: chat's dispatches spend the other's budget, and a new turn in one chat must
        #: not be refused because of what it did this morning.
        self.dispatched: Dict[str, int] = {}
        self.depth = 0
        self.session = ""
        #: Why a team that exists in the tree is not installed here. A tool that
        #: silently offers seven of ten teams looks complete and is not.
        self.notes: Dict[str, str] = {}
        #: The clients this runtime built, handed to the bridge for the teams that
        #: declare them. Empty means a team that needs one reports unavailable.
        self.adapters: Dict[str, Any] = {}

    # ------------------------------------------------------------------ bridge
    def _bridge(self) -> Any:
        from types import SimpleNamespace

        from core.agents.orchestrator import SubAgentBridge
        from core.approval import AuditLog

        if self.registry is None or not len(self.registry):
            raise ToolError(
                "no teams are installed: pass a stage root or a workspace root so the "
                "runtime can build them, or there is nothing to dispatch to")
        # A gated dispatch must be audited or it does not run, and the bridge reads
        # the audit log off a runtime. The planner's runtime is the chat runtime, so
        # when there is no gate-bearing runtime here the log is opened on the gate's
        # own file - the same file the approval is spent from.
        gate = self.gate if self.gate is not None else getattr(self.runtime, "gate", None)
        runtime = self.runtime
        audit = getattr(runtime, "audit", None)
        if audit is None and gate is not None:
            audit = AuditLog(gate.path, redactor=getattr(runtime, "redactor", None))
            runtime = SimpleNamespace(audit=audit, gate=gate,
                                      redactor=getattr(runtime, "redactor", None))
        return SubAgentBridge(registry=self.registry, runtime=runtime, gate=gate,
                              redactor=getattr(runtime, "redactor", None),
                              memory=self.memory)

    def begin_run(self, session: str = "") -> None:
        """A new turn starts with a fresh budget for that session."""
        self.session = str(session or "")
        self.dispatched[self.session] = 0
        self.depth = 0

    def reset_run(self) -> None:  # kept for callers that only know "a run started"
        self.begin_run(self.session)

    # ------------------------------------------------------------------- calls
    async def execute(self, **kwargs: Any) -> Dict[str, Any]:
        action = str(kwargs.get("action") or "list")
        if action == "list":
            return self._list()
        if action != "run":
            raise ToolError(f"unknown dispatch_team action {action!r}")
        if self.depth > 0:
            # A team running its own goal must not dispatch another team: the
            # budget bounds a run, and this bounds the recursion inside it.
            return {"ok": False, "status": "refused", "untrusted": False,
                    "error": "a team cannot dispatch another team from inside its own run"}
        used = self.dispatched.get(self.session, 0)
        if used >= self.budget:
            return {"ok": False, "status": "refused", "untrusted": False,
                    "error": f"this run has already dispatched {used} teams "
                             f"(budget {self.budget}); finish what they returned or ask "
                             "the owner for another run"}
        team = str(kwargs.get("team") or "").strip()
        capability = str(kwargs.get("capability") or "").strip()
        inputs = kwargs.get("inputs") or {}
        if not team:
            raise ToolError("run needs a team")
        if not capability:
            raise ToolError("run needs a capability")
        if not isinstance(inputs, dict):
            raise ToolError("inputs must be an object")

        bridge = self._bridge()
        self.dispatched[self.session] = used + 1
        self.depth += 1
        try:
            result = bridge.run(
                capability, inputs, agent=team,
                adapters=self.adapters or None,
                approval_token=kwargs.get("approval_token") or None,
                stage_root=self.roots.get("stage"),
                workspace_root=self.roots.get("workspace"),
                extra_roots=self.roots.get("extra") or None,
            )
        finally:
            self.depth -= 1
        payload = {
            "ok": bool(getattr(result, "ok", False)),
            "status": str(getattr(result, "status", "")),
            "team": team,
            "capability": capability,
            "output": getattr(result, "output", None),
            "error": getattr(result, "error", ""),
            "untrusted": bool(getattr(result, "untrusted", False)),
            "dispatches_left": max(0, self.budget - self.dispatched.get(self.session, 0)),
        }
        if payload["status"] == "needs_approval":
            payload.update(self._ask_owner(team, capability, inputs, result))
        return payload

    def _list(self) -> Dict[str, Any]:
        if self.registry is None:
            return {"ok": True, "action": "list", "teams": [],
                    "note": "no roots were given, so no team is installed"}
        teams: List[Dict[str, Any]] = []
        for manifest in self.registry.manifests():
            teams.append({"team": manifest.name, "capabilities": sorted(manifest.capabilities),
                          "side_effects": manifest.side_effects,
                          "needs_approval": manifest.needs_approval})
        return {"ok": True, "action": "list", "teams": teams,
                "dispatches_left": max(0, self.budget - self.dispatched.get(self.session, 0)),
                "not_installed": dict(self.notes)}

    def _ask_owner(self, team: str, capability: str, inputs: Dict[str, Any],
                   result: Any) -> Dict[str, Any]:
        """Deliver the question, or say plainly that there is nobody to ask."""
        from core.agents.orchestrator import approval_binding

        channel = self.channel
        gate = self.gate if self.gate is not None else getattr(self.runtime, "gate", None)
        try:
            # The same binding the bridge refused on: plugin, capability and the
            # canonical digest of the payload, so the approval cannot be spent on a
            # different payload of the same team.
            manifest = self.registry.get(team).manifest
            binding = approval_binding(manifest, capability, inputs)
        except Exception as exc:  # noqa: BLE001 - a missing manifest is a refusal
            return {"awaiting_approval": False,
                    "note": f"the approval binding could not be built: {exc}"}
        if channel is None or gate is None:
            return {"awaiting_approval": False,
                    "note": "this team needs approval and no owner channel is "
                            "configured, so the dispatch stops here"}
        try:
            from core.approval import token_reference

            approval = gate.issue(binding, workflow_id=f"team:{team}")
            reference = token_reference(approval.token)
            channel.deliver_request(workflow_id=f"team:{team}", step_name=capability,
                                    binding=binding, expires_at=approval.expires_at,
                                    token_ref=reference, raw_token=approval.token)
        except Exception as exc:  # noqa: BLE001 - asking is not the dispatch
            return {"awaiting_approval": False,
                    "note": f"the approval could not be asked for: {exc}"}
        return {"awaiting_approval": True, "reference": reference,
                "note": "the owner has been asked; this turn ends here and the answer "
                        "arrives through the approval channel"}
