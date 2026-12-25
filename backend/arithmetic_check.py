"""Recompute the numeric equalities written in an answer, such as "\\frac{73}{10} = 7.4", without any LLM."""

from __future__ import annotations

import ast
import math
import re
from fractions import Fraction

_MATH_SPAN_RE = re.compile(r"\$\$?([^$]+)\$\$?|\\\((.+?)\\\)", re.DOTALL)
# A new statement starts here, so the two sides are not one chain of equalities.
_BREAK_RE = re.compile(
    r"\\(?:Longrightarrow|Leftrightarrow|Rightarrow|rightarrow|implies|iff|to|qquad|quad|leqslant|geqslant|leq?|geq?|neq?)"
    r"(?![A-Za-z])|\\\\|[;<>≤≥≠⇒⇔→\n]|,\s"
)
_EQUAL_RE = re.compile(r"(=|\\approx(?![A-Za-z])|\\simeq(?![A-Za-z])|≈|≃)")
_NUMBER = r"\d+(?:\.\d+)?"
_FRAC_RE = re.compile(r"\\[dt]?frac\s*(?:\{([^{}]*)\}|(\d))\s*(?:\{([^{}]*)\}|(\d))")
_SQRT_RE = re.compile(r"\\sqrt\s*(?:\{([^{}]*)\}|(\d))")
_COUNT_RE = re.compile(
    r"([CA])\s*(?:_\{?(\d+)\}?\s*\^\{?(\d+)\}?|\^\{?(\d+)\}?\s*_\{?(\d+)\}?)|P_\{?(\d+)\}?(?![\d}\s]*\^)|\\d?binom\{(\d+)\}\{(\d+)\}"
)
_PLAIN_RE = re.compile(r"^(?:[0-9+\-*/().\s,]|C\(|A\(|P\(|R\()+$")
# "P(2)" or "R(6)" is the value of a function. Only C(n,k) and A(n,k), with two arguments, are counting formulas.
_FUNCTION_VALUE_RE = re.compile(r"[PR]\s*\(|[CA]\s*\([^(),]*\)")
_LITERAL_RE = re.compile(rf"^\(?\s*([+-]?{_NUMBER})\s*\)?$")
# The text may quote a false statement on purpose, e.g. when teaching propositions or common mistakes.
_QUOTED_FALSE_RE = re.compile(r"\bsai\b|không đúng|phủ định|mệnh đề|nhầm", re.IGNORECASE)
_MAX_LENGTH = 200


def _to_expression(segment: str) -> str | None:
    """Rewrite one side of an equality as a plain arithmetic expression, or return None when it is not numeric."""
    text = re.sub(r"\\text\{[^{}]*\}\s*$", "", segment.strip()).strip().rstrip(".,")
    if _FUNCTION_VALUE_RE.search(text.replace("\\left", "")):
        return None
    text = text.replace("\u2212", "-").replace("\\left", "").replace("\\right", "").replace("\\,", "").replace("\\!", "")
    text = _COUNT_RE.sub(
        lambda m: f"P({m[6]})" if m[6] else f"C({m[7]},{m[8]})" if m[7] else f"{m[1]}({m[2] or m[5]},{m[3] or m[4]})", text,
    )
    for _ in range(4):  # innermost first, so nested fractions and roots unfold
        before = text
        text = _SQRT_RE.sub(lambda m: f"R({m[1] or m[2]})", text)
        text = _FRAC_RE.sub(lambda m: f"(({m[1] or m[2]})/({m[3] or m[4]}))", text)
        if text == before:
            break
    text = re.sub(r"\\times|\\cdot|\\ast|×|·", "*", text).replace("\\div", "/").replace(":", "/")
    text = re.sub(r"(?<![\d.])(\d{1,3})\s*!", r"P(\1)", text)
    text = re.sub(r"\^\s*\{\s*(-?\d+)\s*\}|\^\s*(\d)", lambda m: f"**({m[1] or m[2]})", text)
    text = re.sub(rf"({_NUMBER})\s*(?:\\%|%)", r"(\1/100)", text)
    text = re.sub(r"(?<![\d,(])(\d+),(\d+)(?![\d,)])", r"\1.\2", text)  # Vietnamese decimal comma
    text = re.sub(r"([\d)])\s*(?=[(CAPR])", r"\1*", re.sub(r"\)\s*(?=\d)", ")*", text))
    text = text.strip()
    return text if text and len(text) <= _MAX_LENGTH and _PLAIN_RE.match(text) and re.search(r"\d", text) else None


def _evaluate(node: ast.AST) -> Fraction | float:
    if isinstance(node, ast.Expression):
        return _evaluate(node.body)
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return Fraction(str(node.value))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        value = _evaluate(node.operand)
        return -value if isinstance(node.op, ast.USub) else value
    if isinstance(node, ast.BinOp):
        left, right = _evaluate(node.left), _evaluate(node.right)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            return left / right
        if isinstance(node.op, ast.Pow) and right == int(right) and abs(right) <= 20 and abs(left) <= 10**6:
            return left ** int(right)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        values = [_evaluate(arg) for arg in node.args]
        if node.func.id == "R" and len(values) == 1 and values[0] >= 0:
            root = math.sqrt(values[0])
            return Fraction(round(root)) if Fraction(round(root)) ** 2 == values[0] else root
        if all(value == int(value) and 0 <= value <= 100 for value in values):
            numbers = [int(value) for value in values]
            if node.func.id == "P" and len(numbers) == 1:
                return Fraction(math.factorial(numbers[0]))
            if node.func.id == "C" and len(numbers) == 2:
                return Fraction(math.comb(*numbers))
            if node.func.id == "A" and len(numbers) == 2:
                return Fraction(math.perm(*numbers))
    raise ValueError("Not a plain arithmetic expression.")


def _value(expression: str) -> Fraction | float | None:
    try:
        return _evaluate(ast.parse(expression, mode="eval"))
    except (ValueError, SyntaxError, ZeroDivisionError, OverflowError, TypeError, RecursionError):
        return None


def _agree(left: str, right: str, approximate: bool) -> bool:
    """Compare two sides, allowing only the rounding a person would accept."""
    a, b = _value(left), _value(right)
    if a is None or b is None or a == b:
        return True
    difference = abs(float(a) - float(b))
    rounded_input = "." in left
    literal = _LITERAL_RE.match(right)
    if literal is None:
        exact = isinstance(a, Fraction) and isinstance(b, Fraction) and not rounded_input and "." not in right
        return not exact and difference <= max(0.01 * abs(float(a)), 1e-9)
    if re.fullmatch(r"\(?\s*[+-]?\d{1,3}(?:\.\d{3})+\s*\)?", right) and a == _value(right.replace(".", "")):
        return True  # 1.000 written for one thousand
    decimals = len(literal[1].partition(".")[2])
    unit = 10.0**-decimals
    if rounded_input:
        return difference <= max(unit, 0.01 * abs(float(a)))
    if isinstance(a, Fraction) and (a * 10**decimals).denominator == 1:
        return False  # the exact value fits in these digits, so nothing had to be rounded
    return (decimals > 0 or approximate) and difference < unit


def find_wrong_equalities(text: str) -> list[str]:
    """Return each numeric equality in the text whose two sides differ, with the value it should have."""
    wrong: list[str] = []
    for line in re.split(r"\n(?=[^$]*(?:\$[^$]*\$[^$]*)*$)", text):
        for match in _MATH_SPAN_RE.finditer(line):
            around = line[max(0, match.start() - 60):match.end() + 60]
            if _QUOTED_FALSE_RE.search(around):
                continue
            for statement in _BREAK_RE.split(match[1] or match[2]):
                parts = _EQUAL_RE.split(statement)
                for index in range(0, len(parts) - 2, 2):
                    left, right = _to_expression(parts[index]), _to_expression(parts[index + 2])
                    if left is None or right is None or _agree(left, right, parts[index + 1] != "="):
                        continue
                    value = _value(left)
                    shown = str(value) if isinstance(value, Fraction) and value.denominator == 1 else f"{float(value):.4g}"
                    finding = f"{parts[index].strip()} = {shown}, không phải {parts[index + 2].strip()}"
                    if finding not in wrong:
                        wrong.append(finding)
    return wrong
