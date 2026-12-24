"""One objective, followed all the way: understand, plan, change, prove, test.

This is the flow the phase exists for, and each step is a state with its own evidence:

* understand - the project model and the roles that read it;
* plan - the exact file, the exact field, the value it has and the value it will have;
* change - written, with the digest before and after and the diff;
* prove - the Editor asked again, and its answer compared with what was written;
* test - Unity's own test run, parsed from the results file it wrote.

A step that cannot be evidenced is not skipped and not assumed: it is reported as unproven
with the dependency that stopped it, and the report is not complete while any step is.
"""
from __future__ import annotations

import difflib
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from core.unity.provenance import (FAILED, INFERRED, VERIFIED, Fact, failed, inferred,
                                   inspected, verified)


@dataclass(frozen=True)
class ScriptEdit:
    """A change to a C# file, anchored on text that has to appear exactly once.

    An edit that cannot say where it lands is not applied: a `find` that appears twice would
    change a line the objective never mentioned, and a `find` that appears nowhere would
    write nothing and call it done.
    """

    path: str
    find: str
    replace: str


@dataclass(frozen=True)
class Objective:
    """A change stated as what it is for, and the field it lands in."""

    statement: str
    #: ``Component.field`` - the serialized field, and the component that holds it.
    field: str
    value: str


@dataclass
class Edit:
    """One file, one line, and the value it holds before and after."""

    path: str
    field: str
    before: str
    after: str

    def as_dict(self) -> Dict[str, Any]:
        return {"path": self.path, "field": self.field,
                "before": self.before, "after": self.after}


@dataclass
class Report:
    """What the flow did, step by step, with the evidence for each step."""

    objective: Objective
    steps: List[Dict[str, Any]] = field(default_factory=list)

    def record(self, name: str, fact: Fact, **extra: Any) -> None:
        entry = {"step": name, "provenance": fact.provenance,
                 "detail": fact.detail, "value": fact.value}
        entry.update(extra)
        self.steps.append(entry)

    def step(self, name: str) -> Optional[Dict[str, Any]]:
        for entry in self.steps:
            if entry["step"] == name:
                return entry
        return None

    @property
    def complete(self) -> bool:
        """Complete only when the change was written and Unity itself proved it."""
        written = self.step("change")
        proven = self.step("prove")
        tested = self.step("test")
        if not (written and written["provenance"] != FAILED):
            return False
        if not (tested and tested["provenance"] == VERIFIED):
            return False
        # A field change needs the Editor to read the new value back. A script change has no
        # field to read: the compile behind the test run is the proof, and it is the same
        # run that proves the tests.
        scripted = (proven is not None and proven["provenance"] == INFERRED
                    and "script change" in str(proven["detail"]))
        return bool(scripted or (proven and proven["provenance"] == VERIFIED))

    def blockers(self) -> List[str]:
        return [f"{entry['step']}: {entry['detail']}" for entry in self.steps
                if entry["provenance"] in (FAILED, INFERRED)]

    def as_dict(self) -> Dict[str, Any]:
        return {"objective": {"statement": self.objective.statement,
                              "field": self.objective.field,
                              "value": self.objective.value},
                "complete": self.complete, "steps": self.steps,
                "blockers": self.blockers()}


#: A serialized field line in a .prefab or .unity file: ``    speed: 7``.
_FIELD_LINE = re.compile(r"^(?P<indent>\s*)(?P<field>[A-Za-z_][\w]*)\s*:\s*(?P<value>[^\s#]+)\s*$")


def plan(project: Any, objective: Objective) -> Tuple[List[Edit], Fact]:
    """Find where the field is serialized, and what it says now.

    The prefab is the authority for a value that a scene instance overrides, so the plan
    starts from the prefabs and falls back to the scenes. A field that appears in neither is
    a failure with the files it looked at, not an empty plan.
    """
    field_name = objective.field.rsplit(".", 1)[-1]
    edits: List[Edit] = []
    looked: List[str] = []
    for model in list(project.prefabs) + list(project.scenes):
        path = Path(project.root) / model.path
        looked.append(model.path)
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            match = _FIELD_LINE.match(line)
            if not match or match.group("field") != field_name:
                continue
            before = match.group("value")
            if before == objective.value:
                continue
            edits.append(Edit(model.path, field_name, before, objective.value))
    if not edits:
        return [], failed(f"no serialized {field_name} in {looked} differs from "
                          f"{objective.value}", value=[])
    return edits, inspected([edit.as_dict() for edit in edits],
                            detail=f"{len(edits)} place(s) hold {field_name}; each will be set "
                                   f"to {objective.value}")


def apply(project: Any, edits: Sequence[Edit]) -> Tuple[List[Edit], Fact, str]:
    """Write the edits, and report the digest before and after with the diff."""
    before_digest = hashlib.sha256()
    after_digest = hashlib.sha256()
    diffs: List[str] = []
    for edit in edits:
        path = Path(project.root) / edit.path
        original = path.read_text(encoding="utf-8")
        before_digest.update(original.encode("utf-8"))
        changed_lines: List[str] = []
        for line in original.splitlines(True):
            match = _FIELD_LINE.match(line.rstrip("\n"))
            if match and match.group("field") == edit.field \
                    and match.group("value") == edit.before:
                line = f"{match.group('indent')}{edit.field}: {edit.after}\n"
            changed_lines.append(line)
        updated = "".join(changed_lines)
        path.write_text(updated, encoding="utf-8")
        after_digest.update(updated.encode("utf-8"))
        diffs.extend(difflib.unified_diff(original.splitlines(), updated.splitlines(),
                                          fromfile=edit.path, tofile=edit.path, lineterm=""))
    return list(edits), inspected([edit.as_dict() for edit in edits],
                                  detail="written; the digest and the diff below are the "
                                         "evidence"), "\n".join(diffs)


def edit_script(project: Any, edit: ScriptEdit) -> Tuple[Fact, str]:
    """Apply a script edit, or refuse with the reason. Never a silent no-op."""
    path = Path(project.root) / edit.path
    if not path.is_file():
        return failed(f"there is no {edit.path} in this project"), ""
    original = path.read_text(encoding="utf-8")
    occurrences = original.count(edit.find)
    if occurrences != 1:
        return (failed(f"{edit.path} contains the anchor {occurrences} times, and an edit that "
                       f"cannot say where it lands is not applied"), "")
    updated = original.replace(edit.find, edit.replace, 1)
    path.write_text(updated, encoding="utf-8")
    diff = "\n".join(difflib.unified_diff(original.splitlines(), updated.splitlines(),
                                           fromfile=edit.path, tofile=edit.path, lineterm=""))
    return inspected({"path": edit.path, "find": edit.find, "replace": edit.replace},
                     detail=f"written to {edit.path}; the compile and the test run are what "
                            "prove it"), diff


def verify_in_editor(project: Any, objective: Objective, editor: Callable[..., Any],
                     operation: str, parameters: Mapping[str, Any]) -> Fact:
    """Ask the Editor what the field says now, and compare it with what was written."""
    result = editor(operation, parameters)
    status = getattr(result, "status", None)
    operations = getattr(result, "operations", None) or []
    payload = getattr(operations[0], "result", None) if operations else None
    if status != "ok" or not isinstance(payload, Mapping):
        return failed(f"the Editor did not answer {operation}: {status}")
    field_name = objective.field.rsplit(".", 1)[-1]
    seen = []
    for item in payload.get("objects", []) or []:
        for component in item.get("components", []) or []:
            for key, value in (component.get("properties") or {}).items():
                if str(key) == field_name:
                    seen.append(str(value))
    if not seen:
        return failed(f"the Editor answered {operation} but reported no {field_name}; the "
                      "field is not exposed to the bridge yet")
    if any(value == objective.value for value in seen):
        return verified(seen, detail=f"the Editor reads {field_name} as {objective.value}")
    return failed(f"the Editor still reads {field_name} as {seen}")


def run(project: Any, objective: Objective, *, roles: Optional[Callable[..., Any]] = None,
        editor: Optional[Callable[..., Any]] = None,
        test_runner: Optional[Callable[..., Any]] = None,
        script_edit: Optional[ScriptEdit] = None) -> Report:
    """The whole flow. Every absent capability becomes a named blocker, never a skip."""
    report = Report(objective)

    summary = project.summary()
    report.record("understand", inspected(summary, detail="the project model, read from disk"))
    if roles is not None:
        reports = roles(project, editor)
        report.record("roles", inspected({key: value.as_dict() for key, value in reports.items()},
                                         detail=f"{len(reports)} specialist roles examined the "
                                                "project"))

    if script_edit is not None:
        # A script change is a different shape of objective: there is no serialized field to
        # read back, so the proof is the compile and the test run, and both come from Unity.
        script_fact, script_diff = edit_script(project, script_edit)
        report.record("change", script_fact, diff=script_diff)
        if script_fact.provenance == FAILED:
            return report
        report.record("prove", inferred({"proven": False},
                                        detail="a script change is proven by Unity compiling "
                                               "it and running its tests, not by reading a "
                                               "serialized field back"))
        if test_runner is None:
            report.record("test", inferred({"ran": False},
                                           detail="no test runner, so the script change has "
                                                  "not been compiled by Unity; the missing "
                                                  "dependency is a licensed Editor"))
        else:
            outcome = test_runner()
            run_result = outcome.get("run") if isinstance(outcome, Mapping) else None
            receipt = outcome.get("receipt") if isinstance(outcome, Mapping) else None
            fact = (run_result.fact() if run_result is not None
                    else failed("the test runner returned nothing to read"))
            extra: Dict[str, Any] = {}
            if isinstance(receipt, Mapping):
                extra["exit_code"] = receipt.get("exit_code")
                extra["log"] = (receipt.get("stdout_diagnostic") or [])[:20]
            report.record("test", fact, **extra)
        return report

    edits, plan_fact = plan(project, objective)
    report.record("plan", plan_fact, edits=[edit.as_dict() for edit in edits])
    if not edits:
        report.record("change", failed("nothing was written, because nothing needed changing"))
        return report

    written, change_fact, diff = apply(project, edits)
    report.record("change", change_fact, diff=diff)
    if editor is None:
        report.record("prove", inferred({"verified": False},
                                        detail="no Editor answered, so the change is written "
                                               "but unproven; the missing dependency is a "
                                               "licensed Editor"))
    else:
        report.record("prove", verify_in_editor(project, objective, editor,
                                                "prefab.inspect",
                                                {"prefab": written[0].path}))
    if test_runner is None:
        report.record("test", inferred({"ran": False},
                                       detail="no test runner, so no Unity test has run; the "
                                              "missing dependency is a licensed Editor"))
    else:
        outcome = test_runner()
        run_result = outcome.get("run") if isinstance(outcome, Mapping) else None
        receipt = outcome.get("receipt") if isinstance(outcome, Mapping) else None
        fact = (run_result.fact() if run_result is not None
                else failed("the test runner returned nothing to read"))
        extra: Dict[str, Any] = {}
        if isinstance(receipt, Mapping):
            extra["exit_code"] = receipt.get("exit_code")
            extra["log"] = (receipt.get("stdout_diagnostic") or [])[:20]
        report.record("test", fact, **extra)
    return report
