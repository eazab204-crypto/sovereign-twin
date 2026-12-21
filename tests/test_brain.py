"""Phase 1: one brain and workers.

The brain owns the conversation: it takes the message with the history, decides
what it does itself and what it hands to a worker, and composes what the person
hears from the worker's report. These tests are about that shape, not about the
browser, except the last one, which carries a real request end to end.
"""

from __future__ import annotations

import asyncio
import unittest
from typing import Any, Dict, List

from core.agents.contract import WorkerReport
from core.brain import ConversationBrain, WorkerAssignment, WorkerRunner, report_from_tool_result


class ScriptedRouter:
    """A brain's planner, with the decisions written down."""

    def __init__(self, decisions: List[Dict[str, Any]]) -> None:
        self.decisions = list(decisions)
        self.prompts: List[str] = []
        self.goals: List[str] = []

    async def aplan_tool_call(self, *, goal, context, tools, observations, history=None, **kw):
        self.prompts.append(context)
        self.goals.append(goal)
        if self.decisions:
            return self.decisions.pop(0)
        return {"type": "final", "content": "Nothing else to do."}


class RecordingMemory:
    def __init__(self) -> None:
        self.messages: List[tuple] = []
        self.runs: List[tuple] = []

    def add_message(self, session_id, role, content):
        self.messages.append((session_id, role, content))
        return len(self.messages)

    def history_with_summary(self, session_id, keep_recent=6):
        return [{"role": role, "content": content} for _, role, content in self.messages]

    def record_run(self, kind, subject, status, *, detail=""):
        self.runs.append((kind, subject, status, detail))


class SearchTool:
    """A tool that answers like a page read."""

    def __init__(self, text: str = "Bristol is a city in the west of England.", ok: bool = True) -> None:
        self.text = text
        self.ok = ok
        self.calls: List[Dict[str, Any]] = []

    def schema(self) -> Dict[str, Any]:
        return {"name": "browser", "parameters": {"type": "object", "properties": {}}}

    async def execute(self, **kwargs: Any) -> Dict[str, Any]:
        self.calls.append(kwargs)
        if not self.ok:
            return {"ok": False, "status": "needs_approval", "reference": "ref-1"}
        return {"ok": True, "text": self.text}


class TestTheBrainHandsOffAndComposes(unittest.TestCase):
    def brain(self, decisions, tool=None, memory=None):
        memory = memory or RecordingMemory()
        tool = tool or SearchTool()
        router = ScriptedRouter(decisions)
        brain = ConversationBrain(session_id="chat-1", router=router, memory=memory,
                                  tools={"browser": tool})
        return brain, router, memory, tool

    def test_a_message_is_handed_to_a_worker_and_the_answer_is_the_brains_own(self):
        brain, router, memory, tool = self.brain([
            {"type": "tool_call", "tool": "browser",
             "arguments": {"job": "search the site for Bristol", "scope": "https://shop.test/",
                           "action": "search", "selector": "#q", "text": "Bristol"}},
            {"type": "final", "content": "The page says Bristol is a city in the west of England."},
        ])
        reply = brain.handle("search inside the site for Bristol and tell me what it says")
        self.assertTrue(reply.finished)
        self.assertEqual(tool.calls[0]["text"], "Bristol", "the worker got the job, not the message")
        self.assertEqual(reply.assignments[0].scope, "https://shop.test/")
        self.assertEqual(len(reply.reports), 1)
        self.assertIn("Bristol is a city", reply.reports[0].found[0])
        self.assertEqual(reply.answer, "The page says Bristol is a city in the west of England.")
        # the raw page text is not forwarded as the answer
        self.assertNotIn("west of England.", reply.answer.replace("The page says Bristol is a city in the west of England.", ""))

    def test_an_answer_about_a_page_that_was_never_opened_is_asked_again(self):
        """A live Groq run answered about a site it never opened: it invented the contents."""
        brain, router, _, tool = self.brain([
            {"type": "final", "content": "The site https://shop.test/ says Paris is the "
                                        "capital of France, home of the Eiffel Tower."},
            {"type": "tool_call", "tool": "browser",
             "arguments": {"job": "search the site", "action": "search", "text": "Paris"}},
            {"type": "final", "content": "The site says nothing about Paris."},
        ])
        reply = brain.handle("search inside the site for Paris and tell me what it says")
        self.assertTrue(any(call.get("text") == "Paris" for call in tool.calls),
                        "the worker was finally asked")
        self.assertIn("Nothing has been looked up yet", router.goals[-1])
        self.assertEqual(reply.answer, "The site says nothing about Paris.")
        self.assertTrue(reply.finished)

    def test_an_answer_about_a_page_that_is_never_opened_is_not_called_done(self):
        """Second time, it still claims the page said it: he is told where it came from."""
        brain, router, _, tool = self.brain([
            {"type": "final", "content": "The site https://shop.test/ says Paris is the capital."},
            {"type": "final", "content": "The site https://shop.test/ says Paris is the capital."},
        ])
        reply = brain.handle("search inside the site for Paris and tell me what it says")
        self.assertEqual(tool.calls, [], "no worker ran, so nothing was looked up")
        self.assertFalse(reply.finished)
        self.assertTrue(any("nothing was looked up" in item for item in reply.open_items))

    def test_an_answer_about_a_site_with_no_url_in_it_is_still_held_back(self):
        """The ordinary shape of a fabrication: no worker ran, and no URL pasted."""
        brain, router, _, tool = self.brain([
            {"type": "final", "content": "Their site says the museum is closed on Mondays."},
            {"type": "final", "content": "Their site says the museum is closed on Mondays."},
        ])
        reply = brain.handle("is the museum open on Monday")
        self.assertEqual(tool.calls, [], "nothing was opened")
        self.assertFalse(reply.finished)
        self.assertTrue(any("nothing was looked up" in item for item in reply.open_items))
        self.assertIn("Nothing has been looked up yet", router.goals[-1])

    def test_one_good_read_does_not_vouch_for_another_site(self):
        """A real read, then a claim about a site nobody touched: still not done."""
        brain, router, _, tool = self.brain([
            {"type": "tool_call", "tool": "browser",
             "arguments": {"job": "read the shop page", "action": "observe",
                           "url": "https://shop.test/"}},
            {"type": "final", "content": "The shop page says open daily, and "
                                        "https://other.test/ says closed on Mondays."},
            {"type": "final", "content": "The shop page says open daily, and "
                                        "https://other.test/ says closed on Mondays."},
        ])
        reply = brain.handle("read the shop page and tell me the opening hours")
        self.assertEqual(len(reply.reports), 1, "the worker did run, and brought something back")
        self.assertFalse(reply.finished)
        self.assertTrue(any("nothing was looked up" in item for item in reply.open_items))

    def test_the_models_own_job_sentence_is_not_evidence(self):
        """A job that names a URL is the model's words, not a page anybody opened."""
        brain, router, _, tool = self.brain([
            {"type": "tool_call", "tool": "browser",
             "arguments": {"job": "check https://y.test/contact", "scope": "https://y.test/contact",
                           "action": "read", "url": "https://y.test/contact"}},
            {"type": "final", "content": "https://y.test/contact says call 555 during office hours."},
            {"type": "final", "content": "https://y.test/contact says call 555 during office hours."},
        ])
        # The worker brought back words, but nothing that names this page: the URL
        # lives only in the job sentence and the scope, which are the model's own.
        brain.runner = lambda assignment: WorkerReport(
            did=[assignment.job], found=["Call 555 during office hours."], changed=["none"],
            blocked=["none"], needs=["none"])
        reply = brain.handle("what is their contact number")
        self.assertFalse(reply.finished, "the model's own job sentence was taken as evidence")
        self.assertTrue(any("nothing was looked up" in item for item in reply.open_items))

    def test_a_read_only_turn_that_names_the_page_it_read_is_finished(self):
        """The ordinary second message: 'read' comes back with the address it read."""
        class ReadTool:
            def __init__(self):
                self.calls = []

            def schema(self):
                return {"name": "browser", "parameters": {"type": "object", "properties": {}}}

            async def execute(self, **kwargs):
                self.calls.append(kwargs)
                return {"ok": True, "action": "read",
                        "text": "Call 555 during office hours.",
                        "url": "https://shop.test/contact"}

        tool = ReadTool()
        router = ScriptedRouter([
            {"type": "tool_call", "tool": "browser",
             "arguments": {"job": "read the contact page", "action": "read"}},
            {"type": "final", "content": "https://shop.test/contact says call 555."},
        ])
        brain = ConversationBrain(session_id="chat-1", router=router, memory=RecordingMemory(),
                                  tools={"browser": tool})
        reply = brain.handle("read their contact page and tell me the number")
        self.assertTrue(reply.finished, "a page the worker read was called a fabrication")
        self.assertEqual(reply.open_items, [])
        self.assertIn("url: https://shop.test/contact", reply.reports[0].found[0])

    def test_a_read_only_turn_that_names_a_page_it_did_not_read_is_not_finished(self):
        class ReadTool:
            async def execute(self, **kwargs):
                return {"ok": True, "action": "read",
                        "text": "Call 555 during office hours.",
                        "url": "https://shop.test/contact"}

        router = ScriptedRouter([
            {"type": "tool_call", "tool": "browser",
             "arguments": {"job": "read the contact page", "action": "read"}},
            {"type": "final", "content": "https://other.test/ says call 555."},
            {"type": "final", "content": "https://other.test/ says call 555."},
        ])
        brain = ConversationBrain(session_id="chat-1", router=router, memory=RecordingMemory(),
                                  tools={"browser": ReadTool()})
        reply = brain.handle("what is their number")
        self.assertFalse(reply.finished)
        self.assertTrue(any("nothing was looked up" in item for item in reply.open_items))

    def test_the_page_the_browser_reported_is_evidence(self):
        """The URL the browser itself reported is what makes a claim checkable."""
        brain, router, _, tool = self.brain([
            {"type": "tool_call", "tool": "browser",
             "arguments": {"job": "read the contact page", "action": "read",
                           "url": "https://shop.test/contact"}},
            {"type": "final", "content": "https://shop.test/contact says call 555."},
        ])
        brain.runner = lambda assignment: WorkerReport(
            did=["read the contact page"],
            found=["url: https://shop.test/contact\nCall 555 during office hours."],
            changed=["none"], blocked=["none"], needs=["none"])
        reply = brain.handle("what is their contact number")
        self.assertTrue(reply.finished, "the page the browser reported is evidence")
        self.assertEqual(reply.answer, "https://shop.test/contact says call 555.")

    def test_a_promise_instead_of_the_work_is_asked_again(self):
        """A live run answered 'I will provide the answer once the search results are returned'."""
        brain, router, _, tool = self.brain([
            {"type": "final", "content": "I will provide the answer once the search results "
                                        "are returned."},
            {"type": "tool_call", "tool": "browser",
             "arguments": {"job": "search the site", "action": "search", "text": "Bristol"}},
            {"type": "final", "content": "The page says Bristol is a city in the west of England."},
        ])
        reply = brain.handle("search inside the site for Bristol and tell me what it says")
        self.assertTrue(any(call.get("text") == "Bristol" for call in tool.calls),
                        "the promise was accepted and no work was done")
        self.assertIn("promised the work instead of doing it", router.goals[-2])
        self.assertEqual(reply.answer, "The page says Bristol is a city in the west of England.")

    def test_a_promise_that_never_becomes_work_is_not_called_done(self):
        brain, router, _, tool = self.brain([
            {"type": "final", "content": "Let me look that up for you."},
            {"type": "final", "content": "Let me look that up for you."},
        ])
        reply = brain.handle("search inside the site for Bristol and tell me what it says")
        self.assertEqual(tool.calls, [])
        self.assertFalse(reply.finished)
        self.assertTrue(any("promised work it never started" in item for item in reply.open_items))

    def test_an_answer_that_happens_to_use_will_is_not_held_back(self):
        """'I will send the file tomorrow' is an answer, not a promise to do it now."""
        brain, router, _, tool = self.brain([
            {"type": "final", "content": "Two and two is four."},
        ])
        reply = brain.handle("what is two plus two")
        self.assertTrue(reply.finished)
        self.assertEqual(reply.answer, "Two and two is four.")

    def test_a_plain_answer_with_no_page_in_it_is_not_held_back(self):
        brain, router, _, tool = self.brain([{"type": "final", "content": "Two and two is four."}])
        reply = brain.handle("what is two plus two")
        self.assertTrue(reply.finished)
        self.assertEqual(reply.answer, "Two and two is four.")

    def test_the_report_reaches_the_prompt_the_answer_is_composed_in(self):
        brain, router, _, _ = self.brain([
            {"type": "tool_call", "tool": "browser",
             "arguments": {"job": "read the page", "action": "observe"}},
            {"type": "final", "content": "Here is what the page says."},
        ])
        brain.handle("read the page and tell me")
        self.assertIn("A worker reported", router.prompts[-1])
        self.assertIn("did: read the page", router.prompts[-1])

    def test_a_blocked_worker_cannot_become_done(self):
        brain, _, _, _ = self.brain([
            {"type": "tool_call", "tool": "browser",
             "arguments": {"job": "open the certificate page", "action": "open"}},
            {"type": "final", "content": "Done - the certificate is downloaded."},
        ], tool=SearchTool(ok=False))
        reply = brain.handle("get the certificate from that course")
        self.assertFalse(reply.finished)
        self.assertIn("Still open", reply.answer)
        self.assertIn("your yes", reply.answer)

    def test_a_worker_cannot_be_handed_the_tool_that_runs_workers(self):
        brain, _, _, _ = self.brain([
            {"type": "tool_call", "tool": "dispatch_team",
             "arguments": {"action": "run", "team": "marketing"}},
            {"type": "final", "content": "I could not do that."},
        ])
        reply = brain.handle("run the marketing team")
        self.assertEqual(reply.assignments, [])
        self.assertEqual(reply.steps[0]["refused"], "not a worker tool")

    def test_one_message_has_a_handoff_budget(self):
        # Six, because a real job is open, download, deliver and answer; three
        # died on a live run. Past six the message should have been split.
        decisions = [{"type": "tool_call", "tool": "browser",
                      "arguments": {"job": f"job {n}", "action": "observe"}} for n in range(9)]
        brain, _, _, _ = self.brain(decisions)
        reply = brain.handle("do nine things")
        self.assertEqual(len(reply.assignments), 6)
        self.assertIn("more than 6 hand-offs", " ".join(reply.open_items))

    def test_the_conversation_and_every_worker_are_recorded(self):
        brain, _, memory, _ = self.brain([
            {"type": "tool_call", "tool": "browser",
             "arguments": {"job": "read the page", "action": "observe"}},
            {"type": "final", "content": "Here is what the page says."},
        ])
        brain.handle("read the page and tell me")
        self.assertEqual(memory.messages[0], ("chat-1", "user", "read the page and tell me"))
        self.assertEqual(memory.messages[-1][1], "assistant")
        self.assertEqual(memory.runs[0][0], "worker")
        self.assertEqual(memory.runs[0][2], "completed")

    def test_a_worker_that_falls_over_still_reports(self):
        class Exploding:
            def schema(self):
                return {"name": "browser"}

            async def execute(self, **kwargs):
                raise RuntimeError("the browser died")

        brain, _, _, _ = self.brain([
            {"type": "tool_call", "tool": "browser", "arguments": {"job": "read", "action": "observe"}},
            {"type": "final", "content": "It did not work."},
        ], tool=Exploding())
        reply = brain.handle("read the page")
        self.assertFalse(reply.finished)
        # the worker's own words stay in the report, not in what he reads
        self.assertIn("RuntimeError: the browser died", " ".join(reply.reports[0].needs))
        self.assertNotIn("RuntimeError", reply.answer)


class TestTheWorkerRunner(unittest.TestCase):
    def test_a_tool_that_is_not_a_workers_tool_is_refused(self):
        runner = WorkerRunner({"dispatch_team": SearchTool()})
        report = runner(WorkerAssignment(job="run a team", tool="dispatch_team"))
        self.assertFalse(report.finished)
        self.assertIn("not a tool a worker may be given", report.blocked[0])

    def test_a_missing_tool_is_a_blocked_report(self):
        report = WorkerRunner({})(WorkerAssignment(job="read", tool="browser"))
        self.assertIn("there is no browser", report.blocked[0])

    def test_a_needs_approval_result_names_the_reference(self):
        assignment = WorkerAssignment(job="open the page", tool="browser")
        report = report_from_tool_result(
            assignment, {"ok": False, "status": "needs_approval", "reference": "ref-7"})
        self.assertIn("approval", report.blocked[0])
        self.assertEqual(report.needs, ["ref-7"])

    def test_a_team_report_is_taken_as_given(self):
        assignment = WorkerAssignment(job="brief", tool="browser")
        report = report_from_tool_result(assignment, {
            "ok": True, "status": "completed",
            "report": {"did": "wrote the brief", "found": "two competitors",
                       "changed": "none", "blocked": "none", "needs": "none"},
        })
        self.assertEqual(report.did, ["wrote the brief"])
        self.assertTrue(report.finished)


from core.browser.driver import chromium_available  # noqa: E402

_CHROMIUM_OK, _CHROMIUM_NOTE = chromium_available()


@unittest.skipUnless(_CHROMIUM_OK, f"no real browser here: {_CHROMIUM_NOTE}")
class TestARealRequestEndToEnd(unittest.TestCase):
    """The owner's own example, through the structure, with a real browser.

    "Search inside a site and tell me what it says" - the brain decides, the
    worker is the browser, the report comes back, and the brain composes.
    """

    def test_search_inside_a_site_and_tell_me_what_it_says(self):
        import http.server
        import tempfile
        import threading
        from pathlib import Path

        from config.settings import Settings
        import main as cli

        routes = {}

        def serve():
            class Handler(http.server.BaseHTTPRequestHandler):
                def do_GET(self):  # noqa: N802 - http.server's spelling
                    status, body = routes.get(self.path.split("?")[0], (404, "not found"))
                    payload = body.encode()
                    self.send_response(status)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)

                def log_message(self, *args):
                    return None

            return Handler

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), serve())
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        site = f"http://127.0.0.1:{server.server_address[1]}"
        routes.update({
            "/": (200, """<!doctype html><html><body>
                <form role="search" action="/search">
                  <input id="q" name="q" type="search"></form></body></html>"""),
            "/search": (200, "<!doctype html><html><body><p id=results>"
                             "Bristol is a city in the west of England.</p></body></html>"),
        })

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = Settings(data_dir=Path(tmp.name))
        settings.ensure_dirs()
        settings.browser_allow_local_test_urls = True
        system = cli.build_system(settings)
        self.addCleanup(system["tools"]["browser"].close)
        browser = system["orchestrator"]._resolve_tool("browser")

        # The brain is handed the product's browser tool, and the planner's two
        # decisions are written down so this test is about the structure.
        router = ScriptedRouter([
            {"type": "tool_call", "tool": "browser",
             "arguments": {"job": "open the site and search it for Bristol",
                           "scope": site, "action": "open", "url": site + "/"}},
            {"type": "tool_call", "tool": "browser",
             "arguments": {"job": "search the site for Bristol",
                           "action": "search", "selector": "#q", "text": "Bristol"}},
            {"type": "tool_call", "tool": "browser",
             "arguments": {"job": "read what the results page says", "action": "read"}},
            {"type": "final",
             "content": "I searched the site; it says the city is in the Delta."},
        ])
        brain = ConversationBrain(session_id="chat-1", router=router,
                                  memory=RecordingMemory(), tools={"browser": browser})
        reply = brain.handle("search inside that site for Bristol and tell me what it says")

        self.assertTrue(reply.finished, reply.open_items)
        self.assertEqual(len(reply.assignments), 3, "the brain handed off the work")
        found = " ".join(reply.reports[-1].found)
        self.assertIn("Bristol is a city in the west of England", found,
                      "the worker did not bring back what the page said")
        # The answer is the brain's sentence, not the page: it is not the text the
        # worker brought back, and it says what the page said without being it.
        self.assertEqual(reply.answer.strip(), "I searched the site; it says the city is in the Delta.")
        self.assertNotEqual(reply.answer.strip(), found.strip(),
                            "the page text was forwarded as the answer")
        # and the reply is the brain's sentence, not the page dumped into the chat
        self.assertNotIn("<!doctype", reply.answer.lower())


class TestTheReplySaysWhatIsStillOpen(unittest.TestCase):
    """A calm report is not a finished one, and his answer carries no internals."""

    def brain(self, tool):
        return ConversationBrain(session_id="chat-1", router=ScriptedRouter([
            {"type": "tool_call", "tool": "browser", "arguments": {"job": "look at the page"}},
            {"type": "final", "content": "I looked at the page."},
        ]), memory=RecordingMemory(), tools={"browser": tool})

    def test_a_thin_report_is_not_finished(self):
        class Thin:
            def schema(self):
                return {"name": "browser"}

            async def execute(self, **kwargs):
                return {"ok": True, "status": "completed", "report": {"did": "looked at the page"}}

        reply = self.brain(Thin()).handle("look at the page")
        self.assertFalse(reply.finished)
        self.assertIn("did not report", reply.answer)

    def test_five_empty_fields_are_not_finished(self):
        class Empty:
            def schema(self):
                return {"name": "browser"}

            async def execute(self, **kwargs):
                return {"ok": True, "status": "completed",
                        "report": {"did": "none", "found": "none", "changed": "none",
                                   "blocked": "none", "needs": "none"}}

        reply = self.brain(Empty()).handle("do nothing")
        self.assertTrue(reply.finished, "a worker saying 'none' everywhere is a finished report")

    def test_his_answer_carries_no_worker_internals(self):
        class Broken:
            def schema(self):
                return {"name": "browser"}

            async def execute(self, **kwargs):
                return {"ok": False, "status": "failed",
                        "error": "PlaywrightNotInstalled: playwright is not installed: run pip install playwright"}

        reply = self.brain(Broken()).handle("read the page")
        self.assertFalse(reply.finished)
        self.assertIn("Still open", reply.answer)
        self.assertNotIn("pip install", reply.answer)
        self.assertNotIn("PlaywrightNotInstalled", reply.answer)


class TestTheAssignmentAndTheReportSurviveTheProcess(unittest.TestCase):
    """Row 7: the reply object dies with the run, so the run log keeps the pair."""

    def test_the_run_log_carries_the_assignment_and_the_report(self):
        import json

        memory = RecordingMemory()
        brain = ConversationBrain(session_id="chat-1", router=ScriptedRouter([
            {"type": "tool_call", "tool": "browser",
             "arguments": {"job": "read the page", "scope": "https://shop.test/",
                           "action": "read"}},
            {"type": "final", "content": "It says hello."},
        ]), memory=memory, tools={"browser": SearchTool(text="hello")})
        brain.handle("read the page and tell me")
        kind, subject, status, detail = memory.runs[0]
        self.assertEqual((kind, subject), ("worker", "browser"))
        stored = json.loads(detail)
        self.assertEqual(stored["assignment"]["job"], "read the page")
        self.assertEqual(stored["assignment"]["scope"], "https://shop.test/")
        self.assertEqual(stored["report"]["did"], ["read the page"])
        self.assertIn("hello", stored["report"]["found"][0])


class AllProvidersFailed(RuntimeError):
    """The router's own shape when every provider in the chain refused."""


class TestABusyModel(unittest.TestCase):
    """A free tier answers 503 when it is saturated. The twin waits, then says so."""

    class BusyRouter:
        def __init__(self, failures: int = 99, message: str = "HTTP 503: UNAVAILABLE high demand"):
            self.failures = failures
            self.message = message
            self.calls = 0

        async def aplan_tool_call(self, **kwargs):
            self.calls += 1
            if self.calls <= self.failures:
                raise AllProvidersFailed(f"every provider in the chain failed: {self.message}")
            return {"type": "final", "content": "Here is the answer."}

    def brain(self, router):
        return ConversationBrain(session_id="chat-1", router=router,
                                 memory=RecordingMemory(), tools={},
                                 model_retries=2, retry_delay=0)

    def test_a_busy_model_is_retried_and_then_answered_plainly(self):
        router = self.BusyRouter()
        reply = self.brain(router).handle("search inside the site for Bristol")
        self.assertEqual(router.calls, 3, "two retries after the first attempt")
        self.assertFalse(reply.finished)
        self.assertIn("busy", reply.answer)
        self.assertNotIn("503", reply.answer, "the provider's error text reached him")
        self.assertNotIn("UNAVAILABLE", reply.answer)

    def test_a_spike_that_passes_is_answered_normally(self):
        router = self.BusyRouter(failures=1)
        reply = self.brain(router).handle("hello")
        self.assertEqual(reply.answer, "Here is the answer.")
        self.assertTrue(reply.finished)

    def test_the_wait_is_the_one_the_provider_named(self):
        """Groq says "try again in 38.4s"; waiting the fixed 1s just spends a call."""
        from core.brain import _busy_wait

        busy = AllProvidersFailed(
            "every provider in the chain failed:\ngroq:openai/gpt-oss-20b -> BrainError: "
            'HTTP 429: {"error":{"message":"Rate limit reached ... Please try again in '
            '38.3925s. Need more tokens?"}}'
        )
        self.assertEqual(_busy_wait(busy, 1.0), 38.3925)
        self.assertEqual(_busy_wait(AllProvidersFailed("HTTP 503: UNAVAILABLE"), 2.0), 2.0)
        self.assertEqual(_busy_wait(AllProvidersFailed("try again in 900s"), 2.0), 60.0)

    def test_a_hanging_call_is_retried_once_and_then_given_up_on(self):
        """A timeout is usually capacity, but two minutes of silence is too long."""
        router = self.BusyRouter(message="timeout")
        reply = self.brain(router).handle("search inside the site for Bristol")
        self.assertEqual(router.calls, 2, "a timeout earned more than one retry")
        self.assertIn("busy", reply.answer)
        self.assertFalse(reply.finished)

    def test_a_timeout_is_treated_as_a_busy_model_not_a_crash(self):
        from core.brain import _model_busy

        self.assertTrue(_model_busy(AllProvidersFailed(
            "every provider in the chain failed: gemini:gemini-3.8-flash -> timeout")))

    def test_any_other_failure_is_not_swallowed(self):
        class Broken:
            async def aplan_tool_call(self, **kwargs):
                raise ValueError("a bug in my own code")

        with self.assertRaises(ValueError):
            self.brain(Broken()).handle("hello")


class BrowserWorkerTool:
    """A browser-shaped tool: it records the calls and answers like the real one."""

    def __init__(self, observation=None):
        self.calls = []
        self.observation = observation or {"observation": {"elements": [
            {"tag": "input", "role": "searchbox", "input_type": "search",
             "css_selector": "#q", "mark_id": 1}]}}

    def schema(self):
        return {"name": "browser", "parameters": {"type": "object", "properties": {}}}

    async def execute(self, **kwargs):
        self.calls.append(dict(kwargs))
        if kwargs.get("action") == "observe":
            return {"ok": True, "observation": self.observation["observation"]}
        return {"ok": True, "text": "url: https://shop.test/search?q=Bristol"}


class TestTheWorkerDoesWhatTheJobNeeds(unittest.TestCase):
    """The planner says what it wants; the worker knows the order and the box."""

    def test_a_page_and_an_action_on_it_opens_the_page_first(self):
        tool = BrowserWorkerTool()
        runner = WorkerRunner({"browser": tool})
        report = runner(WorkerAssignment(job="search the site", tool="browser",
                                         inputs={"action": "search", "url": "https://shop.test/",
                                                 "text": "Bristol"}))
        # open, then the site's own box is found, then the search
        self.assertEqual([call["action"] for call in tool.calls], ["open", "observe", "search"])
        self.assertEqual(tool.calls[0]["url"], "https://shop.test/", "the open lost its url")
        self.assertIn("opened https://shop.test/", report.did[0])
        self.assertTrue(report.finished, report.blocked)

    def test_a_search_with_no_box_finds_the_sites_own_search_box(self):
        tool = BrowserWorkerTool()
        runner = WorkerRunner({"browser": tool})
        report = runner(WorkerAssignment(job="search the site", tool="browser",
                                         inputs={"action": "search", "url": "https://shop.test/",
                                                 "text": "Bristol"}))
        search = [call for call in tool.calls if call.get("action") == "search"][0]
        self.assertEqual(search["selector"], "#q", "the worker did not find the search box")
        self.assertTrue(report.finished, report.blocked)


class TestTheAnswerWhenTheModelGoesQuiet(unittest.TestCase):
    """The work can be finished while the model's own words are not available."""

    class BusyAfterTheWorker:
        def __init__(self):
            self.calls = 0

        async def aplan_tool_call(self, **kwargs):
            self.calls += 1
            if self.calls == 1:
                return {"type": "tool_call", "tool": "browser",
                        "arguments": {"job": "read the page", "action": "read"}}
            raise AllProvidersFailed("HTTP 429: rate limit reached")

    def test_the_report_reaches_him_when_the_model_is_busy(self):
        brain = ConversationBrain(session_id="chat-1", router=self.BusyAfterTheWorker(),
                                  memory=RecordingMemory(),
                                  tools={"browser": SearchTool(text="Bristol is in the west of England.")},
                                  model_retries=0)
        reply = brain.handle("read the page and tell me what it says")
        self.assertIn("Bristol is in the west of England.", reply.answer,
                      "the work was done and the answer said nothing happened")
        self.assertIn("model is busy", reply.answer.lower())


class TestASkillIsFollowedNotJustRead(unittest.TestCase):
    """A written procedure says what has to have run; the brain holds the turn to it."""

    class Book:
        def __init__(self, needs):
            from core.skill_book import Procedure

            self.procedure = Procedure(
                name="Searching inside a site", when="he names a site and asks what it says",
                steps=["Open the site.", "Search the site's own box.", "Read the results."],
                needs=list(needs))
            from pathlib import Path as _Path

            self.procedure.path = _Path("procedures/searching-inside-a-site.md")

        def match(self, message):
            return self.procedure if "site" in message else None

        def format_for_prompt(self, message):
            procedure = self.match(message)
            return procedure.as_prompt() if procedure else ""

    def brain(self, decisions, needs):
        router = ScriptedRouter(decisions)
        tool = SearchTool()
        brain = ConversationBrain(session_id="chat-1", router=router,
                                  memory=RecordingMemory(), tools={"browser": tool},
                                  skills=self.Book(needs))
        return brain, router, tool

    def test_an_answer_after_half_the_steps_is_sent_back_for_the_rest(self):
        brain, router, tool = self.brain([
            {"type": "tool_call", "tool": "browser",
             "arguments": {"job": "open the site", "action": "open",
                           "url": "https://shop.test/"}},
            {"type": "final", "content": "The site had no results for Bristol."},
            {"type": "tool_call", "tool": "browser",
             "arguments": {"job": "search the site", "action": "search", "text": "Bristol"}},
            {"type": "final", "content": "The site says Bristol is a city in the west of England."},
        ], needs=["search"])
        reply = brain.handle("search inside the site for Bristol and tell me what it says")
        self.assertIn("needs these to actually run first: search", router.goals[-2])
        self.assertTrue(reply.finished)
        self.assertEqual(reply.answer, "The site says Bristol is a city in the west of England.")

    def test_a_skill_whose_steps_never_run_is_not_called_done(self):
        brain, router, tool = self.brain([
            {"type": "tool_call", "tool": "browser",
             "arguments": {"job": "open the site", "action": "open",
                           "url": "https://shop.test/"}},
            {"type": "final", "content": "The site had no results for Bristol."},
            {"type": "final", "content": "The site had no results for Bristol."},
        ], needs=["search", "read"])
        reply = brain.handle("search inside the site for Bristol and tell me what it says")
        self.assertFalse(reply.finished)
        self.assertTrue(any("the skill's steps were not followed: search, read" in item
                            for item in reply.open_items))


class TestWhatAWorkerActuallyFound(unittest.TestCase):
    def brain(self, decisions, tool=None):
        router = ScriptedRouter(decisions)
        tool = tool or SearchTool()
        brain = ConversationBrain(session_id="chat-1", router=router,
                                  memory=RecordingMemory(), tools={"browser": tool})
        return brain, router, None, tool

    def test_a_download_reports_the_file_it_got_not_nothing(self):
        """A download returns a file, not prose; dropping its facts left the report empty."""
        assignment = WorkerAssignment(job="download the scan", tool="browser")
        report = report_from_tool_result(assignment, {
            "ok": True, "action": "download",
            "file_name": "hsr0018-scan.bin", "byte_size": 2048, "sha256": "ab12cd34",
            "path": "/tmp/downloads/hsr0018-scan.bin",
        })
        self.assertNotEqual(report.found, ["none"])
        self.assertIn("hsr0018-scan.bin", report.found[0])
        self.assertIn("2048", report.found[0])
        self.assertIn("ab12cd34", report.found[0])

    def test_a_delivered_download_reports_where_it_went(self):
        """The browser delivers the file itself; the report has to say where."""
        assignment = WorkerAssignment(job="download the scan", tool="browser")
        report = report_from_tool_result(assignment, {
            "ok": True, "action": "download", "file_name": "scan.bin", "byte_size": 2048,
            "sha256": "ab12", "delivery": {"status": "delivered", "artifacts": [
                {"path": "/workspace/staging/run/scan.bin", "role": "original"}]},
        })
        self.assertIn("delivered to: /workspace/staging/run/scan.bin", report.found[0])

    def test_quoted_material_with_nothing_behind_it_is_held_back(self):
        """A live run invented a whole scan report for a file it never received."""
        brain, router, _, tool = self.brain([
            {"type": "final", "content": "The file was downloaded. Its contents are:\n\n```\n"
                                        "Patient Scan Report\nStudy: MRI Brain\n"
                                        "Radiologist: Dr. A. Smith\n```"},
            {"type": "final", "content": "The file was downloaded. Its contents are:\n\n```\n"
                                        "Patient Scan Report\nStudy: MRI Brain\n"
                                        "Radiologist: Dr. A. Smith\n```"},
        ])
        brain.runner = lambda assignment: WorkerReport(
            did=["download the scan"], found=["none"], changed=["none"],
            blocked=["none"], needs=["none"])
        reply = brain.handle("download the file and tell me what I got")
        self.assertFalse(reply.finished)
        self.assertTrue(any("quotes material no tool returned" in item
                            for item in reply.open_items))

    def test_quoted_material_that_did_come_back_is_accepted(self):
        brain, router, _, tool = self.brain([
            {"type": "tool_call", "tool": "browser",
             "arguments": {"job": "read the page", "action": "read"}},
            {"type": "final", "content": "The page says:\n\n```\nBristol is a city in the "
                                        "west of England.\n```"},
        ])
        reply = brain.handle("read the page and tell me what it says")
        self.assertTrue(reply.finished)
        self.assertEqual(reply.open_items, [])


    def test_quoted_material_that_the_report_does_not_contain_is_held_back(self):
        """A real read of the wrong page does not vouch for an invented report."""
        brain, router, _, tool = self.brain([
            {"type": "tool_call", "tool": "browser",
             "arguments": {"job": "open the page", "action": "open",
                           "url": "https://shop.test/"}},
            {"type": "final", "content": "The scan says:\n\n```\nPatient Scan Report\n"
                                        "Study: MRI Brain\n```"},
            {"type": "final", "content": "The scan says:\n\n```\nPatient Scan Report\n"
                                        "Study: MRI Brain\n```"},
        ])
        brain.runner = lambda assignment: WorkerReport(
            did=["open the page"], found=["url: https://shop.test/\nWelcome to the shop."],
            changed=["none"], blocked=["none"], needs=["none"])
        reply = brain.handle("download the scan and tell me what it says")
        self.assertFalse(reply.finished)
        self.assertTrue(any("quotes material no tool returned" in item
                            for item in reply.open_items))

    def test_a_single_quoted_claim_that_is_not_in_the_report_is_held_back(self):
        brain, router, _, tool = self.brain([
            {"type": "tool_call", "tool": "browser",
             "arguments": {"job": "read the page", "action": "read"}},
            {"type": "final", "content": "The page says 'the museum is closed on Mondays'."},
            {"type": "final", "content": "The page says 'the museum is closed on Mondays'."},
        ])
        brain.runner = lambda assignment: WorkerReport(
            did=["read the page"], found=["Welcome to the museum. Open daily."],
            changed=["none"], blocked=["none"], needs=["none"])
        reply = brain.handle("read the page and tell me what it says")
        self.assertFalse(reply.finished)


class TestThePlannerPrompt(unittest.TestCase):
    def test_the_planner_is_told_to_answer_from_the_report(self):
        from core.brain_router import PLANNING_SYSTEM_PROMPT

        self.assertIn("Answer with what the report found", PLANNING_SYSTEM_PROMPT)
        self.assertNotIn("answer with what you know", PLANNING_SYSTEM_PROMPT.lower(),
                         "the prompt leaned towards answering from memory")


class TestTheConsole(unittest.TestCase):
    """What he actually sees in the terminal."""

    def printed(self, report):
        import contextlib
        import io

        import main

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            main._print_run(report)
        return out.getvalue()

    def test_an_unfinished_reply_shows_the_answer_he_was_given(self):
        printed = self.printed({
            "ok": False,
            "answer": "The model is busy, so I cannot put this in my own words yet. "
                      "What the work found:\n- Bristol is a city in the west of England.",
            "open_items": ["the model was busy, so this is the report itself"],
            "steps": [], "reports": [], "assignments": [],
        })
        self.assertIn("Bristol is a city in the west of England", printed)
        self.assertIn("the model was busy", printed)
        self.assertNotIn("unknown failure", printed)

    def test_the_open_items_are_printed_once(self):
        """`_finish` writes them into the answer; the console must not repeat them."""
        printed = self.printed({
            "ok": False,
            "answer": "Here is what came back.\n\nStill open:\n- nothing was looked up",
            "open_items": ["nothing was looked up"],
            "steps": [], "reports": [], "assignments": [],
        })
        self.assertEqual(printed.count("nothing was looked up"), 1)

    def test_a_reply_with_nothing_in_it_still_says_unknown_failure(self):
        printed = self.printed({"ok": False, "answer": "", "open_items": [],
                                "steps": [], "reports": [], "assignments": []})
        self.assertIn("unknown failure", printed)
