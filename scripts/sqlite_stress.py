#!/usr/bin/env python3
"""Concurrency stress test for the SQLite memory store.

Twenty threads hammer the same database at the same time: writes to the profile,
error records, transcript appends and reads of all three, each thread on its own
connection so the contention is real rather than serialised behind one handle.

    python scripts/sqlite_stress.py
    python scripts/sqlite_stress.py --threads 20 --iterations 50 --db /tmp/stress.db

Exit codes: 0 when every thread finished cleanly, 1 on any failure (a
"database is locked" is exactly the failure this exists to catch).
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.memory_engine import MemoryEngine  # noqa: E402


def worker(
    index: int,
    db_path: str,
    iterations: int,
    errors: List[Dict[str, Any]],
    lock: threading.Lock,
) -> int:
    """One thread's worth of work: its own connection, mixed reads and writes."""
    operations = 0
    try:
        memory = MemoryEngine(db_path)
    except Exception as exc:  # noqa: BLE001 - a thread that cannot connect is a failure
        with lock:
            errors.append({"thread": index, "stage": "connect", "error": f"{type(exc).__name__}: {exc}"})
        return 0
    try:
        for step in range(iterations):
            try:
                memory.set_fact(f"stress_thread_{index}_step_{step}", {"thread": index, "step": step})
                memory.get_fact(f"stress_thread_{index}_step_{step}")
                memory.add_message(f"stress_{index}", "user", f"thread {index} step {step}")
                memory.add_message(f"stress_{index}", "assistant", f"ack {step}")
                error_id = memory.record_error(
                    task=f"stress {index}", code="print(1)", stderr=f"failure {step}"
                )
                memory.attach_fix(error_id, "retry with a guard")
                memory.find_past_fixes(f"stress {index}", limit=3)
                memory.get_recent_messages(f"stress_{index}", limit=10)
                memory.stats()
                memory.all_facts()
                operations += 9
            except Exception as exc:  # noqa: BLE001 - record and keep going
                with lock:
                    errors.append(
                        {
                            "thread": index,
                            "stage": f"step {step}",
                            "error": f"{type(exc).__name__}: {exc}",
                        }
                    )
    finally:
        memory.close()
    return operations


def run(threads: int, iterations: int, db_path: Path) -> Dict[str, Any]:
    errors: List[Dict[str, Any]] = []
    lock = threading.Lock()
    results: List[int] = []
    started = time.monotonic()

    def target(index: int) -> None:
        results.append(worker(index, str(db_path), iterations, errors, lock))

    pool = [threading.Thread(target=target, args=(index,), daemon=True) for index in range(threads)]
    for thread in pool:
        thread.start()
    for thread in pool:
        thread.join(timeout=120)
    alive = [thread for thread in pool if thread.is_alive()]

    memory = MemoryEngine(db_path)
    facts = memory.all_facts()
    stats = memory.stats()
    memory.close()

    locked = [error for error in errors if "database is locked" in error["error"].lower()]
    return {
        "threads": threads,
        "iterations": iterations,
        "operations": sum(results),
        "errors": errors,
        "locked_errors": len(locked),
        "threads_still_running": len(alive),
        "facts_stored": sum(1 for key in facts if key.startswith("stress_thread_")),
        "transcript_rows": stats.get("conversation_turns", 0),
        "error_rows": stats.get("episodic_errors", 0),
        "seconds": round(time.monotonic() - started, 2),
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--threads", type=int, default=20)
    parser.add_argument("--iterations", type=int, default=25)
    parser.add_argument("--db", help="Database path (default: a temporary file).")
    parser.add_argument("--keep", action="store_true", help="Keep the temporary database.")
    args = parser.parse_args(argv)

    temporary = None
    if args.db:
        db_path = Path(args.db)
    else:
        temporary = tempfile.mkdtemp()
        db_path = Path(temporary) / "stress.db"

    print(f"sqlite stress: {args.threads} threads x {args.iterations} iterations -> {db_path}")
    report = run(args.threads, args.iterations, db_path)
    print(f"  operations        {report['operations']}")
    print(f"  facts stored      {report['facts_stored']}")
    print(f"  transcript rows   {report['transcript_rows']}")
    print(f"  error rows        {report['error_rows']}")
    print(f"  seconds           {report['seconds']}")
    print(f"  database locked   {report['locked_errors']}")
    print(f"  errors            {len(report['errors'])}")
    for error in report["errors"][:10]:
        print(f"    thread {error['thread']} at {error['stage']}: {error['error']}")
    if report["threads_still_running"]:
        print(f"  threads stuck     {report['threads_still_running']}")

    ok = not report["errors"] and not report["threads_still_running"]
    print("  RESULT            " + ("PASS - no lock contention errors" if ok else "FAIL"))
    if temporary and not args.keep:
        import shutil

        shutil.rmtree(temporary, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
