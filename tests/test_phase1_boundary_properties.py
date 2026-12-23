"""Four properties, one test each, and each one can fail on its own.

A boundary that is only described is not a boundary. Each property here is checked by
something that breaks when the property breaks, and the four are kept apart so a failure
says which property gave way rather than "the security tests are red":

1. no bypass - every route to the input queue goes through the check;
2. capability, not position - holding a backend object is not a right to send;
3. atomic enforcement - a refusal happens before any part of the action has happened;
4. audit evidence - a refusal is recorded, with what was asked and why it stopped.
"""

import ast
import tempfile
import unittest
from pathlib import Path

from core.host import grants, winapi
from tests import decisions
from core.host.simulated import SimulatedBackend

HOST = Path(__file__).resolve().parent.parent / "core" / "host"


def decision(operation="key.press", *, allowed=True):
    return decisions.decision(operation, allowed=allowed)


class TestNoBypass(unittest.TestCase):
    """Property 1: there is one function that sends, and it is the one that checks."""

    def test_the_only_function_that_inserts_events_is_the_one_that_checks(self):
        senders = []
        for path in sorted(HOST.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.FunctionDef):
                    continue
                for child in ast.walk(node):
                    if (isinstance(child, ast.Call)
                            and isinstance(child.func, ast.Attribute)
                            and child.func.attr == "SendInput"):
                        senders.append((path.name, node.name))
        self.assertEqual(senders, [("winapi.py", "_send")],
                         f"SendInput is reached from more than one place: {senders}")
        source = (HOST / "winapi.py").read_text(encoding="utf-8")
        body = source[source.index("def _send("):source.index("def _mouse_input(")]
        # Parsed, not matched as text: the call grew a command id and a target digest,
        # and an assertion on the exact string fails for that reason rather than because
        # the boundary moved. What has to hold is that `_send` calls `grants.require_open`
        # with the grant it was given.
        send_tree = ast.parse(body)
        checks = [call for node in ast.walk(send_tree)
                  if isinstance(node, ast.FunctionDef) and node.name == "_send"
                  for call in ast.walk(node)
                  if isinstance(call, ast.Call)
                  and isinstance(call.func, ast.Attribute)
                  and call.func.attr == "require_open"]
        self.assertEqual(len(checks), 1,
                         f"_send does not check a grant exactly once: {len(checks)}")
        presented = checks[0].args[0] if checks[0].args else None
        self.assertIsInstance(presented, ast.Name)
        self.assertEqual(presented.id, "grant",
                         "_send checks something other than the grant it was given")
        # And it names the operation: `require_open(grant)` alone would be a boundary
        # that cannot tell a lease opened for a key press from one opened for typing.
        operation = [keyword.value for keyword in checks[0].keywords
                     if keyword.arg == "operation"]
        self.assertEqual(len(operation), 1,
                         "_send checks the grant without naming the operation")
        self.assertIsInstance(operation[0], ast.Name)
        self.assertEqual(operation[0].id, "operation",
                         "_send names an operation other than the one it was given")
        # And the check comes before the array is built, not after the events are queued.
        self.assertLess(body.index("require_open"), body.index("SendInput"),
                        "the grant is checked after the events are already queued")


class TestThePolicyDoesNotHandOutDecisions(unittest.TestCase):
    """Property 1b: no production module can record a decision nobody made.

    The policy used to export `_register_test_decision` - a production entry point for
    sealing a decision the policy never made - and a reviewer minted a key press with it.
    It is gone. What remains is `_seal_decision` and the `_DECISIONS` table, both module
    internals; in-process Python cannot hide them, so this test holds the line that can
    be held: nothing in `core/` outside `policy.py` may name either, and the policy may
    not grow a second way to seal a caller's decision.
    """

    def test_the_policy_offers_no_way_to_register_a_decision(self):
        from core.host import policy

        self.assertFalse(hasattr(policy, "_register_test_decision"),
                         "the policy hands out a way to record a decision again")

    def test_no_production_module_reaches_the_decision_store(self):
        offenders = []
        for path in sorted((HOST.parent).glob("*.py")) + sorted(HOST.glob("*.py")):
            if path.name == "policy.py":
                continue
            source = path.read_text(encoding="utf-8")
            if "_seal_decision" in source or "_DECISIONS" in source:
                offenders.append(path.name)
        self.assertEqual(offenders, [],
                         f"production modules name the decision store: {offenders}")

    def test_sealing_happens_only_where_the_policy_decides(self):
        source = (HOST / "policy.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        callers = [node.name for node in ast.walk(tree)
                   if isinstance(node, ast.FunctionDef)
                   for child in ast.walk(node)
                   if isinstance(child, ast.Call)
                   and isinstance(child.func, ast.Name)
                   and child.func.id == "_seal_decision"]
        # `_decide` is where the policy decides - both the approved and the refused
        # path go through it - and `describe_decision` seals the decision it returns so
        # a caller can hand it to the dispatcher. Anything else appearing here is a new
        # way to record a decision, which is what this test exists to catch.
        self.assertEqual(sorted(set(callers)), ["_decide", "describe_decision"],
                         f"_seal_decision is called from {sorted(set(callers))}")


class TestCapabilityNotPosition(unittest.TestCase):
    """Property 2: a backend object is a capability to act only with a grant."""

    def setUp(self):
        grants.reset()

    def tearDown(self):
        grants.reset()

    def test_holding_the_backend_sends_nothing(self):
        backend = SimulatedBackend()
        for call in (lambda: backend.press_key("enter"),
                     lambda: backend.type_text("text"),
                     lambda: backend.click(1, 1),
                     lambda: backend.drag(1, 1, 2, 2),
                     lambda: backend.scroll(1, 1, 1),
                     lambda: backend.move_mouse(1, 1)):
            with self.assertRaises(grants.GrantRefused):
                call()
        self.assertEqual(backend.calls, [], "a backend object sent input on its own")

    def test_a_grant_is_bound_to_its_operation_and_cannot_be_reused(self):
        backend = SimulatedBackend()
        grant = grants.mint(decision("key.press"), operation="key.press")
        with self.assertRaises(grants.GrantRefused):
            backend.type_text("text", grant=grant)
        # The refusal spent it, so the operation it was actually for is refused too.
        with self.assertRaises(grants.GrantRefused):
            backend.press_key("enter", grant=grant)

    def test_a_hand_built_decision_mints_nothing(self):
        # The exact forgery the reviewer recorded: a dataclass written by hand, with no
        # gate, no policy and no approval, used to mint a grant and press a key.
        from core.host.policy import Authorization
        forged = Authorization(operation="key.press", risk="low_risk", allowed=True,
                               reason="")
        with self.assertRaises(grants.GrantRefused):
            grants.mint(forged, operation="key.press")
        self.assertEqual(SimulatedBackend().calls, [])

    def test_a_decision_cannot_be_edited_after_the_policy_made_it(self):
        # The reviewer's bypass: a real allowed decision, with its operation rewritten
        # to something else, used to mint. The decision is frozen, and the mint reads
        # the policy's record rather than the object, so neither route works.
        import dataclasses

        real = decisions.decision("window.list")
        with self.assertRaises(dataclasses.FrozenInstanceError):
            real.operation = "key.press"
        widened = dataclasses.replace(real, operation="key.press")
        with self.assertRaises(grants.GrantRefused):
            grants.mint(widened, operation="key.press")

    def test_a_decision_rebuilt_around_the_seal_mints_nothing(self):
        # object.__new__ skips the dataclass, so the seal can be set by hand. Without a
        # record in the policy it still buys nothing.
        from core.host import policy
        rebuilt = object.__new__(policy.Authorization)
        object.__setattr__(rebuilt, "operation", "key.press")
        object.__setattr__(rebuilt, "risk", "low_risk")
        object.__setattr__(rebuilt, "allowed", True)
        object.__setattr__(rebuilt, "reason", "")
        object.__setattr__(rebuilt, "seal", policy._DECISION)
        object.__setattr__(rebuilt, "decision_id", "")
        with self.assertRaises(grants.GrantRefused):
            grants.mint(rebuilt, operation="key.press")

    def test_the_same_act_pairs_cannot_be_widened_at_runtime(self):
        with self.assertRaises(AttributeError):
            grants.SAME_ACT.add(("fs.write", "key.press"))

    def test_a_decision_the_policy_refused_mints_nothing(self):
        with self.assertRaises(grants.GrantRefused):
            grants.mint(decision(allowed=False), operation="key.press")


class TestAtomicEnforcement(unittest.TestCase):
    """Property 3: nothing of the action happens before the check."""

    def setUp(self):
        grants.reset()

    def tearDown(self):
        grants.reset()

    def test_a_refused_click_does_not_move_the_pointer_first(self):
        backend = SimulatedBackend()
        with self.assertRaises(grants.GrantRefused):
            backend.click(120, 240)
        self.assertEqual(backend.calls, [],
                         "the pointer moved before the grant was checked")

    def test_the_win32_dispatch_opens_before_anything_is_touched(self):
        # The pointer is moved inside the dispatch, so a caller with no grant is refused
        # before SetCursorPos is called - which on a machine without a desktop would
        # otherwise raise a platform error instead of a refusal.
        source = (HOST / "winapi.py").read_text(encoding="utf-8")
        for name in ("def click(", "def scroll(", "def drag("):
            body = source[source.index(name):]
            body = body[:body.index("\n\ndef ")]
            self.assertLess(body.index("grants.dispatch("), body.index("set_cursor_position("),
                            f"{name.strip('def (')} moves the pointer outside its dispatch")

    def test_a_refused_typing_sends_no_character(self):
        backend = SimulatedBackend()
        with self.assertRaises(grants.GrantRefused):
            backend.type_text("rm -rf /")
        self.assertEqual(backend.calls, [], "characters were sent without a grant")


class TestTheLeaseItself(unittest.TestCase):
    """Property 3, at the lease: it holds for a whole dispatch and then it is gone."""

    def setUp(self):
        grants.reset()

    def tearDown(self):
        grants.reset()

    def test_a_typed_string_holds_one_lease_across_many_sends(self):
        # Typing is one SendInput per character; the lease has to survive all of them.
        sent = []
        grant = grants.mint(decision("text.type"), operation="text.type")
        with grants.dispatch(grant, operation="text.type") as live:
            for _ in range(5):
                sent.append(grants.require_open(grant, operation="text.type").token)
        self.assertEqual(len(set(sent)), 1, "the lease changed under the dispatch")
        self.assertEqual(sent[0], live.token)

    def test_a_lease_closes_when_the_dispatch_raises(self):
        grant = grants.mint(decision(), operation="key.press")
        with self.assertRaises(RuntimeError):
            with grants.dispatch(grant, operation="key.press"):
                raise RuntimeError("the driver failed mid-dispatch")
        with self.assertRaises(grants.GrantRefused):
            grants.require_open(grant, operation="key.press")

    def test_a_second_use_after_the_dispatch_is_refused(self):
        grant = grants.mint(decision(), operation="key.press")
        with grants.dispatch(grant, operation="key.press"):
            pass
        with self.assertRaises(grants.GrantRefused):
            grants.require_open(grant, operation="key.press")

    def test_a_nested_dispatch_with_the_same_grant_is_refused(self):
        grant = grants.mint(decision(), operation="key.press")
        with grants.dispatch(grant, operation="key.press"):
            with self.assertRaises(grants.GrantRefused):
                with grants.dispatch(grant, operation="key.press"):
                    pass


class TestAuditEvidence(unittest.TestCase):
    """Property 4: every refusal leaves a record of what was asked and why it stopped."""

    def setUp(self):
        grants.reset()

    def tearDown(self):
        grants.reset()

    def test_a_refusal_is_recorded_with_the_operation_and_the_reason(self):
        before = len(grants.refusals())
        with self.assertRaises(grants.GrantRefused):
            SimulatedBackend().press_key("enter")
        recorded = grants.refusals()[before:]
        self.assertEqual(len(recorded), 1, f"the refusal was not recorded: {recorded}")
        entry = recorded[0]
        self.assertEqual(entry["operation"], "key.press")
        self.assertEqual(entry["presented"], "nothing")
        self.assertFalse(entry["dispatched"])
        self.assertIn("requires a grant", entry["reason"])

    def test_a_refusal_that_presented_something_says_what_it_was(self):
        backend = SimulatedBackend()
        grant = grants.mint(decision(), operation="key.press")
        with self.assertRaises(grants.GrantRefused):
            backend.type_text("text", grant=grant)
        entry = grants.refusals()[-1]
        self.assertEqual(entry["operation"], "text.type")
        self.assertEqual(entry["presented"], "InputGrant")
        self.assertIn("issued for", entry["reason"])

    def test_an_allowed_dispatch_records_no_refusal(self):
        backend = SimulatedBackend()
        backend.press_key("enter", grant=grants.mint(decision(), operation="key.press"))
        self.assertEqual(grants.refusals(), [],
                         "an allowed dispatch was recorded as a refusal")


if __name__ == "__main__":
    unittest.main()
