"""Print every skipped test with its exact reason, one line each.

The suite skips what this machine cannot do - a real browser, Blender, Unity - and
a summary count hides which is which. CI runs this so the list is on the record.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from skip_registry import check  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    sys.path.insert(0, str(ROOT))
    loader = unittest.TestLoader()
    suite = loader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
    result = unittest.TextTestRunner(stream=open("/dev/null", "w"), verbosity=0).run(suite)
    print(f"skipped: {len(result.skipped)}")
    for test, reason in result.skipped:
        print(f"SKIP {test.id()} :: {reason}")
    for test, trace in result.failures:
        print(f"FAIL {test.id()} :: {trace.strip().splitlines()[-1][:200]}")
    for test, trace in result.errors:
        print(f"ERROR {test.id()} :: {trace.strip().splitlines()[-1][:200]}")
    print(f"failures: {len(result.failures)} errors: {len(result.errors)}")

    # A skip is honest only if it is expected: an unregistered one means a test quietly
    # stopped running somewhere nobody agreed to.
    unregistered = check(result.skipped)
    for line in unregistered:
        print(f"UNREGISTERED {line}")
    if unregistered:
        print(f"unregistered skips: {len(unregistered)}")

    return 1 if (result.failures or result.errors or unregistered) else 0


if __name__ == "__main__":
    raise SystemExit(main())
