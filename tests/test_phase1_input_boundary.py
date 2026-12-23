"""No path to the keyboard that does not pass the boundary.

The grant is only worth having if every way to send input goes through it, so this file
does not test a chosen call site. It reads the source and walks the paths the code
actually has - the planner's route through the host agent, the backend's own methods, the
Win32 primitives underneath them - and it fails when any one of them can reach a keystroke
without a grant, including one added later by someone who did not know this file existed.

The behavioural rows come second: each path is exercised, and each has to refuse.
"""

import ast
import unittest
from pathlib import Path

from core.host import grants, winapi
from tests import decisions
from core.host.simulated import SimulatedBackend

HOST = Path(__file__).resolve().parent.parent / "core" / "host"

#: The functions that put events on the input queue. A function that calls `_send` sends.
PRIMITIVES = {"press_key", "type_text", "click", "scroll", "drag"}

#: What the agent may call on a backend to move the machine.
BACKEND_INPUT = {"press_key", "type_text", "click", "scroll", "drag", "move_mouse"}


def _functions(path):
    """Every function and method in a module, with its source node."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node


def _calls(node):
    """Every name this function calls, as written."""
    names = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            target = child.func
            if isinstance(target, ast.Attribute):
                names.add(target.attr)
            elif isinstance(target, ast.Name):
                names.add(target.id)
    return names


def _takes_grant(node):
    return "grant" in {arg.arg for arg in node.args.args + node.args.kwonlyargs}


def _spends_a_grant(node, method="require"):
    """Does this function itself call grants.<method>?"""
    for child in ast.walk(node):
        if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute):
            if child.func.attr == method and isinstance(child.func.value, ast.Name):
                if child.func.value.id == "grants":
                    return True
    return False


def _authorisation(operation):
    """A decision the policy has recorded, for a test that needs a real grant."""
    return decisions.decision(operation)


class TestEverySendingFunctionDemandsAGrant(unittest.TestCase):
    """The sweep over the real code, not a list of the call sites I remembered."""

    def test_SendInput_is_reached_from_exactly_one_function_and_it_checks(self):
        # Keyed on the call itself, not on a name: a second function that reaches
        # SendInput is a second door, whatever it is called.
        callers = []
        for path in sorted(HOST.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.FunctionDef):
                    continue
                for child in ast.walk(node):
                    if (isinstance(child, ast.Call)
                            and isinstance(child.func, ast.Attribute)
                            and child.func.attr == "SendInput"):
                        callers.append((path.name, node))
        self.assertEqual([name for name, _ in callers], ["winapi.py"],
                         f"SendInput is reached from more than one module: {callers}")
        self.assertEqual(len(callers), 1,
                         f"SendInput is reached from {len(callers)} functions: "
                         f"{[node.name for _, node in callers]}")
        self.assertTrue(_spends_a_grant(callers[0][1], "require_open"),
                        "the function that calls SendInput does not check a grant first")

    def test_every_call_into_the_sending_function_carries_a_grant(self):
        callers = []
        for node in _functions(HOST / "winapi.py"):
            for child in ast.walk(node):
                if (isinstance(child, ast.Call) and isinstance(child.func, ast.Name)
                        and child.func.id == "_send"):
                    callers.append((node.name, child))
        self.assertGreaterEqual(len(callers), 4, "the sweep is finding no callers of _send")
        for name, call in callers:
            with self.subTest(function=name):
                self.assertIn("grant", {keyword.arg for keyword in call.keywords},
                              f"{name} calls _send without a grant")

    def test_every_backend_input_method_requires_a_grant_or_forwards_one(self):
        for module in ("simulated.py", "win32.py"):
            for node in _functions(HOST / module):
                if node.name not in BACKEND_INPUT:
                    continue
                with self.subTest(module=module, method=node.name):
                    self.assertTrue(_takes_grant(node),
                                    f"{module}:{node.name} does not take a grant")
                    forwards = any(
                        isinstance(child, ast.Call) and "grant" in
                        {keyword.arg for keyword in child.keywords}
                        for child in ast.walk(node))
                    self.assertTrue(_spends_a_grant(node) or forwards,
                                    f"{module}:{node.name} neither spends a grant nor "
                                    "forwards one to something that does")

    def test_every_dispatch_site_in_the_agent_mints_a_grant(self):
        sites = []
        for node in _functions(HOST / "agent.py"):
            for child in ast.walk(node):
                if not isinstance(child, ast.Call):
                    continue
                func = child.func
                if not isinstance(func, ast.Attribute):
                    continue
                if not (isinstance(func.value, ast.Attribute)
                        and func.value.attr == "backend"):
                    continue
                if func.attr not in BACKEND_INPUT:
                    continue
                sites.append((node.name, func.attr, child))
        self.assertGreaterEqual(len(sites), 7,
                                "the dispatch sites are not being found: "
                                f"{[(name, method) for name, method, _ in sites]}")
        for name, method, call in sites:
            with self.subTest(function=name, method=method):
                minted = any(
                    keyword.arg == "grant"
                    and isinstance(keyword.value, ast.Call)
                    and isinstance(keyword.value.func, ast.Attribute)
                    and keyword.value.func.attr == "mint"
                    for keyword in call.keywords)
                self.assertTrue(minted,
                                f"{name} calls backend.{method} without minting a grant")

    def test_SendInput_cannot_be_reached_by_another_name(self):
        # `getattr(user32, "SendInput")` and `g = user32.SendInput; g(...)` are the same
        # door as `user32.SendInput(...)`. The name is only allowed inside `_send`.
        offenders = []
        for path in sorted(HOST.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                # `_libs` binds the prototype (`argtypes`), it does not call it.
                if not isinstance(node, ast.FunctionDef) or node.name in {"_send", "_libs"}:
                    continue
                for child in ast.walk(node):
                    if isinstance(child, ast.Constant) and child.value == "SendInput":
                        offenders.append(f"{path.name}:{node.name} names SendInput")
                    if isinstance(child, ast.Attribute) and child.attr == "SendInput":
                        # Any read of the name, including an alias taken here and called
                        # later: `f = user32.SendInput` is the same door.
                        offenders.append(f"{path.name}:{node.name} reads SendInput")
        self.assertEqual(offenders, [],
                         "SendInput is reached outside the boundary function: "
                         f"{offenders}")

    def test_nothing_outside_the_host_layer_can_reach_an_input_primitive(self):
        # Structural, not textual: any import of the winapi module from outside
        # core/host, under any spelling, is a route to the primitives. Aliasing and
        # getattr cannot hide an import statement.
        offenders = []
        for root in ("core", "scripts"):
            for path in sorted(Path(__file__).resolve().parent.parent.joinpath(root)
                               .rglob("*.py")):
                if HOST == path.parent:
                    continue
                offenders.extend(_import_offenders(path,
                                                   path.read_text(encoding="utf-8")))
        self.assertEqual(offenders, [],
                         "these modules import the input layer directly: "
                         f"{offenders}")

    def test_a_computed_import_is_refused_even_with_no_name_to_read(self):
        # The sweep cannot know what a computed name resolves to, so it refuses the
        # form. Both spellings are covered, and a literal name of the host layer is
        # still refused by the string check it always had.
        computed = _import_offenders(
            Path("some_module.py"),
            "import importlib\n"
            "name = 'core.host.' + 'winapi'\n"
            "module = importlib.import_module(name)\n")
        self.assertEqual(len(computed), 1, computed)
        self.assertIn("computed name", computed[0])

        dunder = _import_offenders(
            Path("other_module.py"), "name = 'core.host.winapi'\nmodule = __import__(name)\n")
        self.assertEqual(len(dunder), 1, dunder)
        self.assertIn("computed name", dunder[0])

        literal = _import_offenders(
            Path("third_module.py"), "import importlib\n"
            "module = importlib.import_module('core.host.winapi')\n")
        self.assertEqual(len(literal), 1, literal)
        self.assertIn("by name", literal[0])

        clean = _import_offenders(
            Path("fourth_module.py"), "import json\nvalue = json.dumps({'a': 1})\n")
        self.assertEqual(clean, [], clean)


def _import_offenders(path, source):
    """Every way this source reaches the input layer, as text for the failure message.

    Module-level so a test can hand it a synthetic module: the real tree is swept with
    the same function, so what the test proves about a string is what runs on the code.
    """
    offenders = []
    tree = ast.parse(source)
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.ImportFrom) and node.module:
            names = [node.module] + [f"{node.module}.{alias.name}"
                                     for alias in node.names]
        elif isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        for imported in names:
            if imported.startswith("core.host.winapi"):
                offenders.append(f"{path}: imports {imported}")
        # A string is a route too: importlib.import_module and __import__ take the
        # module name as data, where no import statement appears.
        if isinstance(node, ast.Call):
            for argument in node.args:
                if (isinstance(argument, ast.Constant)
                        and isinstance(argument.value, str)
                        and argument.value.startswith("core.host.winapi")):
                    offenders.append(f"{path}: imports {argument.value} by name")
            # A computed name is a route this sweep cannot read, so the call form is
            # refused outside the host layer, where nothing has a reason to import a
            # module by a computed name. Module-name imports only: loading from a file
            # path is a different route, used by the skill loader for skill files, and
            # the report records it as not covered here.
            called = node.func
            name = (called.id if isinstance(called, ast.Name)
                    else called.attr if isinstance(called, ast.Attribute) else "")
            if name in ("__import__", "import_module"):
                first = node.args[0] if node.args else None
                literal = (isinstance(first, ast.Constant)
                           and isinstance(first.value, str))
                if not literal:
                    offenders.append(f"{path}: imports a module by a computed name "
                                     f"({name})")
    return offenders


class TestEachPathRefuses(unittest.TestCase):
    """One row per route to input, each exercised and each refused."""

    def setUp(self):
        grants.reset()

    def tearDown(self):
        grants.reset()

    def test_the_host_agent_refuses_a_press_the_policy_has_not_approved(self):
        # The agent is the only door anything above it has, and the door is where the
        # decision is made: no authorisation, no dispatch, nothing on the desktop.
        import tempfile

        from core.approval import DurableApprovalGate
        from core.host.agent import WindowsHostAgent
        from core.host.paths import PathPolicy
        from core.host.policy import HostPolicy
        from core.host.receipts import Status
        from core.host.simulated import simulated_host

        root = Path(tempfile.mkdtemp())
        gate = DurableApprovalGate(root / "saga.db")
        self.addCleanup(gate.close)
        backend = simulated_host(windows=["Terminal - ConEmu"])
        agent = WindowsHostAgent(
            backend, HostPolicy(path_policy=PathPolicy(roots=[str(root)]), gate=gate),
            evidence_dir=root / "evidence")
        handle = backend.list_windows()[0].handle
        receipt = agent.execute("key.press", {"key": "enter", "window": handle})
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        sent = [call for call in backend.calls if call[0] in BACKEND_INPUT]
        self.assertEqual(sent, [],
                         "the agent dispatched input without the owner's approval")

    def test_the_backend_refuses_a_press_with_no_grant(self):
        backend = SimulatedBackend()
        with self.assertRaises(grants.GrantRefused):
            backend.press_key("enter")
        with self.assertRaises(grants.GrantRefused):
            backend.type_text("rm -rf /")
        with self.assertRaises(grants.GrantRefused):
            backend.click(10, 10)
        with self.assertRaises(grants.GrantRefused):
            backend.drag(1, 1, 2, 2)
        with self.assertRaises(grants.GrantRefused):
            backend.scroll(10, 10, 3)
        with self.assertRaises(grants.GrantRefused):
            backend.move_mouse(10, 10)
        sent = [call for call in backend.calls if call[0] in BACKEND_INPUT]
        self.assertEqual(sent, [], "something was dispatched without a grant")

    def test_the_win32_primitives_refuse_a_call_with_no_grant(self):
        # These run before any Win32 call, so they refuse on Linux too - which is the
        # point: the check is not conditional on the platform being Windows.
        for call in (lambda: winapi.press_key("enter"),
                     lambda: winapi.type_text("hello"),
                     lambda: winapi.click(1, 1),
                     lambda: winapi.scroll(1, 1, 1),
                     lambda: winapi.drag(1, 1, 2, 2)):
            with self.assertRaises(grants.GrantRefused):
                call()

    def test_an_unknown_caller_is_refused_rather_than_trusted(self):
        for impostor in (None, object(), "key.press", 0):
            with self.assertRaises(grants.GrantRefused):
                grants.require(impostor, operation="key.press")

    def test_a_grant_the_policy_did_not_make_is_refused(self):
        with self.assertRaises(grants.GrantRefused):
            grants.mint(None, operation="key.press")
        with self.assertRaises(grants.GrantRefused):
            grants.mint(object(), operation="key.press")


class TestALeaseIsBoundToTheCommandItWasOpenedFor(unittest.TestCase):
    """A grant for one WM_COMMAND cannot send another.

    An approval is about an action, not about a key: "Enter presses OK" is command 1 and
    "Enter presses Delete" is command 2, and a dialog whose default moved between the
    decision and the press is a different action from the one the owner agreed to. The
    check is at the call that inserts the events, so a caller that opens a lease for one
    command and sends another is refused there - not only at the call that opened it.
    """

    def setUp(self):
        grants.reset()
        self.addCleanup(grants.reset)

    def _grant(self, command_id: int):
        return grants.mint(decisions.decision("key.press"), operation="key.press",
                           command_id=command_id)

    def test_a_lease_for_one_command_cannot_send_another(self):
        grant = self._grant(1)
        with self.assertRaises(grants.GrantRefused) as caught:
            with grants.dispatch(grant, operation="key.press", command_id=1):
                winapi._send([], grant=grant, operation="key.press", command_id=2)
        self.assertIn("command", str(caught.exception).lower())

    def test_a_lease_bound_to_a_command_refuses_a_send_that_names_none(self):
        grant = self._grant(1)
        with self.assertRaises(grants.GrantRefused) as caught:
            with grants.dispatch(grant, operation="key.press", command_id=1):
                winapi._send([], grant=grant, operation="key.press")
        self.assertIn("names none", str(caught.exception).lower())

    def test_the_command_the_lease_was_opened_for_is_accepted(self):
        grant = self._grant(1)
        with grants.dispatch(grant, operation="key.press", command_id=1):
            self.assertEqual(winapi._send([], grant=grant, operation="key.press",
                                          command_id=1), 0)

    def test_a_lease_with_no_command_accepts_any_send(self):
        # Typing and clicking have no command id; the check must not invent one for them.
        grant = grants.mint(decisions.decision("key.press"), operation="key.press")
        with grants.dispatch(grant, operation="key.press"):
            self.assertEqual(winapi._send([], grant=grant, operation="key.press"), 0)


class TestALeaseIsBoundToTheTargetItWasOpenedFor(unittest.TestCase):
    """A grant for one target cannot be sent at another.

    The approval covers an action against a target - this window, this control, this
    dialog - and the policy's digest is how it says which. The digest is on the grant and
    the send presents it, so a target that moved between the approval and the dispatch is
    refused at the call that inserts the events, not only where it was last read.
    """

    def setUp(self):
        grants.reset()
        self.addCleanup(grants.reset)

    def _grant(self, digest: str):
        return grants.mint(decisions.decision("key.press"), operation="key.press",
                           digest=digest)

    def test_a_lease_for_one_target_cannot_send_at_another(self):
        grant = self._grant("target-a")
        with self.assertRaises(grants.GrantRefused) as caught:
            with grants.dispatch(grant, operation="key.press", digest="target-a"):
                winapi._send([], grant=grant, operation="key.press", digest="target-b")
        self.assertIn("target", str(caught.exception).lower())

    def test_a_lease_bound_to_a_target_refuses_a_send_that_names_none(self):
        grant = self._grant("target-a")
        with self.assertRaises(grants.GrantRefused) as caught:
            with grants.dispatch(grant, operation="key.press", digest="target-a"):
                winapi._send([], grant=grant, operation="key.press")
        self.assertIn("names none", str(caught.exception).lower())

    def test_the_target_the_lease_was_opened_for_is_accepted(self):
        grant = self._grant("target-a")
        with grants.dispatch(grant, operation="key.press", digest="target-a"):
            self.assertEqual(winapi._send([], grant=grant, operation="key.press",
                                          digest="target-a"), 0)

    def test_a_lease_with_no_target_accepts_any_send(self):
        # A decision that bound no target - a move, a plain press - must not be forced
        # to invent one.
        grant = grants.mint(decisions.decision("key.press"), operation="key.press")
        with grants.dispatch(grant, operation="key.press"):
            self.assertEqual(winapi._send([], grant=grant, operation="key.press",
                                          digest="anything"), 0)


if __name__ == "__main__":
    unittest.main()
