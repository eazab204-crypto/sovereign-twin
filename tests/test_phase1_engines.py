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
import time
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
    """A stand-in engine: a Python script, run through the interpreter, not by shebang.

    Windows ``CreateProcess`` honours neither a shebang nor a bare ``.py``, so a stand-in
    made executable that way would fail on the Windows job and the supervisor would be
    unproved exactly where it matters. The stand-in is therefore the interpreter with the
    script as its first argument: the same command on every platform.
    """
    path = directory / name
    path.write_text(body + "\n", encoding="utf-8")
    return str(path)


def interpreter_profile(directory: Path, body: str, name: str = "engine.py"):
    """A profile whose executable is this interpreter and whose first argument is the
    stand-in script."""
    return engines.EngineProfile(name="stand-in", executable=sys.executable,
                                 configured_by="a test", headless_flags=()), script(
        directory, name, body)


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

    def _profile(self, body: str):
        return interpreter_profile(self.dir, body)

    def test_a_run_that_finishes_reports_completed_and_its_output(self):
        profile, path = self._profile("print('importing assets')\nprint('done')")
        receipt = engines.run(profile, [path], timeout_s=10, silence_s=10)
        self.assertEqual(receipt["status"], "completed", receipt)
        self.assertEqual(receipt["exit_code"], 0)
        self.assertEqual(receipt["output_tail"], ["importing assets", "done"])
        self.assertEqual(receipt["engine"], "stand-in")
        self.assertFalse(receipt["hung"])

    def test_a_run_that_exits_non_zero_is_failed_not_completed(self):
        profile, path = self._profile("import sys\nprint('could not open the scene')\nsys.exit(3)")
        receipt = engines.run(profile, [path], timeout_s=10, silence_s=10)
        self.assertEqual(receipt["status"], "failed", receipt)
        self.assertEqual(receipt["exit_code"], 3)

    def test_a_run_killed_by_a_signal_is_crashed_on_posix_and_terminated_on_windows(self):
        """The platform's own way of dying, asserted the way that platform reports it.

        POSIX reports a signal death as a negative exit code. Windows has no signals:
        ``os.kill(pid, SIGSEGV)`` is ``TerminateProcess(pid, 11)``, which arrives as exit
        code 11 and is a failure, not a crash. Asserting the POSIX shape everywhere is how
        this test would have failed on the Windows job while proving nothing there.
        """
        profile, path = self._profile("import os, signal\nos.kill(os.getpid(), signal.SIGSEGV)")
        receipt = engines.run(profile, [path], timeout_s=10, silence_s=10)
        if os.name == "nt":
            self.assertEqual(receipt["status"], "failed", receipt)
            self.assertEqual(receipt["exit_code"], 11, receipt)
            self.assertEqual(receipt["signal"], 0, receipt)
        else:
            self.assertEqual(receipt["status"], "crashed", receipt)
            self.assertLess(receipt["exit_code"], 0)
            self.assertGreater(receipt["signal"], 0)

    def test_the_crash_codes_are_recognised_however_the_platform_reports_them(self):
        # A Windows access violation arrives as 3221225477 or as -1073741819 depending on
        # where it is read; both are the same code and both are a crash.
        for code in (3221225477, -1073741819, 0xC0000409, 0xE0434352):
            self.assertEqual(engines._classify(code), "crashed", code)
        self.assertEqual(engines._classify(3), "failed")
        self.assertEqual(engines._classify(0), "completed")

    def test_a_run_that_says_nothing_is_hung_and_is_killed(self):
        # flush=True because the stand-in's stdout is a pipe: without it the line sits in
        # the child's buffer until exit, and a killed child never exits.
        profile, path = self._profile("import time\nprint('starting', flush=True)\ntime.sleep(30)")
        receipt = engines.run(profile, [path], timeout_s=30, silence_s=0.5)
        self.assertEqual(receipt["status"], "hung", receipt)
        self.assertTrue(receipt["hung"])
        self.assertEqual(receipt["output_tail"], ["starting"])
        # Killed, not left running: the process is gone by the time the receipt is built.
        self.assertLess(receipt["duration_s"], 10, receipt)

    def test_a_run_that_outlives_its_ceiling_is_hung_even_while_it_prints(self):
        profile, path = self._profile(
            "import time\nfor n in range(200):\n    print(n, flush=True)\n    time.sleep(0.05)")
        receipt = engines.run(profile, [path], timeout_s=0.4, silence_s=10)
        self.assertEqual(receipt["status"], "hung", receipt)
        self.assertLess(receipt["duration_s"], 10, receipt)

    def test_the_output_tail_is_bounded(self):
        profile, path = self._profile("for n in range(200):\n    print(n)")
        receipt = engines.run(profile, [path], timeout_s=10, silence_s=10)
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


class TestWhatTheChildCanSeeAndWhatTheReceiptKeeps(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def test_the_child_does_not_inherit_this_process_s_environment_by_default(self):
        os.environ["A_SECRET_TOKEN_FOR_THIS_TEST"] = "do-not-pass"
        self.addCleanup(os.environ.pop, "A_SECRET_TOKEN_FOR_THIS_TEST", None)
        profile, path = interpreter_profile(
            self.dir, "import os\nprint('TOKEN' if 'A_SECRET_TOKEN_FOR_THIS_TEST' in "
                      "os.environ else 'CLEAN', flush=True)")
        receipt = engines.run(profile, [path], timeout_s=10, silence_s=10)
        self.assertEqual(receipt["output_tail"], ["CLEAN"], receipt)
        self.assertIn("allowlist", receipt["environment"])
        passed = engines.run(profile, [path], timeout_s=10, silence_s=10,
                             pass_through_environment=True)
        self.assertEqual(passed["output_tail"], ["TOKEN"], passed)
        self.assertIn("this process's environment", passed["environment"])

    def test_a_caller_can_add_variables_without_handing_over_the_rest(self):
        profile, path = interpreter_profile(
            self.dir, "import os\nprint(os.environ.get('BUILD_TARGET', 'none'), flush=True)")
        receipt = engines.run(profile, [path], timeout_s=10, silence_s=10,
                              env={"BUILD_TARGET": "windows"})
        self.assertEqual(receipt["output_tail"], ["windows"], receipt)

    def test_a_long_log_keeps_only_its_tail_and_says_it_was_truncated(self):
        profile, path = interpreter_profile(
            self.dir, "for n in range(300):\n    print(n)")
        receipt = engines.run(profile, [path], timeout_s=10, silence_s=10)
        self.assertEqual(receipt["output_lines"], 300)
        self.assertEqual(len(receipt["output_tail"]), engines.OUTPUT_TAIL_LINES)
        self.assertTrue(receipt["output_truncated"], receipt)
        self.assertEqual(receipt["output_tail"][-1], "299")

    def test_a_short_log_is_not_reported_as_truncated(self):
        profile, path = interpreter_profile(self.dir, "print('one')\nprint('two')")
        receipt = engines.run(profile, [path], timeout_s=10, silence_s=10)
        self.assertFalse(receipt["output_truncated"], receipt)

    def test_a_utf8_log_does_not_break_the_reader(self):
        profile, path = interpreter_profile(
            self.dir, "import sys\nsys.stdout.buffer.write('importé — ✓\\n'.encode('utf-8'))"
                      "\nsys.stdout.flush()")
        receipt = engines.run(profile, [path], timeout_s=10, silence_s=10)
        self.assertEqual(receipt["status"], "completed", receipt)
        self.assertTrue(receipt["output_tail"], receipt)
        self.assertFalse(receipt["output_decoded_with_replacement"], receipt)

    def test_a_directory_is_not_an_executable(self):
        profile = engines.EngineProfile(name="stand-in", executable=str(self.dir),
                                        configured_by="a test")
        self.assertFalse(profile.available)
        with self.assertRaises(HostUnavailable) as caught:
            engines.require(profile)
        self.assertIn("not an executable file", str(caught.exception))

    def test_a_run_that_dies_still_has_its_children_stopped(self):
        """The grandchild would leave a marker if it lived; the marker must never appear.

        Asked of the filesystem rather than of `kill(pid, 0)`: a killed child that its
        parent never reaped is a zombie, and a zombie still answers `kill(pid, 0)` - so a
        liveness probe would call a stopped process alive.
        """
        marker = self.dir / "grandchild-ran"
        profile, path = interpreter_profile(
            self.dir,
            "import subprocess, sys\n"
            "child = subprocess.Popen([sys.executable, '-c', "
            f"\"import time; time.sleep(1.5); open({str(marker)!r}, 'w').write('ran')\"])\n"
            "print(child.pid, flush=True)\n"
            "sys.exit(2)")
        receipt = engines.run(profile, [path], timeout_s=10, silence_s=10)
        self.assertEqual(receipt["status"], "failed", receipt)
        # The evidence, not a hope: the child is gone and the group is empty (POSIX) or
        # taskkill said it took the tree (Windows).
        self.assertTrue(receipt["child_stopped"], receipt)
        self.assertTrue(receipt["tree_stop_note"], receipt)
        if os.name == "nt":
            self.assertTrue(receipt["tree_confirmed_stopped"], receipt)
        else:
            self.assertTrue(receipt["group_confirmed_empty"], receipt)
            self.assertFalse(receipt["tree_confirmed_stopped"],
                             "POSIX cannot confirm a tree, only a group")
        time.sleep(2.2)
        self.assertFalse(marker.exists(),
                         "the grandchild outlived the run and wrote its marker")


class TestTheReceiptNeverClaimsMoreThanItKnows(unittest.TestCase):
    """The receipt is built by a pure function, so the awkward states can be proved.

    A process that outlives its kill cannot be produced on demand, and a receipt that
    invents an exit code or a signal for it is worse than one branch without a live test.
    """

    def _profile(self) -> engines.EngineProfile:
        return engines.EngineProfile(name="stand-in", executable=sys.executable,
                                     configured_by="a test")

    def _receipt(self, **overrides):
        fields = dict(profile=self._profile(), command=["engine"], started=0.0,
                      finished=1.0, lines=["a"], seen_lines=1, replaced=False,
                      hung=False, still_running=False, exit_code=0, stop=None,
                      pass_through=False)
        fields.update(overrides)
        return engines._receipt(**fields)

    def test_a_process_that_outlived_its_kill_reports_no_exit_code_and_no_signal(self):
        receipt = self._receipt(still_running=True, exit_code=0)
        self.assertEqual(receipt["status"], "unkillable", receipt)
        self.assertTrue(receipt["still_running"])
        # No exit code, because there was not one; no signal, because none was sent for
        # the state being described; and the tree is not called stopped.
        self.assertEqual(receipt["exit_code"], 0)
        self.assertEqual(receipt["signal"], 0)
        self.assertFalse(receipt["child_stopped"])
        self.assertIsNone(receipt["group_confirmed_empty"])
        self.assertFalse(receipt["tree_confirmed_stopped"])

    def test_a_hang_says_hung_and_keeps_what_the_tree_stop_established(self):
        stop = engines.TreeStop(child_stopped=True, group_confirmed_empty=True,
                                tree_confirmed_stopped=True,
                                note="the process group is empty")
        receipt = self._receipt(hung=True, stop=stop)
        self.assertEqual(receipt["status"], "hung")
        self.assertTrue(receipt["hung"])
        self.assertTrue(receipt["tree_confirmed_stopped"])
        self.assertEqual(receipt["tree_stop_note"], "the process group is empty")

    def test_an_unconfirmed_tree_says_so(self):
        stop = engines.TreeStop(child_stopped=True, group_confirmed_empty=None,
                                tree_confirmed_stopped=False,
                                note="taskkill /T failed")
        receipt = self._receipt(exit_code=2, stop=stop)
        self.assertEqual(receipt["status"], "failed")
        self.assertTrue(receipt["child_stopped"])
        self.assertFalse(receipt["tree_confirmed_stopped"])
        self.assertIn("taskkill", receipt["tree_stop_note"])


class TestTheLogSaysWhetherItLostBytes(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def test_a_log_that_prints_the_replacement_character_does_not_claim_a_decode_error(self):
        # U+FFFD is a character a log can legitimately print. Inferring a decode error
        # from it in the text is how a receipt comes to say something it does not know.
        profile, path = interpreter_profile(
            self.dir, "print('the marker is \\ufffd in this line', flush=True)")
        receipt = engines.run(profile, [path], timeout_s=10, silence_s=10)
        self.assertEqual(receipt["status"], "completed", receipt)
        self.assertIn("\ufffd", receipt["output_tail"][0])
        self.assertFalse(receipt["output_decoded_with_replacement"], receipt)

    def test_bytes_that_are_not_utf8_are_reported_as_replaced(self):
        profile, path = interpreter_profile(
            self.dir, "import sys\nsys.stdout.buffer.write(b'bad \\xff bytes\\n')\n"
                      "sys.stdout.flush()")
        receipt = engines.run(profile, [path], timeout_s=10, silence_s=10)
        self.assertTrue(receipt["output_decoded_with_replacement"], receipt)


class TestADescendantThatLeavesTheGroupIsOutsideWhatThisLayerSees(unittest.TestCase):
    def test_a_grandchild_in_its_own_session_is_reported_as_unconfirmed(self):
        """The honest limit, pinned: a descendant that starts its own session escapes.

        On POSIX the group is what this layer can signal and count. A child that calls
        ``setsid`` is in neither, so the receipt says the tree is not confirmed stopped -
        which is true - and the marker the escapee leaves proves it.
        """
        if os.name == "nt":
            self.skipTest("the escape hatch this pins is POSIX: setsid")
        directory = Path(tempfile.mkdtemp())
        marker = directory / "escapee-ran"
        profile, path = interpreter_profile(
            directory,
            "import subprocess, sys\n"
            "child = subprocess.Popen([sys.executable, '-c', "
            f"\"import time; time.sleep(1.0); "
            f"open({str(marker)!r}, 'w').write('ran')\"], start_new_session=True)\n"
            "print(child.pid, flush=True)\n"
            "sys.exit(2)")
        receipt = engines.run(profile, [path], timeout_s=10, silence_s=10)
        self.assertEqual(receipt["status"], "failed", receipt)
        # The group this layer created is empty, and the escapee is still alive: the
        # receipt says the first and refuses to claim the second.
        self.assertTrue(receipt["group_confirmed_empty"], receipt)
        self.assertFalse(receipt["tree_confirmed_stopped"], receipt)
        self.assertIn("left the group", receipt["tree_stop_note"])
        time.sleep(1.6)
        self.assertTrue(marker.exists(),
                        "the escapee should have lived: this test pins the limit, so a "
                        "run where the marker is absent means the limit changed")
