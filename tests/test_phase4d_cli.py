"""Phase 4D-3b tests: the workflow CLI, offline.

Every test here drives ``main.py`` through its own parser and its own dispatch
functions, with the agent replaced by a recorder: what is being tested is the
command surface, not the saga underneath it.
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest import mock

import main as cli


class FakeAgent:
    def __init__(self, *, fail_integrity: bool = False) -> None:
        self.calls: List[Dict[str, Any]] = []
        self.fail_integrity = fail_integrity

    def close(self) -> None:
        self.calls.append({"call": "close"})

    def submit(self, spec: str, workflow_id: str, context: Dict[str, Any]) -> Dict[str, Any]:
        self.calls.append({"call": "submit", "spec": spec, "workflow_id": workflow_id,
                           "context": context})
        return {}

    def run_or_resume(self, workflow_id: str, **kwargs: Any) -> Dict[str, Any]:
        self.calls.append({"call": "run_or_resume", "workflow_id": workflow_id})
        return {"workflow_id": workflow_id, "status": "AWAITING_APPROVAL"}

    def approve_by_token(self, token: str) -> bool:
        self.calls.append({"call": "approve", "token": token})
        return True

    def deny_by_token(self, token: str, reason: str = "") -> bool:
        self.calls.append({"call": "deny", "token": token, "reason": reason})
        return True

    def resolve_manual(self, workflow_id: str, step: int, outcome: str, note: str = "") -> Dict[str, Any]:
        self.calls.append({"call": "resolve", "workflow_id": workflow_id, "step": step,
                           "outcome": outcome, "note": note})
        return {}

    def retry_compensation(self, workflow_id: str) -> Dict[str, Any]:
        self.calls.append({"call": "retry", "workflow_id": workflow_id})
        return {}

    def status(self, workflow_id: str) -> Dict[str, Any]:
        self.calls.append({"call": "status", "workflow_id": workflow_id})
        return {"workflow_id": workflow_id, "status": "RUNNING"}

    def verify_integrity(self) -> Dict[str, Any]:
        self.calls.append({"call": "verify"})
        if self.fail_integrity:
            from core.master_agent import RuntimeIntegrityError
            raise RuntimeIntegrityError("the audit chain does not verify")
        return {"ok": True}


class CliCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def run_cli(self, argv: List[str], *, stdin: str = "", agent: Optional[FakeAgent] = None):
        out, err = io.StringIO(), io.StringIO()
        agent = agent if agent is not None else FakeAgent()
        system = {"redactor": None, "tools": {}}
        with mock.patch.object(cli, "Settings") as settings, \
                mock.patch.object(cli, "build_system", return_value=system), \
                mock.patch.object(cli, "workflow_agent", return_value=agent), \
                mock.patch.object(sys, "stdin", io.StringIO(stdin)), \
                redirect_stdout(out), redirect_stderr(err):
            settings.load.return_value = object()
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue(), agent

    def context_file(self, payload: Dict[str, Any]) -> str:
        path = self.dir / "context.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return str(path)


class TestTheTokenNeverTravelsInArgv(CliCase):
    def test_a_token_flag_is_refused_without_echoing_it(self):
        # argparse echoes an unrecognised value back in its own error message, so
        # the refusal happens before it parses. Both spellings, and the value must
        # appear in neither stream.
        for argv in (["approve", "--token", "secret-value"],
                     ["approve", "--token=secret-value"]):
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.main(argv)
            self.assertEqual(code, 2)
            self.assertIn("--token-stdin", err.getvalue())
            self.assertNotIn("secret-value", out.getvalue() + err.getvalue())

    def test_the_usage_offers_stdin_and_no_token_flag(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            with self.assertRaises(SystemExit):
                cli.main(["--help"])
        self.assertIn("--token-stdin", out.getvalue())
        self.assertNotIn("--token ", out.getvalue())

    def test_approve_requires_stdin_and_prints_the_token_nowhere(self):
        code, out, err, agent = self.run_cli(["approve", "--token-stdin"],
                                             stdin="token-abc\n")
        self.assertEqual(code, 0)
        self.assertEqual(agent.calls[0]["call"], "approve")
        self.assertNotIn("token-abc", out)
        self.assertNotIn("token-abc", err)

    def test_approve_without_the_stdin_flag_is_refused(self):
        code, out, err, agent = self.run_cli(["approve"])
        self.assertEqual(code, 2)
        self.assertIn("--token-stdin", err)
        self.assertEqual(agent.calls, [])

    def test_an_empty_stdin_is_refused(self):
        code, out, err, agent = self.run_cli(["approve", "--token-stdin"], stdin="")
        self.assertEqual(code, 2)
        self.assertIn("no token arrived", err)

    def test_deny_carries_the_reason_and_keeps_the_token_out_of_the_output(self):
        code, out, err, agent = self.run_cli(["deny", "--token-stdin", "--reason", "no"],
                                             stdin="token-xyz\n")
        self.assertEqual(code, 0)
        self.assertEqual(agent.calls[0], {"call": "deny", "token": "token-xyz", "reason": "no"})
        self.assertNotIn("token-xyz", out + err)


class TestTheExistingFlagsStillWork(CliCase):
    def test_check_still_runs_and_returns_its_code(self):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "Settings") as settings, \
                mock.patch.object(cli, "build_system", return_value={}), \
                mock.patch.object(cli, "check_environment", return_value=0) as check, \
                redirect_stdout(out), redirect_stderr(err):
            settings.load.return_value = object()
            self.assertEqual(cli.main(["--check"]), 0)
        self.assertTrue(check.called, "--check no longer reaches check_environment")

    def test_the_vault_command_still_dispatches(self):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "Settings") as settings, \
                mock.patch.object(cli, "build_system", return_value={"_out": None}), \
                mock.patch.object(cli, "vault_command", return_value=0) as vault, \
                redirect_stdout(out), redirect_stderr(err):
            settings.load.return_value = object()
            self.assertEqual(cli.main(["vault", "list"]), 0)
        self.assertTrue(vault.called)

    def test_a_goal_is_not_treated_as_a_workflow_command(self):
        self.assertNotIn("goal", cli.WORKFLOW_COMMANDS)
        self.assertNotIn("vault", cli.WORKFLOW_COMMANDS)

    def test_the_parser_still_knows_every_flag_that_existed_before(self):
        parser = cli.build_parser() if hasattr(cli, "build_parser") else None
        if parser is None:
            # The parser is built inside main(); parse a full legacy invocation
            # and assert nothing in it is rejected.
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(cli, "Settings") as settings, \
                    mock.patch.object(cli, "build_system", return_value={}), \
                    mock.patch.object(cli, "check_environment", return_value=0), \
                    redirect_stdout(out), redirect_stderr(err):
                settings.load.return_value = object()
                self.assertEqual(cli.main(["--session", "s1", "--json", "--check"]), 0)
            self.assertNotIn("unrecognized", err.getvalue())


class TestTheWorkflowSubcommands(CliCase):
    def test_run_reads_the_context_and_prints_the_snapshot(self):
        path = self.context_file({"url": "https://example.com", "chat_id": 7})
        code, out, err, agent = self.run_cli(
            ["run", "browser_research_and_deliver", "--workflow-id", "wf",
             "--context-file", path, "--stage-root", str(self.dir)])
        self.assertEqual(code, 0)
        submitted = agent.calls[0]
        self.assertEqual(submitted["spec"], "browser_research_and_deliver")
        self.assertEqual(submitted["workflow_id"], "wf")
        self.assertEqual(submitted["context"]["stage_root"], str(self.dir))
        self.assertIn("AWAITING_APPROVAL", out)

    def test_run_without_a_context_file_is_refused(self):
        code, out, err, agent = self.run_cli(["run", "gmail_draft_and_send",
                                              "--workflow-id", "wf"])
        self.assertEqual(code, 2)
        self.assertIn("--context-file", err)

    def test_resume_status_and_retry_reach_the_agent(self):
        for argv, expected in (
            (["resume", "--workflow-id", "wf"], "run_or_resume"),
            (["status", "--workflow-id", "wf"], "status"),
            (["retry-comp", "--workflow-id", "wf"], "retry"),
        ):
            code, out, err, agent = self.run_cli(argv)
            self.assertEqual(code, 0, err)
            self.assertEqual(agent.calls[0]["call"], expected)

    def test_the_exit_code_follows_the_saga_instead_of_always_being_zero(self):
        # The command used to return 0 whatever the saga ended as, so a run that
        # ended in FAILED_AFTER_PIVOT was indistinguishable from one that worked.
        class Ending(FakeAgent):
            def __init__(self, status: str) -> None:
                super().__init__()
                self.ending = status

            def run_or_resume(self, workflow_id: str, **kwargs: Any) -> Dict[str, Any]:
                return {"workflow_id": workflow_id, "status": self.ending}

        for status, expected in (("COMPLETED", 0), ("AWAITING_APPROVAL", 0),
                                 ("NEEDS_MANUAL_REVIEW", 3), ("FAILED_AFTER_PIVOT", 1),
                                 ("COMPENSATED", 1), ("COMPENSATION_FAILED", 1)):
            code, out, err, _agent = self.run_cli(["resume", "--workflow-id", "wf"],
                                                  agent=Ending(status))
            self.assertEqual(code, expected, f"{status} exited {code}: {err}")

    def test_resolve_takes_the_workflow_step_and_outcome_positionally(self):
        code, out, err, agent = self.run_cli(
            ["resolve", "wf", "1", "succeeded", "--note", "it went out"])
        self.assertEqual(code, 0)
        self.assertEqual(agent.calls[0], {"call": "resolve", "workflow_id": "wf",
                                          "step": 1, "outcome": "succeeded",
                                          "note": "it went out"})

    def test_a_missing_workflow_id_is_refused_with_a_non_zero_code(self):
        code, out, err, agent = self.run_cli(["status"])
        self.assertEqual(code, 2)
        self.assertIn("--workflow-id", err)

    def test_verify_audit_exits_non_zero_when_the_chain_does_not_verify(self):
        agent = FakeAgent(fail_integrity=True)
        code, out, err, _ = self.run_cli(["verify-audit"], agent=agent)
        self.assertEqual(code, 1)
        self.assertIn("refused", err)

    def test_verify_audit_exits_zero_when_it_does(self):
        code, out, err, _ = self.run_cli(["verify-audit"])
        self.assertEqual(code, 0)
        self.assertIn('"ok": true', out)


class TestTheAgentIsClosed(CliCase):
    def test_every_invocation_closes_its_agent(self):
        code, out, err, agent = self.run_cli(["status", "--workflow-id", "wf"])
        self.assertEqual(code, 0, err)
        self.assertEqual(agent.calls[-1]["call"], "close",
                         "the CLI left three SQLite connections open")

    def test_a_refused_invocation_still_closes_what_it_opened(self):
        code, out, err, agent = self.run_cli(["status"])
        self.assertEqual(code, 2)
        self.assertIn("--workflow-id", err)
        self.assertEqual([call["call"] for call in agent.calls], ["close"])


class TestTheStageRootIsRequired(CliCase):
    def test_the_browser_workflow_refuses_without_a_stage_root(self):
        with self.assertRaises(ValueError) as caught:
            cli.workflow_agent({"redactor": None, "tools": {}}, stage_root=None,
                               adapters={"browser": object(), "delivery": object(),
                                         "telegram": object()})
        self.assertIn("stage_root", str(caught.exception))

    def test_the_stage_dir_helper_refuses_a_dot_root(self):
        from core.workflows import workflow_stage_dir
        for root in (".", "", None):
            with self.assertRaises(ValueError, msg=root):
                workflow_stage_dir(root, "wf")

    def test_a_relative_dot_is_not_a_delivery_root(self):
        with self.assertRaises(ValueError):
            cli.workflow_agent({"redactor": None, "tools": {}}, stage_root=".",
                               adapters={"browser": object(), "delivery": object(),
                                         "telegram": object()})

    def test_a_real_directory_is_accepted(self):
        agent = cli.workflow_agent({"redactor": None, "tools": {}},
                                   state_dir=self.dir / "state",
                                   stage_root=self.dir,
                                   adapters={"browser": object(), "delivery": object(),
                                             "telegram": object()})
        self.addCleanup(agent.close)
        self.assertIn("browser_research_and_deliver", agent.registry.names())


class TestTheAdaptersAreDiscoveredNotInvented(unittest.TestCase):
    def test_no_tools_means_no_adapters(self):
        self.assertEqual(cli.workflow_adapters({"tools": {}}), {})

    def test_a_broken_client_is_simply_absent(self):
        class Broken:
            timeout = 30.0

            def request(self, *args: Any, **kwargs: Any) -> Any:
                raise AssertionError("never called")

        adapters = cli.workflow_adapters({"tools": {"github": None, "gmail": Broken()}})
        self.assertIn("gmail", adapters)
        self.assertNotIn("github", adapters)

    def test_the_browser_and_delivery_adapters_are_discovered_too(self):
        # 4E: symmetric discovery. With a stage root given, the two adapters that
        # need a directory are found the same way the three service clients are.
        browser, delivery = object(), object()
        adapters = cli.workflow_adapters(
            {"tools": {"browser": browser, "delivery": delivery}},
            stage_root="/tmp/stage")
        self.assertIs(adapters.get("browser"), browser)
        self.assertIs(adapters.get("delivery"), delivery)

    def test_without_a_stage_root_delivery_is_not_discovered_but_the_browser_is(self):
        # The split that remains, and why: a directory nobody chose is not a
        # delivery root, so delivery stays absent until a caller names one. The
        # browser is not a directory - it launches on its own first use - so
        # holding it back until a stage root was named kept the team that reads
        # pages from installing at all.
        adapters = cli.workflow_adapters(
            {"tools": {"browser": object(), "delivery": object()}})
        self.assertIn("browser", adapters)
        self.assertNotIn("delivery", adapters)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
