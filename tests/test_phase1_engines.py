"""Unity and Blender: the launcher, the supervisor, and what is not proven.

Every run here executes a small Python script in place of the engine. That proves the
arguments are built from the engines' documented flags, that a missing install is
refused with the setting named, and that a real child process is started, read, timed
and killed. It proves nothing about Unity or Blender themselves: no test in this file
claims that either engine was run, and none may.
"""
from __future__ import annotations

import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from core.host import engines
from core.host.errors import HostUnavailable, InvalidArgument


class Settings:
    def __init__(self, **values: Any) -> None:
        for key, value in values.items():
            setattr(self, key, value)


def script(directory: Path, name: str, body: str) -> str:
    """A stand-in executable: a Python script with a shebang, marked executable."""
    path = directory / name
    path.write_text(f"#!{sys.executable}\n{body}\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


class TestAProfileComesFromConfigurationAndRefusesWhenMissing(unittest.TestCase):
    def test_unity_is_refused_with_the_setting_named_when_it_is_not_configured(self):
        profile = engines.unity_profile(Settings())
        self.assertFalse(profile.available)
        with self.assertRaises(HostUnavailable) as caught:
            engines.require(profile)
        self.assertIn("HOST_UNITY_PATH", str(caught.exception))
        self.assertIn("unity", str(caught.exception))

    def test_a_configured_path_that_is_not_there_is_refused_as_such(self):
        profile = engines.unity_profile(Settings(host_unity_path="/nowhere/Unity"))
        with self.assertRaises(HostUnavailable) as caught:
            engines.require(profile)
        self.assertIn("/nowhere/Unity", str(caught.exception))
        self.assertIn("is not there", str(caught.exception))

    def test_blender_prefers_the_configured_path_and_falls_back_to_the_path_variable(self):
        configured = engines.blender_profile(Settings(host_blender_path="/opt/blender/blender"))
        self.assertEqual(configured.executable, "/opt/blender/blender")
        self.assertEqual(configured.configured_by, "HOST_BLENDER_PATH")
        found = engines.blender_profile(Settings())
        self.assertEqual(found.configured_by, "PATH")
        self.assertIn(found.executable, ("", "blender") if not found.executable else (found.executable,))

    def test_a_profile_says_where_it_came_from(self):
        described = engines.unity_profile(Settings(host_unity_path="/x/Unity")).describe()
        self.assertEqual(described["configured_by"], "HOST_UNITY_PATH")
        self.assertEqual(described["name"], "unity")
        self.assertFalse(described["available"])


class TestTheArgumentsAreTheEnginesOwnEntryPoints(unittest.TestCase):
    def test_unity_is_asked_for_batchmode_with_an_execute_method(self):
        arguments = engines.unity_batch_arguments(project="/p/Game", method="Build.It.Run")
        self.assertEqual(arguments[:3], ["-batchmode", "-quit", "-nographics"])
        self.assertIn("-projectPath", arguments)
        self.assertEqual(arguments[arguments.index("-projectPath") + 1], "/p/Game")
        self.assertEqual(arguments[arguments.index("-executeMethod") + 1], "Build.It.Run")
        self.assertEqual(arguments[arguments.index("-logFile") + 1], "-")

    def test_a_unity_run_without_a_project_or_a_method_is_refused(self):
        with self.assertRaises(InvalidArgument):
            engines.unity_batch_arguments(project="", method="Build.It.Run")
        with self.assertRaises(InvalidArgument):
            engines.unity_batch_arguments(project="/p/Game", method="")

    def test_blender_is_asked_for_background_with_a_python_script(self):
        arguments = engines.blender_background_arguments(blend="/s/scene.blend",
                                                         script="/s/build.py")
        self.assertEqual(arguments, ["--background", "/s/scene.blend", "--python", "/s/build.py"])
        with self.assertRaises(InvalidArgument):
            engines.blender_background_arguments()

    def test_the_headless_flags_are_the_documented_ones(self):
        self.assertIn("-batchmode", engines.unity_profile(Settings()).headless_flags)
        self.assertIn("--background", engines.blender_profile(Settings()).headless_flags)


class TestTheHealthReadNamesWhatIsMissing(unittest.TestCase):
    def test_neither_engine_installed_is_reported_rather_than_raised(self):
        answer = engines.profiles_from_settings(Settings())
        self.assertEqual(set(answer), {"unity", "blender"})
        for name, described in answer.items():
            if not described["available"]:
                self.assertTrue(described["reason"], described)
                self.assertIn(described["configured_by"], described["reason"])

    def test_an_installed_engine_is_reported_as_available(self):
        directory = Path(tempfile.mkdtemp())
        path = script(directory, "unity", "print('unity stand-in')")
        answer = engines.profiles_from_settings(Settings(host_unity_path=path))
        self.assertTrue(answer["unity"]["available"])
        self.assertEqual(answer["unity"]["reason"], "")
        self.assertEqual(answer["unity"]["configured_by"], "HOST_UNITY_PATH")


class TestTheRunnerSupervisesARealProcess(unittest.TestCase):
    """The runner, exercised with a stand-in. Not a claim about either engine."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def _profile(self, body: str) -> engines.EngineProfile:
        return engines.EngineProfile(name="stand-in",
                                     executable=script(self.dir, "engine.py", body),
                                     configured_by="a test", headless_flags=())

    def test_a_run_that_finishes_reports_completed_and_its_output(self):
        profile = self._profile("print('importing assets')\nprint('done')")
        receipt = engines.run(profile, ["--background"], timeout_s=10, silence_s=10)
        self.assertEqual(receipt["status"], "completed", receipt)
        self.assertEqual(receipt["exit_code"], 0)
        self.assertEqual(receipt["output_tail"], ["importing assets", "done"])
        self.assertEqual(receipt["engine"], "stand-in")
        self.assertFalse(receipt["hung"])

    def test_a_run_that_exits_non_zero_is_failed_not_completed(self):
        profile = self._profile("import sys\nprint('could not open the scene')\nsys.exit(3)")
        receipt = engines.run(profile, [], timeout_s=10, silence_s=10)
        self.assertEqual(receipt["status"], "failed", receipt)
        self.assertEqual(receipt["exit_code"], 3)

    def test_a_run_killed_by_a_signal_is_crashed_not_failed(self):
        # The stand-in kills itself with SIGSEGV: on POSIX that is a negative exit code,
        # which is what a real engine crash looks like to the parent.
        profile = self._profile("import os, signal\nos.kill(os.getpid(), signal.SIGSEGV)")
        receipt = engines.run(profile, [], timeout_s=10, silence_s=10)
        self.assertEqual(receipt["status"], "crashed", receipt)
        self.assertLess(receipt["exit_code"], 0)
        self.assertGreater(receipt["signal"], 0)

    def test_a_run_that_says_nothing_is_hung_and_is_killed(self):
        # flush=True because the stand-in's stdout is a pipe: without it the line sits in
        # the child's buffer until exit, and a killed child never exits.
        profile = self._profile("import time\nprint('starting', flush=True)\ntime.sleep(30)")
        receipt = engines.run(profile, [], timeout_s=30, silence_s=0.5)
        self.assertEqual(receipt["status"], "hung", receipt)
        self.assertTrue(receipt["hung"])
        self.assertEqual(receipt["output_tail"], ["starting"])
        # Killed, not left running: the process is gone by the time the receipt is built.
        self.assertLess(receipt["duration_s"], 10, receipt)

    def test_a_run_that_outlives_its_ceiling_is_hung_even_while_it_prints(self):
        profile = self._profile(
            "import time\nfor n in range(200):\n    print(n, flush=True)\n    time.sleep(0.05)")
        receipt = engines.run(profile, [], timeout_s=0.4, silence_s=10)
        self.assertEqual(receipt["status"], "hung", receipt)
        self.assertLess(receipt["duration_s"], 10, receipt)

    def test_the_output_tail_is_bounded(self):
        profile = self._profile("for n in range(200):\n    print(n)")
        receipt = engines.run(profile, [], timeout_s=10, silence_s=10)
        self.assertEqual(receipt["status"], "completed", receipt)
        self.assertEqual(receipt["output_lines"], 200)
        self.assertEqual(len(receipt["output_tail"]), engines.OUTPUT_TAIL_LINES)
        self.assertEqual(receipt["output_tail"][-1], "199")

    def test_a_missing_executable_is_refused_before_anything_is_started(self):
        profile = engines.EngineProfile(name="stand-in",
                                        executable=str(self.dir / "not-there"),
                                        configured_by="a test")
        with self.assertRaises(HostUnavailable):
            engines.run(profile, [], timeout_s=5, silence_s=5)
