"""A child-process run of the COM sequence, up to but not including the crossing.

What this is: an automation object created on the main thread, then `_automation()`
called three times on a worker thread that has no apartment of its own, then the
apartment type read on both threads - the same steps as
`TestRealComApartment.test_repeated_access_reuses_one_object_and_leaves_the_apartment_alone`,
in their own interpreter, one flushed line per step, exit 0 only if they all finish.

What this is not: a reproduction of the abort. The abort needed one more step - the
worker's objects being carried back to the main thread and released there after the
worker's apartment had been given back - and that step kills the process, so it cannot be
asserted by a test that must stay green. Nothing here claims to have caught it; the
evidence for the abort is the Windows log of run 145, and the guard is that the objects
no longer cross a thread at all.

Why a child process at all: if this sequence ever aborts again, the parent sees a
non-zero exit with the last line reached, instead of a test that vanishes without a
traceback.

    python -m tests.com_probe
"""

from __future__ import annotations

import os
import sys
import threading


def main() -> int:
    print(f"probe: python {sys.version.split()[0]} on {sys.platform}", flush=True)
    if os.name != "nt":
        print("probe: not Windows, nothing to reproduce here", flush=True)
        return 2

    from core.host import uia

    print(f"probe: main apartment before {uia._apartment_type()[0]}", flush=True)
    first = uia._automation()
    print(f"probe: main thread created the object; apartment now "
          f"{uia._apartment_type()[0]}", flush=True)

    seen: dict = {}

    def run() -> None:
        try:
            seen["ids"] = [id(uia._automation()) for _ in range(3)]
            seen["kind"] = uia._apartment_type()[0]
        except BaseException as exc:  # noqa: BLE001 - the reason is the result
            seen["error"] = f"{type(exc).__name__}: {exc}"

    thread = threading.Thread(target=run, name="probe-worker")
    thread.start()
    thread.join(60)
    if thread.is_alive():
        print("probe: the worker never finished", flush=True)
        return 3
    if "error" in seen:
        print(f"probe: the worker raised {seen['error']}", flush=True)
        return 4
    print(f"probe: worker ids {seen['ids']}, apartment {seen['kind']}", flush=True)
    shared = "the same" if seen["ids"][0] == id(first) else "a different"
    print(f"probe: the main thread's object is {shared} object from the worker's",
          flush=True)
    print("PROBE OK", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
