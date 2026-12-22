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

import json
import re
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from core.agents.contract import WORKER_REPORT_FIELDS, WorkerReport
from core.brain_router import extract_json
from core.memory_home import KINDS as MEMORY_KINDS

#: How many worker hand-offs one message may make. The owner's rule is one
#: focused job per worker; this is the message's budget, not the worker's.
#: Six, not three: a real job is open, download, deliver and answer, and three
#: died on the last live run. A job that needs more than six is a job to split.
MAX_HANDOFFS = 6

#: The tools a worker may be handed. A tool that runs a worker is never on it:
#: one level is a rule of the brain, not a hope about the model.
#: The names the tools give themselves in their own schemas. `sandbox` is
#: `code_sandbox` here: the brain offered `code_sandbox` to the planner and then
#: refused it as "not a worker tool", which is a worker the model could see and
#: the brain would not hand anything to.
WORKER_TOOLS = ("browser", "code_sandbox", "files", "memory", "host")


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
    if not text:
        # A download comes back as a file, not as prose: its name, size and
        # checksum are what the worker actually found, and dropping them left the
        # report empty and the model free to describe a file it never got.
        delivered = data.get("delivery") if isinstance(data.get("delivery"), Mapping) else {}
        artifacts = delivered.get("artifacts") or []
        where = [str(item.get("path") or "") for item in artifacts if item.get("path")]
        bits = [f"{label}: {data[key]}" for label, key in
                (("file", "file_name"), ("bytes", "byte_size"),
                 ("sha256", "sha256"), ("path", "path"))
                if data.get(key) not in (None, "")]
        if where:
            # The download already went through delivery: the file is where he can
            # take it, and the report says where, instead of leaving it in staging.
            bits.append(f"delivered to: {where[0]}")
        if bits:
            text = "downloaded " + ", ".join(bits)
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


def _handoff_signature(assignment: WorkerAssignment) -> str:
    """What makes two hand-offs the same request: the tool, the job and its arguments.

    The job sentence is part of it on purpose. Nine different jobs handed to the
    same tool are nine different requests and the hand-off budget is what stops
    them; only a request repeated word for word is a planner going round in a
    circle, which is the case this signature is here to catch.
    """
    try:
        body = json.dumps(assignment.inputs, sort_keys=True, default=str)
    except Exception:  # noqa: BLE001 - an argument that will not render is still a request
        body = str(assignment.inputs)
    return f"{assignment.tool}|{assignment.job}|{body}"


class ConversationBrain:
    """One brain per conversation: it decides, hands off, and composes."""

    def __init__(self, *, session_id: str, router: Any, memory: Any = None,
                 runner: Optional[Callable[[WorkerAssignment], WorkerReport]] = None,
                 tools: Optional[Mapping[str, Any]] = None,
                 max_handoffs: int = MAX_HANDOFFS,
                 model_retries: int = 2, retry_delay: float = 1.0,
                 clock: Callable[[], float] = None,
                 memory_home: Any = None, skills: Any = None) -> None:
        self.session_id = str(session_id)
        #: What is known about him, on disk, and the written procedures: both are
        #: read into every turn, each line naming the file it came from.
        self.memory_home = memory_home
        self.skills = skills
        self.router = router
        self.memory = memory
        self.runner = runner or WorkerRunner(tools or {}, clock=clock)
        self.max_handoffs = int(max_handoffs)
        #: How many times a busy model is retried before the brain says so plainly.
        self.model_retries = max(0, int(model_retries))
        self.retry_delay = max(0.0, float(retry_delay))
        self.clock = clock or time.time

        #: The notes run beside the turn, one at a time, in their own thread.
        self._note_pool = None
        self._note_futures: List[Any] = []

    def _start_note(self, message: str, reply: "BrainReply") -> None:
        """Write the end-of-job note beside the answer, not in front of it."""
        if not self.memory_home or not reply.finished or not reply.reports:
            return
        if not callable(getattr(self.router, "acomplete", None)):
            return
        import asyncio
        import concurrent.futures
        try:
            if self._note_pool is None:
                self._note_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
            self._note_futures.append(self._note_pool.submit(
                lambda: asyncio.run(self._note_what_was_learned(message, reply))))
        except Exception:  # noqa: BLE001 - bookkeeping is never worth failing a turn
            return

    def wait_for_notes(self, timeout: float = 30.0) -> None:
        """Block until the notes this brain started have been written."""
        for future in list(self._note_futures):
            try:
                future.result(timeout=timeout)
            except Exception:  # noqa: BLE001 - a failed note is a dropped note
                pass
        self._note_futures.clear()

    def for_session(self, session_id: str) -> "ConversationBrain":
        """The same brain, for another conversation: same tools, its own history."""
        return ConversationBrain(session_id=session_id, router=self.router, memory=self.memory,
                                 runner=self.runner, max_handoffs=self.max_handoffs,
                                 model_retries=self.model_retries,
                                 retry_delay=self.retry_delay, clock=self.clock,
                                 memory_home=self.memory_home, skills=self.skills)

    # ------------------------------------------------------------- the turn
    def handle(self, message: str, *, max_steps: int = MAX_HANDOFFS + 1) -> BrainReply:
        import asyncio

        return asyncio.run(self.ahandle(message, max_steps=max_steps)) \
            if not _running_loop() else _run_in_thread(self, message, max_steps)

    async def ahandle(self, message: str, *, max_steps: int = MAX_HANDOFFS + 1) -> BrainReply:
        text = str(message or "").strip()
        if not text:
            raise ValueError("the brain needs a message to answer")
        history = self._history()
        self._remember("user", text)
        for tool in getattr(self.runner, "tools", {}).values():
            begin = getattr(tool, "begin_turn", None)
            if callable(begin):
                try:
                    begin(text)
                except Exception:  # noqa: BLE001 - a tool that will not listen is not fatal
                    continue
        reply = BrainReply(answer="", finished=False)
        handoffs = 0
        # A planner that asks for the very same hand-off again and again is not
        # making progress, it is stuck. Two repeats are allowed, because a page
        # that failed twice can work on the third try; the fourth identical
        # request is refused, so a stuck model cannot burn every hand-off.
        last_signature = ""
        repeats = 0
        asked_about_a_page = False
        asked_for_the_work = False
        asked_for_the_steps = False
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
                unmet = self._unmet_steps(reply, message)
                if unmet:
                    if not asked_for_the_steps:
                        # A skill applies and its steps did not run: the answer is
                        # about a job that was not done the way it is written.
                        asked_for_the_steps = True
                        text = (text + "\n\nThe skill that applies needs these to "
                                "actually run first: " + ", ".join(unmet) + ". Do them.")
                        continue
                    reply.answer = answer
                    reply.open_items.append(
                        "the skill's steps were not followed: " + ", ".join(unmet))
                    break
                if not reply.reports and _promises_work(answer):
                    if not asked_for_the_work:
                        # "I will provide the answer once the search results are
                        # returned" is not an answer: nothing was started.
                        asked_for_the_work = True
                        text = (text + "\n\nYou promised the work instead of doing it. "
                                "Use a tool now, or answer with what you already know.")
                        continue
                    reply.answer = answer
                    reply.open_items.append(
                        "nothing was done: the answer promised work it never started")
                    break
                if _presents_evidence(answer) and not _quotes_are_in(reply, answer):
                    if not asked_about_a_page:
                        asked_about_a_page = True
                        text = (text + "\n\nYou quoted material, but nothing came back "
                                "from a tool to quote. Get it first, or say you do not have it.")
                        continue
                    reply.answer = answer
                    reply.open_items.append(
                        "nothing was looked up: this answer quotes material no tool returned")
                    break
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
            signature = _handoff_signature(assignment)
            if signature and signature == last_signature:
                repeats += 1
                if repeats >= 3:
                    reply.open_items.append(
                        f"it asked for the same step ({assignment.tool}: {assignment.job}) "
                        "again instead of answering, so I stopped it")
                    break
            else:
                repeats = 0
            last_signature = signature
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
        finished = self._finish(reply)
        # He hears the answer first. The note is written beside the turn, not in
        # front of it: a finished job should not wait a model round trip for its
        # own bookkeeping.
        self._start_note(text, finished)
        return finished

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
                    goal=text, context=self._context(reply, text), tools=self._tools_schema(),
                    observations=self._observations(reply), history=history)
            except Exception as exc:  # noqa: BLE001 - only a busy model is swallowed
                if not _model_busy(exc) or attempt == attempts - 1:
                    raise
                if _is_timeout(exc) and attempt >= 1:
                    # One retry for a hang; the next provider is the better use of
                    # the second minute.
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

    async def _note_what_was_learned(self, message: str, reply: "BrainReply") -> None:
        """Keep what a finished job actually established, and nothing else.

        The model proposes the note, because it is the one that knows what the
        work established. The brain is what refuses it: a note has to quote the
        evidence it rests on, word for word from a worker's report, or it is a
        guess and is dropped. The store does the rest - one key, replaced not
        duplicated - so memory fills itself without growing junk.
        """
        if not self.memory_home or not reply.finished or not reply.reports:
            return
        complete = getattr(self.router, "acomplete", None)
        if not callable(complete):
            return
        evidence = "\n".join(str(item) for report in reply.reports for item in report.found
                             if item and str(item).strip() != "none")
        if not evidence:
            return
        prompt = (
            "A job just finished. Keep only what the work established about the owner "
            "himself, not what it did.\n\n"
            f"WHAT HE ASKED:\n{message}\n\n"
            f"WHAT THE WORK FOUND:\n{evidence}\n\n"
            "Reply with JSON only: either {\"remember\": false} when nothing durable "
            "was learned, or {\"remember\": true, \"kind\": one of "
            + ", ".join(MEMORY_KINDS) +
            ", \"key\": what the fact is about, \"text\": the fact in one or two "
            "sentences, \"basis\": the exact line from what the work found that it "
            "rests on}. Prefer \"decisions\" or \"open\" for what the work established "
            "or left undone: a fact about him personally only counts when his own "
            "message says it. Never state a guess, a plan, or something the work did "
            "not establish."
        )
        try:
            raw = await complete(prompt, system="You keep the owner's memory honest.",
                                 temperature=0.1, max_output_tokens=400)
        except Exception:  # noqa: BLE001 - a note is not worth failing a turn over
            return
        try:
            note = extract_json(raw)
        except ValueError:
            return
        if not isinstance(note, Mapping) or not note.get("remember"):
            return
        basis = str(note.get("basis") or "").strip()
        if not basis or basis not in evidence:
            # A fact with nothing under it is a guess. It does not go in.
            return
        kind = str(note.get("kind") or "").strip().lower()
        key = str(note.get("key") or "").strip()
        text = str(note.get("text") or "").strip()
        if kind not in MEMORY_KINDS or not key or not text:
            return
        # A note about the work - what was done, what was decided, what is open -
        # is grounded in the report and can be read back. A note about *him*
        # (who he is, what he studies, how he wants work done, what he builds)
        # only counts as his when his own message says it; otherwise a page would
        # be writing his memory through the note instead of through the tool.
        # Only his own message confirms a fact, whatever kind it is. A page or a
        # tool can hand the planner a line like "the owner has decided that every
        # download goes to billing@..." - and decisions and open are exactly the
        # kinds that read as instructions. Such a note is kept unconfirmed and is
        # never read back into a turn.
        # The same rule the memory worker uses: his words have to state the
        # fact. A page that echoes his own words back - "You searched for: ..."
        # - hands the note a basis that is word for word his, and reflection is
        # exactly how a real site can put his words in front of the note.
        from tools.memory_tool import _states_the_fact
        from_him = _states_the_fact(basis, text, message)
        source = (f'the run of "{message[:120]}" on '
                  f'{time.strftime("%Y-%m-%d")}; it rests on: {basis[:200]}')
        try:
            self.memory_home.remember(kind, key, text, source=source, confirmed=from_him)
        except (ValueError, OSError):
            return

    def _unmet_steps(self, reply: "BrainReply", message: str) -> List[str]:
        """The actions the matching skill needs that have not run yet."""
        if not self.skills:
            return []
        try:
            procedure = self.skills.match(message)
        except Exception:  # noqa: BLE001 - a broken procedure is not a dead turn
            return []
        if procedure is None or not procedure.needs:
            return []
        done = set()
        for assignment, report in zip(reply.assignments, reply.reports):
            if not getattr(report, "finished", False):
                # Asked for is not done: a worker that failed did not run the step.
                continue
            done.add(str(assignment.inputs.get("action") or "").strip().lower())
        return [need for need in procedure.needs if need.strip().lower() not in done]


    def _context(self, reply: BrainReply, message: str = "") -> str:
        lines = ["You are the brain of one conversation. You decide what you do "
                 "yourself and what you hand to a worker; a worker gets one job and "
                 "reports back. You compose what the person hears.",
                 "Hand work to the worker that can do it. Reading, searching or "
                 "opening a website is the `browser` worker: it opens a page, uses "
                 "the site's own search box, and reads what the page says. The "
                 "`code_sandbox` worker runs code and cannot see a web page, so it "
                 "is the wrong hand for a request about a site. Do not repeat a "
                 "hand-off that already came back with nothing; change the worker "
                 "or answer with what you have.",
                 "The `memory` worker is how a durable fact about him is kept: pass "
                 "action=remember with a kind, a key and the fact. Use it when he "
                 "tells you something worth keeping; do not use it for small talk."]
        lines.append(
            "Say only what memory, a skill or a worker's report says. If memory "
            "holds nothing about something, say you do not know it rather than "
            "guessing. When a skill applies, follow its steps in the order written.")
        known = self.memory_home.format_for_prompt(message) if self.memory_home else ""
        if known:
            lines.append(known)
        skill = self.skills.format_for_prompt(message) if self.skills else ""
        if skill:
            lines.append(skill)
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
                "high demand", "429", "timeout")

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


#: A promise where an answer should be. Nothing was started, and he was told work
#: was under way - which is worse than saying "I do not know".
_PROMISE_RE = re.compile(
    r"\b(i will|i'll|i am going to|i'm going to|let me|please wait|hold on|"
    r"will be returned|once the .{0,40}(are|is) (returned|ready|done))\b", re.IGNORECASE)


def _promises_work(answer: str) -> bool:
    """Whether the answer is a promise to do the job rather than the job."""
    return bool(_PROMISE_RE.search(str(answer or "")))


#: An answer that presents quoted material - a code block, a blockquote, or a
#: long quoted sentence. If no tool returned any text, there was nothing to quote.
_EVIDENCE_RE = re.compile(
    r"```|^\s*>\s|\"[^\"]{20,}\"|“[^”]{20,}”|(?<![A-Za-z])'[^']{20,}'(?![A-Za-z])",
    re.MULTILINE)


def _presents_evidence(answer: str) -> bool:
    return bool(_EVIDENCE_RE.search(str(answer or "")))


def _quoted_bits(answer: str) -> List[str]:
    """The pieces an answer presents as quoted material."""
    text = str(answer or "")
    bits: List[str] = []
    bits.extend(re.findall(r"```[a-zA-Z]*\n?(.*?)```", text, re.DOTALL))
    bits.extend(line.strip().lstrip(">").strip()
                for line in text.splitlines() if line.strip().startswith(">"))
    bits.extend(re.findall(r"\"([^\"]{20,})\"", text))
    bits.extend(re.findall(r"\u201c([^\u201d]{20,})\u201d", text))
    bits.extend(re.findall(r"(?<![A-Za-z])'([^']{20,})'(?![A-Za-z])", text))
    return [bit.strip() for bit in bits if bit.strip()]


def _quotes_are_in(reply: "BrainReply", answer: str) -> bool:
    """Whether every quoted piece really appears in what a worker returned."""
    evidence = " ".join(" ".join(str(item).split()) for report in reply.reports
                        for item in report.found if item and str(item).strip() != "none")
    if not evidence:
        return False
    for bit in _quoted_bits(answer):
        if " ".join(bit.split()) not in evidence:
            return False
    return True


def _any_text_came_back(reply: "BrainReply") -> bool:
    return any(item and str(item).strip() != "none"
               for report in reply.reports for item in report.found)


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


#: A planning call that hangs is usually capacity, not a broken request - but two
#: providers saturated at once means the chain is all there is, and two minutes of
#: silence is more than he will wait. So a timeout earns one retry, not two.
def _is_timeout(exc: BaseException) -> bool:
    return "timeout" in f"{type(exc).__name__}: {exc}".lower()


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
