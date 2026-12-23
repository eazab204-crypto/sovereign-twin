"""What this layer may spend on a laptop that also does the owner's work.

The machine is an i7-8665U with 16 GB. Each bound here is a count, a refusal over the
ceiling, and the numbers in the refusal, so going over is a refusal in a receipt rather
than a swap storm or a process the operating system kills.
"""
from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path

from core.approval import DurableApprovalGate
from core.host import resources
from core.host.agent import WindowsHostAgent
from core.host.errors import HostUnavailable, InvalidArgument
from core.host.paths import PathPolicy
from core.host.policy import HostPolicy
from core.host.receipts import Status
from core.host.simulated import simulated_host


class TestTheThreadBudget(unittest.TestCase):
    def test_a_slot_is_held_for_as_long_as_the_thread_lives(self):
        guard = resources.ResourceGuard(resources.Budget(max_threads=2))
        release = threading.Event()
        held = []

        def worker() -> None:
            guard.acquire_thread(what="a driver call")
            held.append(True)
            release.wait(5)
            guard.release_thread()

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        deadline = time.monotonic() + 5
        while len(held) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(len(held), 2, "the two slots were never taken")
        with self.assertRaises(HostUnavailable) as caught:
            guard.acquire_thread(what="a third call")
        self.assertIn("2", str(caught.exception))
        self.assertIn("slots are in use", str(caught.exception))
        release.set()
        for thread in threads:
            thread.join(5)
        # Released: the budget is whole again, and the refusal is on the record.
        self.assertEqual(guard.usage()["threads_live"], 0)
        self.assertEqual(guard.usage()["refusals"], 1)
        self.assertEqual(guard.refusals()[0]["kind"], "threads")

    def test_a_slot_taken_and_released_returns_the_budget(self):
        guard = resources.ResourceGuard(resources.Budget(max_threads=1))
        for _ in range(10):
            with guard.thread_slot(what="a driver call"):
                self.assertEqual(guard.usage()["threads_live"], 1)
        self.assertEqual(guard.usage()["threads_live"], 0)
        self.assertEqual(guard.usage()["threads_free"], 1)


class TestTheMemoryCeiling(unittest.TestCase):
    def test_a_reservation_over_the_ceiling_is_refused_before_allocating(self):
        guard = resources.ResourceGuard(
            resources.Budget(memory_ceiling_bytes=1024 * 1024))
        with guard.reserve(600 * 1024, what="a capture"):
            with self.assertRaises(HostUnavailable) as caught:
                with guard.reserve(600 * 1024, what="a second capture"):
                    pass
        message = str(caught.exception)
        self.assertIn("ceiling", message)
        self.assertIn(str(1024 * 1024), message)
        self.assertEqual(guard.usage()["memory_reserved_bytes"], 0)
        self.assertEqual(guard.refusals()[0]["kind"], "memory")

    def test_reservations_are_released_and_the_ceiling_is_not_sticky(self):
        guard = resources.ResourceGuard(
            resources.Budget(memory_ceiling_bytes=1024 * 1024))
        for _ in range(20):
            with guard.reserve(600 * 1024):
                pass
        self.assertEqual(guard.usage()["memory_reserved_bytes"], 0)

    def test_a_negative_reservation_is_refused_as_malformed(self):
        guard = resources.ResourceGuard()
        with self.assertRaises(InvalidArgument):
            with guard.reserve(-1):
                pass


class TestTheLedgerIsBounded(unittest.TestCase):
    def test_a_ledger_keeps_the_newest_and_counts_what_it_dropped(self):
        ledger = resources.BoundedLedger(3)
        for number in range(10):
            ledger.add({"n": number})
        self.assertEqual([entry["n"] for entry in ledger.entries()], [7, 8, 9])
        self.assertEqual(ledger.dropped, 7)

    def test_the_abandoned_worker_ledger_is_bounded_and_says_what_it_dropped(self):
        from core.host import uia

        self.assertEqual(uia.abandoned_workers_dropped() >= 0, True)
        self.assertLessEqual(len(uia.abandoned_workers()), resources.DEFAULT_LEDGER_SIZE)
        self.assertIsInstance(uia.abandoned_workers(), list)


class TestTheBudgetComesFromConfiguration(unittest.TestCase):
    def test_the_defaults_are_a_16_gb_laptop_s_budget(self):
        budget = resources.budget_from_settings(object())
        self.assertEqual(budget.max_threads, resources.DEFAULT_MAX_THREADS)
        self.assertEqual(budget.memory_ceiling_bytes, resources.DEFAULT_MEMORY_CEILING)
        # Half a gigabyte and 32 threads: not what an editor gets, what the layer gets.
        self.assertLess(budget.memory_ceiling_bytes, 2 * 1024 * 1024 * 1024)
        self.assertLessEqual(budget.max_threads, 64)

    def test_configured_values_win(self):
        class Settings:
            host_max_threads = 4
            host_memory_ceiling_mb = 256
            host_ledger_size = 8

        budget = resources.budget_from_settings(Settings())
        self.assertEqual(budget.max_threads, 4)
        self.assertEqual(budget.memory_ceiling_bytes, 256 * 1024 * 1024)
        self.assertEqual(budget.ledger_size, 8)

    def test_a_budget_of_zero_threads_is_refused(self):
        with self.assertRaises(InvalidArgument):
            resources.Budget(max_threads=0)


class TestTheAgentObeysItsBudget(unittest.TestCase):
    """The wiring, not just the counter: a spent budget stops a driver call."""

    def _agent(self, budget: resources.Budget):
        root = Path(tempfile.mkdtemp())
        gate = DurableApprovalGate(root / "saga.db")
        self.addCleanup(gate.close)
        backend = simulated_host(windows=["Project Manager"])
        guard = resources.ResourceGuard(budget)
        agent = WindowsHostAgent(
            backend,
            HostPolicy(path_policy=PathPolicy(roots=[str(root)]), gate=gate),
            evidence_dir=root / "evidence", resources=guard)
        return agent, backend, guard

    def _approved(self, agent, handle):
        asked = agent.request_approval("key.press", {"key": "Enter", "window": handle})
        self.assertTrue(agent.policy.grant_approval(asked["token"]))
        return asked

    def test_a_driver_call_is_refused_when_the_thread_budget_is_spent(self):
        agent, backend, guard = self._agent(resources.Budget(max_threads=1))
        handle = backend.list_windows()[0].handle
        asked = self._approved(agent, handle)
        guard.acquire_thread(what="a test holding the only slot")
        try:
            receipt = agent.execute("key.press", {"key": "Enter", "window": handle},
                                    approval_token=asked["token"])
        finally:
            guard.release_thread()
        self.assertEqual(receipt["status"], Status.FAILED, receipt)
        self.assertIn("slots are in use", receipt["error"]["message"], receipt)
        self.assertEqual(backend.window(handle).keys, [],
                         "a key was sent after the budget said no")

    def test_no_new_call_starts_while_the_abandoned_table_is_full(self):
        agent, backend, guard = self._agent(resources.Budget(ledger_size=2))
        handle = backend.list_windows()[0].handle
        asked = self._approved(agent, handle)
        alive = threading.Event()
        stuck = threading.Thread(target=alive.wait, daemon=True)
        stuck.start()
        self.addCleanup(alive.set)
        agent._abandoned = {1: stuck, 2: stuck}
        receipt = agent.execute("key.press", {"key": "Enter", "window": handle},
                                approval_token=asked["token"])
        self.assertEqual(receipt["status"], Status.FAILED, receipt)
        self.assertIn("abandoned", receipt["error"]["message"], receipt)
        self.assertEqual(backend.window(handle).keys, [])
