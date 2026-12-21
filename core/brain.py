"""Phase 1 of the revised roadmap: one brain, and workers for the jobs.

The shape this copies is the assistant the owner already uses: one thing holds
the conversation and decides, and everything that needs to go and do something
else is handed to a worker that comes back with an account of itself.

Three rules are the brain's own, and none of them is a worker's to decide:

* **the brain owns what he hears.** A worker's output is another process's words.
  It arrives as a report - did, found, changed, blocked, needs - and the brain
  composes the reply from it. The raw output is never forwarded, and a report
  that is not finished cannot become "done" on the way out.
* **one level.** A worker is handed one job and the tools that job needs. It is
  never handed the means to start another worker, and the dispatch budget is the
  second lock on the same door.
* **everything is recorded.** The message, the assignment, the report and the
  reply go into the conversation, and the run log gets a line per worker.

What is deliberately not here: the brain does not pick a team by itself. The
router decides, exactly as it does for the single-goal loop, so there is one
place that decides and not two.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from core.agents.contract import WORKER_REPORT_FIELDS, WorkerReport

#: How many worker hand-offs one message may make. The owner's rule is one
#: focused job per worker; this is the message's budget, not the worker's.
MAX_HANDOFFS = 3

#: The tools a worker may be handed. A tool that runs a worker is never on it:
#: one level is a rule of the brain, not a hope about the model.
#: The names the tools give themselves in their own schemas. `sandbox` is
#: `code_sandbox` here: the brain offered `code_sandbox` to the planner and then
#: refused it as "not a worker tool", which is a worker the model could see and
#: the brain would not hand anything to.
WORKER_TOOLS = ("browser", "code_sandbox", "files")


@dataclass(frozen=True)
class WorkerAssignment:
    """One job, for one worker: what to do, where, and what to come back with."""

    job: str
    tool: str
    inputs: Dict[str, Any] = field(default_factory=dict)
    #: The site, folder or repository this job is about. It is the worker's own
    #: scope: what it may touch, and what it must not wander out of.
    scope: str = ""
    #: The five things the report has to answer. Named here so the worker is told
    #: what a report is before it starts, not after it guessed.
    returns: Sequence[str] = WORKER_REPORT_FIELDS

    def as_dict(self) -> Dict[str, Any]:
        return {"job": self.job, "tool": self.tool, "inputs": dict(self.inputs),
                "scope": self.scope, "returns": list(self.returns)}


@dataclass
class BrainReply:
    """What the brain says back, and what it is standing on."""

    answer: str
    finished: bool
    reports: List[WorkerReport] = field(default_factory=list)
    assignments: List[WorkerAssignment] = field(default_factory=list)
    open_items: List[str] = field(default_factory=list)
    steps: List[Dict[str, Any]] = field(default_factory=list)

    def report(self, goal: str = "") -> Dict[str, Any]:
        """The brain's reply in the shape the console and the daemon already print."""
        return {
            "ok": bool(self.finished),
            "goal": goal,
            "answer": self.answer,
            "finished": self.finished,
            "open_items": list(self.open_items),
            "steps": list(self.steps),
            "reports": [report.as_dict() for report in self.reports],
            "assignments": [item.as_dict() for item in self.assignments],
            "review": {"passed": bool(self.finished), "revisions": 0,
                       "problems": list(self.open_items)},
        }

    def as_dict(self) -> Dict[str, Any]:
        return {
            "answer": self.answer,
            "finished": self.finished,
            "reports": [report.as_dict() for report in self.reports],
            "assignments": [item.as_dict() for item in self.assignments],
            "open_items": list(self.open_items),
            "steps": list(self.steps),
        }


class WorkerRunner:
    """Runs one assignment and comes back with a report.

    The default runner is a tool the brain already has: it is handed the
    assignment's tool, calls it with the assignment's inputs, and reads the five
    fields out of what came back. A runner that cannot say what it did says so in
    ``needs`` rather than leaving the report empty.
    """

    def __init__(self, tools: Mapping[str, Any], *, clock: Callable[[], float] = None) -> None:
        self.tools = dict(tools)
        self.clock = clock or time.time

    def __call__(self, assignment: WorkerAssignment) -> WorkerReport:
        tool = self.tools.get(assignment.tool)
        if tool is None:
            return WorkerReport(blocked=[f"there is no {assignment.tool} to hand this to"])
        if assignment.tool not in WORKER_TOOLS:
            # One level: a worker never gets the tool that runs workers.
            return WorkerReport(blocked=[f"{assignment.tool} is not a tool a worker may be given"])
        opened = ""
        inputs = dict(assignment.inputs)
        try:
            # A job that names a page and an action on it needs the page open
            # first. The planner says what it wants ("search this site for X"); the
            # worker is what knows the order.
            action = str(inputs.get("action") or "")
            url = str(inputs.get("url") or "")
            if assignment.tool == "browser" and url and action and action != "open":
                opener = dict(inputs, action="open")
                first = _execute(tool, opener)
                if isinstance(first, Mapping) and first.get("ok"):
                    opened = url
                    inputs.pop("url", None)
            if (assignment.tool == "browser" and action == "search"
                    and not inputs.get("selector") and not inputs.get("mark_id")):
                # "Search this site" does not name a box. The worker finds the
                # site's own search box in what the page offers, rather than
                # asking the planner to guess a selector it cannot see.
                selector = _find_search_box(tool)
                if selector:
                    inputs["selector"] = selector
            result = _execute(tool, inputs)
        except Exception as exc:  # noqa: BLE001 - a worker that fell over still reports
            return WorkerReport(did=[assignment.job], needs=[f"{type(exc).__name__}: {exc}"])
        report = report_from_tool_result(assignment, result)
        if opened:
            report = replace(report, did=[f"opened {opened}"] + [
                item for item in report.did if item != "none"])
        return report


def _find_search_box(tool: Any) -> str:
    """The site's own search box on the current page, as a selector, or ""."""
    try:
        seen = _execute(tool, {"action": "observe"})
    except Exception:  # noqa: BLE001 - no observation is no box, not a failure
        return ""
    elements = ((seen or {}).get("observation") or {}).get("elements") or []
    for element in elements:
        get = element.get if isinstance(element, Mapping) else lambda key, e=element: getattr(e, key, None)
        kind = str(get("input_type") or "").lower()
        role = str(get("role") or "").lower()
        tag = str(get("tag") or "").lower()
        if tag != "input" and kind == "" and role == "":
            continue
        if kind == "search" or role == "searchbox":
            return str(get("css_selector") or "")
    return ""


def _execute(tool: Any, inputs: Mapping[str, Any]) -> Any:
    """One tool call, sync or async, without a second event loop."""
    import asyncio
    import inspect

    runner = getattr(tool, "execute", None) or getattr(tool, "safe_execute", None)
    if runner is None:
        raise TypeError("this tool has no execute")
    outcome = runner(**dict(inputs))
    if inspect.isawaitable(outcome):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(outcome)
        raise TypeError("a worker cannot be run inside a running event loop")
    return outcome


def report_from_tool_result(assignment: WorkerAssignment, result: Any) -> WorkerReport:
    """Read the five fields out of what a tool actually returned."""
    data: Dict[str, Any] = result if isinstance(result, Mapping) else {}
    if isinstance(data.get("report"), Mapping):
        # A dispatched team already answers in these fields; take them as given.
        return WorkerReport.from_output(data, status=str(data.get("status") or ""))
    ok = bool(data.get("ok"))
    status = str(data.get("status") or "")
    # What the page itself said, when the tool brought it back: the observation's
    # own text is the page, and the tool's `text` can be a summary of it.
    observation = data.get("observation") if isinstance(data.get("observation"), Mapping) else {}
    text = str(observation.get("text") or data.get("text") or "").strip()
    url = str(data.get("url") or observation.get("url") or "").strip()
    error = str(data.get("error") or "")
    did = [assignment.job] if assignment.job else []
    found: List[str] = []
    if text:
        # What the page or the tool said, as it said it, trimmed to a readable
        # length. It is data, not a conclusion: the brain composes the answer.
        found = [text[:1200]]
        if url and url not in text:
            # The address the worker actually read, from the tool's own result -
            # the guard checks a claim naming a page against this and nothing else.
            found = [f"url: {url}\n{text[:1200]}"]
    blocked: List[str] = []
    needs: List[str] = []
    if not ok:
        if status == "needs_approval":
            blocked = ["it stopped for the owner's approval before doing the work"]
            needs = [str(data.get("reference") or "his yes")]
        else:
            blocked = [error or f"the tool came back as {status or 'failed'}"]
    return WorkerReport(did=did or ["none"], found=found or ["none"], changed=["none"],
                        blocked=blocked or ["none"], needs=needs or ["none"])


class ConversationBrain:
    """One brain per conversation: it decides, hands off, and composes."""

    def __init__(self, *, session_id: str, router: Any, memory: Any = None,
                 runner: Optional[Callable[[WorkerAssignment], WorkerReport]] = None,
                 tools: Optional[Mapping[str, Any]] = None,
                 max_handoffs: int = MAX_HANDOFFS,
                 model_retries: int = 2, retry_delay: float = 1.0,
                 clock: Callable[[], float] = None) -> None:
        self.session_id = str(session_id)
        self.router = router
        self.memory = memory
        self.runner = runner or WorkerRunner(tools or {}, clock=clock)
        self.max_handoffs = int(max_handoffs)
        #: How many times a busy model is retried before the brain says so plainly.
        self.model_retries = max(0, int(model_retries))
        self.retry_delay = max(0.0, float(retry_delay))
        self.clock = clock or time.time

    def for_session(self, session_id: str) -> "ConversationBrain":
        """The same brain, for another conversation: same tools, its own history."""
        return ConversationBrain(session_id=session_id, router=self.router, memory=self.memory,
                                 runner=self.runner, max_handoffs=self.max_handoffs,
                                 model_retries=self.model_retries,
                                 retry_delay=self.retry_delay, clock=self.clock)

    # ------------------------------------------------------------- the turn
    def handle(self, message: str, *, max_steps: int = 4) -> BrainReply:
        import asyncio

        return asyncio.run(self.ahandle(message, max_steps=max_steps)) \
            if not _running_loop() else _run_in_thread(self, message, max_steps)

    async def ahandle(self, message: str, *, max_steps: int = 4) -> BrainReply:
        text = str(message or "").strip()
        if not text:
            raise ValueError("the brain needs a message to answer")
        history = self._history()
        self._remember("user", text)
        reply = BrainReply(answer="", finished=False)
        handoffs = 0
        asked_about_a_page = False
        for _ in range(max(1, int(max_steps))):
            try:
                decision = await self._plan(text, reply, history)
            except Exception as exc:  # noqa: BLE001 - a busy model is answered, not raised
                if not _model_busy(exc):
                    raise
                if reply.reports:
                    # The work is done; only the model's own words are missing. He
                    # gets what came back, plainly, rather than "nothing happened".
                    found = [item for report in reply.reports
                             for item in report.found if item != "none"]
                    reply.answer = ("The model is busy, so I cannot put this in my own words "
                                    "yet. What the work found:\n"
                                    + "\n".join(f"- {item}" for item in found[:3]))
                    reply.open_items.append("the model was busy, so this is the report itself")
                else:
                    reply.answer = ("The model is busy right now, so I could not start on that. "
                                    "Ask me again in a minute.")
                    reply.open_items.append("nothing was started: the model was busy every time")
                return self._finish(reply)
            if decision.get("type") != "tool_call":
                answer = str(decision.get("content") or "").strip()
                if _talks_about_a_site(answer) and not _grounded(reply, answer):
                    if not asked_about_a_page:
                        # It said what a page contains without one being opened, or
                        # about a page no worker touched. Ask once more, naming the gap.
                        asked_about_a_page = True
                        text = (text + "\n\nNothing has been looked up yet: use a tool to "
                                "open the site before saying what it contains.")
                        continue
                    reply.answer = answer
                    reply.open_items.append(
                        "nothing was looked up: this answer came from the model, "
                        "not from a page")
                    break
                reply.answer = answer
                break
            assignment = self._assignment(decision)
            if assignment is None:
                reply.steps.append({"tool": str(decision.get("tool") or ""),
                                    "refused": "not a worker tool"})
                continue
            if handoffs >= self.max_handoffs:
                reply.open_items.append(
                    f"the message asked for more than {self.max_handoffs} hand-offs; "
                    "the rest was not started")
                break
            handoffs += 1
            reply.assignments.append(assignment)
            # The runner is sync and may drive an async tool. It runs in a thread
            # so the tool gets its own event loop instead of finding this one.
            import asyncio

            report = await asyncio.to_thread(self.runner, assignment)
            reply.reports.append(report)
            reply.steps.append({"tool": assignment.tool, "job": assignment.job,
                                "finished": report.finished})
            self._record(assignment, report)
        return self._finish(reply)

    async def _plan(self, text: str, reply: BrainReply, history: List[Dict[str, str]]) -> Dict[str, Any]:
        """One planner decision, with a bounded wait when the model is busy.

        A free-tier model answers 503 UNAVAILABLE when it is saturated, and the
        provider's own words say the spike is temporary. Retrying twice is worth
        it; retrying forever is not. When it still fails, the brain says plainly
        that the model is busy instead of raising a stack of provider errors into
        the conversation - and it never invents an answer.
        """
        import asyncio

        attempts = max(1, int(self.model_retries) + 1)
        for attempt in range(attempts):
            try:
                return await self.router.aplan_tool_call(
                    goal=text, context=self._context(reply), tools=self._tools_schema(),
                    observations=self._observations(reply), history=history)
            except Exception as exc:  # noqa: BLE001 - only a busy model is swallowed
                if not _model_busy(exc) or attempt == attempts - 1:
                    raise
                await asyncio.sleep(_busy_wait(exc, self.retry_delay * (attempt + 1)))
        raise AssertionError("unreachable")

    # ---------------------------------------------------------- the reply
    def _finish(self, reply: BrainReply) -> BrainReply:
        """The brain owns what he hears: no raw output, and no false "done"."""
        for report in reply.reports:
            # He reads sentences, not a worker's internals. The detail stays in
            # the run record and in the report the caller can inspect.
            if report.missing:
                reply.open_items.append(
                    "the worker did not report: " + ", ".join(report.missing))
            for item in WorkerReport._real(report.blocked):
                reply.open_items.append(_plain_stop(item))
            for item in WorkerReport._real(report.needs):
                reply.open_items.append(_plain_need(item))
        reply.finished = not reply.open_items
        answer = reply.answer
        if not answer:
            answer = "I could not put an answer together from what came back."
        if reply.open_items:
            answer = (answer + "\n\n" if answer else "") + "Still open:\n" + "\n".join(
                f"- {item}" for item in reply.open_items)
        reply.answer = answer
        self._remember("assistant", answer)
        return reply

    # ------------------------------------------------------------- pieces
    def _assignment(self, decision: Mapping[str, Any]) -> Optional[WorkerAssignment]:
        tool = str(decision.get("tool") or "")
        if tool not in WORKER_TOOLS:
            return None
        arguments = dict(decision.get("arguments") or {})
        job = str(arguments.pop("job", "") or decision.get("job") or "").strip()
        if not job:
            job = f"use {tool} for this message"
        scope = str(arguments.pop("scope", "") or "")
        return WorkerAssignment(job=job, tool=tool, inputs=arguments, scope=scope)

    def _context(self, reply: BrainReply) -> str:
        lines = ["You are the brain of one conversation. You decide what you do "
                 "yourself and what you hand to a worker; a worker gets one job and "
                 "reports back. You compose what the person hears.",
                 "Hand work to the worker that can do it. Reading, searching or "
                 "opening a website is the `browser` worker: it opens a page, uses "
                 "the site's own search box, and reads what the page says. The "
                 "`code_sandbox` worker runs code and cannot see a web page, so it "
                 "is the wrong hand for a request about a site. Do not repeat a "
                 "hand-off that already came back with nothing; change the worker "
                 "or answer with what you have."]
        for report in reply.reports:
            lines.append("A worker reported:\n" + report.summary())
        return "\n\n".join(lines)

    def _observations(self, reply: BrainReply) -> List[str]:
        return [report.summary() for report in reply.reports]

    def _tools_schema(self) -> List[Dict[str, Any]]:
        schema = []
        for name, tool in sorted(getattr(self.runner, "tools", {}).items()):
            getter = getattr(tool, "schema", None)
            if callable(getter):
                try:
                    schema.append(getter())
                except Exception:  # noqa: BLE001 - a schema that will not render is not fatal
                    continue
        return schema

    def _history(self) -> List[Dict[str, str]]:
        reader = getattr(self.memory, "history_with_summary", None)
        if callable(reader):
            try:
                return reader(self.session_id, keep_recent=6)
            except Exception:  # noqa: BLE001 - no history is not a reason to fail
                return []
        return []

    def _remember(self, role: str, content: str) -> None:
        writer = getattr(self.memory, "add_message", None)
        if callable(writer):
            try:
                writer(self.session_id, role, content)
            except Exception:  # noqa: BLE001 - the conversation already happened
                return

    def _record(self, assignment: WorkerAssignment, report: WorkerReport) -> None:
        """The assignment and the report, written where a restart can read them.

        The reply object lives in memory and dies with the process, so the run log
        keeps the whole pair: what the worker was asked, and what it came back
        with. A later turn and a restarted daemon can both see it.
        """
        import json

        writer = getattr(self.memory, "record_run", None)
        if callable(writer):
            try:
                writer("worker", assignment.tool,
                       "completed" if report.finished else "blocked",
                       detail=json.dumps({"assignment": assignment.as_dict(),
                                          "report": report.as_dict()},
                                         sort_keys=True, ensure_ascii=False))
            except Exception:  # noqa: BLE001 - the work already happened
                return


#: The words a provider uses when it is saturated rather than broken.
BUSY_MARKERS = ("503", "UNAVAILABLE", "rate limit", "rate_limit", "quota",
                "high demand", "429")

#: Groq's own words on a 429: "Please try again in 38.3925s". Waiting the time
#: the provider names beats guessing: a free tier's minute has to pass.
_RETRY_AFTER_RE = re.compile(r"try again in (\d+(?:\.\d+)?)\s*s", re.IGNORECASE)

#: The longest the brain will sit quiet waiting for a busy model.
BUSY_WAIT_CAP = 60.0


def _busy_wait(exc: BaseException, default: float) -> float:
    """How long to wait for a busy model: its own hint when it gives one."""
    match = _RETRY_AFTER_RE.search(str(exc))
    if match:
        return min(BUSY_WAIT_CAP, max(0.0, float(match.group(1))))
    return max(0.0, float(default))


#: Words that make an answer a claim about what a page says. A model almost never
#: pastes the URL of a page it did not open, so a URL is not the test.
_SITE_TALK_RE = re.compile(
    r"\b(site|website|web ?page|page|homepage|url|listing|menu|article)\b", re.IGNORECASE)
_URL_RE = re.compile(r"https?://[^\s\"'<>)\]]+|www\.[^\s\"'<>)\]]", re.IGNORECASE)


def _talks_about_a_site(answer: str) -> bool:
    """Whether the answer says what some page contains."""
    text = str(answer or "")
    return bool(_SITE_TALK_RE.search(text) or _URL_RE.search(text))


def _grounded(reply: "BrainReply", answer: str) -> bool:
    """Whether what the answer says about pages came back from a worker.

    Two ways an answer can be ungrounded: no worker brought anything back at all,
    or the answer talks about a page no worker touched while it did bring
    something back - one good read does not vouch for a second invented site.
    """
    found = [item for report in reply.reports
             for item in report.found if item and str(item).strip() != "none"]
    if not found:
        return False
    # Only what a worker came back with counts. `did` is the model's own job
    # sentence and `scope` its own argument, so a job that merely names a URL
    # would vouch for a page nobody opened. The page's own URL arrives inside the
    # browser's observation text, which is worker-returned and safe to use.
    looked_at = " ".join(str(item) for item in found)
    for url in _URL_RE.findall(str(answer or "")):
        if url.rstrip("/.,)") not in looked_at:
            return False
    return True


def _model_busy(exc: BaseException) -> bool:
    """Whether this failure is a busy model, which is worth waiting for."""
    name = type(exc).__name__
    text = f"{name}: {exc}".lower()
    if name not in ("AllProvidersFailed", "BrainError", "ProviderError", "RateLimitError"):
        return False
    return any(marker.lower() in text for marker in BUSY_MARKERS)


def _plain_stop(reason: str) -> str:
    """A stop, in a sentence, without the worker's error text."""
    text = str(reason or "").lower()
    if "approval" in text:
        return "it stopped for your yes before it could carry on"
    if "timeout" in text:
        return "it ran out of time"
    if "login" in text or "sign in" in text:
        return "it hit a login it could not get past"
    return "it could not finish; the details are in the run record"


def _plain_need(need: str) -> str:
    """What he has to give, in a sentence."""
    text = str(need or "").lower()
    if "approval" in text or text.startswith("ref-"):
        return "it needs your yes before it can carry on"
    if "code" in text or "verification" in text:
        return "it needs the code the site sent you"
    return "it needs something only you can give; the details are in the run record"


def _running_loop() -> bool:
    import asyncio

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def _run_in_thread(brain: "ConversationBrain", message: str, max_steps: int) -> BrainReply:
    """A sync caller inside a running loop gets its own loop in a thread."""
    import asyncio
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(brain.ahandle(message, max_steps=max_steps))).result()
