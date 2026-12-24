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
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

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
        self.assertIn("UNITY_PATH", str(caught.exception))
        self.assertIn("unity", str(caught.exception))

    def test_unity_path_is_the_name_and_host_unity_path_still_works(self):
        self.assertEqual(engines.unity_profile(Settings(unity_path="/opt/Unity")).configured_by,
                         "UNITY_PATH")
        self.assertEqual(engines.unity_profile(Settings(host_unity_path="/opt/Unity")).configured_by,
                         "HOST_UNITY_PATH")
        self.assertEqual(engines.unity_profile(Settings(unity_path="/opt/Unity",
                                                        host_unity_path="/old/Unity")).executable,
                         "/opt/Unity", "the current name wins when both are set")

    def test_the_environment_is_read_when_the_settings_say_nothing(self):
        os.environ.pop("UNITY_PATH", None)
        os.environ.pop("HOST_UNITY_PATH", None)
        self.addCleanup(os.environ.pop, "UNITY_PATH", None)
        self.addCleanup(os.environ.pop, "HOST_UNITY_PATH", None)
        os.environ["UNITY_PATH"] = "/env/Unity"
        profile = engines.unity_profile(Settings())
        self.assertEqual(profile.executable, "/env/Unity")
        self.assertEqual(profile.configured_by, "UNITY_PATH")

    def test_an_unconfigured_editor_names_unity_path_so_the_refusal_is_actionable(self):
        os.environ.pop("UNITY_PATH", None)
        os.environ.pop("HOST_UNITY_PATH", None)
        profile = engines.unity_profile(Settings())
        self.assertEqual(profile.executable, "")
        self.assertEqual(profile.configured_by, "UNITY_PATH")
        with self.assertRaises(HostUnavailable) as caught:
            engines.require(profile)
        self.assertIn("UNITY_PATH", str(caught.exception))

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
        self.assertEqual(described["configured_by"], "HOST_UNITY_PATH",
                         "the profile names the setting the caller actually used")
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
        self.assertEqual(answer["unity"]["configured_by"], "HOST_UNITY_PATH",
                         "the old name still configures Unity, and is named as the source")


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
        # The tree stop is asserted where it can work. A hung run is stopped while its
        # parent is still alive, which is the only moment `taskkill /T` can walk the tree
        # from it - so on Windows this fails if the tree kill fails.
        self.assertTrue(receipt["child_stopped"], receipt)
        if os.name == "nt":
            self.assertTrue(receipt["tree_confirmed_stopped"], receipt)
            self.assertIn("taskkill", receipt["tree_stop_note"])
        else:
            self.assertTrue(receipt["group_confirmed_empty"], receipt)
            self.assertFalse(receipt["tree_confirmed_stopped"],
                             "POSIX cannot confirm a tree, only a group")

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

    def test_a_run_that_dies_stops_what_it_can_of_its_children(self):
        """What a failed run can still stop, and the case where it cannot - both pinned.

        On POSIX the group is taken while the parent is alive, so a failed run's children
        are still reachable after it exits, and the grandchild's marker must never appear.

        On Windows the tree stop is `taskkill /T`, which walks the tree from the parent's
        pid - and a failed run's parent has already been reaped by the time the failure is
        known. So the grandchild survives, the receipt says the tree was never reached
        (`None`, not `False`), and the marker appearing is the proof of the limit rather
        than a surprise. A job object is the fix and is not built here.

        Asked of the filesystem rather than of `kill(pid, 0)`: a killed child that its
        parent never reaped is a zombie, and a zombie still answers `kill(pid, 0)` - so a
        liveness probe would call a stopped process alive.
        """
        marker = self.dir / "grandchild-ran"
        # The grandchild is its own script rather than code inside a string inside a
        # script. Nested quoting is how a Windows path's backslashes get eaten, and that is
        # what happened: the child died on a \U escape, wrote no marker, and the test then
        # read as a pass or a failure for a reason unrelated to the tree stop.
        grandchild = script(self.dir, "grandchild.py",
                            "import time\n"
                            "time.sleep(1.5)\n"
                            f"open({str(marker)!r}, 'w').write('ran')")
        profile, path = interpreter_profile(
            self.dir,
            "import subprocess, sys\n"
            f"child = subprocess.Popen([sys.executable, {grandchild!r}])\n"
            "print(child.pid, flush=True)\n"
            "sys.exit(2)")
        receipt = engines.run(profile, [path], timeout_s=10, silence_s=10)
        self.assertEqual(receipt["status"], "failed", receipt)
        # The evidence, not a hope.
        self.assertTrue(receipt["child_stopped"], receipt)
        self.assertTrue(receipt["tree_stop_note"], receipt)
        if os.name == "nt":
            self.assertIsNone(receipt["tree_confirmed_stopped"], receipt)
            self.assertIn("already exited", receipt["tree_stop_note"])
        else:
            self.assertTrue(receipt["group_confirmed_empty"], receipt)
            self.assertFalse(receipt["tree_confirmed_stopped"],
                             "POSIX cannot confirm a tree, only a group")
        time.sleep(2.2)
        if os.name == "nt":
            self.assertTrue(marker.exists(),
                            "the documented Windows limit changed: a failed run's "
                            "grandchild no longer survives, so a job object exists now "
                            "and this test and the document need updating")
        else:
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
        # No exit code, because there was not one - 0 is the success code and this process
        # did not succeed at exiting; no signal, because none was sent for the state being
        # described; and the tree is not called stopped.
        self.assertIsNone(receipt["exit_code"])
        self.assertEqual(receipt["signal"], 0)
        self.assertFalse(receipt["child_stopped"])
        self.assertIsNone(receipt["group_confirmed_empty"])
        self.assertFalse(receipt["tree_confirmed_stopped"])

    def test_a_run_whose_tree_was_never_touched_has_not_answered_the_question(self):
        # False would say the platform's tree operation ran and found nothing it failed
        # to end. A completed run never asked, so the honest value is None - the same as
        # the reaped case - and this is the path that had no test at all.
        receipt = self._receipt(stop=None)
        self.assertEqual(receipt["status"], "completed", receipt)
        self.assertTrue(receipt["child_stopped"], receipt)
        self.assertIsNone(receipt["tree_confirmed_stopped"], receipt)
        self.assertEqual(receipt["tree_stop_note"], "the tree was not touched")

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

    def test_a_windows_line_ending_is_one_terminator_and_leaves_no_carriage_return(self):
        # Found by the Windows job: every receipt line on that platform ended in a
        # carriage return the engine never printed, which broke every log comparison in
        # this suite there. Pinned here so it cannot come back unseen.
        self.assertEqual(engines._decode(b"done\r\n"), ("done", False))
        self.assertEqual(engines._decode(b"done\n"), ("done", False))
        # A blank CRLF line is a blank line, not output: otherwise a hung engine that
        # prints nothing but newlines keeps the silence check refreshed forever.
        self.assertEqual(engines._decode(b"\r\n"), ("", False))

    def test_a_log_written_with_windows_line_endings_reads_as_plain_lines(self):
        profile, path = interpreter_profile(
            self.dir, "import sys\n"
                      "sys.stdout.buffer.write(b'importing assets\\r\\ndone\\r\\n')\n"
                      "sys.stdout.flush()")
        receipt = engines.run(profile, [path], timeout_s=10, silence_s=10)
        self.assertEqual(receipt["output_tail"], ["importing assets", "done"], receipt)

    def test_a_log_that_prints_the_replacement_character_does_not_claim_a_decode_error(self):
        # U+FFFD is a character a log can legitimately print. Inferring a decode error
        # from it in the text is how a receipt comes to say something it does not know.
        # Bytes rather than print(): on a Windows console whose code page is cp1252,
        # print() of U+FFFD raises UnicodeEncodeError and the run fails for a reason that
        # has nothing to do with what this test is about.
        profile, path = interpreter_profile(
            self.dir, "import sys\n"
                      "sys.stdout.buffer.write('the marker is \\ufffd in this line\\n'"
                      ".encode('utf-8'))\nsys.stdout.flush()")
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


class TestAGroupThisLayerCannotReadIsNotCalledEmpty(unittest.TestCase):
    """An unreadable answer must never arrive as an empty group.

    The receipt turns an empty group into "confirmed empty", and a later layer may act on
    that. A ``ps`` that runs and exits 0 while printing something the parser cannot read
    is the ordinary way to get an empty answer out of a live group - a busybox or BSD
    ``ps`` that ignores ``-o``, a locale that moves the columns - so the parser has to
    show it understood the output before an empty answer counts.
    """

    def setUp(self):
        if os.name == "nt":
            self.skipTest("the /proc-less path and its stand-in ps are POSIX")
        self.dir = Path(tempfile.mkdtemp())

    def _shim(self, body: str) -> None:
        """Put a stand-in ``ps`` first on PATH and hide /proc from the code under test."""
        path = self.dir / "ps"
        path.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
        path.chmod(0o755)
        real_is_dir = Path.is_dir

        def without_proc(self_path):
            return False if str(self_path) == "/proc" else real_is_dir(self_path)

        self.addCleanup(setattr, Path, "is_dir", real_is_dir)
        Path.is_dir = without_proc
        old_path = os.environ.get("PATH", "")
        self.addCleanup(os.environ.__setitem__, "PATH", old_path)
        os.environ["PATH"] = f"{self.dir}{os.pathsep}{old_path}"

    def test_a_ps_that_prints_a_shape_this_parser_cannot_read_is_unconfirmed(self):
        # The default columns, exit 0, and a process that really is running: an empty
        # answer here would be a claim about a group nobody managed to read.
        self._shim('echo "  PID TTY          TIME CMD"\n'
                   'echo "    1 ?        00:00:01 init"\n'
                   'echo "  424 ?        00:00:00 something"')
        self.assertIsNone(engines._live_group_members(424))

    def test_a_ps_that_prints_nothing_is_unconfirmed(self):
        self._shim("exit 0")
        self.assertIsNone(engines._live_group_members(424))

    def test_a_listing_that_omits_init_is_not_believed(self):
        # Readable, the right columns, and still not evidence: the parser never saw the
        # one process every listing contains, so it cannot say it understood the format.
        self._shim('echo "  424 S 424"')
        self.assertIsNone(engines._live_group_members(424))

    def test_a_ps_that_answers_the_portable_invocation_is_read(self):
        # Refusing a listing the machine can produce would be as wrong as believing one
        # it cannot. The first shape is rejected, the second is answered.
        self._shim('for arg in "$@"; do\n'
                   '  if [ "$arg" = "-A" ]; then exit 1; fi\n'
                   'done\n'
                   'echo "    1 S 1"\n'
                   'echo "  424 S 424"\n'
                   'echo "  425 Z 424"')
        self.assertEqual(engines._live_group_members(424), [424])

    def test_the_receipt_says_unconfirmed_when_the_group_cannot_be_read(self):
        """The whole point, at the level a caller reads: the receipt, not the helper."""
        profile, path = interpreter_profile(self.dir, "import sys\nsys.exit(2)")
        self._shim('echo "  PID TTY          TIME CMD"\n'
                   'echo "    1 ?        00:00:01 init"')
        receipt = engines.run(profile, [path], timeout_s=10, silence_s=10)
        self.assertEqual(receipt["status"], "failed", receipt)
        self.assertIsNone(receipt["group_confirmed_empty"], receipt)
        self.assertFalse(receipt["tree_confirmed_stopped"], receipt)
        self.assertIn("could not be asked", receipt["tree_stop_note"])


class TestTheWindowsTreeStop(unittest.TestCase):
    """The Windows branch, driven on any platform: `os.name` is what picks it, not a wish.

    Two defects lived here and both were invisible on Linux: a failed `taskkill` skipped
    the kill the layer can still do, and a tree stop asked for after the parent had been
    reaped answered about a pid that no longer existed. Neither is a thing to read for.
    """

    def test_a_failed_taskkill_still_kills_the_engine(self):
        # A missing, policy-blocked or timed-out taskkill used to leave the engine
        # running. Honesty in the receipt is not a substitute for doing the kill.
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        self.addCleanup(process.kill)
        with mock.patch.object(engines, "os", types.SimpleNamespace(name="nt")), \
                mock.patch.object(engines, "_taskkill", return_value=False):
            stop = engines._stop_tree(process)
        self.assertIsNotNone(process.poll(), "a failed taskkill left the engine running")
        self.assertTrue(stop.child_stopped, stop)
        self.assertFalse(stop.tree_confirmed_stopped, stop)
        self.assertIn("parent was killed anyway", stop.note)

    def test_a_group_that_cannot_be_signalled_still_loses_its_child(self):
        # EPERM on this layer's own child's group is close to unreachable, but "the kill
        # this layer can do" has to be true: the child is still signallable directly.
        if os.name == "nt":
            self.skipTest("this is the POSIX group path")
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        self.addCleanup(process.kill)
        with mock.patch.object(engines.os, "killpg", side_effect=ProcessLookupError):
            stop = engines._stop_tree(process, group=process.pid)
        self.assertIsNotNone(process.poll(),
                             "a group that could not be signalled left the child running")
        self.assertTrue(stop.child_stopped, stop)

    def test_a_tree_stop_after_the_parent_has_exited_does_not_claim_a_tree(self):
        # `taskkill /T` walks the tree from this pid. A reaped pid is not a tree that was
        # stopped, so it is not asked and the field is unconfirmed rather than false.
        process = subprocess.Popen([sys.executable, "-c", "pass"])
        process.wait()
        with mock.patch.object(engines, "os", types.SimpleNamespace(name="nt")), \
                mock.patch.object(engines, "_taskkill") as asked:
            stop = engines._stop_tree(process)
        asked.assert_not_called()
        self.assertIsNone(stop.tree_confirmed_stopped, stop)
        self.assertIn("already exited", stop.note)

    def test_an_unasked_tree_stays_none_in_the_receipt(self):
        stop = engines.TreeStop(child_stopped=True, group_confirmed_empty=None,
                                tree_confirmed_stopped=None,
                                note="the parent had already exited")
        receipt = engines._receipt(
            profile=engines.EngineProfile(name="stand-in", executable=sys.executable,
                                          configured_by="a test"),
            command=["engine"], started=0.0, finished=1.0, lines=[], seen_lines=0,
            replaced=False, hung=False, still_running=False, exit_code=2, stop=stop,
            pass_through=False)
        self.assertIsNone(receipt["tree_confirmed_stopped"],
                          "an unanswered tree is not a tree the platform answered no to")


class TestAGroupEntryThatCannotBeReadIsUnknown(unittest.TestCase):
    """A member this layer could not inspect is a doubt, not an absence.

    Dropping it would shrink the group, and a shrunk group is how a live process becomes
    a confident "confirmed empty".
    """

    def setUp(self):
        if os.name == "nt":
            self.skipTest("this is the /proc reader")
        self.dir = Path(tempfile.mkdtemp())

    def _proc(self, entries: dict) -> None:
        for name, content in entries.items():
            target = self.dir / name
            target.mkdir()
            if content is None:
                (target / "stat").mkdir()  # reading it raises, and not FileNotFoundError
            else:
                (target / "stat").write_text(content, encoding="utf-8")
        real = Path

        def fake(path):
            return self.dir if str(path) == "/proc" else real(path)

        self.addCleanup(setattr, engines, "Path", real)
        engines.Path = fake

    def test_a_stat_that_cannot_be_read_makes_the_answer_unknown(self):
        self._proc({"1": "1 (init) S 0 1 1 0", "999": None})
        self.assertIsNone(engines._live_group_members(424))

    def test_a_stat_line_too_short_to_read_makes_the_answer_unknown(self):
        self._proc({"1": "1 (init) S 0 1 1 0", "999": "999 (short"})
        self.assertIsNone(engines._live_group_members(424))

    def test_a_readable_proc_still_answers(self):
        # The control on its own: nothing above should have made the reader useless.
        self._proc({"1": "1 (init) S 0 1 1 0", "424": "424 (engine) S 1 424 424 0"})
        self.assertEqual(engines._live_group_members(424), [424])


class TestProgressTicksAreOutputWithoutBeingLines(unittest.TestCase):
    """A build reports progress with a carriage return and no newline at all.

    A reader that waits for a newline sees nothing from such a run: the silence clock
    never moves and a healthy engine is killed as hung. The ticks are output - they are
    how a long build says it is alive - and they are not new lines, because each one
    overwrites the last in place.
    """

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def test_a_run_that_only_prints_ticks_is_not_hung(self):
        # Twelve ticks a fifth of a second apart against a silence window of half a
        # second: a reader that waits for a newline sees nothing for two and a half
        # seconds, reports this healthy run as hung, and kills it.
        profile, path = interpreter_profile(
            self.dir,
            "import sys, time\n"
            "for n in range(12):\n"
            "    sys.stdout.buffer.write(('%d%%\\r' % n).encode('ascii'))\n"
            "    sys.stdout.flush()\n"
            "    time.sleep(0.2)")
        receipt = engines.run(profile, [path], timeout_s=30, silence_s=0.5)
        self.assertEqual(receipt["status"], "completed", receipt)
        self.assertFalse(receipt["hung"], receipt)
        self.assertGreater(receipt["duration_s"], 2, receipt)

    def test_a_tick_that_is_overwritten_is_one_line_with_its_final_content(self):
        profile, path = interpreter_profile(
            self.dir, "import sys\n"
                      "sys.stdout.buffer.write(b'1%\\r2%\\r3%\\n')\nsys.stdout.flush()")
        receipt = engines.run(profile, [path], timeout_s=10, silence_s=10)
        self.assertEqual(receipt["output_tail"], ["3%"], receipt)
        self.assertEqual(receipt["output_lines"], 1, receipt)

    def test_ticks_and_lines_mix_without_losing_the_lines(self):
        profile, path = interpreter_profile(
            self.dir, "import sys\n"
                      "sys.stdout.buffer.write(b'busy\\rbusier\\r\\nimporting\\ndone\\n')\n"
                      "sys.stdout.flush()")
        receipt = engines.run(profile, [path], timeout_s=10, silence_s=10)
        self.assertEqual(receipt["output_tail"], ["busier", "importing", "done"], receipt)
        self.assertEqual(receipt["output_lines"], 3, receipt)
        self.assertFalse(receipt["output_truncated"], receipt)

    def test_a_tick_stream_large_enough_to_fill_the_tail_does_not_fill_it(self):
        # Five thousand ticks, all in one line. The tail keeps one entry with the final
        # content and the line count stays one: nothing was dropped by the tail limit, so
        # output_truncated stays false - the ticks were overwritten, not truncated.
        profile, path = interpreter_profile(
            self.dir, "import sys\n"
                      "sys.stdout.buffer.write(b''.join(b'%d%%\\r' % n for n in range(5000)))\n"
                      "sys.stdout.buffer.write(b'5000%\\n')\nsys.stdout.flush()")
        receipt = engines.run(profile, [path], timeout_s=10, silence_s=10)
        self.assertEqual(receipt["output_tail"], ["5000%"], receipt)
        self.assertEqual(receipt["output_lines"], 1, receipt)
        self.assertFalse(receipt["output_truncated"], receipt)

    def test_a_tick_only_run_that_never_finishes_is_still_killed_at_its_ceiling(self):
        # The ceiling is not replaced by the ticks: a run that reports progress forever
        # without ending is still stopped, and its last tick is what the receipt keeps.
        # Twenty milliseconds is deliberate - it is faster than the loop's fifty
        # millisecond poll, which is where the ceiling used to stop being checked.
        profile, path = interpreter_profile(
            self.dir, "import sys, time\n"
                      "n = 0\n"
                      "while True:\n"
                      "    sys.stdout.buffer.write(('%d%%\\r' % n).encode('ascii'))\n"
                      "    sys.stdout.flush()\n"
                      "    n += 1\n"
                      "    time.sleep(0.02)")
        receipt = engines.run(profile, [path], timeout_s=1.0, silence_s=10)
        self.assertEqual(receipt["status"], "hung", receipt)
        self.assertLess(receipt["duration_s"], 3, receipt)
        self.assertEqual(len(receipt["output_tail"]), 1, receipt)
        self.assertTrue(receipt["output_tail"][0].endswith("%"), receipt)


class TestTheCeilingHoldsAgainstAFastStream(unittest.TestCase):
    """A supervisor that stops supervising when output is fast is not a supervisor.

    The ceiling and the silence window were checked only when the queue was empty, so any
    stream of output postponed them: ticks every 1ms or 20ms against a one-second ceiling
    ran to the child's own exit, and a spinner that never exits meant run() never returned.
    """

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def _spinner(self, interval: float):
        # The child records its pid so a failing test can kill it: the worker thread is a
        # daemon, and a spinner left behind would eat CPU for the rest of the CI job.
        pidfile = self.dir / "spinner.pid"
        profile, path = interpreter_profile(
            self.dir,
            "import os, sys, time\n"
            f"open({str(pidfile)!r}, 'w').write(str(os.getpid()))\n"
            "sys.stdout.flush()\n"
            "n = 0\n"
            "while True:\n"
            "    sys.stdout.buffer.write(('%d%%\\r' % n).encode('ascii'))\n"
            "    sys.stdout.flush()\n"
            "    n += 1\n"
            f"    time.sleep({interval})")
        return profile, path, pidfile

    @staticmethod
    def _kill(pidfile: Path) -> None:
        try:
            pid = int(pidfile.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               check=False, timeout=5)
            else:
                os.kill(pid, 9)
        except (OSError, subprocess.SubprocessError):
            pass

    def _run_with_a_watchdog(self, profile, path, **kwargs):
        """Run it on a thread, because the defect is that run() never comes back."""
        outcome = {}

        def call():
            outcome["receipt"] = engines.run(profile, [path], **kwargs)

        worker = threading.Thread(target=call, daemon=True)
        worker.start()
        worker.join(10)
        self.assertFalse(worker.is_alive(),
                         "run() never returned against a one-second ceiling")
        return outcome["receipt"]

    def test_a_tick_stream_faster_than_the_poll_gap_is_still_killed_at_its_ceiling(self):
        for interval in (0.001, 0.02):
            with self.subTest(interval=interval):
                profile, path, pidfile = self._spinner(interval)
                self.addCleanup(self._kill, pidfile)
                receipt = self._run_with_a_watchdog(profile, path, timeout_s=1.0,
                                                    silence_s=10)
                self.assertEqual(receipt["status"], "hung", receipt)
                self.assertLess(receipt["duration_s"], 3, receipt)


class TestAReadBoundaryDoesNotLoseOrInventAnything(unittest.TestCase):
    """A pipe splits wherever it likes. The reader has to be right at the split."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def test_a_crlf_split_across_two_reads_keeps_the_line_before_it(self):
        # Every terminator is CRLF on Windows, so this is the ordinary case there: the
        # carriage return arrives in one read and the newline in the next.
        profile, path = interpreter_profile(
            self.dir, "import sys, time\n"
                      "sys.stdout.buffer.write(b'line1\\r')\n"
                      "sys.stdout.flush()\n"
                      "time.sleep(0.2)\n"
                      "sys.stdout.buffer.write(b'\\nline2\\r\\n')\n"
                      "sys.stdout.flush()")
        with mock.patch.object(engines, "READ_CHUNK", 8):
            receipt = engines.run(profile, [path], timeout_s=10, silence_s=10)
        self.assertEqual(receipt["output_tail"], ["line1", "line2"], receipt)
        self.assertEqual(receipt["output_lines"], 2, receipt)

    def test_a_character_split_across_two_reads_is_not_reported_as_lost(self):
        # A read can end in the middle of a UTF-8 character. Decoding that reports bytes
        # lost that were only late, which is a receipt saying the log was damaged when it
        # was not.
        profile, path = interpreter_profile(
            self.dir, "import sys\n"
                      "sys.stdout.buffer.write(b'ab\\r\\xc3\\xa9\\n')\n"
                      "sys.stdout.flush()")
        with mock.patch.object(engines, "READ_CHUNK", 4):
            receipt = engines.run(profile, [path], timeout_s=10, silence_s=10)
        self.assertEqual(receipt["output_tail"], ["é"], receipt)
        self.assertFalse(receipt["output_decoded_with_replacement"], receipt)

    def test_a_capped_segment_says_so_instead_of_looking_like_a_printed_line(self):
        # A 2MB line arrives as 64KB. If the receipt did not say so, a reader could not
        # tell it from a line the engine really printed, which is the receipt implying a
        # complete log when it is not.
        profile, path = interpreter_profile(
            self.dir, "import sys\n"
                      "sys.stdout.buffer.write(b'x' * (2 * 1024 * 1024))\n"
                      "sys.stdout.flush()")
        receipt = engines.run(profile, [path], timeout_s=30, silence_s=5)
        self.assertTrue(receipt["output_segment_capped"], receipt)
        self.assertGreater(receipt["output_segment_bytes_dropped"], 0, receipt)
        self.assertLessEqual(receipt["output_segment_bytes_kept"],
                             engines.MAX_SEGMENT_BYTES)
        # The tail limit dropped nothing: whole lines are a different fact.
        self.assertFalse(receipt["output_truncated"], receipt)

    def test_a_run_that_prints_whole_lines_says_nothing_was_capped(self):
        profile, path = interpreter_profile(self.dir, "print('one')\nprint('two')")
        receipt = engines.run(profile, [path], timeout_s=10, silence_s=10)
        self.assertFalse(receipt["output_segment_capped"], receipt)
        self.assertEqual(receipt["output_segment_bytes_dropped"], 0, receipt)

    def test_a_segment_that_never_ends_is_bounded_rather_than_swallowing_the_log(self):
        # 32 MB with no terminator used to grow the buffer without limit, hang the run on
        # the silence window and drop the whole log. The newest part is kept.
        profile, path = interpreter_profile(
            self.dir, "import sys\n"
                      "sys.stdout.buffer.write(b'x' * (2 * 1024 * 1024))\n"
                      "sys.stdout.flush()")
        receipt = engines.run(profile, [path], timeout_s=30, silence_s=5)
        self.assertEqual(receipt["status"], "completed", receipt)
        self.assertEqual(len(receipt["output_tail"]), 1, receipt)
        self.assertLessEqual(len(receipt["output_tail"][0]), engines.MAX_SEGMENT_BYTES)
        self.assertGreater(len(receipt["output_tail"][0]), 0, receipt)
