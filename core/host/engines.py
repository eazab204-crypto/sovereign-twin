"""Unity and Blender, driven through their own command lines rather than their GUIs.

Both engines have a first-class non-interactive entry point, and driving their windows
instead would be the wrong answer even if it worked: a batch run reports its own exit
code, its own log, and whether it crashed, and a GUI gives none of that. So this module
is a launcher and a supervisor, not a clicker.

What is proven here and what is not, stated because the difference matters:

* **Proven on Linux and on the Windows CI job:** the argument each engine is given is
  built from the documented flags, the executable path comes from configuration and a
  missing one is refused with a reason, and the runner starts a real process, reads its
  output, reports its exit code, stops its tree, and kills it when it hangs. The
  stand-in is run through the interpreter rather than by a shebang, so the same seven
  cases execute on Windows instead of failing there, and the crash case asserts the
  shape that platform actually reports: a negative exit code on POSIX, the terminating
  code on Windows.
* **Proven only against a stand-in:** every test runs a small Python script in place of
  Unity or Blender. That proves the supervisor and nothing about either engine.
* **Not proven anywhere yet:** that a real Unity editor accepts `-executeMethod` on this
  machine, that a real Blender accepts `--background --python`, and what either prints
  when it fails. Those need a real install, a real project and a real scene, and no test
  in this tree claims them. The document says so in the same words.

The receipt a run produces is a plain dict so it can travel into an :class:`ActionReceipt`
unchanged: ``status`` is one of ``completed``, ``failed``, ``crashed``, ``hung`` or
``unavailable``, and it carries the exit code, the signal when there was one, the last
lines of output, and the duration.
"""
from __future__ import annotations

import os
import queue
from collections import deque
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from core.host.errors import HostUnavailable, InvalidArgument

#: How long to wait for a line of output before calling a run hung. A batch build that
#: prints nothing for this long is not progressing in any way this layer can see.
DEFAULT_SILENCE_S = 120.0
#: How long a killed run is given to die before it is reported as still running.
KILL_GRACE_S = 5.0
#: The tail of the output kept in the receipt.
OUTPUT_TAIL_LINES = 40


@dataclass(frozen=True)
class EngineProfile:
    """One engine, as this machine has it: a path and the way it is asked to work.

    ``executable`` is a configured path, never a guess. ``configured_by`` names where it
    came from so a refusal can say which setting to fix.
    """

    name: str
    executable: str
    configured_by: str
    #: The flags that make this engine run without its interface. They are the engine's
    #: own documented flags; nothing here invents a way to drive it.
    headless_flags: Sequence[str] = field(default_factory=tuple)

    @property
    def available(self) -> bool:
        """A configured path that is a file. A directory is not an engine."""
        return bool(self.executable) and Path(self.executable).is_file()

    def describe(self) -> Dict[str, Any]:
        return {"name": self.name, "executable": self.executable,
                "configured_by": self.configured_by,
                "available": self.available,
                "headless_flags": list(self.headless_flags)}


def _from_settings(settings: Any, key: str) -> str:
    return str(getattr(settings, key, "") or "").strip()


def unity_profile(settings: Any) -> EngineProfile:
    """Unity, from ``HOST_UNITY_PATH`` (or the settings attribute of that name).

    The editor is a per-machine install - ``C:\\Program Files\\Unity\\Hub\\Editor\\<version>
    \\Editor\\Unity.exe`` on Windows, ``/Applications/Unity/Hub/Editor/<version>/Unity.app/
    Contents/MacOS/Unity`` on a Mac - so there is no path this module could guess that
    would be right on two machines. An unset path is refused with the setting named.
    """
    path = _from_settings(settings, "host_unity_path") or os.environ.get("HOST_UNITY_PATH", "")
    return EngineProfile(name="unity", executable=str(path).strip(),
                         configured_by="HOST_UNITY_PATH",
                         headless_flags=("-batchmode", "-nographics", "-quit"))


def blender_profile(settings: Any) -> EngineProfile:
    """Blender, from ``HOST_BLENDER_PATH`` or, failing that, the one on ``PATH``.

    Blender installs to a predictable place on every platform and is usually on ``PATH``
    as ``blender``, so looking there is not a guess: it is the same lookup a shell does.
    The configuration still wins when it is set, because a machine can have several
    versions and the owner is the one who knows which.

    **The two engines have different trust levels here, on purpose.** A ``PATH`` lookup
    runs whichever binary the first directory on ``PATH`` holds, and anything that can
    write to that directory can put one there. Unity is never found that way: its editor
    path is per machine and per version, so a guess would be wrong anyway, and requiring
    ``HOST_UNITY_PATH`` means the owner named the binary. A caller that wants the same
    for Blender sets ``HOST_BLENDER_PATH``; the health read says which one it used.
    """
    configured = (_from_settings(settings, "host_blender_path")
                  or os.environ.get("HOST_BLENDER_PATH", "")).strip()
    if configured:
        return EngineProfile(name="blender", executable=configured,
                             configured_by="HOST_BLENDER_PATH",
                             headless_flags=("--background",))
    found = shutil.which("blender") or ""
    return EngineProfile(name="blender", executable=found, configured_by="PATH",
                         headless_flags=("--background",))


def require(profile: EngineProfile) -> EngineProfile:
    """The profile, or a refusal that names the setting to fix."""
    if not profile.executable:
        raise HostUnavailable(
            f"{profile.name} is not configured: set {profile.configured_by} to the "
            f"{profile.name} executable, and this layer will run it headless")
    if not profile.available:
        if Path(profile.executable).exists():
            raise HostUnavailable(
                f"{profile.name} is configured as {profile.executable!r} "
                f"({profile.configured_by}) and that is not an executable file")
        raise HostUnavailable(
            f"{profile.name} is configured as {profile.executable!r} "
            f"({profile.configured_by}) and that file is not there")
    return profile


def unity_batch_arguments(*, project: str, method: str,
                          log_file: str = "-") -> List[str]:
    """``-batchmode -quit -projectPath P -executeMethod M``: Unity's own entry point.

    ``-executeMethod`` names a static method in the project's editor scripts; that method
    is the project's, not this layer's, so what it does is the project's business. The
    log goes to stdout with ``-logFile -`` so the run can be supervised at all.
    """
    if not str(project or "").strip():
        raise InvalidArgument("a Unity batch run needs a project path")
    if not str(method or "").strip():
        raise InvalidArgument("a Unity batch run needs -executeMethod to name a method")
    return ["-batchmode", "-quit", "-nographics", "-projectPath", str(project),
            "-executeMethod", str(method), "-logFile", str(log_file or "-")]


def blender_background_arguments(*, blend: str = "", script: str = "",
                                 extra: Sequence[str] = ()) -> List[str]:
    """``--background [file.blend] --python script.py``: Blender's own entry point."""
    arguments: List[str] = ["--background"]
    if str(blend or "").strip():
        arguments.append(str(blend))
    if str(script or "").strip():
        arguments.extend(["--python", str(script)])
    if not str(blend or "").strip() and not str(script or "").strip():
        raise InvalidArgument(
            "a Blender background run needs a .blend file, a --python script, or both")
    arguments.extend(str(item) for item in extra or ())
    return arguments


#: What a child inherits when the caller does not say. A build engine needs its own
#: directories and the search path; it does not need the owner's tokens, keys or the
#: credentials this process was started with. A project's ``-executeMethod`` and a
#: ``--python`` script are arbitrary code by design, so the default is a clean
#: environment and passing the parent's through is something a caller asks for.
INHERITED_ENVIRONMENT = ("PATH", "SystemRoot", "SystemDrive", "windir", "COMSPEC",
                         "PATHEXT", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE",
                         "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES",
                         "PROGRAMFILES(X86)", "LANG", "LC_ALL", "TZ",
                         "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE")


def child_environment(extra: Optional[Dict[str, str]] = None, *,
                      pass_through: bool = False) -> Dict[str, str]:
    """The environment an engine run gets: an allowlist, not this process's.

    ``pass_through=True`` hands the child everything this process has, which is what a
    caller needs when the engine must reach a licensed service through the owner's own
    configuration - and is also how a token in the environment reaches arbitrary project
    code. It is off by default and named in the receipt either way.
    """
    base = dict(os.environ) if pass_through else {
        name: os.environ[name] for name in INHERITED_ENVIRONMENT if name in os.environ}
    base.update({str(key): str(value) for key, value in (extra or {}).items()})
    return base


def _tail(lines: Sequence[str]) -> List[str]:
    return [line.rstrip("\n") for line in list(lines)[-OUTPUT_TAIL_LINES:]]


def _classify(exit_code: int) -> str:
    """What the exit code says happened, keeping a crash apart from a failure.

    On POSIX a process killed by a signal reports a negative code, which is a crash and
    not a failed build; on Windows a crash is an access-violation code. Both are reported
    as ``crashed``, because "the engine died" and "the engine said no" are different
    facts and a caller acts differently on each.
    """
    if exit_code == 0:
        return "completed"
    if exit_code < 0 and os.name != "nt":
        # POSIX reports a signal death as -N. On Windows a negative value is the same
        # crash code seen as signed, which the mask below covers.
        return "crashed"
    # 0xC0000005 (access violation), 0xC0000409 (stack buffer overrun), 0xE0434352
    # (unhandled .NET exception): the three a Unity or Blender crash usually reports.
    # Masked, because Windows reports the same code as 3221225477 or as -1073741819
    # depending on where it is read.
    if (int(exit_code) & 0xFFFFFFFF) in (0xC0000005, 0xC0000409, 0xE0434352):
        return "crashed"
    return "failed"


def run(profile: EngineProfile, arguments: Sequence[str], *,
        timeout_s: float = 600.0, silence_s: float = DEFAULT_SILENCE_S,
        cwd: Optional[str] = None, env: Optional[Dict[str, str]] = None,
        pass_through_environment: bool = False,
        clock: Callable[[], float] = time.monotonic) -> Dict[str, Any]:
    """Run the engine headless and report what happened, including a hang.

    A hang is not a timeout of the whole run: a build can take an hour and be healthy.
    What separates the two is output - an engine that prints nothing at all for
    ``silence_s`` is not doing anything this layer can see - so the silence is what is
    watched, and the whole run has its own ceiling as well.

    The process is this layer's own child, so it can be killed. That is the difference
    between this and a driver call: a Win32 call inside another process cannot be
    stopped, and this can.

    Three things the receipt tells you that a bare exit code does not: whether the run
    was killed because it stopped talking, whether its children may have survived (on
    Windows this layer can only kill the tree through ``taskkill``, and says so), and
    whether the output it kept is the whole log or its tail. The child gets
    :func:`child_environment`, not this process's environment, unless the caller asks for
    the pass-through.
    """
    require(profile)
    command = [profile.executable, *[str(item) for item in arguments]]
    started = clock()
    # Only the tail is kept: a long build prints far more than a receipt can carry, and
    # holding every line of an hour of output is a memory leak with a friendly name.
    lines: "deque" = deque(maxlen=OUTPUT_TAIL_LINES)
    seen_lines = 0
    replaced = False
    try:
        process = subprocess.Popen(
            command, cwd=cwd,
            env=child_environment(env, pass_through=pass_through_environment),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            # The log is UTF-8 because that is what both engines write; the locale
            # encoding on a Windows runner is not, and decoding with it raised inside the
            # reader thread and truncated the log with nothing in the receipt to say so.
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            start_new_session=(os.name != "nt"))
    except OSError as exc:
        raise HostUnavailable(
            f"{profile.name} could not be started from {profile.executable!r}: {exc}")
    # The group is taken while the parent is alive. After it exits, `getpgid` on its pid
    # raises - which is exactly the moment a failed run's children are still running and
    # need to be found.
    try:
        group = os.getpgid(process.pid) if os.name != "nt" else 0
    except (OSError, ProcessLookupError):
        group = 0
    # The output is read on its own thread and handed over through a queue. A blocking
    # `readline()` here would make the silence check unreachable - the supervisor would
    # sit in the read until the engine printed something or exited, which is the one
    # thing a hung engine never does.
    assert process.stdout is not None
    stream = process.stdout
    inbound: "queue.Queue" = queue.Queue()

    def pump() -> None:
        try:
            for line in stream:
                inbound.put(line)
        finally:
            inbound.put(None)

    threading.Thread(target=pump, name="engine-output", daemon=True).start()
    last_output = started
    hung = False
    try:
        while True:
            try:
                line = inbound.get(timeout=0.05)
            except queue.Empty:
                line = ""
            if line:
                lines.append(line)
                seen_lines += 1
                if "\ufffd" in line:
                    replaced = True
                last_output = clock()
                continue
            if line is None or process.poll() is not None:
                break
            now = clock()
            if now - last_output >= float(silence_s):
                hung = True
                break
            if now - started >= float(timeout_s):
                hung = True
                break
    finally:
        if hung:
            _terminate(process, group=group)
    try:
        exit_code = process.wait(timeout=KILL_GRACE_S * 2)
        still_running = False
    except subprocess.TimeoutExpired:
        # The child outlived even the kill. Reporting a number for a process that is
        # still there would be a receipt describing something that is not true.
        exit_code = -1
        still_running = True
    finished = clock()
    status = "hung" if hung else _classify(int(exit_code))
    children_survived = False
    if status != "completed" and not still_running:
        # A run that failed or crashed can leave children behind - importers, compilers,
        # a licence daemon - and they hold the run's files open. Cleaning up only on a
        # hang left them running for every other abnormal end.
        children_survived = not _terminate(process, group=group)
    # Closing the pipe waits for the reader thread, which waits for every writer to let
    # go - and a child that inherited the pipe holds it open for as long as it lives.
    # Bounded, so the supervisor never waits on a process it is not supervising.
    _close_quietly(stream)
    return {"engine": profile.name, "status": status, "exit_code": int(exit_code),
            "signal": (-int(exit_code) if int(exit_code) < 0 else 0),
            "command": command, "duration_s": round(finished - started, 3),
            "output_tail": _tail(lines), "output_lines": seen_lines,
            "output_truncated": seen_lines > len(lines),
            "output_decoded_with_replacement": bool(replaced),
            "hung": bool(hung), "still_running": bool(still_running),
            "children_may_have_survived": bool(children_survived),
            "environment": ("this process's environment" if pass_through_environment
                            else "an allowlist of the variables a build needs"),
            "executable": profile.executable, "configured_by": profile.configured_by}


def profiles_from_settings(settings: Any) -> Dict[str, Dict[str, Any]]:
    """Both engines as this machine has them, for a health read that names the setting.

    Never raises: an engine that is not installed is the ordinary state of a machine that
    does not do 3D work, and a status read that threw for that would be useless.
    """
    answer: Dict[str, Dict[str, Any]] = {}
    for profile in (unity_profile(settings), blender_profile(settings)):
        described = profile.describe()
        described["reason"] = "" if profile.available else (
            f"not configured: set {profile.configured_by}"
            if not profile.executable else
            f"{profile.executable!r} is not there")
        answer[profile.name] = described
    return answer


def _close_quietly(stream: Any, seconds: float = 1.0) -> None:
    """Close a pipe without waiting forever for the writer that still holds it."""
    def close() -> None:
        try:
            stream.close()
        except (OSError, ValueError):
            pass

    closer = threading.Thread(target=close, name="engine-close", daemon=True)
    closer.start()
    closer.join(float(seconds))


def _terminate(process: subprocess.Popen, *, group: int = 0) -> bool:
    """Stop the engine and the processes it started, and say whether it is gone.

    A build spawns children (compilers, importers, a licence daemon), and killing only the
    parent leaves them running with the run's files open. On POSIX the process is started
    in its own session for exactly this, so the whole group can be signalled. On Windows
    there is no session to signal from Python, so ``taskkill /T`` is used and the receipt
    says the tree was asked for rather than guaranteed - a job object is the real answer
    and is not built here.

    Returns True when the process is gone by the end, False when it is still there.
    """
    _signal_tree(process, hard=False, group=group)
    try:
        process.wait(timeout=KILL_GRACE_S)
        return True
    except subprocess.TimeoutExpired:
        pass
    _signal_tree(process, hard=True, group=group)
    try:
        process.wait(timeout=KILL_GRACE_S)
        return True
    except subprocess.TimeoutExpired:
        return False


def _signal_tree(process: subprocess.Popen, *, hard: bool, group: int = 0) -> None:
    if os.name == "nt":
        # /T takes the tree, /F forces it. A failure here is not fatal: the direct kill
        # below is the fallback and the receipt records that the tree was only asked for.
        try:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=KILL_GRACE_S, check=False)
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            process.kill()
        except OSError:
            pass
        return
    number = signal.SIGKILL if hard else signal.SIGTERM
    if group:
        try:
            os.killpg(int(group), number)
            return
        except (OSError, ProcessLookupError):
            pass
    try:
        process.send_signal(number)
    except (OSError, ProcessLookupError):
        return
