"""Deriving a correction from the failure, instead of being handed one.

The failure already says almost everything needed to fix it: the function the failing
assertion called, the arguments it was called with, the value it produced, and the
value the test expected. What is left is the body.

So this module does not guess. It reads the function from the syntax tree, requires
that its body is a single return of a simple expression, reads the arguments off the
call as literals, and then evaluates a small bounded set of candidate expressions over
those arguments - the arithmetic combinations of the parameters, and nothing else. A
candidate that produces the expected value is a correction; a candidate set with none,
or with more than one, is a refusal with the reason.

Three things make that honest rather than clever:

* nothing in the project is executed - the candidates are evaluated by this module's
  own arithmetic over literal values, not by calling the code;
* a body that is not one simple expression is refused, not rewritten;
* two candidates that both produce the expected value are a refusal, because "one of
  these two" is not a diagnosis.

It is narrow on purpose. It fixes a defect of the shape "this expression computes the
wrong thing", which is the shape a deliberately introduced defect usually has, and it
says so when the defect is not that shape.
"""
from __future__ import annotations

import ast
import itertools
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.workforce.project import Project, ProjectError

#: How many candidates one derivation may try. Bounded so a function with eight
#: parameters cannot turn a refusal into a search.
MAX_CANDIDATES = 120

#: The largest exponent this module will evaluate. 64 keeps a candidate cheap: the
#: point of the bound is that a derivation cannot become a computation.
MAX_EXPONENT = 64

#: The largest result, in decimal digits, a candidate may produce. Past this the value
#: is not a number anybody's function returns, and computing it is work done on
#: somebody else's machine for nothing.
MAX_DIGITS = 4096

#: The binary operators a candidate may use, and how each is evaluated here.
_BINARY = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
    ast.FloorDiv: lambda a, b: a // b,
    ast.Mod: lambda a, b: a % b,
    ast.Pow: None,  # replaced below by a bounded power; see _power
}

#: How each operator is written when a candidate becomes source.
_SYMBOL = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/",
           ast.FloorDiv: "//", ast.Mod: "%", ast.Pow: "**"}


class DerivationError(ValueError):
    """The failure is not one this module can derive a correction for."""


@dataclass(frozen=True)
class Correction:
    """A derived correction: the file, the new text, and what it was derived from."""

    path: str
    content: str
    expression: str
    arguments: Tuple[Any, ...]
    expected: Any
    actual: Any

    def as_dict(self) -> Dict[str, Any]:
        return {"path": self.path, "expression": self.expression,
                "arguments": list(self.arguments), "expected": self.expected,
                "actual": self.actual, "derived": True}


def _power(base: Any, exponent: Any) -> Any:
    """A bounded power: an exponent out of range is a refusal, not a long wait."""
    if isinstance(exponent, float) or isinstance(base, float):
        raise DerivationError("a candidate raises a float to a power, which this module "
                              "does not evaluate")
    if abs(int(exponent)) > MAX_EXPONENT:
        raise DerivationError(
            f"a candidate raises to the power {exponent}, past the {MAX_EXPONENT} this "
            "module evaluates")
    if abs(int(base)) > 10 ** 6:
        raise DerivationError(f"a candidate raises the base {base}, which is too large to "
                              "raise to a power here")
    return int(base) ** int(exponent)


_BINARY[ast.Pow] = _power


def _bounded(value: Any) -> Any:
    """Refuse a result too large to be a value anybody's function returns."""
    if isinstance(value, int) and not isinstance(value, bool):
        if value.bit_length() > MAX_DIGITS * 4:
            raise DerivationError(
                f"a candidate produced an integer of about {value.bit_length() // 3} digits, "
                f"past the {MAX_DIGITS} this module allows")
    return value


def _literal(text: str) -> Any:
    try:
        return ast.literal_eval(str(text).strip())
    except (ValueError, SyntaxError):
        raise DerivationError(f"{text!r} is not a literal value, so it cannot be used as an "
                             "argument without running something")


def _evaluate(expression: str, env: Dict[str, Any]) -> Any:
    """Evaluate one candidate expression over literal values, and nothing else.

    A small arithmetic evaluator rather than ``eval``: the candidates are built by this
    module from a fixed operator table, and a real ``eval`` would be a door where a
    window was needed.
    """
    tree = ast.parse(expression, mode="eval")
    return _eval_node(tree.body, env)


def _eval_node(node: ast.AST, env: Dict[str, Any]) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id not in env:
            raise DerivationError(f"{node.id!r} is not one of the function's arguments")
        return env[node.id]
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
        left = _eval_node(node.left, env)
        right = _eval_node(node.right, env)
        try:
            return _bounded(_BINARY[type(node.op)](left, right))
        except ZeroDivisionError:
            raise DerivationError(
                f"a candidate divides by zero for these arguments ({left!r} and {right!r})")
        except (OverflowError, ValueError, TypeError) as exc:
            raise DerivationError(f"a candidate could not be evaluated: {exc}")
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_eval_node(node.operand, env)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        name = node.func.id
        values = [_eval_node(argument, env) for argument in node.args]
        if name == "abs" and len(values) == 1:
            return abs(values[0])
        if name == "min" and values:
            return min(values)
        if name == "max" and values:
            return max(values)
        if name == "sum" and len(values) == 1:
            return sum(values)
    raise DerivationError("the candidate expression is not one this module evaluates")


def _candidates(parameters: Sequence[str]) -> List[str]:
    """The expressions worth trying, in a fixed order, bounded by MAX_CANDIDATES."""
    names = [str(name) for name in parameters]
    found: List[str] = list(names)
    for left, right in itertools.permutations(names, 2):
        # Only the operators whose order changes the answer are tried both ways. A
        # commutative operator written backwards is the same correction spelled
        # differently, and offering it twice turns a determined answer into an
        # ambiguous one for no reason.
        commutative = left < right
        for symbol in ("+", "-", "*", "/", "//", "%", "**"):
            if symbol in ("+", "*") and not commutative:
                continue
            found.append(f"{left} {symbol} {right}")
    for name in names:
        found.extend([f"abs({name})", f"-{name}"])
    if len(names) >= 2:
        joined = ", ".join(names)
        found.extend([f"min({joined})", f"max({joined})", f"sum(({joined},))"])
    return found[:MAX_CANDIDATES]


def _function_at(tree: ast.AST, line: int) -> Optional[ast.AST]:
    """The function whose ``def`` is at ``line``, or None."""
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.lineno == line:
            return node
    return None


def _call_in(source: str, symbol: str) -> Optional[ast.Call]:
    """The first call to ``symbol`` in a line of source, as a node."""
    try:
        tree = ast.parse(source.strip(), mode="eval")
    except SyntaxError:
        return None
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                and node.func.id == symbol:
            return node
    return None


def derive_correction(project: Project, diagnosis: Dict[str, Any]) -> Correction:
    """Derive the corrected text for the failure ``diagnosis`` describes."""
    if not isinstance(diagnosis, dict) or not diagnosis.get("located"):
        raise DerivationError("there is no located failure to derive a correction from")
    symbol = str(diagnosis.get("symbol") or "").strip()
    if not symbol:
        raise DerivationError(
            "the failing line names no function the map could resolve, so there is nothing "
            "to correct")
    definition = str(diagnosis.get("definition_file") or "").strip()
    definition_line = int(diagnosis.get("definition_line") or 0)
    if not definition or definition_line <= 0:
        raise DerivationError("the failure does not say which definition to correct")

    expected = _literal(diagnosis.get("expected"))
    actual = _literal(diagnosis.get("actual"))
    call = _call_in(str(diagnosis.get("source_line") or ""), symbol)
    if call is None:
        raise DerivationError(
            f"the failing line does not call {symbol!r} in a form this module can read")
    arguments: List[Any] = []
    for node in call.args:
        try:
            arguments.append(ast.literal_eval(node))
        except (ValueError, SyntaxError):
            raise DerivationError(
                f"the call passes {ast.dump(node)[:40]!r}, which is not a literal, so the "
                "correction cannot be derived without running the project's code")

    text = project.read_text(definition)
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        raise DerivationError(f"{definition} does not parse: {exc}")
    function = _function_at(tree, definition_line)
    if function is None:
        raise DerivationError(
            f"no function starts at {definition}:{definition_line}, so the line the failure "
            "points at is not a definition this module can rewrite")
    body = [node for node in function.body if not isinstance(node, ast.Expr)
            or not isinstance(getattr(node, "value", None), ast.Constant)]
    if len(body) != 1 or not isinstance(body[0], ast.Return) or body[0].value is None:
        raise DerivationError(
            f"{symbol!r} has a body this module does not rewrite: it wants exactly one "
            "return of one expression")
    current = body[0].value
    parameters = [argument.arg for argument in function.args.args]
    if len(arguments) != len(parameters):
        raise DerivationError(
            f"{symbol!r} takes {len(parameters)} argument(s) and the failing call passed "
            f"{len(arguments)}")

    env = dict(zip(parameters, arguments))
    matches: List[Tuple[str, Any]] = []
    tried = 0
    for candidate in _candidates(parameters):
        tried += 1
        try:
            value = _evaluate(candidate, env)
        except DerivationError:
            # An arithmetic failure in one candidate is that candidate being wrong, not
            # the derivation failing: the next candidate is tried.
            continue
        except (ZeroDivisionError, OverflowError, ValueError, TypeError):
            continue
        if value == expected:
            matches.append((candidate, value))
    if not matches:
        raise DerivationError(
            f"none of the {tried} candidate expressions yields {expected!r} for "
            f"{dict(env)}; the defect is not one this module derives")
    distinct = {candidate for candidate, _ in matches}
    if len(distinct) > 1:
        raise DerivationError(
            f"{len(distinct)} candidate expressions yield {expected!r} for {dict(env)} "
            f"({sorted(distinct)}); the correction is not determined, so none is applied")

    expression = matches[0][0]
    current_source = ast.get_source_segment(text, current) or ""
    if not current_source:
        raise DerivationError(f"the return expression in {definition} could not be read")
    lines = text.splitlines(keepends=True)
    index = current.lineno - 1
    line = lines[index]
    if current_source not in line:
        raise DerivationError(
            f"the expression in {definition}:{current.lineno} is not on one line, and this "
            "module only rewrites a one-line return")
    lines[index] = line.replace(current_source, expression, 1)
    corrected = "".join(lines)
    if corrected == text:
        raise DerivationError(f"the derived expression is the one already in {definition}")
    return Correction(path=definition, content=corrected, expression=expression,
                      arguments=tuple(arguments), expected=expected, actual=actual)
