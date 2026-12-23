"""The write tier of the engineering team: write inside the project, run its tests.

Every test here builds a real project in a temporary directory and runs the real
command. Nothing is mocked: the point of this tier is that the exit code is the
project's own verdict, and a fake subprocess would prove nothing about that.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from core.agents.contract import ContractError, validate_output
from core.agents.sandbox import AgentContext
from core.agents.teams.engineering import MANIFEST, EngineeringAgent
from core.workforce.command import CommandError, run_command, run_command_sync
from core.workforce.project import Project, ProjectError

BROKEN = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
TEST_FILE = """import unittest
from calc import add


class TestAdd(unittest.TestCase):
    def test_adds(self):
        self.assertEqual(add(2, 3), 5)
"""


def make_project(root: Path, *, test_command=None, module=BROKEN) -> Path:
    """A real project: a module with a defect, a test that catches it, a command."""
    (root / "tests").mkdir(parents=True, exist_ok=True)
    (root / "calc.py").write_text(module, encoding="utf-8")
    (root / "tests" / "__init__.py").write_text("", encoding="utf-8")
    (root / "tests" / "test_calc.py").write_text(TEST_FILE, encoding="utf-8")
    declaration = {"test_command": test_command or [
        sys.executable, "-m", "unittest", "-q", "tests.test_calc"]}
    (root / ".workforce.json").write_text(json.dumps(declaration), encoding="utf-8")
    return root


class WorkforceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="workforce-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        make_project(self.root)
        self.agent = EngineeringAgent()
        self.context = AgentContext(MANIFEST, workspace_root=self.root)

    def run_action(self, **inputs):
        return self.agent.run(self.context, inputs)


class TestTheWriteIsContained(WorkforceTestCase):
    def test_an_absolute_path_is_refused(self):
        result = self.run_action(action="write", path="/etc/passwd", content="x")
        self.assertFalse(result.ok)
        self.assertIn("absolute", result.error)

    def test_a_path_that_climbs_out_is_refused(self):
        result = self.run_action(action="write", path="../outside.py", content="x")
        self.assertFalse(result.ok)
        self.assertIn("climbs out", result.error)

    def test_a_symlink_is_refused_rather_than_followed(self):
        outside = Path(tempfile.mkdtemp(prefix="workforce-outside-"))
        self.addCleanup(shutil.rmtree, outside, True)
        (outside / "target.py").write_text("original\n", encoding="utf-8")
        link = self.root / "linked.py"
        try:
            link.symlink_to(outside / "target.py")
        except (OSError, NotImplementedError):  # pragma: no cover - platform without symlinks
            self.skipTest("this platform cannot make a symlink")
        result = self.run_action(action="write", path="linked.py", content="replaced\n")
        self.assertFalse(result.ok)
        self.assertIn("symlink", result.error)
        # The file the link pointed at is untouched: the refusal was a refusal.
        self.assertEqual((outside / "target.py").read_text(encoding="utf-8"), "original\n")

    def test_an_executable_extension_is_refused(self):
        result = self.run_action(action="write", path="run.sh", content="#!/bin/sh\n")
        self.assertFalse(result.ok)
        self.assertIn(".sh", result.error)

    def test_a_write_reports_the_digest_before_and_after_and_the_diff(self):
        before = (self.root / "calc.py").read_bytes()
        result = self.run_action(action="write", path="calc.py", content=FIXED)
        self.assertTrue(result.ok, result.error)
        written = result.output["written"]
        self.assertEqual(written["before_sha256"], __import__("hashlib").sha256(before).hexdigest())
        self.assertNotEqual(written["sha256"], written["before_sha256"])
        self.assertFalse(written["created"])
        self.assertEqual((self.root / "calc.py").read_text(encoding="utf-8"), FIXED)
        self.assertIn("-    return a - b", written["diff"])
        self.assertIn("+    return a + b", written["diff"])
        self.assertIn("a/calc.py", written["diff"])

    def test_a_new_file_is_reported_as_created_with_no_before_digest(self):
        result = self.run_action(action="write", path="notes.md", content="a note\n")
        self.assertTrue(result.ok, result.error)
        self.assertTrue(result.output["written"]["created"])
        self.assertIsNone(result.output["written"]["before_sha256"])

    def test_the_answer_passes_the_agents_own_manifest(self):
        result = self.run_action(action="write", path="calc.py", content=FIXED)
        validate_output(MANIFEST, result, artifact_root=self.root)


class TestTheRunIsTheProjectsOwnVerdict(WorkforceTestCase):
    def test_a_failing_project_reports_the_real_failure(self):
        result = self.run_action(action="run")
        self.assertTrue(result.ok, result.error)  # the role did its job
        self.assertFalse(result.output["passed"])  # the project's tests did not
        run = result.output["run"]
        self.assertNotEqual(run["exit_code"], 0)
        self.assertFalse(run["timed_out"])
        self.assertIn("AssertionError", run["stderr"])
        self.assertEqual(run["command"][0], sys.executable)

    def test_the_same_run_passes_after_the_real_fix(self):
        self.assertFalse(self.run_action(action="run").output["passed"])
        self.assertTrue(self.run_action(action="write", path="calc.py", content=FIXED).ok)
        result = self.run_action(action="run")
        self.assertTrue(result.output["passed"], result.output["run"]["stderr"])
        self.assertEqual(result.output["run"]["exit_code"], 0)

    def test_a_project_with_no_declaration_is_not_run_against(self):
        (self.root / ".workforce.json").unlink()
        result = self.run_action(action="run")
        self.assertFalse(result.ok)
        self.assertIn(".workforce.json", result.error)

    def test_a_declaration_that_is_not_json_is_refused(self):
        (self.root / ".workforce.json").write_text("{not json", encoding="utf-8")
        result = self.run_action(action="run")
        self.assertFalse(result.ok)
        self.assertIn("not readable JSON", result.error)

    def test_the_child_does_not_inherit_a_secret_from_the_environment(self):
        os.environ["WORKFORCE_TEST_TOKEN"] = "should-not-travel"
        self.addCleanup(os.environ.pop, "WORKFORCE_TEST_TOKEN", None)
        (self.root / ".workforce.json").write_text(json.dumps({"test_command": [
            sys.executable, "-c",
            "import os;print('LEAKED' if 'WORKFORCE_TEST_TOKEN' in os.environ else 'CLEAN')",
        ]}), encoding="utf-8")
        result = self.run_action(action="run")
        self.assertIn("CLEAN", result.output["run"]["stdout"])
        self.assertNotIn("LEAKED", result.output["run"]["stdout"])

    def test_a_command_that_outlives_its_timeout_is_ended_with_its_tree(self):
        (self.root / ".workforce.json").write_text(json.dumps({"test_command": [
            sys.executable, "-c", "import time;time.sleep(30)"]}), encoding="utf-8")
        project = Project.open(self.root, [sys.executable, "-c", "import time;time.sleep(30)"])
        outcome = run_command_sync(project, timeout=1.0)
        self.assertTrue(outcome.timed_out)
        self.assertFalse(outcome.passed)
        self.assertNotEqual(outcome.kill_method, "none")
        self.assertLess(outcome.duration_seconds, 20)

    def test_a_noisy_command_is_capped_and_says_how_much_was_dropped(self):
        (self.root / ".workforce.json").write_text(json.dumps({"test_command": [
            sys.executable, "-c", "print('x' * 200000)"]}), encoding="utf-8")
        project = Project.open(self.root, [sys.executable, "-c", "print('x' * 200000)"])
        outcome = run_command_sync(project, max_output_bytes=1000)
        self.assertTrue(outcome.truncated)
        self.assertIn("truncated", outcome.stdout)
        self.assertLess(len(outcome.stdout), 1200)


class TestTheBoundaryIsDeclaredAndTrue(unittest.TestCase):
    def test_the_isolation_facts_are_reported(self):
        from core.workforce.command import isolation

        facts = isolation()
        self.assertFalse(facts["shell"])
        self.assertTrue(facts["environment_scrubbed"])
        self.assertTrue(facts["wall_clock_timeout"])
        self.assertTrue(facts["output_capped"])
        # The two that must never be claimed: this runner is not a sandbox.
        self.assertFalse(facts["filesystem_isolated"])
        self.assertFalse(facts["network_isolated"])

    def test_os_resource_limits_are_reported_honestly_per_platform(self):
        import os

        from core.workforce.command import isolation

        facts = isolation()
        if os.name == "nt":
            self.assertEqual(facts["os_resource_limits"], "none on Windows")
        else:
            self.assertEqual(facts["os_resource_limits"], "posix rlimits")

    def test_a_command_is_an_argument_not_a_shell_line(self):
        # The same characters that would be a redirection in a shell are an argument
        # here, and the program receives them as one.
        root = Path(tempfile.mkdtemp(prefix="workforce-argv-"))
        self.addCleanup(shutil.rmtree, root, True)
        command = [sys.executable, "-c",
                   "import sys;print(len(sys.argv) - 1, sys.argv[1])", "a;b|c"]
        project = Project.open(root, command)
        outcome = run_command_sync(project)
        self.assertTrue(outcome.passed, outcome.stderr)
        self.assertIn("1 a;b|c", outcome.stdout)

    def test_the_result_carries_the_isolation_facts_with_the_run(self):
        root = Path(tempfile.mkdtemp(prefix="workforce-iso-"))
        self.addCleanup(shutil.rmtree, root, True)
        project = Project.open(root, [sys.executable, "-c", "print('hi')"])
        outcome = run_command_sync(project)
        self.assertFalse(outcome.as_dict()["isolation"]["network_isolated"])


class TestTheCommandIsNeverAShell(unittest.TestCase):
    def test_a_shell_string_is_refused(self):
        root = Path(tempfile.mkdtemp(prefix="workforce-"))
        self.addCleanup(shutil.rmtree, root, True)
        with self.assertRaises(ProjectError) as caught:
            Project.open(root, ["python3 -m unittest && echo done"])
        self.assertIn("shell", str(caught.exception))

    def test_a_shell_as_the_first_element_is_refused(self):
        root = Path(tempfile.mkdtemp(prefix="workforce-"))
        self.addCleanup(shutil.rmtree, root, True)
        for shell in ("sh", "/bin/bash", "cmd.exe", "powershell"):
            with self.assertRaises(ProjectError):
                Project.open(root, [shell, "-c", "true"])

    def test_a_single_element_with_a_metacharacter_is_read_as_a_shell_line(self):
        root = Path(tempfile.mkdtemp(prefix="workforce-"))
        self.addCleanup(shutil.rmtree, root, True)
        for line in ("python3 -m unittest > log.txt", "pytest; rm -rf /", "python3|x"):
            with self.assertRaises(ProjectError):
                Project.open(root, [line])

    def test_a_command_substitution_is_refused_in_any_element(self):
        root = Path(tempfile.mkdtemp(prefix="workforce-"))
        self.addCleanup(shutil.rmtree, root, True)
        with self.assertRaises(ProjectError):
            Project.open(root, ["python3", "-m", "unittest", "$(whoami)"])
        with self.assertRaises(ProjectError):
            Project.open(root, ["python3", "-m", "unittest", "a\nb"])

    def test_an_empty_command_is_refused(self):
        root = Path(tempfile.mkdtemp(prefix="workforce-"))
        self.addCleanup(shutil.rmtree, root, True)
        with self.assertRaises(ProjectError):
            Project.open(root, [])

    def test_a_root_that_is_not_a_directory_is_refused(self):
        with self.assertRaises(ProjectError):
            Project.open("/nonexistent-workforce-root", ["python3", "-m", "unittest"])

    def test_run_command_refuses_something_that_is_not_a_project(self):
        with self.assertRaises(CommandError):
            run_command_sync({"root": "."})


class TestTheHostStillComputesTheAuthority(unittest.TestCase):
    def test_the_write_tier_is_gated_by_the_host(self):
        # requires_approval is the manifest's claim; needs_approval is the host's
        # answer, and the host's answer is what the bridge acts on.
        self.assertTrue(MANIFEST.needs_approval)
        self.assertEqual(MANIFEST.side_effects, "local_write")

    def test_the_new_capabilities_are_declared_and_have_no_wildcard(self):
        self.assertIn("code_edit", MANIFEST.capabilities)
        self.assertIn("code_verify", MANIFEST.capabilities)
        for item in MANIFEST.capabilities + MANIFEST.allowed_tools:
            self.assertNotIn("*", item)

    def test_an_undeclared_input_key_is_refused_by_the_contract(self):
        from core.agents.contract import validate_payload

        with self.assertRaises(ContractError):
            validate_payload(MANIFEST.input_schema,
                             {"action": "run", "shell": "rm -rf /"}, path="input")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
