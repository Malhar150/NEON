"""Skill: a safe calculator.

Expressions are parsed with :mod:`ast` and evaluated by walking the tree with
an explicit allow-list of operators, functions and constants. ``eval()`` is
never used, so input like ``__import__('os')`` is simply rejected.
"""

from __future__ import annotations

import ast
import math
import operator
from typing import Any, Callable

from neon.skills.registry import SkillError, skill

MAX_EXPRESSION_LENGTH = 300
MAX_INT_BITS = 10_000  # about 3,000 decimal digits
MAX_FUNCTION_ARGS = 20

_BINARY_OPS: dict[type[ast.operator], Callable[[Any, Any], Any]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}
_UNARY_OPS: dict[type[ast.unaryop], Callable[[Any], Any]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}
_FUNCTIONS: dict[str, Callable[..., Any]] = {
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "sqrt": math.sqrt,
    "floor": math.floor,
    "ceil": math.ceil,
    "exp": math.exp,
    "log": math.log,
    "log10": math.log10,
    "log2": math.log2,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
}
_CONSTANTS: dict[str, float] = {"pi": math.pi, "e": math.e, "tau": math.tau}
_REPLACEMENTS = {"^": "**", "×": "*", "÷": "/", "−": "-"}


def evaluate(expression: str) -> int | float:
    """Safely evaluate an arithmetic expression. Raises :class:`SkillError`."""
    text = expression.strip()
    for old, new in _REPLACEMENTS.items():
        text = text.replace(old, new)
    text = text.rstrip("=").strip()
    if not text:
        raise SkillError("the expression is empty")
    if len(text) > MAX_EXPRESSION_LENGTH:
        raise SkillError(f"the expression is too long (max {MAX_EXPRESSION_LENGTH} characters)")
    try:
        tree = ast.parse(text, mode="eval")
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        raise SkillError(f"could not understand {expression.strip()!r} as a math expression") from None
    try:
        return _eval(tree.body)
    except SkillError:
        raise
    except ZeroDivisionError:
        raise SkillError("division by zero") from None
    except OverflowError:
        raise SkillError("the result is too large") from None
    except (ValueError, TypeError) as exc:
        raise SkillError(f"math error: {exc}") from None
    except RecursionError:
        raise SkillError("the expression is nested too deeply") from None


def format_number(value: int | float) -> str:
    if isinstance(value, int):
        return str(value)
    if value.is_integer() and abs(value) < 1e15:
        return str(int(value))
    return f"{value:.12g}"


def _eval(node: ast.AST) -> int | float:
    if isinstance(node, ast.Constant):
        value = node.value
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise SkillError(f"only numbers are allowed, not {value!r}")
        return _check(value)
    if isinstance(node, ast.BinOp):
        left = _eval(node.left)
        right = _eval(node.right)
        if isinstance(node.op, ast.Pow):
            return _check(_power(left, right))
        op = _BINARY_OPS.get(type(node.op))
        if op is None:
            raise SkillError(f"the operator {type(node.op).__name__} is not supported")
        return _check(op(left, right))
    if isinstance(node, ast.UnaryOp):
        op = _UNARY_OPS.get(type(node.op))
        if op is None:
            raise SkillError(f"the operator {type(node.op).__name__} is not supported")
        return _check(op(_eval(node.operand)))
    if isinstance(node, ast.Name):
        if node.id in _CONSTANTS:
            return _CONSTANTS[node.id]
        raise SkillError(f"unknown name {node.id!r}")
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in _FUNCTIONS:
            raise SkillError(
                "unknown function; available: " + ", ".join(sorted(_FUNCTIONS))
            )
        if node.keywords:
            raise SkillError("keyword arguments are not supported")
        if not node.args or len(node.args) > MAX_FUNCTION_ARGS:
            raise SkillError(f"{node.func.id}() needs between 1 and {MAX_FUNCTION_ARGS} arguments")
        args = [_eval(arg) for arg in node.args]
        name = node.func.id
        if name == "round" and len(args) == 2 and (
            not isinstance(args[1], int) or abs(args[1]) > 15
        ):
            raise SkillError("round() takes a whole number of digits between -15 and 15")
        try:
            return _check(_FUNCTIONS[name](*args))
        except TypeError:
            raise SkillError(f"wrong number of arguments for {name}()") from None
    raise SkillError(f"{type(node).__name__} is not allowed in a calculation")


def _power(base: int | float, exponent: int | float) -> int | float:
    # Exact integer powers can get huge; refuse before computing them.
    # (Float powers raise OverflowError on their own, which evaluate() reports.)
    if isinstance(base, int) and isinstance(exponent, int) and exponent > 0 and abs(base) > 1:
        if exponent * (abs(base).bit_length() - 1) > MAX_INT_BITS:
            raise SkillError("the result is too large")
    return base**exponent


def _check(value: Any) -> int | float:
    if isinstance(value, complex):
        raise SkillError("the result is not a real number")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SkillError("the result is not a number")
    if isinstance(value, int) and value.bit_length() > MAX_INT_BITS:
        raise SkillError("the result is too large")
    if isinstance(value, float) and not math.isfinite(value):
        raise SkillError("the result is not a finite number")
    return value


@skill(
    name="calculator",
    description=(
        "Evaluate an arithmetic expression exactly. Supports + - * / // % ** (or ^), "
        "parentheses, sqrt, abs, round, min, max, floor, ceil, exp, log, log10, log2, "
        "sin, cos, tan and the constants pi, e and tau. Use it for any calculation."
    ),
    parameters={
        "type": "object",
        "properties": {
            "expression": {
                "type": "string",
                "description": "The expression to evaluate, for example '(2 + 3) * 4' or 'sqrt(16)'.",
            }
        },
        "required": ["expression"],
    },
)
def calculator(expression: str) -> str:
    result = evaluate(expression)
    return f"{expression.strip()} = {format_number(result)}"
