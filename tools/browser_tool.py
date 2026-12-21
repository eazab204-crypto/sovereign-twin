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
import threading
from typing import Any, Callable, Dict, Optional

#: How long one page read may take end to end, in seconds.
DEFAULT_TIMEOUT = 90.0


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

        return operator_from_settings(self.settings, session, redactor=self.redactor,
                                      gate=self.gate, on_challenge=self.on_challenge,
                                      delivery=self._delivery_engine())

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
        return self._thread.submit(method(**kwargs), timeout=timeout)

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
