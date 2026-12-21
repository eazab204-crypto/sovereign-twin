"""Routing a task to one plugin, and running it inside the Phase 4 layer.

The router is deterministic on purpose. A capability maps to exactly one plugin,
and when it does not, the answer is a refusal that names what does exist - never
the first plugin that happened to register. A model that picks a plugin by
vibes is a model that can be talked into picking the wrong one.

The bridge is where a plugin meets the runtime it does not get to bypass: the
dispatch and its terminal status are audited through the hash chained log, the
approval floor is enforced through the durable gate with an ``ActionBinding`` for
the action, and a handoff between two teams is a saga whose steps are typed and
whose payloads are validated before the next one runs.
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from core.agents.contract import (
    credential_keys,
    AgentResult,
    ContractError,
    SubAgentManifest,
    validate_output,
    validate_payload,
)
from core.agents.registry import SubAgentRegistry
from core.agents.sandbox import AgentContext, named_root


class RoutingError(LookupError):
    """The task does not name one plugin this runtime can run."""


class UnknownCapability(RoutingError):
    """No registered plugin claims the capability."""


class AmbiguousCapability(RoutingError):
    """More than one plugin claims it, and none was named."""


class AgentRouter:
    """Capability to plugin, with every ambiguity refused."""

    def __init__(self, registry: SubAgentRegistry) -> None:
        self.registry = registry

    def route(self, task_type: str, *, agent: Optional[str] = None) -> SubAgentManifest:
        wanted = str(task_type).strip()
        if not wanted:
            raise UnknownCapability("the task names no capability")
        if agent:
            chosen = self.registry.get(agent).manifest
            if wanted not in chosen.capabilities:
                raise UnknownCapability(
                    f"{chosen.name} does not claim {wanted!r}; it claims "
                    f"{sorted(chosen.capabilities)}")
            return chosen
        claimants = self.registry.capabilities().get(wanted, [])
        if not claimants:
            raise UnknownCapability(
                f"no sub-agent claims {wanted!r}; this runtime knows "
                f"{sorted(self.registry.capabilities())}")
        if len(claimants) > 1:
            raise AmbiguousCapability(
                f"{wanted!r} is claimed by {claimants}; name the agent explicitly rather than "
                "letting this runtime pick one")
        return self.registry.get(claimants[0]).manifest


def approval_binding(manifest: SubAgentManifest, task_type: str,
                     inputs: Mapping[str, Any]) -> Any:
    """The exact action an approval is for: plugin, capability, tier and payload.

    Phase 4 binds an approval to the action it was issued for. A sub-agent action
    is the plugin, the capability and the *payload*, so the payload's canonical
    digest goes into the binding: an approval for one target cannot be spent on a
    different target on the same plugin, which is the whole point of binding it.
    The digest is over canonical JSON, so the same inputs produce the same binding
    in a process that restarts.
    """
    import hashlib

    from core.approval import ActionBinding, canonical

    payload = hashlib.sha256(
        canonical(dict(inputs or {})).encode("utf-8")).hexdigest()[:32]
    return ActionBinding(operation=str(task_type), target=str(manifest.name),
                         path=f"{manifest.side_effects}:{payload}")


#: The receipt a saga leaves behind for the step it has just spent an approval
#: for. It is a ContextVar rather than an entry in the saga's context: that dict
#: is persisted as JSON, and a live object in it would be a receipt a restart
#: could resurrect.
import contextvars as _contextvars

_ACTIVE_RECEIPT: "contextvars.ContextVar[Optional[ConsumedApproval]]" = _contextvars.ContextVar(
    "subagent_approval_receipt", default=None)


class ConsumedApproval:
    """A single-use proof that one approval was spent, for one binding.

    The bridge does not take a string that says "approved": a string is what the
    previous version took, and any caller could pass one. This object can only be
    made by the code that has just spent an approval, it names the binding it was
    spent for, and it can be claimed once.
    """

    __slots__ = ("binding_digest", "issuer", "_used")

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        raise TypeError(
            "a ConsumedApproval is issued by the saga after it spends an approval; "
            "there is no public constructor")

    @classmethod
    def _issue(cls, binding_digest: str, issuer: str) -> "ConsumedApproval":
        if not str(binding_digest or "").strip():
            raise ContractError("a receipt needs the binding it was spent for")
        receipt = object.__new__(cls)
        receipt.binding_digest = str(binding_digest)
        receipt.issuer = str(issuer or "unknown")
        receipt._used = False
        return receipt

    def claim(self, expected_digest: str) -> None:
        """Spend this receipt for the action being dispatched, once."""
        if self._used:
            raise ContractError(
                f"this approval was already spent on {self.binding_digest[:32]}; a receipt is "
                "single use")
        if str(expected_digest) != self.binding_digest:
            raise ContractError(
                f"the receipt is for {self.binding_digest[:32]} and this dispatch is "
                f"{str(expected_digest)[:32]}: an approval for one action does not approve "
                "another")
        self._used = True


def active_receipt() -> Optional["ConsumedApproval"]:
    """The receipt for the step running right now, or None outside a saga."""
    return _ACTIVE_RECEIPT.get()


@contextmanager
def receipt_for(binding_digest: str, issuer: str) -> Any:
    """Hold a fresh receipt for one step's execution, and clear it afterwards."""
    token = _ACTIVE_RECEIPT.set(ConsumedApproval._issue(binding_digest, issuer))
    try:
        yield
    finally:
        _ACTIVE_RECEIPT.reset(token)


class SubAgentBridge:
    """Runs one plugin task through the runtime's own durability and audit."""

    def __init__(self, *, registry: SubAgentRegistry, runtime: Any = None,
                 redactor: Any = None, gate: Any = None,
                 memory: Any = None,
                 clock: Callable[[], float] = None) -> None:
        import time as _time

        self.registry = registry
        #: Where a dispatch leaves a trace. A team that runs and is forgotten is a
        #: team the next session cannot learn from; the bridge is the only place
        #: that sees every dispatch, so it is where the line is written.
        self.memory = memory
        self.router = AgentRouter(registry)
        self.runtime = runtime
        self.redactor = redactor if redactor is not None else getattr(runtime, "redactor", None)
        self.gate = gate if gate is not None else getattr(runtime, "gate", None)
        self.clock = clock or _time.time
        self._anchor_reconciled = False

    def _remember(self, kind: str, subject: str, status: str, *,
                  detail: str = "") -> None:
        """One run line about a team, and never a reason for the run to fail."""
        writer = getattr(self.memory, "record_run", None)
        if not callable(writer):
            return
        try:
            writer(kind, subject, status, detail=detail)
        except Exception:  # noqa: BLE001 - the dispatch already happened
            pass

    def _redact(self, text: Any) -> str:
        redact = getattr(self.redactor, "redact", None)
        return str(redact(str(text))) if callable(redact) else str(text)

    # ------------------------------------------------------------------ audit
    def _audit(self, event: str, *, critical: bool = False, **fields: Any) -> None:
        audit = getattr(self.runtime, "audit", None)
        if audit is None:
            if critical:
                raise ContractError(
                    "this dispatch needs an audit record and there is no audit log to write "
                    "it to, so it does not run")
            return
        redact = getattr(self.redactor, "redact", None)
        clean = (lambda text: str(redact(text))) if callable(redact) else str
        safe = {key: clean(value) if isinstance(value, str) else value
                for key, value in fields.items()}
        try:
            audit.append(event, **safe)
        except Exception as exc:  # noqa: BLE001 - a refused audit is a refusal
            if critical:
                # An allowed gated action with no audit record is the one failure
                # this must not swallow: the record is the evidence it happened.
                raise ContractError(
                    f"the audit record for {event} could not be written ({exc}); the action "
                    "does not run") from exc

    @contextmanager
    def _locked(self) -> Any:
        """Hold the runtime's state lock for one invocation, when there is one.

        A bridge run mutates the same state a saga does, so it runs under the same
        lock. A lock this process already holds is not re-entered: ``flock`` on a
        second descriptor in the same process would block against ourselves.
        """
        runtime = self.runtime
        if runtime is None:
            yield
            return
        lock = getattr(runtime, "state_lock", None)
        if lock is not None:
            if getattr(lock, "held", False):
                yield
                return
            with lock:
                yield
            return
        directory = getattr(runtime, "state_dir", None)
        if directory is None:
            yield
            return
        from core.state_lock import StateLock

        with StateLock(directory):
            yield

    # ------------------------------------------------------------------- run
    def run(self, task_type: str, inputs: Mapping[str, Any], *,
            agent: Optional[str] = None,
            tools: Optional[Mapping[str, Any]] = None,
            adapters: Optional[Mapping[str, Any]] = None,
            stage_root: Optional[Any] = None,
            workspace_root: Optional[Any] = None,
            untrusted: bool = False,
            approval_token: Optional[str] = None,
            workflow_id: str = "",
            approval_receipt: Optional["ConsumedApproval"] = None,
            extra_roots: Optional[Mapping[str, Any]] = None) -> AgentResult:
        """Route, validate, gate, run, validate the answer, audit it."""
        try:
            chosen = self.router.route(task_type, agent=agent)
        except (RoutingError, KeyError) as exc:
            self._audit("subagent_routing_refused", decision="deny",
                        subject=str(task_type), detail=str(exc))
            raise
        # One lock around the whole dispatch. The audit record, the approval, the
        # plugin run and the output check are a single state change: a second
        # dispatch that could see half of it would be seeing a state this runtime
        # never has, and an approval spent while the lock is not held can be spent
        # twice.
        with self._locked():
            self._reconcile_anchor_once()
            result = self._dispatch(chosen, task_type, inputs, tools=tools, adapters=adapters,
                                    stage_root=stage_root, workspace_root=workspace_root,
                                    untrusted=untrusted, approval_token=approval_token,
                                    workflow_id=workflow_id,
                                    approval_receipt=approval_receipt,
                                    extra_roots=extra_roots)
        # No project tag, for the same reason as the saga: a team does not know
        # the project, and a tag nobody reads is worse than no tag at all.
        self._remember("team", chosen.name, str(getattr(result, "status", "")),
                       detail=str(task_type))
        return result

    def _dispatch(self, chosen: SubAgentManifest, task_type: str,
                  inputs: Mapping[str, Any], *, tools: Optional[Mapping[str, Any]],
                  adapters: Optional[Mapping[str, Any]], stage_root: Any,
                  workspace_root: Any, untrusted: bool,
                  approval_token: Optional[str], workflow_id: str,
                  approval_receipt: Optional["ConsumedApproval"] = None,
                  extra_roots: Optional[Mapping[str, Any]] = None) -> AgentResult:
        """The dispatch itself, always called with the state lock held."""
        # The record comes first. For a gated plugin it is critical: if the audit
        # log is missing or refuses the write, the action does not run and the
        # approval is not spent finding that out afterwards.
        self._audit("subagent_dispatch", critical=chosen.needs_approval, decision="allow",
                    subject=chosen.name, detail=f"{task_type} on team {chosen.team}")
        offending = credential_keys(dict(inputs))
        if offending:
            self._audit("subagent_contract_refused", decision="deny", subject=chosen.name,
                        detail=f"credential-shaped input keys {sorted(set(offending))}")
            raise ContractError(
                f"the input carries credential-shaped keys {sorted(set(offending))}; a "
                "sub-agent is not handed a secret")
        try:
            validate_payload(chosen.input_schema, dict(inputs), path="input")
        except ContractError as exc:
            self._audit("subagent_contract_refused", decision="deny", subject=chosen.name,
                        detail=str(exc))
            raise

        # A saga step carries the host's own approval: the saga asked for it, bound
        # it to this exact payload through binding_for, and spent it before it
        # called this step. The proof is a receipt, not a string: it names the
        # binding it was spent for and it can be claimed once, so a caller cannot
        # talk its way past the gate and a receipt cannot be reused.
        if approval_receipt is not None:
            try:
                if not isinstance(approval_receipt, ConsumedApproval):
                    raise ContractError(
                        "an approval receipt has to be the one the saga issued for a spent "
                        f"approval, not {type(approval_receipt).__name__}")
                digest = approval_binding(chosen, task_type, inputs).digest()
                approval_receipt.claim(digest)
            except ContractError as exc:
                # A receipt that does not hold is a refusal, and a refusal a gated
                # action has to be able to point at afterwards.
                self._audit("subagent_gate_refused", critical=True, decision="deny",
                            subject=chosen.name, detail=self._redact(str(exc)))
                raise
            self._audit("subagent_gate_cleared", critical=True, decision="allow",
                        subject=chosen.name,
                        detail=f"{approval_receipt.issuer}: {digest[:32]}")
        elif chosen.needs_approval and not self._approved(chosen, task_type, inputs,
                                                          approval_token, workflow_id):
            self._audit("subagent_approval_required", decision="deny", subject=chosen.name,
                        detail=f"{chosen.side_effects} needs the owner")
            return AgentResult(
                ok=False, agent=chosen.name, team=chosen.team, status="needs_approval",
                output={}, untrusted=True,
                warnings=[f"{chosen.name} is gated: side_effects={chosen.side_effects}"],
                error="approval required before this agent may run")

        context = AgentContext(
            chosen, tools=tools, adapters=adapters, stage_root=stage_root,
            workspace_root=workspace_root, redactor=self.redactor,
            audit=getattr(self.runtime, "audit", None), untrusted=untrusted,
            inputs=dict(inputs), workflow_id=workflow_id, capability=str(task_type),
            extra_roots=extra_roots)
        plugin = self.registry.get(chosen.name)
        try:
            raw = plugin.run(context, dict(inputs))
        except ContractError as exc:
            detail = self._redact(str(exc))
            self._audit("subagent_failed", decision="deny", subject=chosen.name, detail=detail)
            return AgentResult(ok=False, agent=chosen.name, team=chosen.team, status="failed",
                               output={}, untrusted=context.untrusted, error=detail)
        except Exception as exc:  # noqa: BLE001 - a plugin's crash is its result, not ours
            detail = self._redact(f"{type(exc).__name__}: {exc}")
            self._audit("subagent_failed", decision="deny", subject=chosen.name, detail=detail)
            return AgentResult(ok=False, agent=chosen.name, team=chosen.team, status="failed",
                               output={}, untrusted=context.untrusted, error=detail)

        if not isinstance(raw, AgentResult):
            detail = (f"{chosen.name} returned {type(raw).__name__}, not an AgentResult")
            self._audit("subagent_output_refused", decision="deny", subject=chosen.name,
                        detail=detail)
            raise ContractError(detail)
        raw.untrusted = bool(raw.untrusted or context.untrusted)
        # An artifact a plugin returns is checked against the root that plugin
        # actually wrote into. Without this, a Wave-2 team with only its own root
        # and no stage or workspace root had its artifacts checked against nothing.
        roots = dict(extra_roots or {})
        artifact_root = (named_root(roots, chosen.team) or stage_root or workspace_root)
        try:
            result = validate_output(chosen, raw, redactor=self.redactor,
                                     artifact_root=artifact_root,
                                     capability=str(task_type or ""))
        except ContractError as exc:
            self._audit("subagent_output_refused", decision="deny", subject=chosen.name,
                        detail=str(exc))
            raise
        self._audit("subagent_completed", critical=chosen.needs_approval,
                    decision="allow" if result.ok else "deny",
                    subject=chosen.name, detail=result.status)
        return result

    def _reconcile_anchor_once(self) -> None:
        """Reconcile the audit anchor when the runtime offers it, once per bridge.

        The CLI runtime has no anchor to reconcile and says so by not exposing the
        method; a full runtime does, and a dispatch is a good moment to bring the
        anchor up to date. A failure here is recorded rather than raised: the
        anchor is the record of what happened, not permission to do it.
        """
        if self._anchor_reconciled:
            return
        self._anchor_reconciled = True
        reconcile = getattr(self.runtime, "reconcile_anchor", None)
        if not callable(reconcile):
            return
        try:
            outcome = reconcile()
        except Exception as exc:  # noqa: BLE001 - recorded, not swallowed silently
            self._audit("subagent_anchor_reconcile_failed", decision="deny",
                        detail=self._redact(f"{type(exc).__name__}: {exc}"))
            return
        self._audit("subagent_anchor_reconciled", decision="allow",
                    detail=str(outcome))

    # -------------------------------------------------------------- approval
    def _approved(self, manifest: SubAgentManifest, task_type: str,
                  inputs: Mapping[str, Any], token: Optional[str],
                  workflow_id: str) -> bool:
        if self.gate is None:
            return False
        from core.approval import ActionBinding

        binding = approval_binding(manifest, task_type, inputs)
        # The gate's own contract: ``consume(binding)`` spends a live approval for
        # exactly this action. The owner's answer arrives as a token, and granting
        # it is the gate's job - the bridge never holds a token of its own.
        if token:
            grant = getattr(self.gate, "grant", None)
            pending = getattr(self.gate, "pending_token", None)
            if callable(grant):
                if callable(pending):
                    # A token is a yes for *one* action. Granting a token issued
                    # for a different binding would approve that other action as a
                    # side effect, so the token is only granted when the gate says
                    # it is the pending one for this binding.
                    mine = pending(binding)
                    if mine is not None and str(mine) == str(token):
                        grant(str(token))
                else:
                    # A gate with no token lookup keeps its old contract: it can
                    # only be a test double, and the real gate always has one.
                    grant(str(token))
        consume = getattr(self.gate, "consume", None)
        if callable(consume) and bool(consume(binding)):
            return True
        issue = getattr(self.gate, "issue", None)
        if callable(issue):
            issue(binding, workflow_id=workflow_id)
        return False


def _types_agree(left: Any, right: Any) -> bool:
    """Whether two declared schema types can be the same value."""
    if left is None or right is None:
        return True
    left_set = set(left if isinstance(left, (list, tuple)) else [left])
    right_set = set(right if isinstance(right, (list, tuple)) else [right])
    return bool(left_set & right_set)


def _schema_compatible(producer: Mapping[str, Any], consumer: Mapping[str, Any],
                       path: str) -> str:
    """The first reason these two schemas cannot carry the same value, or ""."""
    if not isinstance(producer, Mapping) or not isinstance(consumer, Mapping):
        return ""
    if not _types_agree(producer.get("type"), consumer.get("type")):
        return (f"{path}: the step before produces {producer.get('type')!r} and the next takes "
                f"{consumer.get('type')!r}")
    accepted_enum = consumer.get("enum")
    produced_enum = producer.get("enum")
    if accepted_enum is not None:
        if produced_enum is None:
            # An unconstrained producer can emit anything, so nothing it produces is
            # guaranteed to be one of the values the next step accepts.
            return (f"{path}: the step before does not constrain its values to "
                    f"{list(accepted_enum)}")
        # Strict type equality: True is not 1 and False is not 0, whatever Python's
        # == says about them.
        extra = [value for value in produced_enum
                 if not any(type(value) is type(candidate) and value == candidate
                            for candidate in accepted_enum)]
        if extra:
            return (f"{path}: the step before can produce {extra}, which the next step does "
                    f"not accept ({list(accepted_enum)})")
    if consumer.get("type") == "array" and producer.get("type") == "array":
        inner = _schema_compatible(producer.get("items") or {}, consumer.get("items") or {},
                                   f"{path}[]")
        if inner:
            return inner
    if producer.get("type") == "object" and consumer.get("type") == "object":
        produced = producer.get("properties") or {}
        produced_required = set(producer.get("required") or ())
        accepted = consumer.get("properties") or {}
        for name in consumer.get("required") or ():
            if name not in produced:
                return (f"{path}.{name} is required by the next step and not declared by the "
                        "one before it")
            if name not in produced_required:
                return (f"{path}.{name} is required by the next step and only optional in the "
                        "one before it")
            inner = _schema_compatible(produced[name], accepted.get(name) or {},
                                       f"{path}.{name}")
            if inner:
                return inner
        # A shared property both declare is compared whether or not the consumer
        # requires it: when it is present, it has to be the same shape.
        for name, accepted_schema in accepted.items():
            if name in (consumer.get("required") or ()) or name not in produced:
                continue
            inner = _schema_compatible(produced[name], accepted_schema, f"{path}.{name}")
            if inner:
                return inner
    return ""


def check_handoff(previous: SubAgentManifest, following: SubAgentManifest) -> None:
    """Refuse a handoff whose output cannot be the next step's input.

    Checked when the pipeline is built, not when it runs: a pipeline that cannot
    type-check is a mistake in the plan, and finding out halfway through is how a
    saga ends up compensated for a reason that was knowable at the start.
    """
    out_properties = dict(previous.output_schema.get("properties") or {})
    out_required = set(previous.output_schema.get("required") or ())
    in_schema = following.input_schema
    in_properties = dict(in_schema.get("properties") or {})
    for name in in_schema.get("required") or ():
        if name in out_properties and name not in out_required:
            # Declared but optional upstream: the build would pass and the run
            # would fail whenever that step did not happen to produce it.
            raise ContractError(
                f"{following.name} requires {name!r}, and {previous.name} only declares it as "
                "an optional output, so this handoff cannot be relied on")
        if name not in out_properties:
            raise ContractError(
                f"{previous.name} does not produce {name!r}, which {following.name} requires: "
                f"it produces {sorted(out_properties)}")
        if not _types_agree(out_properties[name].get("type"),
                            (in_properties.get(name) or {}).get("type")):
            raise ContractError(
                f"{previous.name} produces {name!r} as {out_properties[name].get('type')!r} and "
                f"{following.name} takes it as {(in_properties.get(name) or {}).get('type')!r}")
        deeper = _schema_compatible(out_properties[name], in_properties.get(name) or {}, name)
        if deeper:
            raise ContractError(f"{previous.name} into {following.name}: {deeper}")


def project_handoff(schema: Mapping[str, Any], payload: Mapping[str, Any]) -> Dict[str, Any]:
    """The part of a handoff the next step declares, when its schema is strict.

    A handoff is a validated output handed to the next step. A schema with
    ``additionalProperties: False`` refuses keys it does not declare, so a
    producer with a richer answer than the consumer's input would make a pipeline
    that type-checks at build time refuse to run at the first handoff. The
    payload is projected to what the next step declares; a missing required key
    still fails that step's own validation, which is the check that matters.
    """
    given = dict(payload or {})
    if schema.get("additionalProperties", True) is not False:
        return given
    declared = set(schema.get("properties") or {})
    return {key: value for key, value in given.items() if key in declared}


def build_handoff_spec(name: str, steps: Sequence[Mapping[str, Any]], *,
                       bridge: SubAgentBridge, stage_root: Any = None,
                       workspace_root: Any = None,
                       tools: Optional[Mapping[str, Any]] = None,
                       adapters: Optional[Mapping[str, Any]] = None,
                       extra_roots: Optional[Mapping[str, Any]] = None) -> Any:
    """A saga whose steps hand one team's validated output to the next.

    The compatibility of every handoff is checked here, at build time, against the
    manifests: a pipeline like research -> media that asks media for something
    research does not produce is refused before anything runs. Each step then gets
    the same tools, adapters and roots the caller gave this function, so a step
    cannot run in a narrower or wider world than the pipeline was built for.
    """
    from core.saga import SagaSpec, SagaStep

    ordered = list(steps)
    if not ordered:
        raise ContractError("a handoff pipeline needs at least one step")
    manifests: List[SubAgentManifest] = []
    for index, step in enumerate(ordered):
        if not isinstance(step, Mapping):
            raise ContractError(f"step {index} is not an object")
        manifest = bridge.router.route(str(step.get("task_type") or ""),
                                       agent=step.get("agent"))
        if manifests:
            check_handoff(manifests[-1], manifest)
        manifests.append(manifest)

    #: Each step's validated output, for the step after it, keyed by the workflow
    #: and the step: one spec object can be run for two workflows, and a carry
    #: keyed by the step alone let the second workflow's step one see the first
    #: workflow's output. The saga stores a step's result but hands the next step
    #: only the workflow context, so the handoff is carried here - in this process
    #: only. A pipeline resumed in a new process starts with an empty carry and
    #: says so rather than running a step on nothing.
    carried: Dict[Tuple[str, int], Tuple[Dict[str, Any], bool]] = {}

    def make(index: int, step: Mapping[str, Any]) -> SagaStep:
        task_type = str(step.get("task_type") or "")
        agent = step.get("agent")
        label = str(step.get("name") or f"step{index}")
        manifest = manifests[index]

        def step_inputs(context: Dict[str, Any]) -> Dict[str, Any]:
            # ``in`` rather than a truthiness test: an upstream step that produced
            # an empty output must not silently fall back to the static inputs.
            if "__handoff__" in context:
                return project_handoff(manifest.input_schema,
                                       dict(context.get("__handoff__") or {}))
            key = (str(context.get("workflow_id") or ""), index)
            if key in carried:
                return project_handoff(manifest.input_schema, carried[key][0])
            if index:
                raise ContractError(
                    f"{label}: the step before it has produced nothing this process can see. "
                    "A handoff pipeline runs from its first step; a pipeline resumed after a "
                    "restart cannot pick up a handoff that only lived in the process that made it")
            return dict(step.get("inputs") or {})

        def execute(context: Dict[str, Any]) -> Dict[str, Any]:
            inputs = step_inputs(context)
            workflow = str(context.get("workflow_id") or "")
            # The taint travels with the handoff: the step before read a body
            # nobody wrote, so this step is acting on untrusted input even though
            # the workflow context it was handed says nothing about it.
            previous = carried.get((workflow, index))
            tainted = bool(context.get("untrusted")) or bool(previous[1] if previous else False)
            result = bridge.run(task_type, inputs, agent=agent,
                                tools=tools, adapters=adapters,
                                stage_root=stage_root, workspace_root=workspace_root,
                                untrusted=tainted,
                                workflow_id=workflow,
                                approval_receipt=active_receipt(),
                                extra_roots=extra_roots)
            payload = {"__handoff__": dict(result.output),
                       "untrusted": bool(result.untrusted or tainted),
                       "status": result.status}
            if result.status != "completed":
                raise ContractError(f"{label}: {result.agent} returned {result.status}: "
                                    f"{result.error}")
            # Only a completed step's output is carried: a failed step's empty or
            # partial answer must not become the next step's input. The taint is
            # stored as well as passed on, so a step whose own result does not
            # mention it still carries the upstream taint forward.
            carried[(workflow, index + 1)] = (dict(result.output),
                                              bool(result.untrusted or tainted))
            return payload

        def undo(context: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, Any]:
            return {"handoff": label, "reversed": False}

        def binding_for(context: Dict[str, Any]) -> Any:
            # The same inputs ``execute`` will use, so the approval is bound to the
            # payload the step actually runs with and to nothing else - including
            # the projection, which is part of what it runs with.
            return approval_binding(manifest, task_type, step_inputs(context))

        # A step that writes outside this machine is a pivot: there is no honest
        # way to claim it was undone, and it is never retried on an ambiguous
        # answer. ``requires_approval`` is the manifest's host floor, not its claim,
        # and a gated step without a binding is refused by the saga itself - so the
        # binding is built here rather than left to whoever assembles the spec.
        # A step that writes outside this machine has no honest undo, so it is a
        # pivot: the saga records that it cannot be reversed instead of calling a
        # compensation that would report ``reversed: False`` as if it were one.
        reversible = manifest.side_effects not in ("external_write", "destructive")
        return SagaStep(label, execute, undo if reversible else None,
                        idempotent=reversible,
                        # A write outside this machine cannot be undone and cannot
                        # be repeated, so a raise from it is the same fact a crash
                        # is: the effect may have landed, and only a person can say.
                        # The saga refuses a step that declares none of the three.
                        halts_on_raise=not reversible,
                        requires_approval=manifest.needs_approval,
                        binding_for=binding_for if manifest.needs_approval else None)

    return SagaSpec(name, tuple(make(index, step) for index, step in enumerate(ordered)))
