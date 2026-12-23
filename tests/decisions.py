"""Decisions for tests, in the policy's own form.

A test that needs a grant needs a decision the policy recorded, because ``grants.mint``
refuses anything the policy has no record of. Rather than each test file reaching into
the policy, this is the one place that does it.

What this is not: a boundary. The policy used to offer
``_register_test_decision`` - a production entry point for recording a decision nobody
made - and it is gone, because a production affordance for forging a decision is worse
than a test that names the internals it needs. What remains is ``_seal_decision`` and the
``_DECISIONS`` table it writes, both ordinary module internals that any code in this
process can name. Python has no private names, so that cannot be closed here; the
document's known-limitation register says so, in the same place as the seal.
"""

from core.host import policy


def decision(operation: str, *, allowed: bool = True, risk: str = "guarded"):
    """A decision the policy has recorded, for tests and the native harness.

    Sealed by the policy's own function, so ``grants.mint`` sees a real record. This is
    the test tree reaching into a production internal on purpose, and it is the only
    place that does.
    """
    return policy._seal_decision(
        policy.Authorization(operation=str(operation), risk=str(risk),
                             allowed=bool(allowed), reason="decision made for a test"))
