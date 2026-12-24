"""Running the project's Unity tests and reading what they said.

The bridge cannot answer this one, and the reason is in the bridge's own refusal: a batch
run whose scripts do not compile cannot reach an `-executeMethod` at all, so asking a method
inside the Editor whether the project compiles is circular. Unity's `-runTests` is the
supported way round it: the Editor compiles, runs the platform's tests, and writes a results
file, and the exit code and that file are the evidence.

The parsing is here rather than in the caller because the results file is the claim: a run
counted as passed only when the file says so, and a file that does not parse is a failure
with the text it could not read, not a zero.
"""
from __future__ import annotations

import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from core.unity.provenance import Fact, failed, verified


@dataclass(frozen=True)
class TestRun:
    """What a Unity test run produced, as the results file describes it."""

    total: int
    passed: int
    failed: int
    skipped: int
    duration_s: float
    cases: tuple = ()
    #: Why the run is not a pass, when it is not one.
    reason: str = ""

    @property
    def ok(self) -> bool:
        return self.total > 0 and self.failed == 0 and not self.reason

    def as_dict(self) -> Dict[str, Any]:
        return {"total": self.total, "passed": self.passed, "failed": self.failed,
                "skipped": self.skipped, "duration_s": self.duration_s,
                "ok": self.ok, "reason": self.reason,
                "cases": [dict(case) for case in self.cases]}

    def fact(self, detail: str = "") -> Fact:
        if self.ok:
            return verified(self.as_dict(),
                            detail=detail or f"{self.passed} of {self.total} passed")
        return failed(self.reason or "the run did not pass", value=self.as_dict())


def parse_results(xml_text: str) -> TestRun:
    """Read Unity's results XML, or say what was wrong with it."""
    text = (xml_text or "").strip()
    if not text:
        return TestRun(0, 0, 0, 0, 0.0, reason="the run wrote no results file")
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError as exc:
        return TestRun(0, 0, 0, 0, 0.0,
                       reason=f"the results file does not parse: {exc}")
    # Unity writes <test-run ...> at the root; a nested run keeps the same attribute names.
    run = root if root.tag == "test-run" else root.find(".//test-run")
    if run is None:
        return TestRun(0, 0, 0, 0, 0.0,
                       reason="the results file has no test-run element")

    def number(name: str) -> int:
        try:
            return int(run.get(name, "0"))
        except (TypeError, ValueError):
            return 0

    cases: List[Dict[str, str]] = []
    for case in run.iter("test-case"):
        cases.append({"name": case.get("name", ""), "result": case.get("result", ""),
                      "duration": case.get("duration", "")})
    try:
        duration = float(run.get("duration", "0") or 0)
    except (TypeError, ValueError):
        duration = 0.0
    total = number("total")
    failed_count = number("failed")
    reason = ""
    if total == 0:
        reason = "the results file records no tests, so nothing was proven"
    elif failed_count:
        names = [case["name"] for case in cases if case["result"] == "Failed"]
        reason = f"{failed_count} test(s) failed: {', '.join(names[:5])}"
    return TestRun(total, number("passed"), failed_count, number("skipped"), duration,
                   tuple(cases), reason)
