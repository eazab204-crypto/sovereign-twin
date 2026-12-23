"""Phase 6: the owner answers a workflow's approval question from Telegram.

The gate was already cross-process; what was missing was that nothing built the
channel and nothing fed it updates. These tests are about that join, and about
the two things that can still go wrong once it exists: the process that asked
the question is not the process that hears the answer, and two answers arrive for
one question.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List

import main as cli
from config.settings import Settings
from core.approval import ActionBinding, DurableApprovalGate, token_reference
from core.connectors import ConnectorPermanentError
from integrations.telegram_bot import TelegramBot


class FakeTelegram:
    def __init__(self) -> None:
        self.sent: List[Dict[str, Any]] = []

    def send_message(self, chat_id: Any, text: str) -> Dict[str, Any]:
        self.sent.append({"chat_id": chat_id, "text": text})
        return {"ok": True}

    def get_updates(self, offset, timeout=0):
        return []

    def get_me(self):
        return {"id": 1, "username": "probe"}


class StubGithub:
    def request(self, method, path, payload=None):
        return {"result": {"head_sha": "0" * 40}}


class ChannelCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def settings(self, **overrides: Any) -> Settings:
        base = {"telegram_bot_token": "token-value", "telegram_allowed_user_ids": [11],
                "data_dir": self.root}
        base.update(overrides)
        return Settings(**base)

    def system(self, **overrides: Any) -> Dict[str, Any]:
        return {"settings": self.settings(**overrides), "redactor": None, "tools": {}}

    def channel(self, **overrides: Any):
        channel = cli.telegram_approval_channel(self.system(**overrides), self.root)
        if channel is not None:
            channel.api = FakeTelegram()
            # The channel holds the gate and the audit it was built with, and it has
            # no close of its own: close both with the test. Left to the collector,
            # the handles outlive the temporary directory on Windows and the cleanup
            # then fails on a file nobody is using any more.
            self.addCleanup(channel.gate.close)
            if getattr(channel, "audit", None) is not None:
                self.addCleanup(channel.audit.close)
        return channel

    def issue(self, binding: ActionBinding):
        """The approval a saga would have issued, on the file both sides share."""
        gate = DurableApprovalGate(self.root / "saga.db")
        try:
            approval = gate.issue(binding, workflow_id="wf", step_index=2)
        finally:
            gate.close()
        return approval.token, token_reference(approval.token)

    def approve_update(self, reference: str) -> Dict[str, Any]:
        return {"callback_query": {"data": f"approve:{reference}",
                                   "from": {"id": 11}, "chat": {"id": 11}}}


class TestWhenThereIsNoChannel(ChannelCase):
    def test_a_system_with_no_settings_gets_no_channel(self):
        self.assertIsNone(cli.telegram_approval_channel({}, self.root))

    def test_an_unconfigured_bot_gets_no_channel(self):
        self.assertIsNone(self.channel(telegram_bot_token="", telegram_allowed_user_ids=[]))

    def test_two_owner_ids_are_refused_rather_than_guessed(self):
        # A shared allowlist is not an owner: picking one of them would deliver a
        # question to someone the workflow never asked.
        import io
        from contextlib import redirect_stderr

        noise = io.StringIO()
        with redirect_stderr(noise):
            channel = self.channel(telegram_allowed_user_ids=[11, 12])
        self.assertIsNone(channel)
        self.assertIn("exactly one allowlisted owner", noise.getvalue())


class TestTheChannelLivesOnTheRunsOwnFile(ChannelCase):
    def test_the_gate_and_the_state_file_are_in_the_state_directory(self):
        channel = self.channel()
        self.assertIsNotNone(channel)
        self.assertEqual(Path(channel.gate.path), self.root / "saga.db")
        self.assertEqual(Path(channel.state_path), self.root / "telegram-approvals.json")


class TestTheAnswerCanArriveInAnotherProcess(ChannelCase):
    """The process that asked is gone; a new one opens the same directory."""

    def test_a_restarted_channel_answers_the_question_the_old_one_asked(self):
        asked = self.channel()
        binding = ActionBinding(operation="comment", target="o/r", path="1:abc")
        token, reference = self.issue(binding)
        asked.deliver_request(workflow_id="wf", step_name="github_apply_write",
                              binding=binding, expires_at=10 ** 9, token_ref=reference,
                              raw_token=token)
        self.assertIn(reference, asked.awaiting)
        self.assertEqual(len(asked.api.sent), 1)
        # A new process: new channel object, new gate object, same files.
        restarted = self.channel()
        self.assertTrue(restarted.handle_update(self.approve_update(reference)))
        gate = DurableApprovalGate(self.root / "saga.db")
        try:
            self.assertIsNotNone(gate.live_token(binding),
                                 "the grant did not reach the gate on disk")
        finally:
            gate.close()

    def test_two_answers_to_one_question_spend_it_once(self):
        asked = self.channel()
        binding = ActionBinding(operation="comment", target="o/r", path="1:abc")
        token, reference = self.issue(binding)
        asked.deliver_request(workflow_id="wf", step_name="github_apply_write",
                              binding=binding, expires_at=10 ** 9, token_ref=reference,
                              raw_token=token)
        first = self.channel()
        second = self.channel()
        self.assertTrue(first.handle_update(self.approve_update(reference)))
        with self.assertRaises(ConnectorPermanentError):
            second.handle_update(self.approve_update(reference))
        gate = DurableApprovalGate(self.root / "saga.db")
        try:
            self.assertFalse(gate.grant(token), "the approval was granted twice")
        finally:
            gate.close()


class TestTheQuestionReachesTheOwnerAndTheRunContinues(ChannelCase):
    def test_a_paused_saga_is_answered_from_telegram_and_completes(self):
        channel = self.channel()
        system = self.system()
        agent = cli.workflow_agent(system, state_dir=self.root,
                                   adapters={"github": StubGithub()}, channel=channel)
        try:
            agent.submit("github_write_action", "wf-tg", {
                "workflow_id": "wf-tg", "read_path": "/repos/o/r/pulls/1",
                "write_path": "/repos/o/r/issues/1/comments", "action_kind": "comment",
                "repo": "o/r", "target_ref": "1", "body": "hello",
            })
            paused = agent.run_or_resume("wf-tg")
            self.assertEqual(paused["status"], "AWAITING_APPROVAL")
            self.assertEqual(len(channel.api.sent), 1, "the owner was never asked")
            reference = next(iter(channel.awaiting))
            self.assertNotIn("raw-token", channel.api.sent[0]["text"])
            self.assertTrue(channel.handle_update(self.approve_update(reference)))
            finished = agent.run_or_resume("wf-tg")
            self.assertEqual(finished["status"], "COMPLETED")
        finally:
            agent.close()


class TestTheDaemonForwardsAnswers(ChannelCase):
    def bot(self, channel) -> TelegramBot:
        bot = TelegramBot(object(), self.settings(), api=FakeTelegram())
        bot.approval_channel = channel
        return bot

    def test_a_callback_query_is_answered_and_not_run_as_a_goal(self):
        import asyncio

        channel = self.channel()
        binding = ActionBinding(operation="comment", target="o/r", path="1:abc")
        token, reference = self.issue(binding)
        channel.deliver_request(workflow_id="wf", step_name="github_apply_write",
                                binding=binding, expires_at=10 ** 9, token_ref=reference,
                                raw_token=token)
        bot = self.bot(channel)
        ran = asyncio.run(bot.handle_update(self.approve_update(reference)))
        self.assertFalse(ran, "an approval answer must not start a goal")
        self.assertEqual(bot.stats["updates_handled"], 1)

    def test_the_daemon_still_handles_ordinary_messages(self):
        import asyncio

        bot = self.bot(None)
        ran = asyncio.run(bot.handle_update({
            "message": {"text": "/help", "from": {"id": 11}, "chat": {"id": 11}}}))
        self.assertFalse(ran)
        self.assertEqual(len(bot.api.sent), 1)


class TestAReferenceAskedAfterTheChannelWasBuilt(ChannelCase):
    """The daemon reads its state file once, at boot; the shell asks later."""

    def test_a_channel_built_before_the_question_still_answers_it(self):
        from core.approval import token_reference

        daemon_channel = self.channel()          # built first, as a daemon would
        asking_channel = self.channel()          # the shell process, later
        binding = ActionBinding(operation="comment", target="o/r", path="1:abc")
        token, reference = self.issue(binding)
        asking_channel.deliver_request(workflow_id="wf", step_name="github_apply_write",
                                       binding=binding, expires_at=10 ** 9,
                                       token_ref=reference, raw_token=token)
        self.assertNotIn(reference, daemon_channel.awaiting,
                         "the daemon channel already knew the reference, so this proves nothing")
        self.assertTrue(daemon_channel.handle_update(self.approve_update(reference)))
        gate = DurableApprovalGate(self.root / "saga.db")
        try:
            self.assertIsNotNone(gate.live_token(binding),
                                 "the answer reached a channel that did not know the question")
        finally:
            gate.close()

    def test_the_reasons_for_a_missing_team_reach_the_model(self):
        import argparse
        import asyncio
        import main as cli
        from config.settings import Settings

        root = self.root
        # Point every team root at a directory that does not exist, so a team
        # really is missing here rather than merely unconfigured.
        empty = root / "no-teams"
        system = cli.build_system(Settings(
            data_dir=root, workspace_dir=empty, teams_dir=empty, stage_dir=empty,
            education_dir=empty, office_dir=empty, marketing_dir=empty,
            business_dir=empty))

        self.addCleanup(system["close"])
        args = argparse.Namespace(workspace_root=None, stage_root=None, education_root=None,
                                  office_root=None, marketing_root=None, business_root=None)
        cli.wire_teams(system, args, state_dir=root)
        tool = system["orchestrator"]._resolve_tool("dispatch_team")
        listed = asyncio.run(tool.execute(action="list"))
        self.assertEqual(listed["teams"], [])
        self.assertIn("engineering", listed["not_installed"])
        self.assertIn("workspace root", listed["not_installed"]["engineering"])

if __name__ == "__main__":  # pragma: no cover
    unittest.main()
