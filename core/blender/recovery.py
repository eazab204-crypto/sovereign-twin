"""A failure that is kept, diagnosed, corrected and re-run.

The brief's item L asks for a reproducible failure, its diagnosis, the correction, a
re-execution and a successful verification - with the original failure evidence preserved.
That last clause is the one that matters: a run that quietly retries until something works
teaches nothing and hides the defect, so this module keeps the first attempt exactly as it came
back, including the process exit code and the tail of what it printed, and puts it in the same
record as the attempt that succeeded.
"""
from typing import Any, Dict, List, Optional

from core.blender.bridge import BlenderBridge

#: Failures this project has actually seen, and what each one means. A failure that matches
#: none of these is reported as undiagnosed rather than guessed at.
KNOWN = {
    3: {
        "cause": "the operation refused, and the response says why",
        "seen_as": ("a request that names a file which is not there fails inside Blender with "
                    "FileNotFoundError and writes that answer; the process itself exited 3"),
        "correction": "make the file the request needs, then ask again",
    },
    -6: {
        "cause": "the process was aborted",
        "seen_as": ("EEVEE Next needs a GPU or a GL context; on a headless runner it does not "
                    "fail politely, it aborts the process and writes no response"),
        "correction": "render with CYCLES on the CPU, which needs no display",
    },
}


def _evidence(result: Any) -> Dict[str, Any]:
    """The failure, kept as it came back rather than summarised into a message."""
    receipt = result.receipt or {}
    return {"status": result.status, "error": result.error,
            "implementation": result.implementation,
            "exit_code": receipt.get("exit_code"),
            "command": receipt.get("command"),
            "stderr_tail": receipt.get("stderr_tail", ""),
            "stdout_tail": receipt.get("stdout_tail", "")}


def diagnose(evidence: Dict[str, Any]) -> Dict[str, Any]:
    """What the evidence says, and what to do about it - or that it is not recognised."""
    exit_code = evidence.get("exit_code")
    known = KNOWN.get(exit_code)
    if known is None:
        return {"diagnosed": False, "exit_code": exit_code,
                "reason": ("this failure matches nothing this project has seen before; it is "
                           "reported undiagnosed rather than guessed at")}
    return {"diagnosed": True, "exit_code": exit_code, "cause": known["cause"],
            "seen_as": known["seen_as"], "correction": known["correction"]}


def run_with_recovery(bridge: BlenderBridge, operation: str, parameters: Dict[str, Any],
                      correction: Optional[Dict[str, Any]] = None,
                      prepare: Optional[Any] = None) -> Dict[str, Any]:
    """Run it; if it fails, diagnose and re-run with the correction, keeping both attempts."""
    first = bridge.run(operation, parameters)
    record: Dict[str, Any] = {"operation": operation, "parameters": parameters,
                              "attempts": [], "status": ""}
    record["attempts"].append({"attempt": 1, **_evidence(first)})
    if first.ok:
        record["status"] = "succeeded-first-time"
        record["result"] = first.result
        return record

    diagnosis = diagnose(record["attempts"][0])
    record["diagnosis"] = diagnosis
    if not diagnosis["diagnosed"] or (correction is None and prepare is None):
        record["status"] = "failed-undiagnosed" if not diagnosis["diagnosed"] else "failed"
        return record

    if prepare is not None:
        # The correction may be a change to the world rather than to the request: a missing
        # file is fixed by making the file, and the run has to be able to do that and say so.
        record["prepared"] = str(prepare() or "")
    second_parameters = dict(parameters)
    second_parameters.update(correction or {})
    second = bridge.run(operation, second_parameters)
    record["attempts"].append({"attempt": 2, **_evidence(second)})
    record["correction"] = correction
    record["corrected_parameters"] = second_parameters
    if second.ok:
        record["status"] = "recovered"
        record["result"] = second.result
    else:
        record["status"] = "failed-after-correction"
    return record
