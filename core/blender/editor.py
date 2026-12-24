"""Driving a real Blender Editor session, on a virtual display.

Background mode is what the rest of this package uses, and it cannot answer an interactive
question: there is no window, no screen, no 3D view. This module starts Blender **as the
application** under `xvfb-run`, hands it a request, reads the answer it writes, and reports the
same way the background bridge does - with one extra field that says which mode answered.

It refuses rather than pretends: no `xvfb-run`, no display, or a Blender that exits without
writing a response is a named failure, never an empty success.
"""
import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.blender.bridge import BlenderUnavailable, find_blender

IN_EDITOR = Path(__file__).resolve().parent / "ineditor.py"

#: What the Editor answers. Kept in step with `ineditor.OPERATIONS`.
OPERATIONS = {
    "editor.inspect": "the window, screen, areas and the open file",
    "editor.open": "open a .blend into the running Editor",
    "editor.view_operator": "run an operator that needs a 3D view",
    "editor.switch_workspace": "switch the workspace, which needs a UI",
    "editor.save": "save the file from the Editor",
    "editor.quit": "quit the application",
}


@dataclass
class EditorResult:
    status: str
    implementation: str
    blender_version: str = ""
    result: Dict[str, Any] = field(default_factory=dict)
    error: str = ""
    receipt: Dict[str, Any] = field(default_factory=dict)
    steps: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    @property
    def provenance(self) -> str:
        if self.ok and self.implementation == "blender-editor":
            return "verified-through-blender-editor"
        return "failed-to-inspect"


def xvfb() -> str:
    """The virtual display launcher, or a refusal that says what is missing."""
    found = shutil.which("xvfb-run")
    if not found:
        raise BlenderUnavailable(
            "xvfb-run is not installed, so a Blender Editor session cannot be started here; "
            "install xvfb (Debian/Ubuntu: xvfb) or run on a machine with a display")
    return found


class EditorBridge:
    """One Editor session per request: it starts, answers, and quits."""

    def __init__(self, executable: str = "", timeout_s: float = 300.0) -> None:
        self.executable = executable
        self.timeout_s = timeout_s
        #: The last session's stderr, so a caller can tell "no GL here" from "the code broke".
        self.last_stderr = ""

    def command(self, request_path: Path, response_path: Path) -> List[str]:
        blender = find_blender(self.executable)
        return [xvfb(), "-a", blender, "--factory-startup",
                "--python", str(IN_EDITOR), "--", str(request_path), str(response_path)]

    def run_many(self, steps: List[Any], quit_when_done: bool = True) -> EditorResult:
        operations = [{"operation": name, "parameters": dict(parameters or {})}
                      for name, parameters in steps]
        with tempfile.TemporaryDirectory() as directory:
            request_path = Path(directory) / "request.json"
            response_path = Path(directory) / "response.json"
            request_path.write_text(json.dumps({"operations": operations,
                                                "quit": quit_when_done}, indent=2),
                                    encoding="utf-8")
            command = self.command(request_path, response_path)
            try:
                completed = subprocess.run(command, capture_output=True, text=True,
                                           timeout=self.timeout_s)
            except subprocess.TimeoutExpired:
                return EditorResult(status="failed", implementation="blender-editor",
                                    error="the Editor did not answer within %ss"
                                          % (self.timeout_s,),
                                    receipt={"command": command, "timeout": True})
            receipt = {"command": command, "exit_code": completed.returncode,
                       "stdout_tail": completed.stdout[-2000:],
                       "stderr_tail": completed.stderr[-2000:]}
            self.last_stderr = completed.stderr[-2000:]
            if not response_path.is_file():
                return EditorResult(
                    status="failed", implementation="blender-editor",
                    error=("the Editor wrote no response file; it ended with %s"
                           % (completed.returncode,)), receipt=receipt)
            payload = json.loads(response_path.read_text(encoding="utf-8"))
            return EditorResult(status=str(payload.get("status", "")),
                                implementation=str(payload.get("implementation", "")),
                                blender_version=str(payload.get("blender_version", "")),
                                result=dict(payload.get("result") or {}),
                                error=str(payload.get("error") or ""),
                                receipt=receipt,
                                steps=[dict(step) for step in payload.get("operations") or []])

    def run(self, operation: str, parameters: Optional[Dict[str, Any]] = None) -> EditorResult:
        return self.run_many([(operation, parameters or {})])
