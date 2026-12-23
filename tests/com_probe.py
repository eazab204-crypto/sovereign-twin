"""The COM sequence that aborted the Windows suite, run in a child interpreter.

Why a separate process: the abort this reproduces is an access violation inside a COM
call, which kills the interpreter without a Python traceback, so an in-process test
cannot report it - it can only vanish. The parent process runs this module and reads the
exit code: 0 means the sequence finished, anything else means it did not, and the printed
lines say how far it got.

    python -m tests.com_probe

The sequence is the one in
`TestRealComApartment.test_repeated_access_reuses_one_object_and_leaves_the_apartment_alone`:
an automation object created on the main thread, then `_automation()` called on a worker
thread that has no apartment of its own, three times, then the apartment type read on
both threads.

One thing this does **not** do, and it is the thing that aborted the suite: it never
hands an apartment-bound object from one thread to another. The old test returned the
three objects to the caller, the worker ended and uninitialised its apartment, and the
surviving references were then released on a thread with no apartment - an access
violation with no traceback. Only identities cross threads here.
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
