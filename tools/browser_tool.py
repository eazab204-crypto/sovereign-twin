"""The browser as a client a team can be handed, without a browser at boot.

The operator is a session, not a client: ``BrowserOperator`` needs a live
Playwright browser, so building one inside ``build_system`` would launch Chromium
on every boot, every ``--check`` and every daemon start - including the starts
that never read a page. This module is the thin thing in between.

- Nothing launches at construction. The tool exists, so a team that reads pages
  can install, and the launch waits for the first call that actually needs it.
- The first call launches once; every later call reuses the same session, so a
  run that reads five pages starts one browser, not five.
- A launch that fails is recorded here and reported to the caller, so the
  planner and ``--check`` both see the reason instead of a silent gap.
- ``close()`` is safe to call when nothing was ever launched, and a browser that
  did launch is closed exactly once.

The browser runs on its own thread with its own event loop. The callers that
need it are synchronous - a team plugin asks the adapter for a page and gets one
back - and a dispatch already runs inside a loop, so sharing that loop would
deadlock and ``asyncio.run`` would refuse to start.
"""

from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path
from typing import Any, Callable, Dict, Optional

#: How long one page read may take end to end, in seconds.
DEFAULT_TIMEOUT = 90.0


class BrowserApprovalBroker:
    """Ask the owner through the channel the daemon already feeds.

    A critical browser action is refused by the policy with a challenge that
    carries the token. Until this existed the challenge went nowhere: the tool
    told the model a question was pending and nobody was ever asked.

    The question is kept in memory only. The policy's token store is in memory
    too, so a token written to disk would be dead by the time a restarted process
    read it - persistence that cannot work is worse than none, and a plaintext
    token in a state file is worse than both. What survives a restart is the
    owner's yes, in the durable gate, which is where the channel records it.

    A released token is bound to the exact action it was issued for: observing the
    page after asking is the model's natural next step, and it must not spend the
    approval the click is waiting for.
    """

    def __init__(self, channel: Any, *, gate: Any = None) -> None:
        self.channel = channel
        self.gate = gate
        #: reference -> {"binding": ActionBinding, "token": str}. Keyed by the
        #: reference the caller is handed back, so the retry names the question it
        #: is answering and nothing has to map one tool's action name onto the
        #: policy's.
        self.pending: Dict[str, Dict[str, Any]] = {}
        #: The reference of the question asked most recently, which is the one the
        #: caller is told about.
        self.last_reference: str = ""

    # --------------------------------------------------------------- asking
    @staticmethod
    def key(action: str, target: str = "", path: str = "") -> str:
        return f"{action}|{target}|{path}"

    def ask(self, challenge: Any) -> str:
        """Deliver one challenge to the owner and return its reference."""
        from core.approval import ActionBinding, token_reference

        if self.channel is None:
            raise BrowserUnavailable(
                "this action needs the owner's approval and no approval channel is wired "
                "in this process, so it cannot be approved here")
        binding = ActionBinding(operation=str(getattr(challenge, "action", "") or "browser"),
                                target=str(getattr(challenge, "url", "") or
                                           getattr(challenge, "domain", "")),
                                path=str(getattr(challenge, "target_selector", "") or ""))
        reference = token_reference(binding)
        # Two tokens, on purpose. The policy's own token is what satisfies the
        # action, and it stays here until the owner answers. The durable gate's
        # token is what the owner's yes is recorded against, because that is the
        # gate the daemon's channel already grants.
        gate_token = ""
        if self.gate is not None:
            gate_token = str(self.gate.issue(binding).token)
        self.pending[reference] = {"binding": binding, "token": str(challenge.token)}
        self.last_reference = reference
        self.channel.deliver_request(
            workflow_id="browser",
            step_name=str(getattr(challenge, "action", "") or "browser"),
            binding=binding,
            expires_at=getattr(challenge, "expires_at", None),
            token_ref=reference,
            raw_token=gate_token or challenge.token,
        )
        return reference

    # ------------------------------------------------------------- answering
    def approved_token(self, reference: str = "", *, action: str = "",
                       path: str = "", target: str = "") -> Optional[str]:
        """The token for the question ``reference``, if the owner has said yes.

        The caller names the question it is retrying. Without a name nothing is
        released: an approval that could be collected by any action was the
        defect this replaces, and a click on one page must never spend the yes
        given for another.
        """
        if self.gate is None:
            return None
        entry = None
        key = str(reference or "")
        if key:
            entry = self.pending.get(key)
        else:
            # No reference: the caller is retrying the same action after a run
            # that ended, and a run that ended cannot carry one. Match the action
            # and the element instead - and refuse when two questions match, so a
            # yes given for one page is never spent on another.
            # Without a reference the action, the element *and* the page have to
            # agree. Matching on the action alone let a retry shaped for one page
            # collect another page's yes, which the policy then refuses as
            # tampered - so nothing ran unapproved, but his yes was spent and the
            # retry failed instead of asking again.
            candidates = [ref for ref, stored in self.pending.items()
                          if path and target
                          and stored["binding"].operation == action
                          and stored["binding"].path == path
                          and stored["binding"].target == target]
            if len(candidates) == 1:
                key = candidates[0]
                entry = self.pending[key]
        if entry is None:
            return None
        binding = entry["binding"]
        if not self.gate.live_token(binding):
            return None
        # The yes is spent against the binding it was granted for. A failure to
        # spend it is not swallowed: an approval that stays live is a second
        # action the owner never agreed to.
        self.gate.consume(binding)
        self.pending.pop(key, None)
        if self.last_reference == key:
            self.last_reference = ""
        return str(entry["token"])


class BrowserUnavailable(RuntimeError):
    """No browser here: the reason is on the exception and on the tool."""


class _BrowserThread:
    """One thread, one event loop, for the browser's whole life."""

    def __init__(self) -> None:
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

    def _start(self) -> asyncio.AbstractEventLoop:
        with self._lock:
            if self._loop is not None:
                return self._loop
            loop = asyncio.new_event_loop()
            thread = threading.Thread(target=self._serve, args=(loop,),
                                      name="browser-loop", daemon=True)
            thread.start()
            self._loop = loop
            self._thread = thread
            return loop

    @staticmethod
    def _serve(loop: asyncio.AbstractEventLoop) -> None:
        asyncio.set_event_loop(loop)
        loop.run_forever()

    def submit(self, coro: Any, timeout: Optional[float] = None) -> Any:
        loop = self._start()
        return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout)

    def stop(self) -> None:
        with self._lock:
            loop, thread = self._loop, self._thread
            self._loop, self._thread = None, None
        if loop is None:
            return
        loop.call_soon_threadsafe(loop.stop)
        if thread is not None:
            thread.join(timeout=5)
        try:
            loop.close()
        except RuntimeError:  # pragma: no cover - already closed by the thread
            pass


class BrowserTool:
    """A browser client: lazy launch, one session, a recorded reason when absent."""

    name = "browser"
    description = "reads pages through the browser operator; launches on first use"

    def __init__(
        self,
        settings: Any,
        *,
        redactor: Any = None,
        manager_factory: Optional[Callable[[], Any]] = None,
        operator_factory: Optional[Callable[[Any, Any, Any], Any]] = None,
        gate: Any = None,
        on_challenge: Optional[Callable[[Any], None]] = None,
        timeout: float = DEFAULT_TIMEOUT,
        text_limit: int = 4000,
    ) -> None:
        self.settings = settings
        self.redactor = redactor
        self.timeout = float(timeout)
        self.text_limit = int(text_limit)
        self._manager_factory = manager_factory
        #: The approval gate a critical action must satisfy, and the sink the
        #: question goes to. Both are set after boot by the same wiring that gives
        #: the teams theirs, because the gate lives on the state file.
        self.gate = gate
        self.on_challenge = on_challenge
        self.broker: Optional[BrowserApprovalBroker] = None
        #: The page the browser is on, so a retry that carries no reference can
        #: still say which page it is retrying on.
        self.last_url: str = ""
        #: The site the owner named. Reading and searching inside it is the work
        #: he asked for; the policy grades everything else as before. It belongs
        #: to one run: ``begin_run`` clears it, because the daemon builds one
        #: BrowserTool at boot and a scope that outlived its run would pin every
        #: later goal to the first site ever opened.
        self.scope: str = ""
        #: Which run the scope belongs to.
        self.run_id: str = ""
        #: A seam for tests: the operator a fake session is wrapped in. Production
        #: leaves it None and gets the console's own construction below.
        self._operator_factory = operator_factory
        self._manager: Any = None
        self._operator: Any = None
        self._thread: Optional[_BrowserThread] = None
        self._launch_attempted = False
        self._unavailable: Optional[str] = None
        self._closed = False
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- state
    @property
    def launched(self) -> bool:
        return self._operator is not None

    @property
    def unavailable(self) -> Optional[str]:
        """Why there is no browser here, or None when it is fine (or untried)."""
        return self._unavailable

    def describe(self) -> str:
        if self._closed:
            return "browser: closed"
        if self._unavailable:
            return f"browser: unavailable ({self._unavailable})"
        if self.launched:
            return "browser: launched"
        return "browser: not launched yet (starts on first use)"

    # ---------------------------------------------------------------- launch
    def _manager_for(self) -> Any:
        if self._manager is not None:
            return self._manager
        if self._manager_factory is not None:
            self._manager = self._manager_factory()
            return self._manager
        from core.browser.operator import BrowserConfig, BrowserSessionManager

        self._manager = BrowserSessionManager(BrowserConfig.from_settings(self.settings))
        return self._manager

    def _operator_for(self) -> Any:
        """The operator, launched once. Raises BrowserUnavailable with the reason."""
        if self._closed:
            raise BrowserUnavailable("this browser client is closed")
        with self._lock:
            if self._operator is not None:
                return self._operator
            if self._unavailable is not None:
                raise BrowserUnavailable(self._unavailable)
            self._launch_attempted = True
            thread = _BrowserThread()
            try:
                manager = self._manager_for()
                operator = thread.submit(self._open_operator(manager), timeout=self.timeout)
            except Exception as exc:  # noqa: BLE001 - a missing browser is a reason, not a crash
                thread.stop()
                self._unavailable = self._reason(exc)
                raise BrowserUnavailable(self._unavailable) from exc
            self._thread = thread
            self._operator = operator
            return operator

    async def _open_operator(self, manager: Any) -> Any:
        """The console's own construction, not a second and weaker one.

        Building the operator here with a bare ``manager.operator()`` gave the
        teams a default policy with no domain allowlist and no delivery engine,
        which is a different browser from the one the console drives. The session
        is still the manager's - that is what makes the launch lazy and shared.
        """
        session = await manager.session()
        if self._operator_factory is not None:
            return self._operator_factory(self.settings, session, self.redactor)
        from core.browser.operator import operator_from_settings

        # No gate on the policy itself: the policy's gate check is a second,
        # different approval model (a request granted per key and purpose), and
        # giving it one made every critical action fail with "approval denied"
        # even after the owner had said yes. The durable gate lives in the
        # broker, which is where the owner's answer is actually recorded.
        operator = operator_from_settings(self.settings, session, redactor=self.redactor,
                                          on_challenge=self.on_challenge,
                                          delivery=self._delivery_engine())
        if self.scope:
            operator.policy.set_scope(self.scope)
        return operator

    def _delivery_engine(self) -> Any:
        """The engine that decides which files may be uploaded or received.

        Without one the operator accepts an upload only from its own download
        directory, so a file the user actually has could not be sent. The engine
        is the console's own, rooted at the workspace.
        """
        try:
            from core.files.delivery import engine_from_settings

            return engine_from_settings(self.settings, self.redactor)
        except Exception:  # noqa: BLE001 - no engine means the narrower rule
            return None

    @staticmethod
    def _reason(exc: BaseException) -> str:
        text = str(exc).strip() or type(exc).__name__
        return f"{type(exc).__name__}: {text}"

    # ---------------------------------------------------------------- calls
    def fetch(self, url: str, *, workflow_id: str = "") -> Dict[str, Any]:
        """Read one page and report what was on it.

        The shape is the one the research team reads: ``summary``, ``url``,
        ``pagination_status``, ``complete``, ``artifact_path``. ``complete`` is
        False here on purpose - a single page proves a page was read, not that a
        walk over a site finished, and the team is told so rather than being
        handed a completion it did not earn.
        """
        operator = self._operator_for()
        try:
            navigated = self._thread.submit(self._navigate(operator, url), timeout=self.timeout)
            text = self._thread.submit(self._read_text(operator), timeout=self.timeout)
        except Exception as exc:  # noqa: BLE001 - a failed read is a result, not a crash
            raise BrowserUnavailable(self._reason(exc)) from exc
        if not text:
            # A page with no body text still has something to say: fall back to
            # what the operator saw, so a report is never silently empty.
            observed = self._thread.submit(
                operator.observe(include_screenshot=False), timeout=self.timeout)
            text = str(observed.get("text") or "")
        summary = text[: self.text_limit]
        final_url = str((navigated or {}).get("url") or url)
        return {
            "ok": True,
            "action": "fetch",
            "result": {
                "summary": summary,
                "url": final_url,
                "pagination_status": "single_page",
                "complete": False,
                "artifact_path": "",
                "workflow_id": workflow_id,
                "chars": len(text),
                "truncated": len(text) > self.text_limit,
            },
        }

    @staticmethod
    async def _navigate(operator: Any, url: str) -> Dict[str, Any]:
        return await operator.navigate(url)

    @staticmethod
    async def _read_text(operator: Any) -> str:
        """The page's own words, not the element map: what a reader wants."""
        page = await operator.page()
        return str(await page.evaluate("document.body ? document.body.innerText : ''") or "")

    def begin_run(self, run_id: str) -> str:
        """A new run starts with no site named.

        This is called once at the top of every run, and the run id is only a
        label: the session id does not change between two goals in one chat, so a
        reset that waited for it to change never happened at all.
        """
        key = str(run_id or "")
        if True:
            self.run_id = key
            self.scope = ""
            policy = getattr(self._operator, "policy", None) if self._operator is not None else None
            if policy is not None and hasattr(policy, "set_scope"):
                policy.set_scope("")
        return self.scope

    def set_scope(self, url: str) -> str:
        """Name the site this work is about, for the policy that grades it.

        The first site of the run wins, and a later open does not rename it. The
        model is what calls ``open``, so a scope that followed every navigation
        would hand an approved departure the same free rein on the new site: one
        yes, collected once, would quietly widen. Leaving the first site keeps
        asking, which is what the owner asked for.
        """
        if self.scope:
            return self.scope
        self.scope = str(url or "")
        operator = self._operator
        policy = getattr(operator, "policy", None) if operator is not None else None
        if policy is not None and hasattr(policy, "set_scope"):
            return str(policy.set_scope(self.scope))
        return self.scope

    def set_approval_channel(self, channel: Any, *, gate: Any = None) -> None:
        """Wire the owner's channel, so a critical action can actually be asked.

        Without this the tool can only refuse: the policy issues a challenge and
        there is nowhere for it to go.
        """
        self.gate = gate if gate is not None else self.gate
        self.broker = BrowserApprovalBroker(channel, gate=self.gate)
        self.on_challenge = self.broker.ask
        # An operator built before this call already captured the sink, so a
        # browser started early would keep asking nobody.
        operator = self._operator
        policy = getattr(operator, "policy", None) if operator is not None else None
        if policy is not None:
            policy.on_challenge = self.broker.ask

    def take_approved_token(self, reference: str = "", *, action: str = "",
                            path: str = "", target: str = "") -> Optional[str]:
        """The token for the question the caller is retrying, if he said yes.

        A reference names it exactly. Without one the action and the element do,
        which is what lets a run that ended - and so could not carry a reference
        forward - still collect the answer to the question it asked.
        """
        if self.broker is None:
            return None
        return self.broker.approved_token(reference, action=action, path=path,
                                          target=target)

    def call(self, action: str, **kwargs: Any) -> Dict[str, Any]:
        """Run one operator action on the browser thread and return its dict.

        This is the door the planner uses: one browser, one session, every action
        the operator already implements, instead of the single `fetch` it could
        reach before. An action that needs approval raises ApprovalRequiredError
        from the policy, and the caller decides what to do with the question.
        """
        operator = self._operator_for()
        method = getattr(operator, action, None)
        if method is None or action.startswith("_"):
            raise BrowserUnavailable(f"the browser has no action named {action!r}")
        timeout = self.timeout * 2 if action in ("download", "upload_file") else self.timeout
        result = self._thread.submit(method(**kwargs), timeout=timeout)
        url = ""
        if isinstance(result, dict):
            url = str(result.get("url") or (result.get("observation") or {}).get("url") or "")
        if url:
            self.last_url = url
        return result

    def navigate(self, url: str, *, workflow_id: str = "") -> Dict[str, Any]:
        """The adapter's own entry point, kept so a caller may use either name."""
        return self.fetch(url, workflow_id=workflow_id)

    # ---------------------------------------------------------------- teardown
    def close(self) -> None:
        """Close the browser if one was launched. Safe to call twice, or never used."""
        if self._closed:
            return
        self._closed = True
        thread, manager = self._thread, self._manager
        self._thread, self._manager, self._operator = None, None, None
        if thread is not None and manager is not None:
            try:
                thread.submit(manager.close(), timeout=30)
            except Exception:  # noqa: BLE001 - a teardown that failed is still a teardown
                pass
        if thread is not None:
            thread.stop()

    def __enter__(self) -> "BrowserTool":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()
