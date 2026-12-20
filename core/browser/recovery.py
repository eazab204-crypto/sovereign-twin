"""Bounded retry, recovery and readiness for the browser operator.

The rule that shapes this module: a retry is only safe when repeating the work
cannot repeat its effect. A read can be repeated. A commit cannot, and once a
commit has been dispatched and its outcome is unknown, asking again is how an
order is placed twice.
"""

from __future__ import annotations

import asyncio
import math
import random
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, Optional, Tuple

#: HTTP statuses that mean "later", not "no".
RETRYABLE_STATUS = frozenset({429, 502, 503, 504})
#: Statuses that mean the answer will not change.
FINAL_STATUS = frozenset({400, 401, 403, 404, 405, 410, 422})

#: Driver messages that mean the page moved under us, not that the work failed.
#: Narrow on purpose: "navigation" and "stale" alone appear in errors that are
#: not transient, and retrying those would repeat work that cannot succeed.
TRANSIENT_MARKERS = (
    "detached", "execution context was destroyed", "context was destroyed",
    "target closed", "target page, context or browser has been closed",
    "frame was detached", "element is not attached", "net::err_",
)


class RecoveryError(RuntimeError):
    """Recovery refused to continue: the circuit is open, or the budget is spent."""


@dataclass(frozen=True)
class RecoveryConfig:
    """Every number here comes from outside, so every one is validated."""

    max_attempts: int = 3
    base_backoff_s: float = 0.05
    max_backoff_s: float = 1.0
    jitter: float = 0.0
    deadline_s: float = 10.0
    circuit_failures: int = 3
    circuit_cooldown_s: float = 30.0
    stability_polls: int = 3
    stability_timeout_s: float = 3.0
    poll_interval_s: float = 0.05


def number(value: Any, name: str, *, integral: bool = False,
           minimum: Optional[float] = None, maximum: Optional[float] = None) -> float:
    """A finite number from outside, or a refusal. ``bool`` is not a number."""
    if isinstance(value, bool):
        raise RecoveryError(f"{name} has to be a number, not a boolean")
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise RecoveryError(f"{name} has to be numeric, not {value!r}") from exc
    if not math.isfinite(result):
        raise RecoveryError(f"{name} has to be finite, not {value!r}")
    if integral and result != int(result):
        raise RecoveryError(f"{name} has to be a whole number, not {value!r}")
    if minimum is not None and result < minimum:
        raise RecoveryError(f"{name} has to be at least {minimum}, not {result}")
    if maximum is not None and result > maximum:
        raise RecoveryError(f"{name} has to be at most {maximum}, not {result}")
    return result


def build_config(**kwargs: Any) -> RecoveryConfig:
    """A validated config; anything unusable is refused before it runs."""
    base = RecoveryConfig()
    fields = {
        "max_attempts": (int(number(kwargs.get("max_attempts", base.max_attempts), "max_attempts",
                                   integral=True, minimum=1, maximum=10))),
        "base_backoff_s": number(kwargs.get("base_backoff_s", base.base_backoff_s), "base_backoff_s",
                                 minimum=0.0, maximum=60.0),
        "max_backoff_s": number(kwargs.get("max_backoff_s", base.max_backoff_s), "max_backoff_s",
                                minimum=0.0, maximum=120.0),
        "jitter": number(kwargs.get("jitter", base.jitter), "jitter", minimum=0.0, maximum=10.0),
        "deadline_s": number(kwargs.get("deadline_s", base.deadline_s), "deadline_s",
                             minimum=0.0, maximum=600.0),
        "circuit_failures": int(number(kwargs.get("circuit_failures", base.circuit_failures),
                                       "circuit_failures", integral=True, minimum=1, maximum=100)),
        "circuit_cooldown_s": number(kwargs.get("circuit_cooldown_s", base.circuit_cooldown_s),
                                     "circuit_cooldown_s", minimum=0.0, maximum=3600.0),
        "stability_polls": int(number(kwargs.get("stability_polls", base.stability_polls),
                                      "stability_polls", integral=True, minimum=1, maximum=50)),
        "stability_timeout_s": number(kwargs.get("stability_timeout_s", base.stability_timeout_s),
                                      "stability_timeout_s", minimum=0.0, maximum=120.0),
        "poll_interval_s": number(kwargs.get("poll_interval_s", base.poll_interval_s),
                                  "poll_interval_s", minimum=0.0, maximum=10.0),
    }
    if fields["max_backoff_s"] < fields["base_backoff_s"]:
        raise RecoveryError("max_backoff_s cannot be below base_backoff_s")
    return RecoveryConfig(**fields)


def classify(exc: BaseException) -> Tuple[bool, str]:
    """Whether repeating the work could help, and what kind of failure it was.

    The order matters: the typed refusals are checked first, because several of
    them subclass OSError or RuntimeError and would otherwise look transient.
    """
    from core.browser.credentials import DomainMismatch
    from core.browser.policy import BrowserPolicyError
    from core.browser.visual import VisualGroundingError

    from core.browser.som import SoMError

    if isinstance(exc, SoMError):
        # The page moved under the read. The caller re-observes before retrying;
        # a mutating action is never repeated, so this only helps a read.
        return True, "stale_dom"
    if isinstance(exc, DomainMismatch):
        return False, "domain"
    if isinstance(exc, VisualGroundingError):
        return False, "grounding"
    if isinstance(exc, BrowserPolicyError):
        # A refusal is the system working. Approval failures live here too.
        return False, "policy"
    status = getattr(exc, "status", None) or getattr(exc, "status_code", None)
    if isinstance(status, int):
        if status in FINAL_STATUS:
            return False, "http_final"
        if status in RETRYABLE_STATUS:
            return True, "http_transient"
    name = type(exc).__name__
    if name in ("BeforeunloadHold", "DialogHold"):
        return False, "beforeunload"
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return True, "timeout"
    if isinstance(exc, (ConnectionError, OSError)):
        return True, "network"
    message = str(exc).lower()
    if any(marker in message for marker in TRANSIENT_MARKERS):
        return True, "transient_dom"
    return False, "unknown"


class CircuitBreaker:
    """Per-host breaker: closed, open, half-open."""

    def __init__(self, *, failures: int = 3, cooldown_s: float = 30.0,
                 clock: Callable[[], float] = time.monotonic) -> None:
        # These two come from a config, and a config can be wrong.
        self.failures = int(number(failures, "circuit_failures", integral=True, minimum=1, maximum=100))
        self.cooldown_s = number(cooldown_s, "circuit_cooldown_s", minimum=0.0, maximum=3600.0)
        self.clock = clock
        self._state: Dict[str, Dict[str, float]] = {}

    def _entry(self, host: str) -> Dict[str, float]:
        return self._state.setdefault(host, {"count": 0.0, "opened_at": 0.0})

    def state(self, host: str) -> str:
        entry = self._entry(host)
        if entry["count"] < self.failures:
            return "closed"
        if self.clock() - entry["opened_at"] >= self.cooldown_s:
            return "half_open"
        return "open"

    def allow(self, host: str) -> bool:
        return self.state(host) != "open"

    def record_failure(self, host: str) -> None:
        entry = self._entry(host)
        entry["count"] += 1
        if entry["count"] >= self.failures:
            entry["opened_at"] = self.clock()

    def record_success(self, host: str) -> None:
        self._state[host] = {"count": 0.0, "opened_at": 0.0}


async def run(
    operation: Callable[[], Awaitable[Any]],
    *,
    config: RecoveryConfig,
    host: str = "",
    breaker: Optional[CircuitBreaker] = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    clock: Callable[[], float] = time.monotonic,
    rng: Callable[[], float] = random.random,
    repeatable: bool = False,
) -> Tuple[Any, Dict[str, Any]]:
    """Run one operation, retrying only what may safely be repeated.

    ``repeatable=False`` is for anything that has already been dispatched: the
    first failure is final, whatever its class, because a second attempt could
    repeat the effect.
    """
    started = clock()
    attempts = 0
    last_kind = ""
    while True:
        attempts += 1
        if breaker is not None and not breaker.allow(host):
            raise RecoveryError(f"the circuit for {host or 'this host'} is open")
        try:
            result = await operation()
        except BaseException as exc:  # noqa: BLE001 - the class decides, not the caller
            retryable, kind = classify(exc)
            last_kind = kind
            if not repeatable or not retryable:
                raise
            if breaker is not None:
                breaker.record_failure(host)
            elapsed = clock() - started
            if attempts >= config.max_attempts or elapsed >= config.deadline_s:
                raise
            delay = min(config.base_backoff_s * (2 ** (attempts - 1)), config.max_backoff_s)
            if config.jitter:
                delay += config.jitter * rng()
            if elapsed + delay > config.deadline_s:
                raise
            await sleep(delay)
            continue
        if breaker is not None:
            breaker.record_success(host)
        telemetry = {
            "attempts": attempts,
            "error_kind": last_kind,
            "stop_reason": "ok" if attempts == 1 else "recovered",
            "elapsed_ms": int((clock() - started) * 1000),
        }
        return result, telemetry


async def wait_for_stable_dom(
    sample: Callable[[], Awaitable[str]],
    *,
    config: RecoveryConfig,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Dict[str, Any]:
    """Wait until the page's hash stops moving, within a bounded window.

    A page with a clock or a ticker never settles, so the window is the answer:
    the caller gets the last hash it saw and a stop reason that says so.
    """
    started = clock()
    last = ""
    stable = 0
    polls = 0
    while polls < config.stability_polls:
        polls += 1
        current = str(await sample() or "")
        if not current:
            # A page that cannot report a hash has not settled: two empty answers
            # are two failures to look, not two matching ones.
            stable = 0
            last = ""
            if clock() - started >= config.stability_timeout_s:
                return {"stable": False, "hash": "", "polls": polls, "stop_reason": "no_hash"}
            await sleep(config.poll_interval_s)
            continue
        if current == last:
            stable += 1
        else:
            stable = 1
            last = current
        if stable >= 2:
            return {"stable": True, "hash": last, "polls": polls, "stop_reason": "stable"}
        if clock() - started >= config.stability_timeout_s:
            return {"stable": False, "hash": last, "polls": polls, "stop_reason": "timeout"}
        await sleep(config.poll_interval_s)
    # No sample ever produced a hash: that is "no_hash", not "max_polls".
    reason = "no_hash" if not last else "max_polls"
    return {"stable": False, "hash": last, "polls": polls, "stop_reason": reason}
