from __future__ import annotations

import ast
import math
import re
from pathlib import Path

import pytest

from neon.skills import SkillError, SkillRegistry
from neon.skills import calculator as calculator_module
from neon.skills.calculator import calculator, evaluate, format_number


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("2 + 2", 4),
        ("(2 + 3) * 4", 20),
        ("2 ^ 10", 1024),
        ("2 ** 0.5", math.sqrt(2)),
        ("10 / 4", 2.5),
        ("7 // 2", 3),
        ("7 % 3", 1),
        ("-3 + +5", 2),
        ("sqrt(16)", 4.0),
        ("abs(-7.5)", 7.5),
        ("round(3.14159, 2)", 3.14),
        ("round(2.5)", 2),
        ("max(1, 9, 3)", 9),
        ("min(4, 2)", 2),
        ("floor(2.7)", 2),
        ("ceil(2.1)", 3),
        ("log10(1000)", 3.0),
        ("log(e)", 1.0),
        ("log2(8)", 3.0),
        ("exp(0)", 1.0),
        ("sin(0) + cos(0) + tan(0)", 1.0),
        ("pi * 2", math.tau),
        ("tau", math.tau),
        ("3 × 4", 12),
        ("8 ÷ 2", 4.0),
        ("5 − 3", 2),
        ("1e3 + 1", 1001.0),
        ("2 + 2 =", 4),
        ("2 ** -2", 0.25),
        ("2 ** 1000", 2**1000),
        ("(-2) ** 3", -8),
    ],
)
def test_valid_expressions(expression: str, expected: float) -> None:
    assert evaluate(expression) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("expression", "output"),
    [
        ("10/4", "10/4 = 2.5"),
        ("10/2", "10/2 = 5"),
        ("0.1 + 0.2", "0.1 + 0.2 = 0.3"),
        (" 2^64 ", "2^64 = 18446744073709551616"),
        ("1/3", "1/3 = 0.333333333333"),
        ("1e20 * 3", "1e20 * 3 = 3e+20"),
    ],
)
def test_output_format(expression: str, output: str) -> None:
    assert calculator(expression) == output


def test_format_number() -> None:
    assert format_number(7) == "7"
    assert format_number(7.0) == "7"
    assert format_number(-0.5) == "-0.5"
    assert format_number(1e16) == "1e+16"


@pytest.mark.parametrize(
    ("expression", "message"),
    [
        ("__import__('os').system('echo hacked')", "unknown function"),
        ("open('secrets.txt')", "unknown function"),
        ("eval('1+1')", "unknown function"),
        ("(1).__class__", "Attribute is not allowed"),
        ("lambda: 1", "Lambda is not allowed"),
        ("[1, 2]", "List is not allowed"),
        ("'a' * 3", "only numbers are allowed"),
        ("True + 1", "only numbers are allowed"),
        ("x + 1", "unknown name 'x'"),
        ("1 if 1 else 2", "IfExp is not allowed"),
        ("2 < 3", "Compare is not allowed"),
        ("1 << 10", "LShift is not supported"),
        ("2 & 3", "BitAnd is not supported"),
        ("~5", "Invert is not supported"),
        ("not 1", "Not is not supported"),
        ("sqrt(x=4)", "keyword arguments"),
        ("max(*[1, 2])", "Starred is not allowed"),
        ("math.sqrt(4)", "unknown function"),
        ("sqrt()", "needs between 1 and"),
        ("round(1, 2, 3)", "wrong number of arguments for round()"),
        ("min(5)", "wrong number of arguments for min()"),
        ("", "empty"),
        ("   ", "empty"),
        ("=", "empty"),
        ("1 +", "could not understand"),
        ("2 +* 3", "could not understand"),
        ("1" * 400, "too long"),
        ("9 ** 9 ** 9", "too large"),
        ("10 ** 100000", "too large"),
        ("2 ** 5000 * 2 ** 5001", "too large"),
        ("1.5 ** 100000", "too large"),
        ("1e308 * 10", "not a finite number"),
        ("exp(1000)", "too large"),
        ("1/0", "division by zero"),
        ("5 // 0", "division by zero"),
        ("5 % 0", "division by zero"),
        ("sqrt(-1)", "math error"),
        ("log(0)", "math error"),
        ("(-8) ** 0.5", "not a real number"),
        ("round(1.5, 1000000000)", "round() takes"),
        ("round(1.5, 2.5)", "round() takes"),
        ("1j", "only numbers are allowed"),
    ],
)
def test_rejected_expressions(expression: str, message: str) -> None:
    with pytest.raises(SkillError, match=re.escape(message)):
        evaluate(expression)


def test_errors_reach_the_model_as_error_results(registry: SkillRegistry) -> None:
    result = registry.execute("calculator", {"expression": "__import__('os')"})
    assert not result.ok
    assert result.output.startswith("Error: unknown function")
    ok = registry.execute("calculator", {"expression": 6})  # numbers are coerced to text
    assert ok.ok and ok.output == "6 = 6"


def test_calculator_never_calls_eval_or_exec() -> None:
    tree = ast.parse(Path(calculator_module.__file__).read_text(encoding="utf-8"))
    called = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert not called & {"eval", "exec", "compile", "__import__"}
