"""Which import puts this thread into a COM apartment, and which one.

A test that finds the main thread already in an apartment needs to know who put it
there. Guessing at Python, ``comtypes`` or the test runner is how a real finding gets
filed as an environment quirk, so this module does the experiment instead: it starts a
fresh process, asks ``CoGetApartmentType`` before anything is imported, and asks again
after each import that could plausibly initialise COM. The first change is the answer.

``CoGetApartmentType`` reports what is already true and initialises nothing, so asking
does not disturb what is being measured.

    python -m tests.diagnose_com_apartment

It prints one line per stage and exits 0 whatever it finds: it is evidence, not a
check. It runs on the Windows CI job, where there is no interactive desktop, because
an apartment is created without one.
"""

from __future__ import annotations

import ctypes
import importlib
import sys

STAGES = (
    ("startup", None),
    ("comtypes", "comtypes"),
    ("comtypes.client", "comtypes.client"),
    ("core.host.uia", "core.host.uia"),
    ("tests.test_phase1_uia_windows", "tests.test_phase1_uia_windows"),
)

NAMES = {0: "sta", 1: "mta", 2: "none", 3: "main-sta"}


def apartment() -> str:
    """This thread's apartment, from ole32, without initialising anything."""
    if sys.platform != "win32":
        return "not Windows"
    try:
        kind = ctypes.c_int(0)
        quality = ctypes.c_int(0)
        code = int(ctypes.WinDLL("ole32", use_last_error=True).CoGetApartmentType(
            ctypes.byref(kind), ctypes.byref(quality)))
    except Exception as exc:  # noqa: BLE001 - a diagnostic reports, never raises
        return f"unknown ({type(exc).__name__}: {exc})"
    if code != 0:
        return f"none (CoGetApartmentType 0x{code & 0xFFFFFFFF:08X})"
    return NAMES.get(int(kind.value), f"type {int(kind.value)}")


def main() -> int:
    print(f"python {sys.version.split()[0]} on {sys.platform}")
    print(f"sys.coinit_flags {getattr(sys, 'coinit_flags', 'absent')!r}")
    previous = apartment()
    print(f"stage startup: {previous}")
    for label, module in STAGES[1:]:
        try:
            importlib.import_module(module)
        except Exception as exc:  # noqa: BLE001 - an import that fails is a fact
            print(f"stage {label}: could not be imported ({type(exc).__name__}: {exc})")
            continue
        now = apartment()
        changed = " <-- this import changed it" if now != previous else ""
        print(f"stage {label}: {now}{changed}")
        previous = now
    try:
        import comtypes  # noqa: F401

        print(f"comtypes version {getattr(comtypes, '__version__', 'unknown')}")
    except Exception:  # noqa: BLE001
        print("comtypes version: not installed")
    print(f"final: {apartment()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
