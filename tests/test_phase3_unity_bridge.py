"""Phase 3: the Editor bridge contract, and the stand-in that speaks it.

No test here starts Unity. What they prove is the host side: the request the bridge
writes, the command line Unity's own ``-executeMethod`` needs, the response it reads back,
and the one thing that matters most about a bridge in a system that reports evidence -
that a response from the stand-in can never be read as a response from an Editor.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from core.host import engines
from core.unity.bridge import (CONTRACT, DEFAULT_METHOD, OPERATIONS, REQUEST_VAR,
                               RESPONSE_VAR, BridgeError, BridgeRequest, UnityBridge,
                               bridge_for, parse_response)
from core.unity.provenance import FAILED, INFERRED, INSPECTED, VERIFIED

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "fixtures" / "unity-mini"
STAND_IN = ROOT / "tools" / "unity_standin.py"


def stand_in_bridge(project: Path = FIXTURE) -> UnityBridge:
    """A bridge whose far end is the stand-in, started as a real child process."""
    profile = engines.EngineProfile(name="unity-stand-in", executable=sys.executable,
                                    configured_by="the stand-in")
    return UnityBridge(project, profile=profile, stand_in=STAND_IN)


class TestTheRequest(unittest.TestCase):
    def test_a_request_carries_the_contract_the_operation_and_the_project(self):
        body = BridgeRequest(operation="project.info", project="P", parameters={"a": 1}).as_dict()
        self.assertEqual(body["contract"], CONTRACT)
        self.assertEqual(body["operation"], "project.info")
        self.assertEqual(body["project"], "P")
        self.assertEqual(body["parameters"], {"a": 1})
        self.assertTrue(body["request_id"])

    def test_two_requests_do_not_share_a_request_id(self):
        first = BridgeRequest(operation="project.info").as_dict()["request_id"]
        second = BridgeRequest(operation="project.info").as_dict()["request_id"]
        self.assertNotEqual(first, second)

    def test_an_operation_the_contract_does_not_have_is_refused_before_anything_runs(self):
        with self.assertRaises(ValueError) as caught:
            BridgeRequest(operation="unity.doMagic")
        self.assertIn("unknown operation", str(caught.exception))

    def test_the_contract_names_every_operation_the_workforce_needs(self):
        for operation in ("project.info", "scene.inspect", "prefab.inspect", "asset.write",
                          "scene.modify", "compile.check", "test.run", "build.run",
                          "editor.refresh"):
            self.assertIn(operation, OPERATIONS)


class TestTheCommandLine(unittest.TestCase):
    def test_the_arguments_are_unitys_own_batch_flags(self):
        bridge = stand_in_bridge()
        arguments = bridge.arguments()[1:]  # the stand-in's own path comes first
        self.assertIn("-batchmode", arguments)
        self.assertIn("-quit", arguments)
        self.assertIn("-executeMethod", arguments)
        self.assertEqual(arguments[arguments.index("-executeMethod") + 1], DEFAULT_METHOD)
        self.assertEqual(arguments[arguments.index("-projectPath") + 1], str(FIXTURE))

    def test_the_command_line_starts_with_the_configured_executable(self):
        bridge = stand_in_bridge()
        self.assertEqual(bridge.command_line()[0], sys.executable)


class TestWhatTheStandInAnswers(unittest.TestCase):
    def test_a_scene_inspection_comes_back_through_a_real_process(self):
        result = stand_in_bridge().run("scene.inspect", parameters={"scene": "Main.unity"},
                                       timeout_s=60)
        self.assertEqual(result.status, "ok", result.error)
        operation = result.operation("scene.inspect")
        self.assertIsNotNone(operation)
        self.assertIn("Main Camera [Camera, AudioListener]", operation.result["hierarchy"])
        self.assertEqual(operation.result["path"], "Assets/Scenes/Main.unity")

    def test_a_stand_in_response_is_never_verified_and_says_what_it_is(self):
        result = stand_in_bridge().run("project.info", timeout_s=60)
        self.assertEqual(result.status, "ok", result.error)
        self.assertFalse(result.from_editor)
        self.assertFalse(result.verified)
        self.assertEqual(result.provenance, INFERRED)
        self.assertIn("stand-in", result.implementation)

    def test_the_project_info_agrees_with_the_static_reader(self):
        result = stand_in_bridge().run("project.info", timeout_s=60)
        operation = result.operation("project.info")
        self.assertEqual(operation.result["editor_version"]["value"], "2022.3.22f1")
        self.assertEqual(operation.result["editor_version"]["provenance"], INSPECTED)

    def test_an_operation_that_needs_an_editor_is_unsupported_and_says_why(self):
        result = stand_in_bridge().run("compile.check", timeout_s=60)
        self.assertEqual(result.status, "unsupported")
        self.assertIn("needs a running Unity Editor", result.error)
        self.assertFalse(result.verified)

    def test_the_supervisors_receipt_travels_with_the_result(self):
        result = stand_in_bridge().run("project.info", timeout_s=60)
        self.assertEqual(result.receipt.get("status"), "completed")
        self.assertEqual(result.receipt.get("exit_code"), 0)


class TestARealEditorResponse(unittest.TestCase):
    def test_an_editor_response_is_verified(self):
        payload = {"contract": CONTRACT, "status": "ok", "implementation": "unity-editor",
                   "unity_version": "2022.3.22f1",
                   "operations": [{"operation": "project.info", "status": "ok", "result": {}}]}
        result = parse_response(payload)
        self.assertTrue(result.verified)
        self.assertTrue(result.from_editor)
        self.assertEqual(result.provenance, VERIFIED)

    def test_a_response_naming_another_contract_is_refused(self):
        with self.assertRaises(BridgeError) as caught:
            parse_response({"contract": "unity-bridge/2", "status": "ok",
                            "implementation": "unity-editor"})
        self.assertIn("contract", str(caught.exception))

    def test_a_response_that_does_not_say_who_wrote_it_is_refused(self):
        with self.assertRaises(BridgeError) as caught:
            parse_response({"contract": CONTRACT, "status": "ok"})
        self.assertIn("which implementation", str(caught.exception))

    def test_an_operation_entry_without_a_name_is_refused(self):
        with self.assertRaises(BridgeError):
            parse_response({"contract": CONTRACT, "status": "ok",
                            "implementation": "unity-editor", "operations": [{"status": "ok"}]})

    def test_diagnostics_travel_through(self):
        payload = {"contract": CONTRACT, "status": "failed", "implementation": "unity-editor",
                   "operations": [], "error": "compilation failed",
                   "diagnostics": [{"level": "error", "message": "CS1002: ; expected",
                                    "file": "Assets/Scripts/PlayerController.cs", "line": 12}]}
        result = parse_response(payload)
        self.assertEqual(result.diagnostics[0]["line"], 12)
        self.assertEqual(result.status, "failed")


class TestFailuresAreReportedNotRaised(unittest.TestCase):
    def runner(self, receipt, response=None):
        """A runner that writes whatever response it is given and returns the receipt."""
        def run(profile, arguments, *, env=None, **kwargs):
            if response is not None:
                Path(env[RESPONSE_VAR]).write_text(
                    response if isinstance(response, str) else json.dumps(response),
                    encoding="utf-8")
            return receipt
        return run

    def test_no_response_file_is_a_failure_that_names_the_exit_code(self):
        bridge = UnityBridge(FIXTURE, profile=engines.EngineProfile(
            name="unity", executable=sys.executable, configured_by="test"),
            runner=self.runner({"status": "failed", "exit_code": 1}))
        result = bridge.run("project.info")
        self.assertEqual(result.status, "failed")
        self.assertIn("no response file", result.error)
        self.assertIn("exit code 1", result.error)
        self.assertEqual(result.provenance, FAILED)

    def test_a_response_that_is_not_json_is_a_failure_that_names_the_reason(self):
        bridge = UnityBridge(FIXTURE, profile=engines.EngineProfile(
            name="unity", executable=sys.executable, configured_by="test"),
            runner=self.runner({"status": "completed", "exit_code": 0}, response="{ not json"))
        result = bridge.run("project.info")
        self.assertEqual(result.status, "failed")
        self.assertIn("not JSON", result.error)

    def test_a_response_that_omits_the_operation_says_so(self):
        payload = {"contract": CONTRACT, "status": "ok", "implementation": "unity-editor",
                   "operations": []}
        bridge = UnityBridge(FIXTURE, profile=engines.EngineProfile(
            name="unity", executable=sys.executable, configured_by="test"),
            runner=self.runner({"status": "completed", "exit_code": 0}, response=payload))
        result = bridge.run("project.info")
        self.assertIn("does not mention 'project.info'", result.error)

    def test_a_missing_editor_is_unavailable_with_the_reason_and_nothing_started(self):
        bridge = bridge_for(FIXTURE, settings=SimpleNamespace())
        result = bridge.run("project.info")
        self.assertEqual(result.status, "unavailable")
        self.assertIn("UNITY_PATH", result.error)
        self.assertFalse(result.verified)

    def test_the_two_variables_the_editor_reads_are_set_for_the_child(self):
        seen = {}

        def runner(profile, arguments, *, env=None, **kwargs):
            seen.update(env or {})
            return {"status": "completed", "exit_code": 0}

        bridge = UnityBridge(FIXTURE, profile=engines.EngineProfile(
            name="unity", executable=sys.executable, configured_by="test"), runner=runner)
        bridge.run("project.info")
        self.assertIn(REQUEST_VAR, seen)
        self.assertIn(RESPONSE_VAR, seen)


class TestTheStandInIsConfiguredAsOne(unittest.TestCase):
    def test_bridge_for_a_stand_in_runs_the_interpreter_and_names_the_stand_in(self):
        bridge = bridge_for(FIXTURE, stand_in=STAND_IN)
        self.assertEqual(bridge.profile.executable, sys.executable)
        self.assertEqual(bridge.profile.name, "unity-stand-in")
        self.assertEqual(Path(bridge.arguments()[0]), STAND_IN)

    def test_the_stand_in_says_it_is_a_stand_in_in_the_response_itself(self):
        """The JSON a reader may hold without the docs has to say it, not only a docstring."""
        with tempfile.TemporaryDirectory() as workspace:
            request = BridgeRequest(operation="project.info", project=str(FIXTURE))
            request_path = request.write(Path(workspace) / "request.json")
            response_path = Path(workspace) / "response.json"
            env = dict(os.environ, **{REQUEST_VAR: str(request_path),
                                      RESPONSE_VAR: str(response_path)})
            completed = subprocess.run([sys.executable, str(STAND_IN)], env=env,
                                       capture_output=True, text=True, timeout=60)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            body = json.loads(response_path.read_text(encoding="utf-8"))
        self.assertIs(body["stand_in"], True)
        self.assertEqual(body["implementation"], "stand-in")
        self.assertIn("not by Unity", body["notice"])
        self.assertIn("no evidence at all about the project", body["notice"])


class TestTheContainerLayer(unittest.TestCase):
    """The parts of the docker path that can be checked without docker."""

    def test_a_credential_on_the_command_line_is_redacted(self):
        from core.unity.docker import redact
        command = ["docker", "run", "--env", "UNITY_PASSWORD=hunter2",
                   "/opt/unity/Editor/Unity", "-password", "hunter2", "-quit"]
        shown = redact(command)
        self.assertNotIn("hunter2", " ".join(shown))
        self.assertIn("UNITY_PASSWORD=***", shown)
        self.assertEqual(shown[-2:], ["***", "-quit"])

    def test_a_cached_license_is_checked_before_it_is_trusted(self):
        from core.unity.docker import LICENSE_FILE, license_state
        with tempfile.TemporaryDirectory() as directory:
            self.assertFalse(license_state(directory)["usable"], "no file is not a license")
            fragment = Path(directory) / LICENSE_FILE
            fragment.write_text("<License>half", encoding="utf-8")
            state = license_state(directory)
            self.assertFalse(state["usable"])
            self.assertIn("fragment", state["reason"])
            real = Path(directory) / LICENSE_FILE
            real.write_text('<?xml version="1.0"?>\n<License><Serial>1</Serial>'
                            + "<!-- padding -->" + "x" * 2000 + "</License>", encoding="utf-8")
            self.assertTrue(license_state(directory)["usable"])

    def test_the_reason_is_found_where_it_is_not_the_tail(self):
        """A real batchmode log ends in allocator counters; the reason is in the middle."""
        from core.unity.docker import diagnostic
        log = ["Initialize engine version: 2022.3.22f1",
               "[Licensing::Module] Trying to connect to existing licensing client channel",
               "[Licensing::Client] Error: Code 401 while processing request",
               "Unable to acquire a license for the Editor: the account is not entitled",
               "[ALLOC_TEMP_AssetGarbageCollectorHelper] x 3",
               "  Initial Block Size 64.0 KB",
               "##utp:{\"type\":\"MemoryLeaks\",\"processId\":1}"]
        picked = diagnostic(log)
        self.assertIn("Unable to acquire a license for the Editor: the account is not entitled",
                      picked)
        self.assertIn("[Licensing::Client] Error: Code 401 while processing request", picked)
        self.assertFalse([line for line in picked if "ALLOC_TEMP" in line],
                         "allocator counters are not a reason")
        self.assertEqual(diagnostic(log), picked, "the selection is stable")

    def test_a_credential_in_printed_text_is_replaced(self):
        from core.unity.docker import redact_text
        shown = redact_text("unity -username someone@example.com failed: wrong password",
                            ("someone@example.com", "wrong password"))
        self.assertNotIn("someone@example.com", shown)
        self.assertNotIn("wrong password", shown)
        self.assertIn("unity -username *** failed: ***", shown)

    def test_the_forensic_container_mounts_the_license_and_names_no_credential(self):
        from core.unity import docker
        seen = {}

        def fake_run(command, timeout_s):
            seen["command"] = command
            return {"status": "completed", "exit_code": 0, "argv": command}

        original = docker._run
        docker._run = fake_run
        try:
            with tempfile.TemporaryDirectory() as directory:
                docker.license_forensics("unityci/editor:tag", license_dir=directory)
        finally:
            docker._run = original
        command = seen["command"]
        self.assertIn(f"{Path(directory).resolve()}:{docker.LICENSE_HOME}", command,
                      "the client log is only reachable through the mounted license home")
        self.assertIn("licens", command[-1].lower())
        self.assertNotIn("UNITY_PASSWORD", " ".join(command))
        self.assertLess(command.index("unityci/editor:tag"), command.index("bash"),
                        "the image goes before the command, as it must for docker")

    def test_activation_uses_the_licensing_client_not_the_editor_flags(self):
        """The Editor's flags produced "No valid Unity Editor license found" twice.

        The activation is the licensing client the Editor ships; the Editor itself only
        ever runs with a license already in place. If someone puts -username/-password
        back on the Editor's command line, this test is what fails.
        """
        from core.unity import docker
        with tempfile.TemporaryDirectory() as directory:
            command = docker.activation_command("unityci/editor:tag", directory)
        joined = " ".join(command)
        self.assertNotIn("-username", command)
        self.assertNotIn("-password", command)
        self.assertNotIn("UNITY_BINARY", joined)
        self.assertLess(command.index("unityci/editor:tag"), command.index("bash"))
        self.assertIn("UNITY_EMAIL", command, "the entrypoint reads the account from the env")
        self.assertNotIn("UNITY_EMAIL=", joined,
                         "the value is never in the argv, only the name")
        self.assertIn(docker.LICENSING_CLIENT if (docker := __import__(
            "core.unity.docker", fromlist=["x"])) else "", command[-1])
        self.assertIn("--activate-all", command[-1],
                      "the client activates a Personal seat, the Editor does not")
        self.assertIn("--include-personal", command[-1],
                      "newer clients want it and the script probes the help text first")
        self.assertIn(docker.ACTIVATION_MARKER, command[-1],
                      "personal activation exits 1 on success, so the marker decides")
        self.assertIn("UnityEntitlementLicense.xml", command[-1],
                      "the file it wrote is the real success signal, not the exit code")

    def test_the_entitlement_is_validated_like_the_ulf(self):
        """It lands under the home Unity is given, not at the top of the mount."""
        from core.unity.docker import license_state
        with tempfile.TemporaryDirectory() as directory:
            nested = Path(directory) / ".config" / "unity3d" / "Unity"
            nested.mkdir(parents=True)
            path = nested / "UnityEntitlementLicense.xml"
            path.write_text("<?xml version=\"1.0\"?><EntitlementLicense>", encoding="utf-8")
            state = license_state(directory)
            self.assertFalse(state["usable"], "a truncated entitlement is not a license")
            self.assertIn("UnityEntitlementLicense.xml", state["reason"])
            path.write_text('<?xml version="1.0"?>\n<EntitlementLicense><Seat>1</Seat>'
                            + "x" * 2000 + "</EntitlementLicense>", encoding="utf-8")
            state = license_state(directory)
            self.assertTrue(state["usable"])
            self.assertTrue(state["file"].endswith("UnityEntitlementLicense.xml"),
                            "the validator finds it under the home, not only at the top")

    def test_docker_and_unity_output_never_share_a_key(self):
        """A container that dies before Unity starts must not look like a Unity failure."""
        from core.unity import docker

        class Completed:
            returncode = 1
            stdout = "Initialize engine version: 2022.3.22f1\nNo valid Unity Editor license"
            stderr = "Status: Downloaded newer image for unityci/editor:tag"

        original = docker.subprocess.run
        docker.subprocess.run = lambda *a, **k: Completed()
        try:
            with tempfile.TemporaryDirectory() as directory:
                receipt = docker.probe("unityci/editor:tag", directory)
        finally:
            docker.subprocess.run = original
        self.assertEqual(receipt["exit_code"], 1, "the real exit code, not an echo's")
        self.assertEqual(receipt["stdout_diagnostic"], ["No valid Unity Editor license"])
        self.assertEqual(receipt["stderr_tail"], ["Status: Downloaded newer image for "
                                                  "unityci/editor:tag"])
        self.assertNotIn("Downloaded", " ".join(receipt["stdout_tail"]),
                         "docker's chatter never lands in Unity's stream")

    def test_the_test_run_uses_unity_s_own_switch_and_reads_the_results_file(self):
        """The bridge cannot answer this: a project that does not compile never gets there."""
        from core.unity import docker
        seen = {}

        def fake_run(command, timeout_s):
            seen["command"] = command
            return {"status": "completed", "exit_code": 0, "argv": command,
                    "stdout_head": [], "stdout_diagnostic": [], "stderr_diagnostic": [],
                    "stdout_tail": [], "stderr_tail": []}

        original, available = docker._run, docker.docker_available
        docker._run, docker.docker_available = fake_run, lambda: True
        try:
            with tempfile.TemporaryDirectory() as directory:
                outcome = docker.run_tests("unityci/editor:tag", FIXTURE,
                                           license_dir=directory)
        finally:
            docker._run, docker.docker_available = original, available
        command = seen["command"]
        self.assertIn("-runTests", command)
        self.assertIn("EditMode", command)
        self.assertIn("/bridge/results.xml", command)
        self.assertNotIn("-quit", command,
                         "Unity quits when the run ends; -quit ends it before the tests")
        self.assertFalse(outcome["run"].ok, "no results file is not a pass")
        self.assertIn("no results file", outcome["run"].reason)

    def test_a_machine_without_docker_says_so_rather_than_failing_obscurely(self):
        from core.unity import docker
        if docker.docker_available():
            self.skipTest("docker is installed here, so the refusal cannot be exercised")
        with self.assertRaises(docker.DockerUnavailable):
            docker.run_operation("some/image", FIXTURE, "project.info")


class TestTheDemonstrationScript(unittest.TestCase):
    """The demo is what a report quotes, so its exit codes are part of the contract."""

    def run_demo(self, *arguments: str):
        return subprocess.run([sys.executable, str(ROOT / "scripts" / "unity_bridge_demo.py"),
                               *arguments], capture_output=True, text=True, timeout=120)

    def test_the_stand_in_run_succeeds_and_prints_the_hierarchy(self):
        completed = self.run_demo("--stand-in")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("Main Camera [Camera, AudioListener]", completed.stdout)
        self.assertIn("Player [PlayerController, Rigidbody, CapsuleCollider]", completed.stdout)
        self.assertIn("provenance:     inferred", completed.stdout)

    def test_require_editor_refuses_a_stand_in_answer(self):
        completed = self.run_demo("--stand-in", "--require-editor")
        self.assertEqual(completed.returncode, 5, completed.stdout)
        self.assertIn("only the stand-in answered", completed.stderr)

    def test_with_no_editor_configured_it_says_so_instead_of_claiming_anything(self):
        with tempfile.TemporaryDirectory() as workspace:
            env = {key: value for key, value in os.environ.items()
                   if key not in ("UNITY_PATH", "HOST_UNITY_PATH")}
            completed = subprocess.run([sys.executable, str(ROOT / "scripts" / "unity_bridge_demo.py")],
                                       capture_output=True, text=True, timeout=120, env=env)
        self.assertEqual(completed.returncode, 3, completed.stdout + completed.stderr)
        self.assertIn("no Unity Editor is available here", completed.stderr)


if __name__ == "__main__":
    unittest.main()
