"""Unity and Blender, driven through their own command lines rather than their GUIs.

Both engines have a first-class non-interactive entry point, and driving their windows
instead would be the wrong answer even if it worked: a batch run reports its own exit
code, its own log, and whether it crashed, and a GUI gives none of that. So this module
is a launcher and a supervisor, not a clicker.

What is proven here and what is not, stated because the difference matters:

* **Proven against a stand-in, on Linux here and on the Windows CI job when its run
  says so:** the argument each engine is given is built from the documented flags, the
  executable path comes from configuration and a missing one is refused with a reason,
  and the runner starts a real process, reads its output, reports its exit code, kills
  it when it hangs, and stops what it can of what the run started. The stand-in is run
  through the interpreter rather than by a shebang, so the same cases execute on Windows
  rather than skipping there, and the crash case asserts the shape that platform actually
  reports: a negative exit code on POSIX, the terminating code on Windows. Which cases
  have run on Windows is a fact about a run, not about this file: the report names the
  run, and nothing here claims one that has not finished.
* **Proven only against a stand-in:** every test runs a small Python script in place of
  Unity or Blender. That proves the supervisor and nothing about either engine.
* **Not proven anywhere yet:** that a real Unity editor accepts `-executeMethod` on this
  machine, that a real Blender accepts `--background --python`, and what either prints
  when it fails. Those need a real install, a real project and a real scene, and no test
  in this tree claims them. The document says so in the same words.

The receipt a run produces is a plain dict so it can travel into an :class:`ActionReceipt`
unchanged: ``status`` is one of ``completed``, ``failed``, ``crashed``, ``hung``,
``unkillable`` or ``unavailable``, and it carries the exit code when there was one, the
signal when there was one, the last lines of output, and the duration. ``unkillable`` is
the state where the process outlived its kill: no exit code and no signal are reported,
because there was not one and none was sent.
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

# ``ps`` shapes to try when there is no ``/proc``: GNU, BSD and busybox do not agree on
# the arguments, and a readable listing is better than a refusal. Each answer is checked
# against the pid-1 control before it is believed (see ``_members_from_ps``).
PS_INVOCATIONS = (
    ("-A", "-o", "pid=,stat=,pgid="),
    ("-e", "-o", "pid=,stat=,pgid="),
    ("-A", "-o", "pid=,stat=,pgrp="),
    ("-e", "-o", "pid=,stat=,pgrp="),
    ("-eo", "pid=,stat=,pgid="),
)
#: The name and version of the run receipt's shape, and every field it carries.
#: The run receipt travels inside an :class:`ActionReceipt`'s ``result``, which is a plain
#: dict, so nothing above it would notice a field changing: these are the fields a later
#: phase reads one by one, and the schema test compares them to what ``_receipt`` builds.
RUN_RECEIPT_SCHEMA = "sovereign-twin.host.engine-run"
RUN_RECEIPT_SCHEMA_VERSION = 1

#: Every field a run receipt carries, in the order ``_receipt`` writes them.
RUN_RECEIPT_FIELDS: Tuple[str, ...] = (
    "schema", "schema_version",
    "engine", "status", "exit_code", "signal", "command", "duration_s",
    "output_tail", "output_lines", "output_truncated",
    "output_segment_capped", "output_segment_bytes_dropped", "output_segment_bytes_kept",
    "output_decoded_with_replacement",
    "hung", "still_running",
    "child_stopped", "group_confirmed_empty", "tree_confirmed_stopped", "tree_stop_note",
    "environment", "executable", "configured_by",
)

#: The fields a reader may rely on finding in any run receipt.
RUN_RECEIPT_REQUIRED_FIELDS: Tuple[str, ...] = (
    "engine", "status", "exit_code", "signal", "command", "duration_s",
    "output_tail", "output_lines", "output_truncated",
    "output_decoded_with_replacement", "hung", "still_running",
    "child_stopped", "group_confirmed_empty", "tree_confirmed_stopped", "tree_stop_note",
    "environment", "executable", "configured_by",
)

#: The tail of the output kept in the receipt.
OUTPUT_TAIL_LINES = 40
#: How much is read at a time. The reader splits on the terminators itself rather than
#: using ``readline``, because a build reports progress with a carriage return and no
#: newline at all, and a reader that waits for ``\n`` never sees it.
READ_CHUNK = 65536
#: The most of one unterminated segment that is kept. A build that writes a single line
#: with no terminator - a log turned off its newlines, a binary blob, a mistake - grows the
#: buffer without limit otherwise: 32 MB was measured, which hung the run and dropped the
#: whole log. The newest part is kept, because that is what a terminal shows of a line that
#: long, and progress is sent so the silence clock keeps moving.
MAX_SEGMENT_BYTES = 65536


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
    """Unity, from ``UNITY_PATH`` - one fact, one spelling, with the old name as an alias.

    The editor is a per-machine install - ``C:\\Program Files\\Unity\\Hub\\Editor\\<version>
    \\Editor\\Unity.exe`` on Windows, ``/Applications/Unity/Hub/Editor/<version>/Unity.app/
    Contents/MacOS/Unity`` on a Mac - so there is no path this module could guess that
    would be right on two machines. An unset path is refused with the setting named.

    ``UNITY_PATH`` is the name the settings object already carries, and it is the one to
    use. ``HOST_UNITY_PATH`` still works, in settings or in the environment, because the
    two spellings shipped and a caller that used the older one should not break; the
    profile says which one supplied the path, so a refusal names the right variable.
    """
    for key, name in (("unity_path", "UNITY_PATH"), ("host_unity_path", "HOST_UNITY_PATH")):
        value = _from_settings(settings, key).strip()
        if value:
            return EngineProfile(name="unity", executable=value, configured_by=name,
                                 headless_flags=("-batchmode", "-nographics", "-quit"))
    for name in ("UNITY_PATH", "HOST_UNITY_PATH"):
        value = os.environ.get(name, "").strip()
        if value:
            return EngineProfile(name="unity", executable=value, configured_by=name,
                                 headless_flags=("-batchmode", "-nographics", "-quit"))
    return EngineProfile(name="unity", executable="", configured_by="UNITY_PATH",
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


@dataclass(frozen=True)
class TreeStop:
    """What was done about the processes the run started, and what is actually known.

    Three facts, kept apart because they are different claims:

    * ``child_stopped`` - the process this layer started is gone.
    * ``group_confirmed_empty`` - the process group it created holds no live process.
      This is what POSIX can see, and it is not the tree: a descendant that called
      ``setsid`` left the group and is invisible here.
    * ``tree_confirmed_stopped`` - the platform's own tree operation ran and found
      nothing it failed to end. On Windows that is ``taskkill /T /F`` exiting 0, and exit
      0 means exactly that: taskkill found nothing it failed on. It does not mean the
      tree is empty - a descendant orphaned before taskkill ran is not in the chain it
      walks. On POSIX there is no tree operation, so this stays False: a group that looks
      empty can still have an escapee, and saying otherwise would be the kind of claim
      this receipt exists to avoid.

    ``None`` in either of the last two fields means the question was not answered, which
    is a different thing from answered "no". ``group_confirmed_empty`` is ``None`` when
    the group could not be read. ``tree_confirmed_stopped`` is ``None`` on Windows when
    the parent had already exited before the tree was asked about: ``taskkill /T`` walks
    the tree from that pid, and a pid that no longer exists is not a tree that was
    stopped.
    """

    child_stopped: bool
    group_confirmed_empty: Optional[bool]
    tree_confirmed_stopped: Optional[bool]
    note: str


def _decode(raw: bytes) -> Any:
    """Decode one segment of log, drop its terminator, and say whether it lost bytes.

    Two things happen before decoding, both of them about what the engine actually wrote:

    The terminator is removed, and a Windows CRLF is one terminator rather than a line
    with a stray carriage return on the end. Leaving the CR in put a character into every
    receipt line on Windows that the engine never printed, made a blank CRLF line look
    like output - which is how a hung engine escapes the silence check - and broke every
    log comparison the suite makes on that platform.

    Then a carriage return that is *not* the terminator is an overwrite. A build that
    reports progress writes ``10%\r20%\r30%``, and a terminal shows ``30%``: the segments
    before the last carriage return were overwritten in place, not printed on new lines.
    So the content of a line is what follows its last carriage return. That is what keeps
    ten thousand progress ticks from becoming ten thousand lines in a receipt that only
    keeps forty.

    Strict first on the decode: a log that prints U+FFFD itself is a log printing that
    character, not a log that failed to decode, and inferring one from the other is how a
    receipt comes to say something it does not know.
    """
    body = _without_terminator(raw)
    if b"\r" in body:
        body = body[body.rfind(b"\r") + 1:]
    try:
        return body.decode("utf-8"), False
    except UnicodeDecodeError:
        return body.decode("utf-8", errors="replace"), True


def _decodes_cleanly(raw: bytes) -> bool:
    """Whether these bytes are whole characters, so decoding them loses nothing.

    A read can end in the middle of a UTF-8 character. Decoding that with replacement
    would report bytes lost that were only late, and a receipt that says the log was
    damaged when it was not is the same class of defect as one that misses real damage.
    """
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def _without_terminator(raw: bytes) -> bytes:
    """One line ending removed: CRLF as one terminator, then LF, then a lone CR."""
    if raw.endswith(b"\r\n"):
        return raw[:-2]
    if raw.endswith(b"\n") or raw.endswith(b"\r"):
        return raw[:-1]
    return raw


def _receipt(*, profile: EngineProfile, command: Sequence[str], started: float,
             finished: float, lines: Sequence[str], seen_lines: int, replaced: bool,
             hung: bool, still_running: bool, exit_code: Optional[int],
             stop: Optional[TreeStop], pass_through: bool,
             capped_bytes: int = 0) -> Dict[str, Any]:
    """Build the receipt. Pure, so every field can be proved without a real process."""
    if still_running:
        # The child is still there. A status taken from its exit code would be inventing
        # one, and the signal would be inventing a signal nobody sent.
        status = "unkillable"
        signal_number = 0
        # None, not 0: 0 is the success code, and this process did not exit successfully
        # - it did not exit at all. The signal is 0 for the same reason, and honestly:
        # none was sent for the state being described.
        reported_code = None
    else:
        status = "hung" if hung else _classify(int(exit_code))
        signal_number = -int(exit_code) if int(exit_code) < 0 and os.name != "nt" else 0
        reported_code = int(exit_code)
    return {"schema": RUN_RECEIPT_SCHEMA, "schema_version": RUN_RECEIPT_SCHEMA_VERSION,
            "engine": profile.name, "status": status, "exit_code": reported_code,
            "signal": signal_number,
            "command": list(command), "duration_s": round(finished - started, 3),
            "output_tail": _tail(lines), "output_lines": seen_lines,
            "output_truncated": seen_lines > len(lines),
            # Two different facts, kept apart. output_truncated is whole lines dropped by
            # the tail limit; this is part of one line dropped because a segment with no
            # terminator is capped. A reader that cannot tell a capped line from a printed
            # one would read an incomplete log as a complete one.
            "output_segment_capped": int(capped_bytes) > 0,
            "output_segment_bytes_dropped": int(capped_bytes),
            "output_segment_bytes_kept": min(MAX_SEGMENT_BYTES, int(capped_bytes) + MAX_SEGMENT_BYTES)
            if int(capped_bytes) else 0,
            "output_decoded_with_replacement": bool(replaced),
            "hung": bool(hung), "still_running": bool(still_running),
            "child_stopped": bool(stop.child_stopped) if stop else not still_running,
            "group_confirmed_empty": (stop.group_confirmed_empty if stop else None),
            # Passed through, not coerced: None means "not answered", and a False would
            # say the platform answered no.
            # None when there was no tree stop at all: by the definition of this field,
            # False means the platform's tree operation ran and found nothing it failed to
            # end, and a completed run never asked.
            "tree_confirmed_stopped": (stop.tree_confirmed_stopped if stop else None),
            "tree_stop_note": stop.note if stop else "the tree was not touched",
            "environment": ("this process's environment" if pass_through
                            else "an allowlist of the variables a build needs"),
            "executable": profile.executable, "configured_by": profile.configured_by}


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

    The receipt separates the things a bare exit code cannot: ``hung`` (killed for
    silence), ``still_running`` (it outlived its kill, and then its exit code is not
    reported at all), ``child_stopped`` (the process this layer started is gone),
    ``tree_confirmed_stopped`` (the platform's own tree operation ran and found nothing
    it failed to end - not that the tree is empty, and ``None`` when it was never asked)
    and ``tree_stop_note`` (what the platform said). The child gets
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
            # Bytes, decoded here: a TextIOWrapper with errors="replace" cannot say
            # whether it replaced anything, and a receipt that guesses is worse than one
            # that records.
            bufsize=0, start_new_session=(os.name != "nt"))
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
    # Written by the reader thread and read once the run is over.
    capped = {"bytes": 0}

    def pump() -> None:
        """Read the log as bytes and split it here, on both terminators.

        ``readline`` waits for ``\n``, and a build reports progress with ``\r`` and no
        newline at all - so the reader that waits for a newline delivers nothing, the
        silence clock never moves, and a healthy engine is killed as hung. Chunks are read
        instead and split here: a ``\n`` completes a line, and a ``\r`` in what is left is
        progress, sent as it happens so the clock moves, without becoming a line of its
        own. What follows the last ``\r`` is kept as the live segment; everything before it
        was overwritten in place.
        """
        pending = b""
        try:
            while True:
                chunk = stream.read(READ_CHUNK)
                if not chunk:
                    break
                pending += chunk
                while True:
                    newline = pending.find(b"\n")
                    if newline < 0:
                        break
                    segment, pending = pending[:newline], pending[newline + 1:]
                    inbound.put(("line", *_decode(segment)))
                if len(pending) > MAX_SEGMENT_BYTES:
                    # Nothing has terminated this segment, and it is longer than anything
                    # worth keeping. Keep the newest part, count what was dropped, and say
                    # the line is alive. The count travels to the receipt: a capped line
                    # that a reader cannot tell from a printed one is the receipt implying
                    # a complete log when it is not.
                    capped["bytes"] += len(pending) - MAX_SEGMENT_BYTES
                    pending = pending[-MAX_SEGMENT_BYTES:]
                    if _decodes_cleanly(pending):
                        inbound.put(("progress", *_decode(pending)))
                    continue
                if b"\r" in pending:
                    live = pending[pending.rfind(b"\r") + 1:]
                    # Only content that decodes cleanly is sent as progress: a chunk can
                    # end in the middle of a UTF-8 character, and decoding that would
                    # report lost bytes that were never lost. The rest arrives next read.
                    if _decodes_cleanly(live):
                        inbound.put(("progress", *_decode(pending)))
                        pending = live
            if pending:
                # A last line the engine never terminated is still a line it printed.
                inbound.put(("line", *_decode(pending)))
        finally:
            inbound.put(None)

    threading.Thread(target=pump, name="engine-output", daemon=True).start()
    last_output = started
    progress_open = False
    hung = False
    stop: Optional[TreeStop] = None
    try:
        while True:
            try:
                item = inbound.get(timeout=0.05)
            except queue.Empty:
                # "Nothing arrived" is not "an empty line arrived": an empty line closes
                # the line in flight, and a poll timeout that did the same would end the
                # tick's line once per idle iteration.
                item = ("idle", "", False)
            if item is None:
                break
            # The ceiling is checked on every iteration, before the item is looked at.
            # It used to be checked only when the queue was empty, so a stream of output
            # postponed it for as long as the stream lasted - and a spinner that never
            # exits meant run() never returned at all.
            if clock() - started >= float(timeout_s):
                hung = True
                break
            kind, line, was_replaced = item
            if kind == "progress":
                # Progress is output - it is how a long build says it is alive - but it is
                # not a new line: the ticks before this one were overwritten in place, so
                # the line in flight is replaced rather than appended to. It counts as one
                # line when it first appears, and not again however many ticks follow.
                if line:
                    if progress_open:
                        lines[-1] = line
                    else:
                        lines.append(line)
                        seen_lines += 1
                        progress_open = True
                    replaced = replaced or bool(was_replaced)
                last_output = clock()
                continue
            if kind == "line":
                if progress_open:
                    # The line that was in flight is now terminated, whether or not the
                    # terminator brought content with it. A CRLF split across two reads
                    # arrives as a carriage return and then an empty segment, and leaving
                    # the line open there let the next line overwrite it.
                    progress_open = False
                    if line:
                        lines[-1] = line
                    replaced = replaced or bool(was_replaced)
                    last_output = clock()
                    continue
                if line:
                    lines.append(line)
                    seen_lines += 1
                    replaced = replaced or bool(was_replaced)
                    last_output = clock()
                    continue
            if process.poll() is not None:
                break
            if clock() - last_output >= float(silence_s):
                hung = True
                break
    finally:
        if hung:
            stop = _stop_tree(process, group=group)
    try:
        exit_code = process.wait(timeout=KILL_GRACE_S * 2)
        still_running = False
    except subprocess.TimeoutExpired:
        exit_code = None
        still_running = True
    finished = clock()
    if not hung and not still_running:
        status_now = _classify(int(exit_code))
        if status_now != "completed":
            # A run that failed or crashed can leave children behind - importers,
            # compilers, a licence daemon - and they hold the run's files open. Cleaning
            # up only on a hang left them running for every other abnormal end.
            stop = _stop_tree(process, group=group)
    # Closing the pipe waits for the reader thread, which waits for every writer to let
    # go - and a child that inherited the pipe holds it open for as long as it lives.
    # Bounded, so the supervisor never waits on a process it is not supervising.
    _close_quietly(stream)
    return _receipt(profile=profile, command=command, started=started, finished=finished,
                    lines=lines, seen_lines=seen_lines, replaced=replaced, hung=hung,
                    still_running=still_running, exit_code=exit_code, stop=stop,
                    pass_through=pass_through_environment,
                    capped_bytes=capped["bytes"])


def _stop_tree(process: subprocess.Popen, *, group: int = 0) -> TreeStop:
    """Stop the engine and the processes it started, and say what was confirmed.

    A build spawns children (compilers, importers, a licence daemon), and killing only the
    parent leaves them running with the run's files open. On POSIX the process is started
    in its own session for exactly this, so the whole group can be signalled and then
    asked whether it is empty. On Windows there is no session to signal from Python, so
    ``taskkill /T`` is asked and its exit code is the only evidence there is - a job
    object is the real answer and is not built here.

    ``tree_confirmed_stopped`` is therefore evidence, not hope: it is true only when the
    platform's tree operation ran and found nothing it failed to end. A descendant that
    leaves the group or the job is outside both, and on Windows a tree stop asked for
    after the parent has been reaped cannot reach the tree at all - that case is reported
    as unconfirmed, not as a failure to stop something.
    """
    if os.name == "nt":
        # `taskkill /T` walks the tree from this pid. If the parent has already been
        # reaped there is nothing to walk from, and asking anyway answers 128 - "no such
        # process" - which is not a statement about the tree. So it is not asked, and the
        # receipt says the tree was never reached rather than that it was not stopped.
        reaped = process.poll() is not None
        asked = None if reaped else _taskkill(process.pid)
        # Unconditional: a taskkill that failed, timed out or was never installed must
        # not leave the engine running. The receipt being honest about a failed tree stop
        # is not a substitute for doing the kill this layer can do.
        _kill(process)
        try:
            process.wait(timeout=KILL_GRACE_S)
            child_stopped = True
        except subprocess.TimeoutExpired:
            child_stopped = False
        if reaped:
            tree, note = None, (
                "the parent had already exited, so taskkill /T had no pid to walk from: "
                "the tree was never reached and is not confirmed stopped. A job object is "
                "the fix and is not built here")
        elif asked:
            tree, note = True, (
                "taskkill /T exited 0: it found nothing it failed to end. A descendant "
                "orphaned before it ran is not in the chain it walks")
        else:
            tree, note = False, (
                "taskkill /T failed, so the tree may still be running; the parent was "
                "killed anyway. A job object is the fix and is not built here")
        return TreeStop(child_stopped=child_stopped, group_confirmed_empty=None,
                        tree_confirmed_stopped=tree, note=note)
    # POSIX: signal the group, then ask whether the group is empty.
    if group:
        try:
            os.killpg(int(group), signal.SIGTERM)
        except (OSError, ProcessLookupError):
            # The group could not be signalled - a permission on the group, a group that
            # has already gone. The child is still this layer's own and can be signalled
            # directly, so the kill this layer can do is done rather than skipped.
            try:
                process.send_signal(signal.SIGTERM)
            except (OSError, ProcessLookupError):
                pass
    else:
        try:
            process.send_signal(signal.SIGTERM)
        except (OSError, ProcessLookupError):
            pass
    try:
        process.wait(timeout=KILL_GRACE_S)
        child_stopped = True
    except subprocess.TimeoutExpired:
        child_stopped = False
        if group:
            try:
                os.killpg(int(group), signal.SIGKILL)
            except (OSError, ProcessLookupError):
                _kill(process)
        try:
            process.wait(timeout=KILL_GRACE_S)
            child_stopped = True
        except subprocess.TimeoutExpired:
            child_stopped = False
    if not group:
        return TreeStop(child_stopped=child_stopped, group_confirmed_empty=None,
                        tree_confirmed_stopped=False,
                        note="no process group was recorded, so only the child was "
                             "signalled")
    # A killed process that nobody reaped is a zombie, and a zombie is still a member of
    # its group: `killpg(pgid, 0)` answers "yes, something is there" for a process that is
    # not running at all. So the members are counted and the zombies are discounted.
    members = _live_group_members(int(group))
    if members is None:
        return TreeStop(
            child_stopped=child_stopped, group_confirmed_empty=None,
            tree_confirmed_stopped=False,
            note="the process group could not be asked what is left in it, so nothing "
                 "about the tree is confirmed")
    return TreeStop(
        child_stopped=child_stopped, group_confirmed_empty=not members,
        # Never True on POSIX: an empty group is not an empty tree, and this layer has no
        # way to see a descendant that left it.
        tree_confirmed_stopped=False,
        note=("no live process is left in the group (a killed process waiting to be "
              "reaped is not running); a descendant that left the group is not visible "
              "to this layer" if not members else
              f"{len(members)} process(es) are still alive in the group"))


def _live_group_members(group: int) -> Optional[List[int]]:
    """The processes in a group that are actually running, or None when unaskable.

    ``[]`` means the group was asked and holds nothing; ``None`` means the question could
    not be answered. The difference is the whole point: an unreadable answer must not
    arrive as an empty group, because the receipt turns an empty group into "confirmed
    empty" and a caller may act on that.

    So an answer is believed only when the parser can show it understood the output. The
    control is pid 1: every real listing contains it. That is proof of the *format*, not a
    membership check - nothing here cares which group init is in - and it is what a
    format surprise (a ``ps`` that ignores ``-o``, a locale that moves the columns) fails.
    """
    if not group:
        return None
    proc = Path("/proc")
    if proc.is_dir():
        live: List[int] = []
        understood = False
        try:
            for entry in proc.iterdir():
                if not entry.name.isdigit():
                    continue
                try:
                    stat_line = (entry / "stat").read_text(encoding="utf-8",
                                                           errors="replace")
                except (FileNotFoundError, ProcessLookupError):
                    # The entry went away between the listing and the read. That is a
                    # process that has exited: not a member, and not a doubt.
                    continue
                except OSError:
                    # Anything else - a permission, an I/O error - is a member this layer
                    # could not inspect. Unknown, not absent: dropping it would shrink
                    # the group and could turn a live group into an empty one.
                    return None
                # pid (comm) state ppid pgrp ... ; comm can contain spaces and brackets,
                # so the fields are read from the last ')'.
                fields = stat_line[stat_line.rfind(")") + 2:].split()
                if len(fields) < 3 or not fields[2].isdigit():
                    # A stat line this parser cannot read is not a process that is not
                    # there. Same rule as above: unknown, never absent.
                    return None
                state, pgrp = fields[0], fields[2]
                if int(entry.name) == 1:
                    understood = True
                if state != "Z" and pgrp.isdigit() and int(pgrp) == int(group):
                    live.append(int(entry.name))
        except OSError:
            return None
        return live if understood else None
    for invocation in PS_INVOCATIONS:
        members = _members_from_ps(invocation, group)
        if members is not None:
            return members
    return None


def _members_from_ps(invocation: tuple, group: int) -> Optional[List[int]]:
    """One ``ps`` invocation's answer, or None when its output is not the shape asked for.

    Tried in turn rather than assumed: a busybox or BSD ``ps`` does not take the same
    arguments as GNU's, and refusing to read a listing it can produce would turn a
    readable answer into "unconfirmed" for no reason. The control is the same as the
    ``/proc`` path's - pid 1 must be in what was parsed, which is what shows the columns
    were read as intended.
    """
    try:
        finished = subprocess.run(["ps", *invocation], capture_output=True, text=True,
                                  timeout=KILL_GRACE_S)
    except (OSError, subprocess.SubprocessError):
        return None
    if finished.returncode != 0:
        return None
    live: List[int] = []
    understood = False
    for line in finished.stdout.splitlines():
        parts = line.split()
        if len(parts) < 3 or not parts[0].isdigit() or not parts[2].isdigit():
            continue
        if int(parts[0]) == 1:
            understood = True
        if int(parts[2]) == int(group) and not parts[1].startswith("Z"):
            live.append(int(parts[0]))
    return live if understood else None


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
            f"{profile.executable!r} is not an executable file")
        answer[profile.name] = described
    return answer


def _taskkill(pid: int) -> bool:
    """Ask Windows to take the tree, and say whether it said it did."""
    try:
        finished = subprocess.run(["taskkill", "/T", "/F", "/PID", str(int(pid))],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  timeout=KILL_GRACE_S, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return int(finished.returncode) == 0


def _kill(process: subprocess.Popen) -> None:
    try:
        process.kill()
    except OSError:
        pass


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
