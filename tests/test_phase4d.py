"""Phase 4D-3 tests: the three canonical workflows, end to end and offline."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.approval import ActionBinding
from core.connectors import ConnectorPermanentError, ConnectorTransientError
from core.master_agent import MasterAgent
from core.saga import SAGA_COMPLETED, SagaSpec, SagaStep
from core.workflows import (
    browser_research_and_deliver,
    build_workflows,
    canonical_sha256,
    cleanup_workflow_stage_dir,
    gmail_draft_and_send,
    github_write_action,
    remove_staged_artifact,
    transient_only,
    workflow_stage_dir,
)


class Clock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


class FakeBrowser:
    def __init__(self, *, fail: Optional[BaseException] = None,
                 result: Optional[Dict[str, Any]] = None) -> None:
        self.fail = fail
        self.calls: List[str] = []
        self.result = result

    def fetch(self, url: str, *, workflow_id: str = "") -> Dict[str, Any]:
        self.calls.append(url)
        if self.fail is not None:
            raise self.fail
        payload = {
            "redirect_chain": [url], "pagination_status": "no_next",
            "summary": "a page", "artifact_path": ""}
        payload.update(self.result or {})
        return {"ok": True, "action": "fetch", "result": payload}


class FakeDelivery:
    def __init__(self) -> None:
        self.staged: List[str] = []

    def stage(self, path: str) -> Dict[str, Any]:
        self.staged.append(path)
        return {"ok": True, "path": path}


class FakeTelegram:
    def __init__(self) -> None:
        self.sent: List[Dict[str, Any]] = []

    def send_message(self, chat_id: Any, text: str) -> Dict[str, Any]:
        self.sent.append({"chat_id": chat_id, "text": text})
        return {"ok": True, "action": "send_message", "result": {}}


class FakeGitHub:
    def __init__(self, *, fail: Optional[BaseException] = None) -> None:
        self.fail = fail
        self.calls: List[Dict[str, Any]] = []

    def request(self, method: str, path: str, payload: Any = None) -> Dict[str, Any]:
        self.calls.append({"method": method, "path": path, "payload": payload})
        if self.fail is not None and method.upper() != "GET":
            raise self.fail
        return {"ok": True, "action": method, "result": {"head_sha": "abc", "number": 1}}


class FakeGmailClient:
    def api(self, method: str, path: str, payload: Any = None, params: Any = None,
            retry_auth: bool = True) -> Dict[str, Any]:
        return {"data": {"id": "thread-1"}}


class FakeGmail:
    def __init__(self, *, fail_create: Optional[BaseException] = None) -> None:
        self.client = FakeGmailClient()
        self.fail_create = fail_create
        self.created: List[str] = []
        self.sent: List[str] = []
        self.deleted: List[str] = []
        self.committed: List[str] = []

    def create_draft(self, raw: str) -> Dict[str, Any]:
        self.created.append(raw)
        if self.fail_create is not None:
            raise self.fail_create
        return {"ok": True, "result": {"data": {"id": f"draft-{len(self.created)}"}}}

    def send_draft(self, raw: str, thread_id: str = "") -> Dict[str, Any]:
        self.sent.append(raw)
        return {"ok": True, "action": "send_draft", "result": {}}

    def commit_draft(self, draft_id: str) -> Dict[str, Any]:
        """Send the draft that already exists, the way the Gmail API does it."""
        self.committed.append(draft_id)
        index = int(str(draft_id).rsplit("-", 1)[-1]) - 1
        if 0 <= index < len(self.created):
            self.sent.append(self.created[index])
        return {"ok": True, "action": "commit_draft", "result": {"data": {"id": "msg-1"}}}

    def delete_draft(self, draft_id: str) -> Dict[str, Any]:
        self.deleted.append(draft_id)
        return {"ok": True, "action": "delete_draft", "result": {}}


class WorkflowCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def agent(self, specs: Dict[str, SagaSpec], **kwargs: Any) -> MasterAgent:
        agent = MasterAgent.open(self.root / "state", specs=specs, clock=Clock(), **kwargs)
        self.addCleanup(agent.close)
        return agent


class TestTheRuntimeLetsGoOfTheFile(unittest.TestCase):
    """One file, three connections, and a folder Windows will not remove while any is open."""

    def test_close_releases_the_store_the_audit_log_and_the_gate(self):
        from core.master_agent import build_runtime

        with tempfile.TemporaryDirectory() as tmp:
            runtime = build_runtime(Path(tmp) / "state", clock=Clock())
            # All three open on the same saga.db. Closing only the store - which is
            # what this did first - leaves two handles on a file Windows then
            # refuses to delete, and Linux never notices.
            self.assertEqual(sorted(runtime.open_handles()), ["audit", "gate", "store"])
            runtime.close()
            self.assertEqual(runtime.open_handles(), [])


class TestTheSpecShapes(unittest.TestCase):
    def test_the_browser_workflow_has_the_steps_and_flags_the_plan_names(self):
        spec = browser_research_and_deliver(browser=FakeBrowser(), delivery=FakeDelivery(),
                                            telegram=FakeTelegram(), stage_root="/tmp")
        self.assertEqual(spec.names, ("browser_fetch_and_extract", "stage_delivery_artifact",
                                      "telegram_send_summary"))
        fetch, stage, send = spec.steps
        self.assertTrue(fetch.idempotent)
        self.assertEqual(fetch.max_retries, 2)
        self.assertIsNotNone(fetch.compensate)
        self.assertTrue(stage.idempotent)
        self.assertEqual(stage.max_retries, 1)
        self.assertTrue(send.is_pivot, "the send must be a pivot: it cannot be undone")
        self.assertFalse(send.idempotent)
        self.assertEqual(send.max_retries, 0)
        self.assertTrue(send.requires_approval)

    def test_the_github_workflow_is_read_prepare_then_a_pivot(self):
        spec = github_write_action(github=FakeGitHub())
        self.assertEqual(spec.names, ("github_read_context", "prepare_github_payload",
                                      "github_apply_write"))
        self.assertEqual(spec.steps[0].max_retries, 2)
        self.assertEqual(spec.steps[1].max_retries, 0)
        self.assertTrue(spec.steps[2].is_pivot)
        self.assertTrue(spec.steps[2].requires_approval)

    def test_the_gmail_draft_step_can_never_be_retried(self):
        spec = gmail_draft_and_send(gmail=FakeGmail())
        draft = spec.step_at(1)
        self.assertEqual(draft.name, "gmail_create_draft")
        self.assertFalse(draft.idempotent)
        self.assertEqual(draft.max_retries, 0,
                         "a retry here creates a second draft, which is the whole bug")

    def test_only_a_transient_error_is_retryable(self):
        self.assertTrue(transient_only(ConnectorTransientError("busy")))
        self.assertFalse(transient_only(ConnectorPermanentError("no")))
        self.assertFalse(transient_only(RuntimeError("something else")))


class TestAStepThatHaltsOnARaise(WorkflowCase):
    """A write that cannot be repeated is not "a step that did nothing"."""

    @staticmethod
    def spec(*, halts: bool) -> SagaSpec:
        def boom(context: Dict[str, Any]) -> Dict[str, Any]:
            raise RuntimeError("wrote half the row and then stopped")

        return SagaSpec("halting", (SagaStep(name="write", execute=boom,
                                             idempotent=False, max_retries=0,
                                             halts_on_raise=halts),))

    def test_a_step_that_declares_it_stops_for_a_person_instead_of_compensating(self):
        agent = self.agent({"halting": self.spec(halts=True)})
        agent.submit("halting", "wf", {})
        snapshot = agent.run_or_resume("wf")
        self.assertEqual(snapshot["status"], "NEEDS_MANUAL_REVIEW")
        self.assertEqual(snapshot["steps"][0]["status"], "NEEDS_MANUAL_REVIEW")

    def test_a_step_that_declares_nothing_is_refused_before_it_runs(self):
        # The rule is the engine's, not the reviewer's: a step that can neither be
        # undone nor repeated nor declared a read is a hole waiting for the next
        # workflow somebody writes.
        from core.saga import SagaValidationError

        with self.assertRaises(SagaValidationError) as caught:
            self.spec(halts=False)
        self.assertIn("neither be undone nor repeated", str(caught.exception))

    def test_a_step_that_declares_itself_a_read_keeps_the_clean_failure(self):
        # A read can be repeated and leaves nothing behind, so it may fail cleanly
        # without either flag - and it says so rather than being assumed.
        def boom(context: Dict[str, Any]) -> Dict[str, Any]:
            raise RuntimeError("the read failed")

        spec = SagaSpec("reading", (SagaStep(name="read", execute=boom,
                                             idempotent=True, reads_only=True),))
        agent = self.agent({"reading": spec})
        agent.submit("reading", "wf", {})
        snapshot = agent.run_or_resume("wf")
        self.assertNotEqual(snapshot["status"], "NEEDS_MANUAL_REVIEW")


class TestTheGmailWorkflow(WorkflowCase):
    def test_a_crash_in_the_draft_step_halts_and_never_creates_a_second_draft(self):
        gmail = FakeGmail(fail_create=ConnectorPermanentError("the draft could not be created"))
        agent = self.agent({"gmail_draft_and_send": gmail_draft_and_send(gmail=gmail)})
        agent.submit("gmail_draft_and_send", "wf", {
            "thread_id": "t1", "recipient": "owner@example.com", "raw_message": "hello"})
        snapshot = agent.run_or_resume("wf")
        self.assertEqual(len(gmail.created), 1, "the draft step ran more than once")
        self.assertIn(snapshot["status"], ("NEEDS_MANUAL_REVIEW", "FAILED_AFTER_PIVOT",
                                           "COMPENSATED"))
        self.assertNotEqual(snapshot["status"], SAGA_COMPLETED)

    def test_a_failed_draft_is_deleted_by_its_compensator(self):
        gmail = FakeGmail()
        agent = self.agent({"gmail_draft_and_send": gmail_draft_and_send(gmail=gmail)})
        agent.submit("gmail_draft_and_send", "wf", {
            "thread_id": "t1", "recipient": "owner@example.com", "raw_message": "hello"})
        paused = agent.run_or_resume("wf", include_token=True)
        self.assertEqual(paused["status"], "AWAITING_APPROVAL")
        self.assertTrue(agent.deny_by_token(paused["approval_token"], "not today"))
        after = agent.run_or_resume("wf")
        self.assertEqual(after["status"], "COMPENSATED")
        self.assertEqual(gmail.deleted, ["draft-1"], "the draft was left behind")

    def test_a_draft_created_without_an_id_stops_for_a_person(self):
        # The POST has already created the draft when the id is missing, so the
        # raise cannot be treated as "nothing happened": without halts_on_raise the
        # step is marked FAILED, the read before it is compensated, and the draft
        # stays in the mailbox while the saga reports COMPENSATED.
        class IdlessGmail(FakeGmail):
            def create_draft(self, raw: str) -> Dict[str, Any]:
                self.created.append(raw)
                return {"ok": True, "result": {"data": {}}}

        gmail = IdlessGmail()
        agent = self.agent({"gmail_draft_and_send": gmail_draft_and_send(gmail=gmail)})
        agent.submit("gmail_draft_and_send", "wf", {
            "thread_id": "t1", "recipient": "owner@example.com", "raw_message": "hello"})
        # The draft step runs before the approval, so the halt lands there.
        after = agent.run_or_resume("wf")
        self.assertEqual(after["status"], "NEEDS_MANUAL_REVIEW")
        self.assertEqual(after["steps"][1]["status"], "NEEDS_MANUAL_REVIEW")
        self.assertEqual(gmail.deleted, [], "the draft step compensated itself as if nothing landed")

    def test_the_send_step_commits_the_draft_and_leaves_nothing_in_drafts(self):
        gmail = FakeGmail()
        agent = self.agent({"gmail_draft_and_send": gmail_draft_and_send(gmail=gmail)})
        agent.submit("gmail_draft_and_send", "wf", {
            "thread_id": "t1", "recipient": "owner@example.com", "raw_message": "hello"})
        paused = agent.run_or_resume("wf", include_token=True)
        self.assertTrue(agent.approve_by_token(paused["approval_token"]))
        done = agent.run_or_resume("wf")
        self.assertEqual(done["status"], SAGA_COMPLETED)
        # The id that went to /drafts/send is the id the draft step got back, so
        # the message the person saw in Drafts is the message that went out.
        self.assertEqual(gmail.committed, ["draft-1"])
        self.assertEqual(gmail.sent, ["hello"])
        self.assertEqual(gmail.deleted, [], "the committed draft was also deleted")

    def test_a_send_with_no_draft_to_commit_is_refused(self):
        # No draft id on disk means the draft step never ran: sending the raw
        # message then would be a message nobody drafted.
        gmail = FakeGmail()
        spec = gmail_draft_and_send(gmail=gmail)
        with self.assertRaises(ValueError):
            spec.step_at(2).execute({"thread_id": "t1", "raw_message": "hello",
                                     "workflow_id": "nothing-was-drafted"})
        self.assertEqual(gmail.committed, [])
        self.assertEqual(gmail.sent, [])

    def test_a_resume_can_be_asked_not_to_hand_out_the_raw_token(self):
        # The raw token is a bearer credential, and a snapshot is the kind of
        # object that ends up in a log line. A caller that only wants to know
        # where the saga stopped asks for it to be left out, and the agent never
        # returns it unless its own caller asked.
        gmail = FakeGmail()
        agent = self.agent({"gmail_draft_and_send": gmail_draft_and_send(gmail=gmail)})
        context = {"thread_id": "t1", "recipient": "owner@example.com",
                   "raw_message": "hello"}
        agent.submit("gmail_draft_and_send", "wf-a", context)
        quiet = agent.orchestrator.resume("wf-a", include_token=False)
        self.assertNotIn("approval_token", quiet)
        self.assertEqual(quiet["status"], "AWAITING_APPROVAL")
        agent.submit("gmail_draft_and_send", "wf-b", dict(context, raw_message="hello two"))
        asked = agent.orchestrator.resume("wf-b", include_token=True)
        self.assertIn("approval_token", asked)
        agent.submit("gmail_draft_and_send", "wf-c", dict(context, raw_message="hello three"))
        view = agent.run_or_resume("wf-c")
        self.assertNotIn("approval_token", view, "the agent returned a token nobody asked for")
        # And the default itself is the safe side: a caller who says nothing gets
        # a snapshot with no bearer token in it.
        agent.submit("gmail_draft_and_send", "wf-d", dict(context, raw_message="hello four"))
        default = agent.orchestrator.resume("wf-d")
        self.assertNotIn("approval_token", default)

    def test_the_binding_digest_changes_when_the_body_changes(self):
        spec = gmail_draft_and_send(gmail=FakeGmail())
        binding_for = spec.step_at(2).binding_for
        first = binding_for({"thread_id": "t", "recipient": "r", "raw_message": "hello"})
        second = binding_for({"thread_id": "t", "recipient": "r", "raw_message": "hellp"})
        self.assertNotEqual(first.digest(), second.digest(),
                            "an approval for one body would authorise another")
        self.assertEqual(first.operation, "gmail.send")

    def test_an_approval_for_one_body_cannot_send_another(self):
        gmail = FakeGmail()
        agent = self.agent({"gmail_draft_and_send": gmail_draft_and_send(gmail=gmail)})
        context = {"thread_id": "t1", "recipient": "owner@example.com", "raw_message": "hello"}
        agent.submit("gmail_draft_and_send", "wf-a", context)
        paused = agent.run_or_resume("wf-a", include_token=True)
        # The same request with one character changed is a different action, so
        # the token granted for the first must not authorise the second.
        changed = dict(context, raw_message="hellp")
        agent.submit("gmail_draft_and_send", "wf-b", changed)
        second = agent.run_or_resume("wf-b")
        self.assertEqual(second["status"], "AWAITING_APPROVAL")
        # The token granted for the first body must not authorise the second:
        # its reference and digest belong to a different action.
        self.assertNotEqual(second.get("approval_token"), paused["approval_token"])
        self.assertTrue(agent.approve_by_token(paused["approval_token"]))
        agent.run_or_resume("wf-a")
        self.assertEqual(len(gmail.sent), 1, "a second send happened")
        # The send commits the draft the previous step created, so the message in
        # Drafts is the message that went out and no draft is left behind.
        self.assertEqual(gmail.committed, ["draft-1"])
        self.assertEqual(gmail.sent, [context["raw_message"]])
        self.assertEqual(gmail.deleted, [])
        self.assertNotIn("hellp", gmail.sent)
        self.assertEqual(agent.status("wf-b")["approval"]["state"], "pending")


class TestTheBrowserWorkflow(WorkflowCase):
    def test_the_whole_workflow_runs_to_completion_after_an_approval(self):
        # The fetch returns a summary nothing else in the context mentions, so the
        # only way it can reach the send step is by the workflow carrying it.
        fetched = "the page says 42 units are on hand, and 7 are spoken for"
        browser, delivery, telegram = FakeBrowser(result={"summary": fetched}), \
            FakeDelivery(), FakeTelegram()
        spec = browser_research_and_deliver(browser=browser, delivery=delivery,
                                            telegram=telegram, stage_root=self.root)
        agent = self.agent({spec.name: spec})
        agent.submit(spec.name, "wf", {"url": "https://example.com/a", "chat_id": 7,
                                       "workflow_id": "wf", "stage_root": str(self.root)})
        paused = agent.run_or_resume("wf", include_token=True)
        self.assertEqual(paused["status"], "AWAITING_APPROVAL")
        self.assertEqual(paused["current_step_index"], 2)
        self.assertEqual(telegram.sent, [])
        agent.approve_by_token(paused["approval_token"])
        done = agent.run_or_resume("wf")
        self.assertEqual(done["status"], SAGA_COMPLETED)
        self.assertEqual(len(telegram.sent), 1)
        self.assertEqual(telegram.sent[0]["chat_id"], 7)
        # Not "a send happened": the text that was sent is the text that was
        # fetched, which is the whole point of the workflow.
        self.assertEqual(telegram.sent[0]["text"], fetched)

    def test_the_pagination_status_is_carried_and_never_says_complete_for_no_next(self):
        browser = FakeBrowser()
        spec = browser_research_and_deliver(browser=browser, delivery=FakeDelivery(),
                                            telegram=FakeTelegram(), stage_root=self.root)
        agent = self.agent({spec.name: spec})
        agent.submit(spec.name, "wf", {"url": "https://example.com/a", "chat_id": 7,
                                       "workflow_id": "wf", "stage_root": str(self.root)})
        agent.run_or_resume("wf", include_token=True)
        step = agent.orchestrator.snapshot("wf")["steps"][0]
        self.assertEqual(step["result"]["pagination_status"], "no_next")
        self.assertNotEqual(step["result"]["pagination_status"], "complete")
        # 4E Gap 1: the operator's own verdict is carried too, so a caller has a
        # boolean to check instead of a string to interpret.
        self.assertFalse(step["result"]["complete"])

    def test_the_workflow_carries_a_proven_completion(self):
        browser = FakeBrowser(result={"complete": True, "pagination_status": "completed"})
        spec = browser_research_and_deliver(browser=browser, delivery=FakeDelivery(),
                                            telegram=FakeTelegram(), stage_root=self.root)
        agent = self.agent({spec.name: spec})
        agent.submit(spec.name, "wf", {"url": "https://example.com/a", "chat_id": 7,
                                       "workflow_id": "wf", "stage_root": str(self.root)})
        agent.run_or_resume("wf", include_token=True)
        step = agent.orchestrator.snapshot("wf")["steps"][0]
        self.assertTrue(step["result"]["complete"],
                        "a completion the operator proved must survive into the step")

    def test_a_permanent_error_is_not_retried(self):
        browser = FakeBrowser(fail=ConnectorPermanentError("nope"))
        spec = browser_research_and_deliver(browser=browser, delivery=FakeDelivery(),
                                            telegram=FakeTelegram(), stage_root=self.root)
        agent = self.agent({spec.name: spec})
        agent.submit(spec.name, "wf", {"url": "https://example.com/a", "chat_id": 7,
                                       "workflow_id": "wf", "stage_root": str(self.root)})
        agent.run_or_resume("wf")
        self.assertEqual(len(browser.calls), 1, "a permanent error was retried")

    def test_a_transient_error_is_retried(self):
        class Flaky(FakeBrowser):
            def fetch(self, url: str, *, workflow_id: str = "") -> Dict[str, Any]:
                self.calls.append(url)
                if len(self.calls) == 1:
                    raise ConnectorTransientError("busy")
                return {"ok": True, "result": {"pagination_status": "complete", "summary": "s"}}

        browser = Flaky()
        spec = browser_research_and_deliver(browser=browser, delivery=FakeDelivery(),
                                            telegram=FakeTelegram(), stage_root=self.root)
        agent = self.agent({spec.name: spec})
        agent.submit(spec.name, "wf", {"url": "https://example.com/a", "chat_id": 7,
                                       "workflow_id": "wf", "stage_root": str(self.root)})
        agent.run_or_resume("wf")
        self.assertEqual(len(browser.calls), 2)


class TestTheStagePaths(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_a_workflow_id_cannot_escape_the_stage_root(self):
        for bad in ("..", "../etc", "a/../../b"):
            with self.assertRaises(ValueError, msg=bad):
                workflow_stage_dir(self.root, bad)

    def test_a_normal_workflow_id_stays_inside(self):
        path = workflow_stage_dir(self.root, "wf-1")
        self.assertEqual(path, self.root.resolve() / "wf-1")

    def test_cleanup_only_touches_the_workflow_directory(self):
        inside = workflow_stage_dir(self.root, "wf-1")
        inside.mkdir(parents=True)
        (inside / "a.txt").write_text("x", encoding="utf-8")
        outside = self.root / "keep.txt"
        outside.write_text("keep", encoding="utf-8")
        result = cleanup_workflow_stage_dir({"stage_root": str(self.root),
                                             "workflow_id": "wf-1"}, {})
        self.assertTrue(result["cleaned"])
        self.assertFalse(inside.exists())
        self.assertTrue(outside.exists(), "cleanup removed something outside the workflow dir")

    def test_removing_a_staged_artifact_outside_the_root_is_refused(self):
        outside = Path(tempfile.mkdtemp()) / "artifact.txt"
        outside.write_text("x", encoding="utf-8")
        with self.assertRaises(ValueError):
            remove_staged_artifact({"stage_root": str(self.root)},
                                   {"staged_path": str(outside)})
        self.assertTrue(outside.exists())


class TestTheRegistryOfWorkflows(WorkflowCase):
    def test_build_workflows_returns_only_what_it_was_given(self):
        workflows = build_workflows(github=FakeGitHub())
        self.assertEqual(sorted(workflows), ["github_write_action"])

    def test_no_adapters_at_all_is_refused(self):
        with self.assertRaises(ValueError):
            build_workflows()

    def test_the_digest_changes_when_one_character_changes(self):
        self.assertNotEqual(canonical_sha256({"raw": "hello"}), canonical_sha256({"raw": "hellp"}))
        self.assertEqual(canonical_sha256({"raw": "hello"}), canonical_sha256({"raw": "hello"}))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
