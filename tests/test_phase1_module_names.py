"""Every module in the tree can be imported, and its runtime names resolve in scope.

The native suite is the only place some of this code runs, and it skips off Windows - so a
name that was never imported there raised NameError on the owner's machine and nowhere
else, and CI was green while the harness was dead. This file imports every test module on
any platform and checks the names each one uses at runtime are names it can actually see.

The first version of this check was module-wide: it unioned every binding in the module
and asked whether the name appeared anywhere. That let a name imported inside one function
satisfy a use inside another, which is exactly the defect it was written to catch - so the
checker now resolves names by scope, and its own two-sided self-test is part of this file.
"""

import ast
import builtins
import importlib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

#: Bound by the interpreter, not by the module.
DUNDERS = {"__file__", "__name__", "__doc__", "__package__", "__spec__", "__loader__",
           "__builtins__", "__class__", "__annotations__"}


def _modules():
    for path in sorted(ROOT.rglob("*.py")):
        relative = path.relative_to(ROOT)
        if any(part in {".git", "__pycache__", "build", "dist"} for part in relative.parts):
            continue
        if relative.parts[0] not in {"core", "tests"}:
            continue
        yield path, ".".join(relative.with_suffix("").parts)


def _own_nodes(nodes):
    """Every node in this scope, without descending into a nested scope's body.

    A nested function's name is bound here; its parameters and locals are not. Without
    this boundary the check is module-wide again by another route - a local of one
    function would count as visible in another, which is the defect it missed.
    """
    stack = list(nodes)
    while stack:
        node = stack.pop()
        yield node
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            # Its name is bound in this scope; its parameters and body are its own.
            continue
        if isinstance(node, (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp,
                             ast.GeneratorExp)):
            # Its body is its own scope, handled by `_lambda_scope` and
            # `_comprehension_scope`; the enclosing scope binds none of its names.
            continue
        stack.extend(ast.iter_child_nodes(node))


def _bindings_in(nodes) -> set:
    """Names these statements bind in the scope that contains them."""
    bound = set()
    for node in _own_nodes(nodes):
        if isinstance(node, ast.Import):
            for alias in node.names:
                bound.add((alias.asname or alias.name).split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                bound.add(alias.asname or alias.name)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(node.name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            bound.add(node.id)
        elif isinstance(node, ast.arg):
            bound.add(node.arg)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
    return bound


def _module_scope(tree) -> set:
    """What the module itself binds: its own statements, not what its functions do."""
    return set(dir(builtins)) | DUNDERS | _bindings_in(tree.body)


def _declared_global(nodes) -> set:
    names = set()
    for node in _own_nodes(nodes):
        if isinstance(node, (ast.Global, ast.Nonlocal)):
            names |= set(node.names)
    return names


def _function_scope(node, outer: set) -> set:
    """What this function can see: its own bindings, what encloses it, and globals."""
    arguments = list(node.args.args) + list(node.args.kwonlyargs)
    own = _bindings_in(node.body) | {arg.arg for arg in arguments}
    for argument in (node.args.vararg, node.args.kwarg):
        if argument is not None:
            own.add(argument.arg)
    return own | (outer - _declared_global(node.body))


def _comprehension_scope(node, outer: set) -> set:
    """What a comprehension's own body can see: its targets, then the enclosing scope."""
    own = set()
    for generator in node.generators:
        for child in ast.walk(generator.target):
            if isinstance(child, ast.Name):
                own.add(child.id)
        for child in ast.walk(generator.iter):
            if isinstance(child, ast.Name):
                own.add(child.id)
    return own | outer


def _lambda_scope(node, outer: set) -> set:
    arguments = list(node.args.args) + list(node.args.kwonlyargs)
    own = {argument.arg for argument in arguments}
    for argument in (node.args.vararg, node.args.kwarg):
        if argument is not None:
            own.add(argument.arg)
    return own | outer


def _annotation_ids(tree) -> set:
    """Names that appear only inside annotations, which are never evaluated at runtime."""
    inside = set()
    for node in ast.walk(tree):
        annotations = []
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            annotations = [node.returns] + [argument.annotation for argument in
                                            node.args.args + node.args.kwonlyargs]
        elif isinstance(node, ast.AnnAssign):
            annotations = [node.annotation]
        for annotation in annotations:
            if annotation is None:
                continue
            for child in ast.walk(annotation):
                if isinstance(child, ast.Name):
                    inside.add(id(child))
    return inside


def unbound_names(source: str):
    """Every runtime name this source uses that no enclosing scope binds.

    Scope by scope, the way Python resolves them: a function sees its own bindings, then
    the functions that enclose it, then the module, then builtins. A name bound only
    inside one function is not visible in another, which is the whole point of the check.
    """
    tree = ast.parse(source)
    annotations = _annotation_ids(tree)
    problems = []

    def check(nodes, scope: set, where: str) -> None:
        for node in nodes:
            if (isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
                    and id(node) not in annotations and node.id not in scope):
                problems.append(f"{where}:{node.lineno} uses {node.id!r}, which nothing "
                                "in that scope binds")

    def check_comprehension(node, scope: set, where: str) -> None:
        """A comprehension binds its targets for itself, and nested ones for themselves."""
        inner = _comprehension_scope(node, scope)
        nested = [child for child in ast.walk(node)
                  if child is not node
                  and isinstance(child, (ast.ListComp, ast.SetComp, ast.DictComp,
                                         ast.GeneratorExp, ast.Lambda))]
        inside_nested = set()
        for child in nested:
            for grandchild in ast.walk(child):
                inside_nested.add(id(grandchild))
        for child in ast.walk(node):
            if id(child) in inside_nested:
                continue
            if (isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load)
                    and id(child) not in annotations and child.id not in inner):
                problems.append(f"{where}:{child.lineno} uses {child.id!r}, which nothing "
                                "in that scope binds")
        for child in nested:
            if isinstance(child, ast.Lambda):
                visit([child.body], _lambda_scope(child, inner), where)
            else:
                check_comprehension(child, inner, where)

    def visit(body, scope: set, where: str) -> None:
        check(list(_own_nodes(body)), scope, where)
        for node in _own_nodes(body):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                # A decorator and a default argument are evaluated where the def is,
                # not inside it: `@register(helper)` and `def f(x=default)` both need
                # names the enclosing scope has to bind.
                check(list(_own_nodes(node.decorator_list)), scope, where)
                check(list(_own_nodes(list(node.args.defaults)
                                      + [d for d in node.args.kw_defaults if d])),
                      scope, where)
                visit(node.body, _function_scope(node, scope), f"{where}.{node.name}")
            elif isinstance(node, ast.ClassDef):
                visit(node.body, scope | _bindings_in(node.body), f"{where}.{node.name}")
            elif isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp,
                                   ast.GeneratorExp)):
                check_comprehension(node, scope, where)
            elif isinstance(node, ast.Lambda):
                visit([node.body], _lambda_scope(node, scope), where)

    visit(tree.body, _module_scope(tree), "<module>")
    return problems


class TestEveryModuleAndItsNames(unittest.TestCase):
    def test_every_test_module_imports(self):
        failures = []
        for path, name in _modules():
            if not name.startswith("tests."):
                continue
            try:
                importlib.import_module(name)
            except Exception as exc:                      # noqa: BLE001 - reported
                failures.append(f"{name}: {type(exc).__name__}: {exc}")
        self.assertEqual(failures, [], f"test modules that cannot be imported: {failures}")

    def test_no_module_uses_a_name_its_scope_does_not_bind(self):
        failures = []
        for path, name in _modules():
            for problem in unbound_names(path.read_text(encoding="utf-8")):
                failures.append(f"{name}{problem}")
        self.assertEqual(failures, [], "names used but not bound: " + "; ".join(failures))

    def test_the_native_harness_decision_works_off_windows(self):
        from tests import test_phase1_uia_windows as native
        from core.host import grants
        decision = native._harness_decision("key.press")
        grant = grants.mint(decision, operation="key.press")
        self.assertEqual(grant.operation, "key.press")

    def test_the_native_harness_delivery_path_resolves_its_names(self):
        # The defect this file was written for, in the form it took: `grants` was
        # imported inside one test method and used inside `_deliver`. Reaching the
        # function is enough - it does not have to run to be checked.
        from tests import test_phase1_uia_windows as native
        import inspect
        source = inspect.getsource(native.TestRealEnterActivation._deliver)
        self.assertIn("grants.mint", source)
        self.assertFalse(unbound_names(inspect.getsource(native)), unbound_names(
            inspect.getsource(native)))


class TestTheCheckerItself(unittest.TestCase):
    """Two directions, because a checker that cannot fail is not a checker."""

    def test_a_function_local_import_used_in_another_function_is_reported(self):
        source = (
            "def one():\n"
            "    from core.host import grants\n"
            "    return grants\n"
            "\n"
            "def two():\n"
            "    return grants.mint(1)\n"
        )
        problems = unbound_names(source)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("'grants'", problems[0])
        self.assertIn(":6", problems[0])

    def test_the_same_name_imported_at_module_level_is_not_reported(self):
        source = (
            "from core.host import grants\n"
            "\n"
            "def one():\n"
            "    return grants\n"
            "\n"
            "def two():\n"
            "    return grants.mint(1)\n"
        )
        self.assertEqual(unbound_names(source), [])

    def test_a_name_bound_only_in_a_nested_function_is_reported_outside_it(self):
        source = (
            "def outer():\n"
            "    def inner():\n"
            "        local = 1\n"
            "        return local\n"
            "    return local\n"
        )
        problems = unbound_names(source)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("'local'", problems[0])

    def test_a_comprehension_variable_used_outside_it_is_reported(self):
        source = (
            "def f():\n"
            "    values = [item for item in range(3)]\n"
            "    return item\n"
        )
        problems = unbound_names(source)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("'item'", problems[0])

    def test_a_nested_comprehension_binds_its_own_variable(self):
        source = (
            "def f(accepted, produced):\n"
            "    return [v for v in produced\n"
            "            if not any(type(v) is type(c) and v == c for c in accepted)]\n"
        )
        self.assertEqual(unbound_names(source), [])

    def test_a_lambda_body_sees_its_own_arguments(self):
        source = (
            "def f():\n"
            "    return lambda item: item + 1\n"
        )
        self.assertEqual(unbound_names(source), [])

    def test_a_lambda_body_using_an_unknown_name_is_reported(self):
        source = (
            "def f():\n"
            "    return lambda item: item + missing\n"
        )
        problems = unbound_names(source)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("'missing'", problems[0])

    def test_a_decorator_and_a_default_argument_are_checked_where_they_run(self):
        source = (
            "def f():\n"
            "    @decorate\n"
            "    def inner(value=default):\n"
            "        return value\n"
            "    return inner\n"
        )
        problems = unbound_names(source)
        names = " ".join(problems)
        self.assertIn("'decorate'", names)
        self.assertIn("'default'", names)

    def test_a_closure_is_not_reported(self):
        source = (
            "def outer():\n"
            "    value = 1\n"
            "    def inner():\n"
            "        return value\n"
            "    return inner\n"
        )
        self.assertEqual(unbound_names(source), [])


if __name__ == "__main__":
    unittest.main()
