"""The dispatcher refuses input it was not given permission to send.

These are the unit-level checks for the grant itself. They exist because the grant is the
one thing standing between an authorised decision and a keystroke, and a grant that can be
reused, borrowed for another operation, kept past its expiry, or skipped entirely is not a
boundary. The architectural sweep over every execution path is a separate test.
"""

import time
import unittest

from core.host.policy import Authorization

from core.host import grants
from core.host.errors import HostError
from core.host.simulated import SimulatedBackend


def decision(operation: str = "key.press", *, allowed: bool = True) -> Authorization:
    """A decision, as the policy makes one, so a grant here is a real one."""
    return Authorization(operation=operation, risk="guarded", allowed=allowed,
                         reason="test decision")


class GrantRefusalTests(unittest.TestCase):
    def setUp(self):
        grants.reset()

    def tearDown(self):
        grants.reset()

    def test_a_press_without_a_grant_is_refused(self):
        backend = SimulatedBackend()
        with self.assertRaises(grants.GrantRefused):
            backend.press_key("enter", [])
        # Refused before anything is recorded, so nothing was sent and nothing looks sent.
        self.assertEqual(backend.calls, [])

    def test_a_grant_is_spent_by_the_press_it_authorises(self):
        backend = SimulatedBackend()
        grant = grants.mint(decision(), operation="key.press")
        backend.press_key("enter", [], grant=grant)
        with self.assertRaises(grants.GrantRefused):
            backend.press_key("enter", [], grant=grant)

    def test_a_grant_for_another_operation_is_refused(self):
        backend = SimulatedBackend()
        grant = grants.mint(decision("mouse.click"), operation="mouse.click")
        with self.assertRaises(grants.GrantRefused):
            backend.press_key("enter", [], grant=grant)

    def test_an_expired_grant_is_refused(self):
        backend = SimulatedBackend()
        grant = grants.mint(decision(), operation="key.press", ttl=-1.0)
        with self.assertRaises(grants.GrantRefused):
            backend.press_key("enter", [], grant=grant)

    def test_a_grant_for_a_different_target_is_refused(self):
        grant = grants.mint(decision(), operation="key.press", digest="window:1:ok")
        with self.assertRaises(grants.GrantRefused):
            grants.require(grant, operation="key.press", digest="window:2:other")

    def test_nothing_mints_a_grant_without_an_authorisation(self):
        with self.assertRaises(grants.GrantRefused):
            grants.mint(None, operation="key.press")

    def test_a_refusal_is_a_host_error_so_callers_handle_it_like_any_other(self):
        self.assertTrue(issubclass(grants.GrantRefused, HostError))

    def test_a_live_grant_is_accepted(self):
        backend = SimulatedBackend()
        grant = grants.mint(decision(), operation="key.press")
        backend.press_key("enter", [], grant=grant)
        self.assertLess(time.monotonic(), grant.expires_at)


if __name__ == "__main__":
    unittest.main()
