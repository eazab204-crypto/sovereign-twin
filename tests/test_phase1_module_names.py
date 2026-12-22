"""Every module in the tree can be imported, and its runtime names resolve.

The native suite is the only place the harness's decision helper runs, and it skips off
Windows - so a name that was never imported there raised NameError on the owner's machine
and nowhere else, and CI was green while the harness was dead. This file imports every
module on any platform and checks the names each one uses at runtime are names it has.

It is deliberately platform-blind: importing a module is not the same as calling into
Windows, and a module that cannot be imported is broken everywhere.
"""

import ast
import builtins
import importlib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _modules():
    for path in sorted(ROOT.rglob("*.py")):
        relative = path.relative_to(ROOT)
        if any(part in {".git", "__pycache__", "build", "dist"} for part in relative.parts):
            continue
        if relative.parts[0] not in {"core", "tests"}:
            continue
        yield path, ".".join(relative.with_suffix("").parts)


def _annotation_names(tree):
    """Every Name that sits inside an annotation, which is not a runtime use.

    With ``from __future__ import annotations`` an annotation is never evaluated, so a
    typing name used only there is not a name the module needs at runtime.
    """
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


def _bound_names(tree):
    """Every name this module binds anywhere: imports, defs, assignments, arguments."""
    bound = set(dir(builtins)) | {"__file__", "__name__", "__doc__", "__package__",
                                  "__spec__", "__loader__"}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(node.name)
            for argument in getattr(node.args, "args", []) if hasattr(node, "args") else []:
                bound.add(argument.arg)
        if isinstance(node, ast.Import):
            for alias in node.names:
                bound.add((alias.asname or alias.name).split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                bound.add(alias.asname or alias.name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            bound.add(node.id)
        elif isinstance(node, ast.arg):
            bound.add(node.arg)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            bound.update(node.names)
        elif isinstance(node, ast.comprehension):
            for child in ast.walk(node.target):
                if isinstance(child, ast.Name):
                    bound.add(child.id)
    return bound


class TestEveryModuleImportsAndItsNamesResolve(unittest.TestCase):
    def test_no_module_uses_a_name_it_never_bound(self):
        failures = []
        for path, name in _modules():
            tree = ast.parse(path.read_text(encoding="utf-8"))
            bound = _bound_names(tree)
            annotations = _annotation_names(tree)
            for node in ast.walk(tree):
                if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                    if id(node) in annotations:
                        continue
                    if node.id not in bound:
                        failures.append(f"{name}:{node.lineno} uses {node.id!r}, "
                                        "which nothing in that module binds")
        self.assertEqual(failures, [], "names used but never bound: " + "; ".join(failures))

    def test_every_test_module_imports(self):
        # Test modules are the ones CI runs; importing one must not depend on a desktop.
        failures = []
        for path, name in _modules():
            if not name.startswith("tests."):
                continue
            try:
                importlib.import_module(name)
            except Exception as exc:                      # noqa: BLE001 - reported
                failures.append(f"{name}: {type(exc).__name__}: {exc}")
        self.assertEqual(failures, [], f"test modules that cannot be imported: {failures}")

    def test_the_native_harness_decision_works_off_windows(self):
        # The exact failure the owner's machine hit: the helper ran only there, and it
        # called a name the module never imported.
        from tests import test_phase1_uia_windows as native
        from core.host import grants
        decision = native._harness_decision("key.press")
        grant = grants.mint(decision, operation="key.press")
        self.assertEqual(grant.operation, "key.press")


if __name__ == "__main__":
    unittest.main()
