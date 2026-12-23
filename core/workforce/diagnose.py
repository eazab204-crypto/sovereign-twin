"""Reading a failure down to the file and the line, before anything is changed.

A failing run prints a traceback. That traceback is the only thing in the run that
says where the defect is, and a repair that does not read it is a guess with a
confident voice. This module turns the text into the few facts a correction needs:

* which test failed, by module, class and method;
* the innermost frame that belongs to *this project* - the file, the line, and the
  source line as it is on disk now, read fresh rather than trusted from the log;
* the assertion's own words, split into what was expected and what was found, when
  the failure is an assertion.

It refuses rather than guesses. A traceback with no frame inside the project is not
this project's defect, and says so. A run that was killed has no traceback at all,
and that is a different answer from "the tests passed". Both are reported as what
they are.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.workforce.project import Project, ProjectError

#: "  File "/tmp/x/calc.py", line 6, in add" - the frame header unittest prints.
_FRAME = re.compile(r'^\s*File "(?P<path>[^"]+)", line (?P<line>\d+)(?:, in (?P<name>.+))?$')

#: "FAIL: test_adds (tests.check_calc.TestCalculator)" - how unittest names the test.
_FAILURE = re.compile(r"^(?:FAIL|ERROR):\s+(?P<method>\w+)\s+\((?P<where>[^)]+)\)")

#: The name a failing line calls, e.g. "add" in "self.assertEqual(add(2, 3), 5)".
_CALLED = re.compile(r"(?<![\w.])([A-Za-z_]\w*)\s*\(")

#: A file that holds tests, rather than the code under test.
_TEST_PATH = re.compile(r"(^|/)(tests?|testing)/|(^|/)test_[^/]*\.py$|(^|/)check_[^/]*\.py$")

#: "AssertionError: 6 != 5" and "AssertionError: -1 != 5 : the message".
_ASSERTION = re.compile(r"^(?P<kind>\w*(?:Error|Exception)):\s*(?P<detail>.*)$")


@dataclass(frozen=True)
class Diagnosis:
    """What a failure says about where the defect is, and nothing beyond it."""

    failed_test: str = ""
    file: str = ""
    line: int = 0
    source_line: str = ""
    error_kind: str = ""
    message: str = ""
    expected: str = ""
    actual: str = ""
    symbol: str = ""
    definition_file: str = ""
    definition_line: int = 0
    reason: str = ""

    @property
    def located(self) -> bool:
        return bool(self.file) and self.line > 0

    def as_dict(self) -> Dict[str, Any]:
        return {"failed_test": self.failed_test, "file": self.file, "line": self.line,
                "source_line": self.source_line, "error_kind": self.error_kind,
                "message": self.message, "expected": self.expected, "actual": self.actual,
                "symbol": self.symbol, "definition_file": self.definition_file,
                "definition_line": self.definition_line,
                "reason": self.reason, "located": self.located}

    @property
    def blame_file(self) -> str:
        """The file a correction belongs in: the definition when one was found.

        An assertion fails in the test, and the test is rarely what is wrong. The
        file to change is the one that defines the name the failing line called, and
        that is resolved through the project's own syntax tree rather than guessed
        from the test's name.
        """
        return self.definition_file or self.file

    def summary(self) -> str:
        """One line a report can print without inventing anything."""
        if not self.located:
            return self.reason or "the failure did not point at a file in this project"
        where = f"{self.file}:{self.line}"
        if self.source_line:
            where += f"  {self.source_line.strip()}"
        return f"{where}  ({self.failed_test or 'the failing test'}: {self.message or 'no message'})"


def _split_assertion(detail: str) -> Tuple[str, str]:
    """The two values an assertion compared, when it printed two.

    unittest writes "6 != 5" for assertEqual, "assertEqual: 6 != 5" in some paths,
    and a bare message otherwise. When there are not exactly two sides, both are
    empty: half a comparison is worse than none, because a repair that reads one
    side will "fix" the wrong operand.
    """
    text = detail.split(" : ")[0].strip()
    for separator in (" != ", " == "):
        if separator in text:
            left, right = text.split(separator, 1)
            # unittest prints "first != second" for assertEqual(first, second), so the
            # LEFT side is what the code produced and the RIGHT side is what the test
            # expected. Reading them the other way round makes every correction wrong
            # in the one way that still compiles.
            return right.strip(), left.strip()
    return "", ""


def _called_names(source_line: str) -> List[str]:
    """The names a line calls, in the order they appear, without the assertion itself."""
    names: List[str] = []
    for match in _CALLED.finditer(source_line or ""):
        name = match.group(1)
        if name in ("self", "assertEqual", "assertTrue", "assertFalse", "assertIn",
                    "assertIsNone", "assertRaises", "print", "len", "str", "int", "float"):
            continue
        if name not in names:
            names.append(name)
    return names


def diagnose(output: str, project: Project, *, code_map: Any = None,
             max_bytes: int = 200_000) -> Diagnosis:
    """Read a run's output and say where the defect is, or why it cannot say."""
    text = str(output or "")[: int(max_bytes)]
    if not text.strip():
        return Diagnosis(reason="the run printed nothing, so there is no traceback to read")
    if "Traceback (most recent call last)" not in text:
        killed = "killed after" in text or "killed by signal" in text
        return Diagnosis(reason=("the run was killed, so there is no traceback; the failure is "
                                 "the kill, not a line of code") if killed else
                         "the run printed no traceback, so no line of code can be blamed")

    # The last traceback in the output is the failure being reported: unittest
    # prints the test's frame first and the failing call second, and the second is
    # the one with the defect in it.
    blocks = text.split("Traceback (most recent call last)")
    tail = blocks[-1]

    frames: List[Tuple[str, int, str]] = []
    for line in tail.splitlines():
        found = _FRAME.match(line)
        if found:
            frames.append((found.group("path"), int(found.group("line")),
                           (found.group("name") or "").strip()))
    if not frames:
        return Diagnosis(reason="the traceback names no file, so there is no line to read")

    inside: List[Tuple[str, int, str]] = []
    for path, line, name in frames:
        try:
            relative = project.relative(path)
        except (ValueError, ProjectError):
            continue
        inside.append((relative, line, name))
    if not inside:
        return Diagnosis(
            reason="every frame in the traceback is outside the project, so this is not the "
                   "project's defect")

    # The innermost frame that is not a test file is the code under test. When the
    # only frames are in tests - which is what an assertion failure looks like - the
    # assertion's own line is the last thing that can be read, and the name it calls
    # is what points at the defect.
    blamed = [item for item in inside if not _TEST_PATH.search(item[0])]
    relative, line, name = (blamed or inside)[-1]
    source_line = ""
    try:
        lines = project.read_text(relative).splitlines()
        if 0 < line <= len(lines):
            source_line = lines[line - 1]
    except ProjectError:
        source_line = ""

    failed_test = ""
    for line_text in text.splitlines():
        match = _FAILURE.match(line_text.strip())
        if match:
            # Python 3.10 prints "FAIL: test_adds (tests.test_calc.TestAdd)" and 3.11
            # prints "FAIL: test_adds (tests.test_calc.TestAdd.test_adds)". Both are
            # the same test, so the method is only appended when it is not already
            # there - appending it twice named a test that does not exist.
            where = match.group("where")
            method = match.group("method")
            failed_test = where if (where == method or where.endswith(f".{method}")) \
                else f"{where}.{method}"
    error_kind, message, expected, actual = "", "", "", ""
    for line_text in reversed(tail.splitlines()):
        match = _ASSERTION.match(line_text.strip())
        if match:
            error_kind = match.group("kind")
            message = match.group("detail").strip()
            expected, actual = _split_assertion(message)
            break

    symbol, definition_file, definition_line = "", "", 0
    if code_map is not None and source_line:
        for candidate in _called_names(source_line):
            found = code_map.define(candidate)
            if found:
                symbol = candidate
                definition_file = found[0].module
                definition_line = int(found[0].line)
                break
    return Diagnosis(failed_test=failed_test, file=relative, line=line,
                     source_line=source_line, error_kind=error_kind, message=message,
                     expected=expected, actual=actual, symbol=symbol,
                     definition_file=definition_file, definition_line=definition_line)


def diagnose_run(run: Any, project: Project, *, code_map: Any = None) -> Diagnosis:
    """Diagnose a finished run from its own record, without re-running anything."""
    if not isinstance(run, dict):
        return Diagnosis(reason=f"there is no run to read, only {type(run).__name__}")
    if run.get("timed_out"):
        return Diagnosis(reason="the run was killed by its timeout, so there is no traceback")
    output = f"{run.get('stdout', '')}\n{run.get('stderr', '')}"
    return diagnose(output, project, code_map=code_map)
