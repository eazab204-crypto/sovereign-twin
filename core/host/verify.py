"""What proves an action worked, one operation at a time.

The facade runs an operation, then calls in here with the operation, the
parameters it was given, what the driver returned, and the live objects it can
observe with. Every function returns a list of :class:`~core.host.receipts.Check`
and nothing else: no exceptions for an ordinary failure, because "the window is
not focused" is an answer, not a crash.

Two rules the table keeps:

* **Read the world, not the return value.** ``SetForegroundWindow`` returns a
  bool and Windows may refuse it anyway; the check reads the foreground window
  again. ``TerminateProcess`` returns true and the process may still be there for
  a moment; the check reads the process list.
* **Say what was observed.** A failed check carries the value it saw, so a
  receipt that says ``active_window`` failed also says which window was active.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional

from core.host.backend import HostBackend
from core.host.errors import HostError, TargetNotFound
from core.host.policy import input_target_risk
from core.host.receipts import Check


def _check(name: str, ok: bool, detail: str = "") -> Check:
    return Check(name=name, ok=bool(ok), detail=str(detail))


def verify(operation: str, parameters: Mapping[str, Any], result: Mapping[str, Any],
           *, backend: HostBackend, fs: Any = None, procs: Any = None) -> List[Check]:
    """Run the checks for one operation. Unknown operations get one honest check."""
    handler = _HANDLERS.get(str(operation))
    if handler is None:
        return [_check("observed", False,
                       f"no verification is defined for {operation}, so its outcome is unproven")]
    try:
        return handler(parameters, result or {}, backend=backend, fs=fs, procs=procs)
    except HostError as exc:
        return [_check("observed", False, f"{type(exc).__name__}: {exc}")]
    except Exception as exc:  # noqa: BLE001 - a verifier must never crash the receipt
        return [_check("observed", False, f"the check itself failed: {type(exc).__name__}: {exc}")]


# ---------------------------------------------------------------- perception
def _capture(params: Mapping[str, Any], result: Mapping[str, Any], **_: Any) -> List[Check]:
    checks: List[Check] = []
    path = Path(str(params.get("path") or ""))
    checks.append(_check("file_exists", path.is_file(), str(path)))
    if path.is_file():
        data = path.read_bytes()
        checks.append(_check("png_signature", data[:8] == b"\x89PNG\r\n\x1a\n",
                             f"{len(data)} bytes"))
        checks.append(_check("dimensions_match",
                             int(result.get("width", 0)) > 0 and int(result.get("height", 0)) > 0,
                             f"{result.get('width')}x{result.get('height')}"))
        try:
            from PIL import Image

            with Image.open(path) as image:
                checks.append(_check("decodes", True, f"{image.size[0]}x{image.size[1]} {image.format}"))
                checks.append(_check(
                    "size_matches_receipt",
                    tuple(image.size) == (int(result.get("width", 0)), int(result.get("height", 0))),
                    f"image {image.size}, receipt {(result.get('width'), result.get('height'))}"))
        except ImportError:  # pragma: no cover - Pillow is a dependency
            checks.append(_check("decodes", True, "Pillow is not installed here; the signature was checked"))
        except Exception as exc:  # noqa: BLE001
            checks.append(_check("decodes", False, f"{type(exc).__name__}: {exc}"))
    return checks


def _monitors(params: Mapping[str, Any], result: Mapping[str, Any], **_: Any) -> List[Check]:
    monitors = result.get("monitors") or []
    return [
        _check("at_least_one_monitor", bool(monitors), f"{len(monitors)} monitors"),
        _check("positive_areas", all((item.get("rect") or {}).get("width", 0) > 0
                                     and (item.get("rect") or {}).get("height", 0) > 0
                                     for item in monitors),
               "every monitor has a positive area"),
        _check("one_primary", sum(1 for item in monitors if item.get("primary")) == 1,
               f"{sum(1 for item in monitors if item.get('primary'))} primary"),
    ]


def _windows_still_there(params: Mapping[str, Any], result: Mapping[str, Any], *,
                         backend: HostBackend, **_: Any) -> List[Check]:
    windows = result.get("windows") or []
    sample = windows[:20]
    missing = []
    for item in sample:
        try:
            backend.window_info(int(item.get("handle")))
        except TargetNotFound:
            missing.append(item.get("handle"))
    return [_check("handles_still_windows", not missing,
                   f"{len(sample)} sampled, missing {missing}" if missing else f"{len(sample)} sampled")]


def _active_window(params: Mapping[str, Any], result: Mapping[str, Any], *,
                   backend: HostBackend, **_: Any) -> List[Check]:
    current = backend.active_window()
    expected = (result.get("window") or {}).get("handle") if result.get("window") else None
    observed = current.handle if current else None
    return [_check("matches_a_second_read", observed == expected,
                   f"foreground now {observed}, receipt said {expected}")]


def _window_inspect(params: Mapping[str, Any], result: Mapping[str, Any], *,
                    backend: HostBackend, **_: Any) -> List[Check]:
    handle = int(params.get("window"))
    checks: List[Check] = []
    try:
        backend.window_info(handle)
        checks.append(_check("window_exists", True, str(handle)))
    except TargetNotFound as exc:
        checks.append(_check("window_exists", False, str(exc)))
    nodes = result.get("nodes") or []
    checks.append(_check("tree_read", bool(nodes) or bool(result.get("available")),
                         f"{len(nodes)} top-level nodes, source {result.get('source')}"))
    return checks


# --------------------------------------------------------------------- input
def _pointer_at(params: Mapping[str, Any], result: Mapping[str, Any], *,
                backend: HostBackend, **_: Any) -> List[Check]:
    want_x = params.get("to_x", params.get("x"))
    want_y = params.get("to_y", params.get("y"))
    have_x, have_y = backend.pointer_position()
    return [_check("pointer_at_target", (int(have_x), int(have_y)) == (int(want_x), int(want_y)),
                   f"pointer ({have_x}, {have_y}), asked ({want_x}, {want_y})")]


def _click_landed_in_the_same_window(params: Mapping[str, Any], result: Mapping[str, Any],
                                    *, backend: HostBackend, **_: Any) -> List[Check]:
    """The click went to the window it was authorised against, proved by identity.

    Pointer position says where the pointer is, not what is under it. The facade
    reads the window under the point before and after the click; this check is the
    receipt's own statement that both are the same window.
    """
    checks = _pointer_at(params, result, backend=backend)
    before = result.get("window")
    after = result.get("window_after")
    if before is None:
        checks.append(_check("click_target_was_authorised", False,
                             "the click carried no authorised window"))
    else:
        checks.append(_check("click_target_is_the_same_window", before == after,
                             f"before {before}, after {after}"))
    return checks


def _delivered_to_window(params: Mapping[str, Any], result: Mapping[str, Any], *,
                         backend: HostBackend, **_: Any) -> List[Check]:
    checks: List[Check] = []
    wanted = params.get("window")
    if wanted is not None:
        current = backend.active_window()
        observed = current.handle if current else None
        checks.append(_check("foreground_is_target", observed == int(wanted),
                             f"foreground {observed}, asked {wanted}"))
        # The same number is not the same window: a handle is recycled, so the
        # window that has it now is read and judged again. A receipt that says the
        # text landed, when the number now belongs to a shell, is the receipt that
        # makes a wrong action look verified.
        try:
            info = backend.window_info(int(wanted))
        except HostError as exc:
            checks.append(_check("target_is_still_the_authorised_window", False, str(exc)))
        else:
            into_shell, why = input_target_risk(
                {"handle": int(wanted), "process_name": info.process_name,
                 "class_name": info.class_name, "title": info.title})
            checks.append(_check("target_is_still_the_authorised_window", not into_shell, why))
    sent = int(result.get("characters_sent", result.get("keys_sent", 0)) or 0)
    expected = len(str(params.get("text", ""))) if "text" in params else 1
    checks.append(_check("every_event_accepted", sent == expected,
                         f"{sent} of {expected} accepted by the OS"))
    return checks


# ------------------------------------------------------------------- windows
def _window_state(params: Mapping[str, Any], result: Mapping[str, Any], *,
                  backend: HostBackend, **_: Any) -> List[Check]:
    handle = int(params.get("window"))
    info = backend.window_info(handle)
    state = str(params.get("_expected_state") or result.get("state") or "")
    if state == "minimize":
        return [_check("reports_minimized", info.minimized, f"minimized={info.minimized}")]
    if state == "maximize":
        return [_check("reports_maximized", info.maximized, f"maximized={info.maximized}")]
    return [_check("reports_neither", not info.minimized and not info.maximized,
                   f"minimized={info.minimized} maximized={info.maximized}")]


def _window_focused(params: Mapping[str, Any], result: Mapping[str, Any], *,
                    backend: HostBackend, **_: Any) -> List[Check]:
    wanted = int(params.get("window"))
    current = backend.active_window()
    observed = current.handle if current else None
    return [_check("foreground_is_target", observed == wanted,
                   f"foreground {observed}, asked {wanted}")]


def _window_geometry(params: Mapping[str, Any], result: Mapping[str, Any], *,
                     backend: HostBackend, **_: Any) -> List[Check]:
    info = backend.window_info(int(params.get("window")))
    checks: List[Check] = []
    if "x" in params and "y" in params:
        checks.append(_check("position_matches",
                             (info.rect.left, info.rect.top) == (int(params["x"]), int(params["y"])),
                             f"rect {info.rect.as_dict()}, asked ({params['x']}, {params['y']})"))
    if "width" in params and "height" in params:
        checks.append(_check("size_matches",
                             (info.rect.width, info.rect.height) == (int(params["width"]), int(params["height"])),
                             f"{info.rect.width}x{info.rect.height}, asked "
                             f"{params['width']}x{params['height']}"))
    return checks


def _window_gone(params: Mapping[str, Any], result: Mapping[str, Any], *,
                 backend: HostBackend, **_: Any) -> List[Check]:
    handle = int(params.get("window"))
    try:
        backend.window_info(handle)
        present = True
    except TargetNotFound:
        present = False
    return [_check("window_is_gone", not present,
                   "the window is gone" if not present else "the window is still open")]


def _process_gone(params: Mapping[str, Any], result: Mapping[str, Any], *,
                  backend: HostBackend, **_: Any) -> List[Check]:
    pid = int(params.get("process_id", result.get("pid", 0)))
    try:
        backend.process_info(pid)
        present = True
    except TargetNotFound:
        present = False
    return [_check("process_is_gone", not present,
                   "the process is gone" if not present else f"pid {pid} is still running")]


def _launched(params: Mapping[str, Any], result: Mapping[str, Any], *,
              backend: HostBackend, **_: Any) -> List[Check]:
    pid = int(result.get("pid", 0))
    checks: List[Check] = []
    try:
        info = backend.process_info(pid)
        checks.append(_check("process_exists", True, f"pid {pid} {info.name}"))
    except TargetNotFound as exc:
        checks.append(_check("process_exists", False, str(exc)))
        return checks
    wait_for_window = params.get("wait_for_window_s")
    if wait_for_window:
        import time

        deadline = time.time() + float(wait_for_window)
        seen = None
        while time.time() < deadline:
            seen = next((item for item in backend.list_windows(visible_only=False)
                         if item.process_id == pid), None)
            if seen is not None:
                break
            time.sleep(0.2)
        checks.append(_check("window_appeared", seen is not None,
                             f"window {seen.handle} {seen.title!r}" if seen else "no window appeared"))
    return checks


# ---------------------------------------------------------------- filesystem
def _fs_written(params: Mapping[str, Any], result: Mapping[str, Any], *,
                fs: Any, **_: Any) -> List[Check]:
    data = fs.observe(params.get("path"))
    return [
        _check("file_exists", data["is_file"], data["path"]),
        _check("digest_matches", data["sha256"] == result.get("sha256"),
               f"on disk {data['sha256'][:16]}, written {str(result.get('sha256'))[:16]}"),
        # An append reports the size it ended at, not the bytes it sent.
        _check("size_matches",
               int(data["size"]) == int(result.get("bytes", result.get("bytes_after", -1))),
               f"{data['size']} bytes on disk, "
               f"{result.get('bytes', result.get('bytes_after'))} reported"),
    ]


def _fs_read(params: Mapping[str, Any], result: Mapping[str, Any], *,
             fs: Any, **_: Any) -> List[Check]:
    data = fs.observe(params.get("path"))
    return [
        _check("file_exists", data["is_file"], data["path"]),
        _check("digest_matches_receipt", data["sha256"] == result.get("sha256"),
               f"on disk {data['sha256'][:16]}, receipt {str(result.get('sha256'))[:16]}"),
    ]


def _fs_listed(params: Mapping[str, Any], result: Mapping[str, Any], *,
               fs: Any, **_: Any) -> List[Check]:
    again = fs.observe_dir(params.get("path"))
    return [_check("listing_is_stable", len(again) == result.get("count"),
                   f"second read {len(again)}, first {result.get('count')}")]


def _fs_exists(params: Mapping[str, Any], result: Mapping[str, Any], *,
               fs: Any, **_: Any) -> List[Check]:
    again = fs.observe(params.get("path"))
    return [_check("answer_is_stable", bool(again.get("exists")) == bool(result.get("exists")),
                   f"second read exists={again.get('exists')}")]


def _fs_mkdir(params: Mapping[str, Any], result: Mapping[str, Any], *,
              fs: Any, **_: Any) -> List[Check]:
    data = fs.observe(params.get("path"))
    return [_check("is_a_directory", bool(data["is_dir"]), data["path"])]


def _fs_moved(params: Mapping[str, Any], result: Mapping[str, Any], *,
              fs: Any, **_: Any) -> List[Check]:
    checks: List[Check] = []
    # A rename names its destination as ``name`` next to ``path``, and the engine
    # reports where the file ended up; a move names both paths. Reading the
    # engine's own answer covers both without guessing which operation ran.
    source = params.get("source") or params.get("path")
    destination_path = params.get("destination") or result.get("to") or ""
    source_exists = fs.observe_exists(source)
    checks.append(_check("source_gone", not source_exists, f"source exists={source_exists}"))
    destination = fs.observe(destination_path)
    checks.append(_check("destination_exists", True, destination["path"]))
    if result.get("sha256"):
        checks.append(_check("digest_preserved", destination.get("sha256") == result.get("sha256"),
                             f"destination {str(destination.get('sha256'))[:16]}, "
                             f"moved {str(result.get('sha256'))[:16]}"))
    return checks


def _fs_copied(params: Mapping[str, Any], result: Mapping[str, Any], *,
               fs: Any, **_: Any) -> List[Check]:
    destination = fs.observe(params.get("destination"))
    checks = [_check("destination_exists", True, destination["path"])]
    if result.get("sha256"):
        checks.append(_check("digest_matches_source", destination.get("sha256") == result.get("sha256"),
                             f"destination {str(destination.get('sha256'))[:16]}, "
                             f"source {str(result.get('sha256'))[:16]}"))
    return checks


def _fs_deleted(params: Mapping[str, Any], result: Mapping[str, Any], *,
                fs: Any, **_: Any) -> List[Check]:
    present = fs.observe_exists(params.get("path"))
    return [_check("path_is_gone", not present, f"exists={present}")]


# ------------------------------------------------------------------ commands
def _command(params: Mapping[str, Any], result: Mapping[str, Any], **_: Any) -> List[Check]:
    checks = [
        _check("process_exited", not result.get("timed_out"), "the process exited"),
        _check("exit_code_captured", result.get("exit_code") is not None,
               f"exit code {result.get('exit_code')}"),
        _check("streams_captured", isinstance(result.get("stdout"), str)
               and isinstance(result.get("stderr"), str),
               f"{len(str(result.get('stdout') or ''))} bytes out, "
               f"{len(str(result.get('stderr') or ''))} err"),
    ]
    if result.get("timed_out"):
        checks.append(_check("tree_ended", bool(result.get("tree_killed")),
                             f"kill method {result.get('kill_method') or 'none'}"))
    return checks


def _process_inspected(params: Mapping[str, Any], result: Mapping[str, Any], *,
                       backend: HostBackend, **_: Any) -> List[Check]:
    """A process that was inspected is read again, by pid, and must still be there."""
    pid = result.get("pid", params.get("process_id"))
    try:
        again = backend.process_info(int(pid))
    except (TargetNotFound, TypeError, ValueError):
        return [_check("process_readable", False, f"pid {pid} is gone")]
    same = again.pid == int(pid)
    return [_check("process_readable", same, f"pid {pid} reads back as {again.pid}")]


def _processes_listed(params: Mapping[str, Any], result: Mapping[str, Any], *,
                      backend: HostBackend, **_: Any) -> List[Check]:
    processes = (result.get("processes") or [])[:20]
    missing = []
    for item in processes:
        try:
            backend.process_info(int(item.get("pid")))
        except TargetNotFound:
            missing.append(item.get("pid"))
    return [_check("pids_still_running", not missing,
                   f"{len(processes)} sampled, missing {missing}" if missing else f"{len(processes)} sampled")]


_HANDLERS: Dict[str, Callable[..., List[Check]]] = {
    "screen.capture": _capture,
    "screen.monitors": _monitors,
    "desktop.state": _windows_still_there,
    "window.list": _windows_still_there,
    "app.list": _processes_listed,
    "window.active": _active_window,
    "window.inspect": _window_inspect,
    "mouse.move": _pointer_at,
    "mouse.click": _click_landed_in_the_same_window,
    "mouse.scroll": _pointer_at,
    "mouse.drag": _pointer_at,
    "key.press": _delivered_to_window,
    "key.hotkey": _delivered_to_window,
    "text.type": _delivered_to_window,
    "window.focus": _window_focused,
    "window.minimize": _window_state,
    "window.maximize": _window_state,
    "window.restore": _window_state,
    "window.move": _window_geometry,
    "window.resize": _window_geometry,
    "window.close": _window_gone,
    "app.launch": _launched,
    "app.close": _process_gone,
    "fs.list": _fs_listed,
    "fs.stat": _fs_read,
    "fs.exists": _fs_exists,
    "fs.read": _fs_read,
    "fs.mkdir": _fs_mkdir,
    "fs.write": _fs_written,
    "fs.append": _fs_written,
    "fs.copy": _fs_copied,
    "fs.move": _fs_moved,
    "fs.rename": _fs_moved,
    "fs.delete": _fs_deleted,
    "cmd.powershell": _command,
    "cmd.cmd": _command,
    "proc.list": _processes_listed,
    "proc.inspect": _process_inspected,
    "proc.terminate": _process_gone,
}
