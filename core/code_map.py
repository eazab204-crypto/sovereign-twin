"""A map of a Python tree, built from the syntax tree rather than from text.

Reading a repository as text answers "what is in this file". It cannot answer
"what calls this function", "what breaks if this changes" or "where is this
defined", because those are questions about structure. This module parses each
file with ``ast`` - no model call, no network, no execution - and keeps the
definitions, the calls between them and the file each one lives in.

It is deliberately a map and not a linter: it records what is there and refuses
to guess. A call whose target is not defined anywhere in the tree is kept with
``resolved = None`` rather than being dropped, so "I could not find it" is
visible instead of looking like "nothing calls it".
"""
from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

#: Directories that are never source: version control, caches, virtualenvs.
SKIP_DIRS = {".git", ".hg", ".svn", "__pycache__", ".mypy_cache", ".pytest_cache",
             ".ruff_cache", "node_modules", ".venv", "venv", "env", "site-packages",
             "build", "dist", ".tox"}
#: A tree larger than this is not mapped in one pass; the map says so.
MAX_FILES = 4000
MAX_FILE_BYTES = 2_000_000


@dataclass(frozen=True)
class Symbol:
    """One definition: where it is, what it is called, what it takes."""

    qualname: str
    name: str
    kind: str          # function | method | class
    module: str        # path relative to the root
    line: int
    args: Tuple[str, ...] = ()

    def as_dict(self) -> Dict[str, Any]:
        return {"qualname": self.qualname, "name": self.name, "kind": self.kind,
                "module": self.module, "line": self.line, "args": list(self.args)}


@dataclass(frozen=True)
class Call:
    """One call site: who called what, where, and whether the target was found."""

    caller: str
    callee: str
    module: str
    line: int
    resolved: Optional[str] = None

    def as_dict(self) -> Dict[str, Any]:
        return {"caller": self.caller, "callee": self.callee, "module": self.module,
                "line": self.line, "resolved": self.resolved}


@dataclass
class CodeMap:
    """Every definition and call site under one root, and the queries over them."""

    root: Path
    symbols: List[Symbol] = field(default_factory=list)
    calls: List[Call] = field(default_factory=list)
    modules: List[str] = field(default_factory=list)
    skipped: List[Dict[str, str]] = field(default_factory=list)
    truncated: bool = False
    _by_name: Dict[str, List[Symbol]] = field(default_factory=dict, repr=False)

    # ------------------------------------------------------------------ build
    @classmethod
    def build(cls, root: Any, *, max_files: int = MAX_FILES) -> "CodeMap":
        base = Path(root)
        if not base.exists() or not base.is_dir():
            raise FileNotFoundError(f"{root!r} is not a directory, so there is nothing to map")
        code_map = cls(root=base)
        files = sorted(path for path in base.rglob("*.py")
                       if not any(part in SKIP_DIRS or part.startswith(".")
                                  for part in path.relative_to(base).parts))
        if len(files) > max_files:
            code_map.truncated = True
            files = files[:max_files]
        for path in files:
            code_map._add_file(path)
        code_map._index()
        return code_map

    def _add_file(self, path: Path) -> None:
        # as_posix: a module name is data that other things compare, so it reads
        # the same on Windows as on Linux rather than carrying backslashes.
        relative = path.relative_to(self.root).as_posix()
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                self.skipped.append({"module": relative, "reason": "larger than the read cap"})
                return
            source = path.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(source, filename=relative)
        except (OSError, SyntaxError, ValueError) as exc:
            # A file that does not parse is recorded, not fatal: one broken file
            # in a tree must not make the map of the other thousand unavailable.
            self.skipped.append({"module": relative, "reason": f"{type(exc).__name__}: {exc}"})
            return
        self.modules.append(relative)
        self._walk(tree, relative, prefix="")

    def _walk(self, node: ast.AST, module: str, prefix: str) -> None:
        """Register every definition under ``node``, and every call exactly once.

        Two rules keep the counts honest: a function's own subtree is walked for
        calls once, by the function, and the walk for definitions does not descend
        into a body it has already claimed. Without that, a call inside a method
        was recorded twice - once for the method and once for the module - and the
        duplicate carried a qualname with a trailing dot.
        """
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                qualname = f"{prefix}{child.name}"
                self.symbols.append(Symbol(qualname, child.name, "class", module, child.lineno))
                self._walk(child, module, prefix=f"{qualname}.")
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qualname = f"{prefix}{child.name}"
                kind = "method" if prefix else "function"
                self.symbols.append(Symbol(
                    qualname, child.name, kind, module, child.lineno,
                    tuple(arg.arg for arg in child.args.args)))
                self._collect_calls(child, module, qualname)
                self._walk_definitions_only(child, module, prefix=f"{qualname}.")
            elif isinstance(node, ast.Module):
                # Top-level code that is not a definition runs at import time.
                self._collect_calls(child, module, "<module>")

    def _walk_definitions_only(self, node: ast.AST, module: str, prefix: str) -> None:
        """Nested definitions inside a body already walked for calls."""
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                qualname = f"{prefix}{child.name}"
                self.symbols.append(Symbol(qualname, child.name, "class", module, child.lineno))
                self._walk(child, module, prefix=f"{qualname}.")
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qualname = f"{prefix}{child.name}"
                self.symbols.append(Symbol(
                    qualname, child.name, "method", module, child.lineno,
                    tuple(arg.arg for arg in child.args.args)))
                self._collect_calls(child, module, qualname)
                self._walk_definitions_only(child, module, prefix=f"{qualname}.")
            else:
                self._walk_definitions_only(child, module, prefix=prefix)

    def _collect_calls(self, node: ast.AST, module: str, caller: str) -> None:
        """Calls directly in this body, not those of a nested definition."""
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if isinstance(child, ast.Call):
                target = child.func
                if isinstance(target, ast.Name):
                    name = target.id
                elif isinstance(target, ast.Attribute):
                    name = target.attr
                else:
                    name = ""
                if name:
                    self.calls.append(Call(caller=caller, callee=name, module=module,
                                           line=getattr(child, "lineno", 0)))
            self._collect_calls(child, module, caller)

    def _index(self) -> None:
        self._by_name = {}
        for symbol in self.symbols:
            self._by_name.setdefault(symbol.name, []).append(symbol)
        known = {symbol.qualname for symbol in self.symbols}
        resolved: List[Call] = []
        for call in self.calls:
            candidates = self._by_name.get(call.callee) or []
            target = candidates[0].qualname if len(candidates) == 1 else (
                call.callee if call.callee in known else None)
            resolved.append(Call(caller=call.caller, callee=call.callee, module=call.module,
                                 line=call.line, resolved=target))
        self.calls = resolved

    # ------------------------------------------------------------------ query
    def define(self, name: str) -> List[Symbol]:
        """Where a name is defined: exact qualname first, then by suffix."""
        wanted = str(name or "").strip()
        if not wanted:
            return []
        exact = [symbol for symbol in self.symbols if symbol.qualname == wanted]
        if exact:
            return exact
        return [symbol for symbol in self.symbols
                if symbol.name == wanted or symbol.qualname.endswith(f".{wanted}")]

    def callers(self, name: str) -> List[Call]:
        """Every call site that reaches this name, resolved or not."""
        wanted = str(name or "").strip()
        if not wanted:
            return []
        targets = {symbol.qualname for symbol in self.define(wanted)} or {wanted}
        return [call for call in self.calls
                if call.resolved in targets or call.callee == wanted]

    def impact(self, name: str, *, depth: int = 3, limit: int = 50) -> Dict[str, Any]:
        """What breaks if this changes: the callers, then their callers, and so on.

        Bounded by ``depth`` and ``limit`` so a hub function in a large tree cannot
        turn one question into the whole repository.
        """
        frontier = [str(name or "").strip()]
        seen: List[str] = []
        levels: List[Dict[str, Any]] = []
        for level in range(1, max(1, int(depth)) + 1):
            next_frontier: List[str] = []
            found: List[Dict[str, Any]] = []
            for current in frontier:
                for call in self.callers(current):
                    if call.caller in seen or call.caller in frontier:
                        continue
                    seen.append(call.caller)
                    found.append({"caller": call.caller, "module": call.module,
                                  "line": call.line})
                    next_frontier.append(call.caller)
                    if len(seen) >= limit:
                        break
                if len(seen) >= limit:
                    break
            if found:
                levels.append({"depth": level, "callers": found})
            frontier = next_frontier
            if not frontier or len(seen) >= limit:
                break
        return {"symbol": str(name or ""), "levels": levels, "count": len(seen),
                "truncated": len(seen) >= limit}

    def outline(self, path: str) -> List[Symbol]:
        """Every definition in one file, in the order they appear."""
        wanted = str(path or "").replace("\\", "/").lstrip("./")
        return [symbol for symbol in self.symbols if symbol.module == wanted]

    def summary(self) -> Dict[str, Any]:
        kinds: Dict[str, int] = {}
        for symbol in self.symbols:
            kinds[symbol.kind] = kinds.get(symbol.kind, 0) + 1
        unresolved = sum(1 for call in self.calls if call.resolved is None)
        return {"root": str(self.root), "modules": len(self.modules),
                "symbols": len(self.symbols), "kinds": kinds,
                "calls": len(self.calls), "unresolved_calls": unresolved,
                "skipped": self.skipped[:20], "truncated": self.truncated}
