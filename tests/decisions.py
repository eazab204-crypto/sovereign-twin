"""Decisions for tests, in the policy's own form.

A test that needs a grant needs a decision the policy made. Rather than each test file
constructing a dataclass and hoping it passes, this is the one place that asks the policy
to record one.

It is a convenience, not a boundary. The function it calls,
``policy._register_test_decision``, is ordinary production code and can be called from
anywhere in the process; this module being in the test tree says where the wrapper lives,
not who can reach the thing it wraps.
"""

from core.host import policy


def decision(operation: str, *, allowed: bool = True, risk: str = "guarded"):
    """A decision the policy has recorded, for tests and the native harness."""
    return policy._register_test_decision(
        policy.Authorization(operation=str(operation), risk=str(risk),
                             allowed=bool(allowed), reason="decision made for a test"))
