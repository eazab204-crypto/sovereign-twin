"""Phase 6 item 1: the memory the runs actually write.

The engine already persisted facts and transcripts for the chat loop. What it
never received was a line about anything that ran, so a workflow, a team or an
approval left nothing behind. These tests are about that join, and about the
engine staying out of the way when there is no memory at all.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict

from core.agents.contract import AgentResult, SubAgentManifest
from core.agents.orchestrator import SubAgentBridge
from core.approval import ActionBinding
from core.agents.registry import SubAgentRegistry
from core.master_agent import MasterAgent
from core.memory_engine import MemoryEngine
from core.saga import SagaSpec, SagaStep
from core.workflows import nothing_to_undo


class MemoryCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.memory = MemoryEngine(self.root / "memory.db")
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(self.memory.close)


class TestTheRunLog(MemoryCase):
    def test_a_run_line_survives_and_reads_back_newest_first(self):
        first = self.memory.record_run("saga", "wf-1", "created", detail="github_write_action")
        second = self.memory.record_run("saga", "wf-1", "COMPLETED", workflow_id="wf-1")
        self.assertGreater(second, first)
        rows = self.memory.recent_runs(10)
        self.assertEqual([row["status"] for row in rows], ["COMPLETED", "created"])
        self.assertEqual(rows[0]["workflow_id"], "wf-1")

    def test_the_log_is_filtered_by_kind(self):
        self.memory.record_run("saga", "wf-1", "created")
        self.memory.record_run("team", "engineering", "completed")
        self.assertEqual([row["kind"] for row in self.memory.recent_runs(10)], ["team", "saga"])
        self.assertEqual([row["subject"] for row in self.memory.recent_runs(10, kind="team")],
                         ["engineering"])

    def test_the_prompt_view_is_oldest_first_and_says_nothing_when_empty(self):
        self.assertEqual(self.memory.format_recent_runs(), "")
        self.memory.record_run("saga", "wf-1", "created")
        self.memory.record_run("approval", "abc123", "granted")
        text = self.memory.format_recent_runs()
        self.assertLess(text.index("wf-1"), text.index("abc123"))
        self.assertIn("Recent runs", text)

    def test_a_blank_kind_is_refused_rather_than_stored(self):
        with self.assertRaises(ValueError):
            self.memory.record_run("  ", "wf-1", "created")


class TestASagaLeavesATrace(MemoryCase):
    def spec(self) -> SagaSpec:
        return SagaSpec("mini", (
            SagaStep(name="only", execute=lambda context: {"done": True},
                     idempotent=True, max_retries=0, compensate=nothing_to_undo),
        ))

    def test_a_completed_run_is_in_memory_with_its_final_status(self):
        agent = MasterAgent.open(self.root / "state", specs={"mini": self.spec()},
                                 memory=self.memory)
        try:
            agent.submit("mini", "wf-mini", {"workflow_id": "wf-mini"})
            snapshot = agent.run_or_resume("wf-mini")
            self.assertEqual(snapshot["status"], "COMPLETED")
        finally:
            agent.close()
        rows = self.memory.recent_runs(10, kind="saga")
        statuses = [row["status"] for row in rows]
        self.assertIn("created", statuses)
        self.assertIn("COMPLETED", statuses)
        self.assertEqual({row["subject"] for row in rows}, {"wf-mini"})

    def test_the_same_run_without_memory_still_works(self):
        """Memory is a record, not a dependency: a missing one changes nothing."""
        agent = MasterAgent.open(self.root / "state2", specs={"mini": self.spec()})
        try:
            agent.submit("mini", "wf-mini-2", {"workflow_id": "wf-mini-2"})
            self.assertEqual(agent.run_or_resume("wf-mini-2")["status"], "COMPLETED")
        finally:
            agent.close()
        self.assertEqual(self.memory.recent_runs(10), [])


class _StubPlugin:
    manifest = SubAgentManifest(
        name="stub_team", team="test", version="1.0", description="a plugin that answers",
        capabilities=("do",), allowed_tools=(), allowed_adapters=(),
        side_effects="read_only", requires_approval=False,
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}},
                       "required": ["ok"], "additionalProperties": False},
    )

    def run(self, context: Any, inputs: Dict[str, Any]) -> AgentResult:
        return AgentResult(ok=True, agent="stub_team", team="test", status="completed",
                           output={"ok": True})


class TestATeamDispatchLeavesATrace(MemoryCase):
    def test_a_dispatch_is_recorded_with_its_status(self):
        registry = SubAgentRegistry()
        registry.register(_StubPlugin())
        bridge = SubAgentBridge(registry=registry, memory=self.memory)
        result = bridge.run("do", {})
        self.assertEqual(result.status, "completed")
        rows = self.memory.recent_runs(5, kind="team")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["subject"], "stub_team")
        self.assertEqual(rows[0]["status"], "completed")
        self.assertEqual(rows[0]["detail"], "do")

    def test_a_bridge_with_no_memory_records_nothing_and_still_runs(self):
        registry = SubAgentRegistry()
        registry.register(_StubPlugin())
        bridge = SubAgentBridge(registry=registry)
        self.assertEqual(bridge.run("do", {}).status, "completed")
        self.assertEqual(self.memory.recent_runs(5), [])


class _StubGithub:
    """Enough of the github adapter for the read step; nothing leaves the process."""

    def __init__(self) -> None:
        self.calls = []

    def request(self, method, path, payload=None):
        self.calls.append((method, path))
        return {"result": {"head_sha": "0" * 40}}


class TestTheCliFactoryWiresMemory(unittest.TestCase):
    """main.workflow_agent is what every `workflow` command goes through."""

    def test_a_workflow_started_through_the_cli_factory_is_in_memory(self):
        import main as cli

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        memory = MemoryEngine(root / "memory.db")
        self.addCleanup(memory.close)
        system = {"memory": memory, "redactor": None, "tools": {}}
        agent = cli.workflow_agent(system, state_dir=root / "state",
                                   adapters={"github": _StubGithub()})
        try:
            agent.submit("github_write_action", "wf-cli", {
                "workflow_id": "wf-cli",
                "read_path": "/repos/o/r/pulls/1",
                "write_path": "/repos/o/r/issues/1/comments",
                "action_kind": "comment",
                "repo": "o/r",
                "target_ref": "1",
                "body": "hello",
            })
            view = agent.run_or_resume("wf-cli")
        finally:
            agent.close()
        self.assertEqual(view["status"], "AWAITING_APPROVAL")
        rows = memory.recent_runs(10, kind="saga")
        self.assertTrue(rows, "the CLI factory did not pass memory into the agent")
        self.assertEqual({row["subject"] for row in rows}, {"wf-cli"})
        self.assertIn("AWAITING_APPROVAL", [row["status"] for row in rows])

    def test_the_same_factory_without_a_memory_key_still_builds_an_agent(self):
        import main as cli

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        agent = cli.workflow_agent({"redactor": None, "tools": {}}, state_dir=root / "state",
                                   adapters={"github": _StubGithub()})
        try:
            # No memory key in the system dict means no memory, not a failure.
            self.assertIsNone(agent.memory)
            agent.submit("github_write_action", "wf-cli-2", {
                "workflow_id": "wf-cli-2", "read_path": "/repos/o/r/pulls/1",
                "write_path": "/repos/o/r/issues/1/comments", "action_kind": "comment",
                "repo": "o/r", "target_ref": "1", "body": "hello",
            })
            self.assertEqual(agent.run_or_resume("wf-cli-2")["status"], "AWAITING_APPROVAL")
        finally:
            agent.close()


class _RecordingGate:
    def grant(self, token):
        return True

    def deny(self, token, reason=""):
        return True


class _QuietTelegram:
    def send_message(self, chat_id, text):
        return {"ok": True}


class TestTheOwnerApprovalLeavesATrace(MemoryCase):
    """The Telegram channel decides on the gate directly, so it records there."""

    def channel(self):
        from core.connectors import TelegramOwnerApprovalChannel

        channel = TelegramOwnerApprovalChannel(
            _QuietTelegram(), owner_chat_id=7, owner_user_id=11,
            gate=_RecordingGate(), memory=self.memory)
        channel.deliver_request(
            workflow_id="wf", step_name="send",
            binding=ActionBinding(operation="send", target="owner"),
            expires_at=10 ** 9, token_ref="ref-1", raw_token="raw-token-value")
        return channel

    def test_an_approval_from_the_owner_is_recorded(self):
        channel = self.channel()
        self.assertTrue(channel.handle_update({
            "callback_query": {"data": "approve:ref-1",
                               "from": {"id": 11}, "chat": {"id": 7}}}))
        rows = self.memory.recent_runs(5, kind="approval")
        self.assertEqual([(row["subject"], row["status"], row["detail"]) for row in rows],
                         [("ref-1", "granted", "telegram")])

    def test_a_refusal_from_the_owner_is_recorded_as_a_denial(self):
        channel = self.channel()
        channel.handle_update({"callback_query": {
            "data": "deny:ref-1", "from": {"id": 11}, "chat": {"id": 7}}})
        rows = self.memory.recent_runs(5, kind="approval")
        self.assertEqual([(row["status"], row["detail"]) for row in rows], [("denied", "telegram")])

    def test_a_channel_with_no_memory_still_decides(self):
        from core.connectors import TelegramOwnerApprovalChannel

        channel = TelegramOwnerApprovalChannel(
            _QuietTelegram(), owner_chat_id=7, owner_user_id=11, gate=_RecordingGate())
        channel.deliver_request(
            workflow_id="wf", step_name="send",
            binding=ActionBinding(operation="send", target="owner"),
            expires_at=10 ** 9, token_ref="ref-1", raw_token="raw-token-value")
        self.assertTrue(channel.handle_update({"callback_query": {
            "data": "approve:ref-1", "from": {"id": 11}, "chat": {"id": 7}}}))
        self.assertEqual(self.memory.recent_runs(5), [])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()


class TestSummarisation(MemoryCase):
    """Old turns are condensed, not dropped, and the loop sees the result."""

    def seed(self, turns: int, session: str = "s") -> None:
        for index in range(turns):
            self.memory.add_message(session, "user", f"goal {index}")
            self.memory.add_message(session, "assistant", f"did {index}")

    def test_turns_older_than_the_window_are_folded_once(self):
        self.seed(10)
        first = self.memory.summarise_session("s", keep_recent=4)
        self.assertEqual(first["folded"], 16)
        self.assertIn("goal 0", first["summary"])
        self.assertNotIn("goal 8", first["summary"])
        self.assertEqual(self.memory.summarise_session("s", keep_recent=4)["folded"], 0)

    def test_the_summary_is_bounded(self):
        for index in range(80):
            self.memory.add_message("s", "user", f"goal {index} " + "x" * 900)
            self.memory.add_message("s", "assistant", "did it " + "y" * 900)
        result = self.memory.summarise_session("s", keep_recent=2)
        self.assertLessEqual(len(result["summary"]),
                             self.memory.SUMMARY_MAX_CHARS + 4)
        self.assertLessEqual(len(result["summary"].splitlines()),
                             self.memory.SUMMARY_MAX_LINES)

    def test_the_loop_sees_the_summary_then_the_recent_turns(self):
        self.seed(10)
        history = self.memory.history_with_summary("s", keep_recent=4)
        self.assertEqual(history[0]["role"], "system")
        self.assertIn("condensed", history[0]["content"])
        self.assertIn("goal 0", history[0]["content"])
        self.assertEqual([turn["content"] for turn in history[1:]],
                         ["goal 8", "did 8", "goal 9", "did 9"])

    def test_clearing_a_session_clears_its_summary(self):
        self.seed(10)
        self.memory.history_with_summary("s", keep_recent=4)
        self.assertTrue(self.memory.get_summary("s"))
        self.memory.clear_session("s")
        self.assertEqual(self.memory.get_summary("s"), "")

    def test_a_short_session_has_no_summary(self):
        self.seed(2)
        self.assertEqual(self.memory.summarise_session("s", keep_recent=6)["folded"], 0)
        self.assertEqual(self.memory.history_with_summary("s", keep_recent=6)[0]["role"], "user")


class _RecordingBrain:
    def __init__(self) -> None:
        self.seen = []

    def require_provider(self) -> None:
        return None

    async def aplan_tool_call(self, *, goal, context, tools, observations, history=None):
        self.seen.append({"context": context, "history": list(history or []), "goal": goal})
        return {"type": "final", "content": "noted"}


class TestTheLoopReadsMemory(unittest.TestCase):
    """The read-back: what the loop hands the model on the next turn."""

    def build(self):
        from config.settings import Settings
        from core.orchestrator import SovereignOrchestrator

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        memory = MemoryEngine(Path(tmp.name) / "memory.db")
        self.addCleanup(memory.close)
        brain = _RecordingBrain()
        orch = SovereignOrchestrator(settings=Settings(), router=brain, memory=memory,
                                     session_id="live")
        return memory, brain, orch

    def test_a_finished_run_is_in_the_next_prompt(self):
        import asyncio

        memory, brain, orch = self.build()
        memory.record_run("saga", "wf-1", "COMPLETED", detail="github_write_action")
        asyncio.run(orch.run_goal("what happened last time?"))
        self.assertIn("wf-1", brain.seen[0]["context"])

    def test_a_long_session_reaches_the_model_condensed(self):
        import asyncio

        memory, brain, orch = self.build()
        for index in range(8):
            memory.add_message("live", "user", f"goal {index}")
            memory.add_message("live", "assistant", f"did {index}")
        asyncio.run(orch.run_goal("and now?"))
        history = brain.seen[0]["history"]
        self.assertEqual(history[0]["role"], "system")
        self.assertIn("goal 0", history[0]["content"])
        self.assertLessEqual(len(history), 7)
