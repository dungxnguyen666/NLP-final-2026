"""Deterministic SymPy verification for whitelisted math problems (TV3 Step 2)."""

from __future__ import annotations

import ast
import concurrent.futures
import re
import time
from itertools import combinations
from typing import Any

from sympy import Rational, binomial, factorial, ff, simplify, sqrt

from .schemas import (
    NUMERIC_EXPRESSION_PATTERN,
    BinomialTermSpec,
    ClassicalProbabilitySpec,
    CombinatoricsSpec,
    FiniteSetSpec,
    LessonPlan,
    LinearInequalityPointSpec,
    MathVerificationResult,
    MathVerificationSpec,
    NumberLike,
    NumericExpressionSpec,
    QuadraticRootsSpec,
    QuadraticVertexSpec,
    SampleStatsSpec,
    TierTask,
    _parse_rational,
)

_NUMERIC_EXPR_RE = re.compile(NUMERIC_EXPRESSION_PATTERN)
_MAX_EXPR_LENGTH = 120
_MAX_AST_NODES = 128
_MAX_POW_EXPONENT = 20
_MAX_POW_BASE_BITS = 256
_MAX_RATIONAL_BITS = 10000

_LATEX_FRAC_ARG = r"(?:\{\s*([+-]?\d+(?:\.\d+)?)\s*\}|(\d))"
_LATEX_FRAC_RE = re.compile(
    rf"\\(?:d|t)?frac\s*{_LATEX_FRAC_ARG}\s*{_LATEX_FRAC_ARG}"
)
_NUMERIC_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_/.])([+-]?\d+(?:/\d+|\.\d+)?)(?![A-Za-z0-9_/]|(?:\.\d))"
)
_VI_DECIMAL_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_/.,])([+-]?\d+),(\d+)(?![A-Za-z0-9_/,]|(?:\.\d))"
)
_PERCENT_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_/.])([+-]?\d+(?:\.\d+)?)\s*%")
_VI_PERCENT_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_/.,])([+-]?\d+),(\d+)\s*%")
_COEFF_VAR_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_/.])([+-]?\d+(?:/\d+|\.\d+)?)(?=\s*\*?\s*[A-Za-z])"
)
_VI_COEFF_VAR_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_/.,])([+-]?\d+),(\d+)(?=\s*\*?\s*[A-Za-z])"
)
_NUM_COEFF_PART = r"(?:\(\s*\d+(?:/\d+|\.\d+)?\s*\)|\d+(?:/\d+|\.\d+)?)"
_QUADRATIC_POLY_RE = re.compile(
    rf"(?<![A-Za-z_])([+-]?\s*(?:{_NUM_COEFF_PART}\s*\*?\s*)?)x\s*(?:\^(?:2|\{{2\}})|\*\*2|²)"
    rf"(?:\s*([+-]\s*(?:{_NUM_COEFF_PART}\s*\*?\s*)?)x(?![\w\^]))?"
    rf"(?:\s*([+-]\s*{_NUM_COEFF_PART}))?",
    re.UNICODE,
)
_VERTEX_COORD_RE = re.compile(
    r"(?:đỉnh(?:\s+[A-Z])?|(?<![A-Za-z_])I)\s*\(\s*([+-]?\d+(?:/\d+|\.\d+)?)\s*[;,]\s*([+-]?\d+(?:/\d+|\.\d+)?)\s*\)",
    re.IGNORECASE | re.UNICODE,
)
_COMBINATORICS_CALL_RE = re.compile(
    r"(?<![A-Za-z_])([CAP])\s*\(\s*(\d+)\s*(?:,\s*(\d+)\s*)?\)"
)
_COMBINATORICS_LATEX_RE = re.compile(
    r"(?<![A-Za-z_])(?:([CA])_\{?(\d+)\}?\^\{?(\d+)\}?|([CA])\^\{?(\d+)\}?_\{?(\d+)\}?|(P)_\{?(\d+)\}?)(?![A-Za-z0-9_])"
)
_POINT_COORD_RE = re.compile(
    r"(?:điểm\s+[A-Z]|(?<![A-Za-z_])[MNP])\s*\(\s*([+-]?\d+(?:/\d+|\.\d+)?)\s*[;,]\s*([+-]?\d+(?:/\d+|\.\d+)?)\s*\)",
    re.IGNORECASE | re.UNICODE,
)
_BRACE_SET_RE = re.compile(r"(?<![\^_A-Za-z])\{([^{}]*)\}")
_BRACKET_LIST_RE = re.compile(r"\[([^\[\]]*)\]")
_BINOMIAL_POWER_RE = re.compile(r"\)\s*\^\s*(?:\{(\d+)\}|(\d+))")
_BINOMIAL_K_RE = re.compile(r"(?<![A-Za-z_])k\s*=\s*(\d+)")
_QUAD_ROOT_ASSIGN_RE = re.compile(
    r"(?<![A-Za-z_])x(?:_?[12])?\s*=\s*([+-]?\d+(?:/\d+|\.\d+)?)",
    re.IGNORECASE,
)
_PROB_TOTAL_OMEGA_RE = re.compile(r"n\s*\(\s*(?:\\Omega|Ω)\s*\)\s*=\s*(\d+)", re.IGNORECASE)
_PROB_TOTAL_VI_RE = re.compile(r"(\d+)\s+kết\s+quả\s+đồng\s+khả\s+năng", re.IGNORECASE | re.UNICODE)
_PROB_FAV_VI_RE = re.compile(r"(\d+)\s+kết\s+quả\s+thuận\s+lợi", re.IGNORECASE | re.UNICODE)
_INEQ_NEG_RE = re.compile(
    r"không\s+(?:thuộc\s+miền\s+nghiệm|là\s+nghiệm|thỏa\s+mãn)",
    re.IGNORECASE | re.UNICODE,
)
_INEQ_POS_RE = re.compile(
    r"(?<!không\s)(?:thuộc\s+miền\s+nghiệm|là\s+nghiệm|thỏa\s+mãn)",
    re.IGNORECASE | re.UNICODE,
)


def _to_rational(value: NumberLike) -> Rational:
    """Convert any NumberLike value into an exact SymPy Rational via Fraction."""
    frac = _parse_rational(value)
    return Rational(frac.numerator, frac.denominator)


def _check_rational_size(value: Rational) -> Rational:
    if value.p.bit_length() > _MAX_RATIONAL_BITS or value.q.bit_length() > _MAX_RATIONAL_BITS:
        raise OverflowError("Intermediate rational value exceeds safe bit-length limit.")
    return value


def _matches_declared(computed: Rational, declared: NumberLike) -> bool:
    """Compare exactly, but accept a declared decimal that is the computed value rounded to the same digits."""
    expected = _to_rational(declared)
    difference = simplify(computed - expected)
    if difference == 0:
        return True
    decimals = len(str(declared).strip().partition(".")[2]) if re.fullmatch(r"\s*[+-]?\d+\.\d+\s*", str(declared)) else 0
    # Half a unit in the last place; whole numbers must be exact.
    return decimals > 0 and abs(difference) <= Rational(1, 2 * 10**decimals)


def _format_rational(value: Rational) -> str:
    simplified = simplify(value)
    return str(simplified)


def _format_quadratic_poly(a: Rational, b: Rational, c: Rational) -> str:
    """Format a*x^2 + b*x + c cleanly for Vietnamese problem statements."""
    terms: list[str] = []

    def _add_term(coeff: Rational, var_part: str) -> None:
        if coeff == 0:
            return
        sign = "-" if coeff < 0 else "+"
        abs_c = abs(coeff)
        if not var_part:
            body = str(abs_c)
        elif abs_c == 1:
            body = var_part
        elif abs_c.q != 1:
            body = f"({abs_c}){var_part}"
        else:
            body = f"{abs_c}{var_part}"

        if not terms:
            terms.append(f"-{body}" if sign == "-" else body)
        else:
            terms.append(f" {sign} {body}")

    _add_term(a, "x^2")
    _add_term(b, "x")
    _add_term(c, "")
    return "".join(terms) if terms else "0"


def _format_linear_2var(a: Rational, b: Rational) -> str:
    """Format a*x + b*y cleanly for Vietnamese inequality statements."""
    terms: list[str] = []
    for coeff, var in ((a, "x"), (b, "y")):
        if coeff == 0:
            continue
        sign = "-" if coeff < 0 else "+"
        abs_c = abs(coeff)
        if abs_c == 1:
            body = var
        elif abs_c.q != 1:
            body = f"({abs_c}){var}"
        else:
            body = f"{abs_c}{var}"
        if not terms:
            terms.append(f"-{body}" if sign == "-" else body)
        else:
            terms.append(f" {sign} {body}")
    return "".join(terms) if terms else "0"


def _eval_numeric_ast(node: ast.AST, counter: list[int]) -> Rational:
    """Safely evaluate a strictly whitelisted arithmetic AST using exact Rationals."""
    counter[0] += 1
    if counter[0] > _MAX_AST_NODES:
        raise ValueError("Arithmetic expression exceeds maximum AST complexity.")

    if isinstance(node, ast.Expression):
        return _eval_numeric_ast(node.body, counter)

    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise ValueError(f"Unsupported constant in arithmetic expression: {node.value!r}")
        return _check_rational_size(_to_rational(node.value))

    if isinstance(node, ast.UnaryOp):
        operand = _eval_numeric_ast(node.operand, counter)
        if isinstance(node.op, ast.UAdd):
            return operand
        if isinstance(node.op, ast.USub):
            return -operand
        raise ValueError(f"Unsupported unary operator: {type(node.op).__name__}")

    if isinstance(node, ast.BinOp):
        left = _eval_numeric_ast(node.left, counter)
        right = _eval_numeric_ast(node.right, counter)

        if isinstance(node.op, ast.Add):
            return _check_rational_size(left + right)
        if isinstance(node.op, ast.Sub):
            return _check_rational_size(left - right)
        if isinstance(node.op, ast.Mult):
            return _check_rational_size(left * right)
        if isinstance(node.op, ast.Div):
            if right == 0:
                raise ZeroDivisionError("Division by zero in numeric expression.")
            return _check_rational_size(left / right)
        if isinstance(node.op, ast.Pow):
            if right.q != 1:
                raise ValueError("Exponent must be an integer in numeric_expression.")
            exp = int(right)
            if abs(exp) > _MAX_POW_EXPONENT:
                raise ValueError(
                    f"Exponent {exp} exceeds safe bound [-{_MAX_POW_EXPONENT}, {_MAX_POW_EXPONENT}]."
                )
            if left.p.bit_length() > _MAX_POW_BASE_BITS or left.q.bit_length() > _MAX_POW_BASE_BITS:
                raise OverflowError("Base of power operation exceeds safe bit-length limit.")
            if left == 0 and exp < 0:
                raise ZeroDivisionError("Zero raised to a negative power.")
            return _check_rational_size(left**exp)

        raise ValueError(f"Unsupported binary operator: {type(node.op).__name__}")

    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        numbers = [arg.value for arg in node.args if isinstance(arg, ast.Constant) and type(arg.value) is int]
        if len(numbers) != len(node.args) or len(numbers) != {"C": 2, "A": 2, "P": 1}.get(node.func.id):
            raise ValueError("Only C(n,k), A(n,k) and P(n) with whole numbers are supported.")
        return _check_rational_size(Rational(_count(node.func.id, *numbers)))

    raise ValueError(f"Unsupported AST node: {type(node).__name__}")


def _count(operation: str, n: int, k: int | None = None) -> int:
    """C(n, k), A(n, k) or P(n) within the range used at school."""
    if not (0 <= n <= 100):
        raise ValueError("Parameter 'n' must satisfy 0 <= n <= 100.")
    if operation == "P":
        return int(factorial(n))
    if k is None or not (0 <= k <= n):
        raise ValueError(f"Operation '{operation}' requires 0 <= k <= n.")
    return int(binomial(n, k)) if operation == "C" else int(ff(n, k))


def _verify_quadratic_vertex(spec: QuadraticVertexSpec) -> MathVerificationResult:
    a = _to_rational(spec.a)
    b = _to_rational(spec.b)
    c = _to_rational(spec.c)
    if a == 0:
        raise ValueError("Coefficient 'a' must be non-zero for quadratic_vertex.")

    expected_x = _to_rational(spec.expected_x)
    expected_y = _to_rational(spec.expected_y)

    x_v = simplify(-b / (2 * a))
    y_v = simplify(a * x_v**2 + b * x_v + c)

    passed = simplify(x_v - expected_x) == 0 and simplify(y_v - expected_y) == 0
    computed_ans = {"x": _format_rational(x_v), "y": _format_rational(y_v)}
    expected_ans = {"x": _format_rational(expected_x), "y": _format_rational(expected_y)}
    poly = _format_quadratic_poly(a, b, c)
    reason = (
        f"Đỉnh của y = {poly} là ({computed_ans['x']}; {computed_ans['y']}); "
        f"đáp án khai báo ({expected_ans['x']}; {expected_ans['y']})."
    )
    return MathVerificationResult(
        status="PASS" if passed else "FAIL",
        problem_type=spec.problem_type,
        computed_answer=computed_ans,
        expected_answer=expected_ans,
        reason=reason,
    )


def _dedupe_sympy_exprs(exprs: list[Any]) -> list[Any]:
    unique: list[Any] = []
    for expr in exprs:
        s_expr = simplify(expr)
        if not any(simplify(s_expr - existing) == 0 for existing in unique):
            unique.append(s_expr)
    return unique


def _verify_quadratic_roots(spec: QuadraticRootsSpec) -> MathVerificationResult:
    """Verify real root set of a*x^2 + b*x + c = 0.

    Normalization rule:
    - Delta < 0: empty set [].
    - Delta = 0: single distinct root [-b/(2a)]; if expected_roots repeats the double
      root (e.g. [1, 1]), it normalizes to the distinct root set [1] and passes.
    - Delta > 0: two distinct real roots compared as an unordered set via sympy.simplify.
    """
    a = _to_rational(spec.a)
    b = _to_rational(spec.b)
    c = _to_rational(spec.c)
    if a == 0:
        raise ValueError("Coefficient 'a' must be non-zero for quadratic_roots.")

    delta = b**2 - 4 * a * c
    if delta < 0:
        computed_roots: list[Any] = []
    elif delta == 0:
        computed_roots = [simplify(-b / (2 * a))]
    else:
        r1 = simplify((-b - sqrt(delta)) / (2 * a))
        r2 = simplify((-b + sqrt(delta)) / (2 * a))
        computed_roots = [r2, r1] if a < 0 else [r1, r2]

    expected_exprs = _dedupe_sympy_exprs([_to_rational(val) for val in spec.expected_roots])

    if len(computed_roots) != len(expected_exprs):
        passed = False
    else:
        remaining = list(expected_exprs)
        passed = True
        for root in computed_roots:
            match_idx = next(
                (idx for idx, exp in enumerate(remaining) if simplify(root - exp) == 0),
                None,
            )
            if match_idx is None:
                passed = False
                break
            remaining.pop(match_idx)

    computed_ans = [str(r) for r in computed_roots]
    expected_ans = [str(r) for r in expected_exprs]
    poly = _format_quadratic_poly(a, b, c)
    reason = (
        f"Tập nghiệm thực của {poly} = 0 là {computed_ans} (Delta = {delta}); "
        f"đáp án khai báo {expected_ans}."
    )
    return MathVerificationResult(
        status="PASS" if passed else "FAIL",
        problem_type=spec.problem_type,
        computed_answer=computed_ans,
        expected_answer=expected_ans,
        reason=reason,
    )


def _verify_combinatorics(spec: CombinatoricsSpec) -> MathVerificationResult:
    n = spec.n
    k = spec.k
    if spec.operation not in ("C", "A", "P"):
        raise ValueError(f"Unsupported combinatorics operation: {spec.operation!r}")
    if spec.operation == "P" and k is not None and k != n:
        raise ValueError("Operation 'P' requires k to be omitted or equal to n.")
    computed = _count(spec.operation, n, k)
    expr_label = f"P({n})" if spec.operation == "P" else f"{spec.operation}({n}, {k})"

    passed = computed == spec.expected_value
    return MathVerificationResult(
        status="PASS" if passed else "FAIL",
        problem_type=spec.problem_type,
        computed_answer=computed,
        expected_answer=spec.expected_value,
        reason=f"Giá trị của {expr_label} là {computed}; đáp án khai báo {spec.expected_value}.",
    )


def _verify_numeric_expression(spec: NumericExpressionSpec) -> MathVerificationResult:
    expr = spec.expression.strip()
    if not expr or len(expr) > _MAX_EXPR_LENGTH or not _NUMERIC_EXPR_RE.match(expr):
        raise ValueError("Expression fails numeric whitelist validation.")

    tree = ast.parse(expr, mode="eval")
    computed = simplify(_eval_numeric_ast(tree, [0]))
    expected = _to_rational(spec.expected_value)
    passed = _matches_declared(computed, spec.expected_value)

    return MathVerificationResult(
        status="PASS" if passed else "FAIL",
        problem_type=spec.problem_type,
        computed_answer=_format_rational(computed),
        expected_answer=_format_rational(expected),
        reason=(
            f"Biểu thức '{expr}' có giá trị {_format_rational(computed)}; "
            f"đáp án khai báo {_format_rational(expected)}."
        ),
    )


def _canonicalize_set(items: list[int | str]) -> list[int | str]:
    seen: set[tuple[str, int | str]] = set()
    result: list[int | str] = []
    for item in items:
        if isinstance(item, bool) or not isinstance(item, (int, str)):
            raise ValueError(f"Unsupported finite_set element type: {type(item).__name__}")
        key = ("int", item) if isinstance(item, int) else ("str", item)
        if key not in seen:
            seen.add(key)
            result.append(item)
    return sorted(result, key=lambda v: (0, v) if isinstance(v, int) else (1, v))


_INTERVAL_ELEMENT_RE = re.compile(r"[<>≤≥∞]|\\(?:le|ge|lt|gt|infty|mathbb)|^[\[\]].*[;,]|[;,].*[\[\]]$")
_PAIR_ELEMENT_RE = re.compile(r"^\(.*[;,].*\)$")


def _describes_interval(spec: FiniteSetSpec) -> bool:
    """Tell whether an infinite set such as "(-2;3]" or "1 < x <= 3" was declared as a single set element."""
    elements = [value.strip() for value in (*spec.set_a, *spec.set_b, *spec.expected_set) if isinstance(value, str)]
    if any(_INTERVAL_ELEMENT_RE.search(value) for value in elements):
        return True
    # "(1;3)" may also be a point, but one lone pair on each side is how a model writes two open intervals.
    return len(spec.set_a) == len(spec.set_b) == 1 and all(
        isinstance(value, str) and _PAIR_ELEMENT_RE.match(value.strip()) for value in (*spec.set_a, *spec.set_b)
    )


def _verify_finite_set(spec: FiniteSetSpec) -> MathVerificationResult:
    if _describes_interval(spec):
        # Comparing intervals as plain labels would reject a correct answer or confirm a wrong one.
        return MathVerificationResult(
            status="UNSUPPORTED",
            problem_type=spec.problem_type,
            reason="Phép toán trên khoảng, đoạn hoặc nửa khoảng chưa được kiểm chứng tự động; cần giáo viên soát đáp án.",
        )
    set_a_list = _canonicalize_set(spec.set_a)
    set_b_list = _canonicalize_set(spec.set_b)
    expected_list = _canonicalize_set(spec.expected_set)

    keys_a = {("int" if isinstance(v, int) else "str", v) for v in set_a_list}
    keys_b = {("int" if isinstance(v, int) else "str", v) for v in set_b_list}

    if spec.operation == "union":
        result_keys = keys_a | keys_b
    elif spec.operation == "intersection":
        result_keys = keys_a & keys_b
    elif spec.operation == "difference":
        result_keys = keys_a - keys_b
    else:
        raise ValueError(f"Unsupported finite_set operation: {spec.operation!r}")

    computed_list = sorted(
        (val for _, val in result_keys),
        key=lambda v: (0, v) if isinstance(v, int) else (1, v),
    )
    expected_keys = {("int" if isinstance(v, int) else "str", v) for v in expected_list}
    passed = result_keys == expected_keys

    return MathVerificationResult(
        status="PASS" if passed else "FAIL",
        problem_type=spec.problem_type,
        computed_answer=computed_list,
        expected_answer=expected_list,
        reason=(
            f"Phép toán '{spec.operation}' cho kết quả {computed_list}; "
            f"đáp án khai báo {expected_list}."
        ),
    )


def _verify_binomial_term(spec: BinomialTermSpec) -> MathVerificationResult:
    """Verify coefficient of the k-th term using C(n, k) * coeff_a**(n - k) * coeff_b**k.

    Convention aligned with Toan 10 KNTT expansion:
        (coeff_a * x + coeff_b)^n = sum_{k=0..n} C(n, k) * coeff_a^(n-k) * coeff_b^k * x^(n-k).
    """
    n, k = spec.n, spec.k
    if not (0 <= k <= n <= 20):
        raise ValueError("BinomialTermSpec requires 0 <= k <= n <= 20.")

    a = _to_rational(spec.coeff_a)
    b = _to_rational(spec.coeff_b)
    expected = _to_rational(spec.expected_coeff)

    computed = simplify(Rational(int(binomial(n, k))) * (a ** (n - k)) * (b**k))
    passed = simplify(computed - expected) == 0

    return MathVerificationResult(
        status="PASS" if passed else "FAIL",
        problem_type=spec.problem_type,
        computed_answer=_format_rational(computed),
        expected_answer=_format_rational(expected),
        reason=(
            f"Hệ số C({n}, {k}) * ({a})^({n - k}) * ({b})^{k} = {_format_rational(computed)}; "
            f"đáp án khai báo {_format_rational(expected)}."
        ),
    )


def _verify_sample_stats(spec: SampleStatsSpec) -> MathVerificationResult:
    if not spec.values:
        raise ValueError("SampleStatsSpec requires at least one value.")

    vals = [_to_rational(v) for v in spec.values]
    expected = _to_rational(spec.expected_value)

    if spec.metric == "mean":
        computed = simplify(sum(vals, Rational(0)) / Rational(len(vals)))
    elif spec.metric == "median":
        ordered = sorted(vals)
        m = len(ordered)
        mid = m // 2
        if m % 2 == 1:
            computed = ordered[mid]
        else:
            computed = simplify((ordered[mid - 1] + ordered[mid]) / Rational(2))
    else:
        raise ValueError(f"Unsupported sample_stats metric: {spec.metric!r}")

    passed = _matches_declared(computed, spec.expected_value)
    return MathVerificationResult(
        status="PASS" if passed else "FAIL",
        problem_type=spec.problem_type,
        computed_answer=_format_rational(computed),
        expected_answer=_format_rational(expected),
        reason=(
            f"Giá trị {spec.metric} của mẫu là {_format_rational(computed)}; "
            f"đáp án khai báo {_format_rational(expected)}."
        ),
    )


def _verify_classical_probability(spec: ClassicalProbabilitySpec) -> MathVerificationResult:
    if spec.total <= 0 or spec.favorable < 0 or spec.favorable > spec.total:
        raise ValueError("ClassicalProbabilitySpec requires 0 <= favorable <= total and total > 0.")

    expected = _to_rational(spec.expected_probability)
    if expected < 0 or expected > 1:
        raise ValueError("Probability must lie in [0, 1].")

    computed = Rational(spec.favorable, spec.total)
    passed = _matches_declared(computed, spec.expected_probability)

    return MathVerificationResult(
        status="PASS" if passed else "FAIL",
        problem_type=spec.problem_type,
        computed_answer=_format_rational(computed),
        expected_answer=_format_rational(expected),
        reason=(
            f"Xác suất {spec.favorable}/{spec.total} = {_format_rational(computed)}; "
            f"đáp án khai báo {_format_rational(expected)}."
        ),
    )


def _verify_linear_inequality_point(spec: LinearInequalityPointSpec) -> MathVerificationResult:
    a = _to_rational(spec.a)
    b = _to_rational(spec.b)
    c = _to_rational(spec.c)
    if a == 0 and b == 0:
        raise ValueError("Coefficients 'a' and 'b' cannot both be zero for linear_inequality_point.")
    x = _to_rational(spec.x)
    y = _to_rational(spec.y)

    lhs = simplify(a * x + b * y)
    rhs = c

    if spec.relation == "<":
        in_region = bool(lhs < rhs)
    elif spec.relation == "<=":
        in_region = bool(lhs <= rhs)
    elif spec.relation == ">":
        in_region = bool(lhs > rhs)
    elif spec.relation == ">=":
        in_region = bool(lhs >= rhs)
    else:
        raise ValueError(f"Unsupported inequality relation: {spec.relation!r}")

    passed = in_region is spec.expected_in_region
    return MathVerificationResult(
        status="PASS" if passed else "FAIL",
        problem_type=spec.problem_type,
        computed_answer=in_region,
        expected_answer=spec.expected_in_region,
        reason=(
            f"Tại ({x}; {y}), vế trái = {_format_rational(lhs)} so với vế phải {_format_rational(rhs)} "
            f"cho quan hệ '{spec.relation}' -> {in_region}; khai báo {spec.expected_in_region}."
        ),
    )


def _dispatch_verify(spec: MathVerificationSpec) -> MathVerificationResult:
    if isinstance(spec, QuadraticVertexSpec):
        return _verify_quadratic_vertex(spec)
    if isinstance(spec, QuadraticRootsSpec):
        return _verify_quadratic_roots(spec)
    if isinstance(spec, CombinatoricsSpec):
        return _verify_combinatorics(spec)
    if isinstance(spec, NumericExpressionSpec):
        return _verify_numeric_expression(spec)
    if isinstance(spec, FiniteSetSpec):
        return _verify_finite_set(spec)
    if isinstance(spec, BinomialTermSpec):
        return _verify_binomial_term(spec)
    if isinstance(spec, SampleStatsSpec):
        return _verify_sample_stats(spec)
    if isinstance(spec, ClassicalProbabilitySpec):
        return _verify_classical_probability(spec)
    if isinstance(spec, LinearInequalityPointSpec):
        return _verify_linear_inequality_point(spec)

    ptype = getattr(spec, "problem_type", "unsupported")
    return MathVerificationResult(
        status="UNSUPPORTED",
        problem_type=str(ptype),
        reason=f"Dạng toán '{ptype}' chưa nằm trong danh sách whitelisted.",
    )


def verify_math(
    spec: MathVerificationSpec,
    *,
    timeout_ms: int = 1000,
) -> MathVerificationResult:
    """Verify a whitelisted math specification without executing arbitrary LLM expressions."""
    start = time.perf_counter()
    problem_type = str(getattr(spec, "problem_type", "unknown"))

    if timeout_ms <= 0:
        elapsed = round((time.perf_counter() - start) * 1000.0, 3)
        return MathVerificationResult(
            status="ERROR",
            problem_type=problem_type,
            reason=f"Giới hạn timeout_ms={timeout_ms} không hợp lệ hoặc hết thời gian ngay lập tức.",
            elapsed_ms=elapsed,
        )

    executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    future = executor.submit(_dispatch_verify, spec)
    try:
        result = future.result(timeout=timeout_ms / 1000.0)
    except concurrent.futures.TimeoutError:
        executor.shutdown(wait=False, cancel_futures=True)
        elapsed = round((time.perf_counter() - start) * 1000.0, 3)
        return MathVerificationResult(
            status="ERROR",
            problem_type=problem_type,
            reason=f"Kiểm chứng toán học vượt quá giới hạn thời gian ({timeout_ms} ms).",
            elapsed_ms=elapsed,
        )
    except Exception as exc:
        executor.shutdown(wait=False, cancel_futures=True)
        elapsed = round((time.perf_counter() - start) * 1000.0, 3)
        return MathVerificationResult(
            status="ERROR",
            problem_type=problem_type,
            reason=f"Lỗi khi tính toán kiểm chứng ({type(exc).__name__}): {exc}",
            elapsed_ms=elapsed,
        )
    else:
        executor.shutdown(wait=False, cancel_futures=True)
        elapsed = round((time.perf_counter() - start) * 1000.0, 3)
        return result.model_copy(update={"elapsed_ms": elapsed})


def verify_plan_math(
    plan: LessonPlan,
    *,
    timeout_ms: int = 1000,
) -> list[MathVerificationResult]:
    """Verify every tier task inside a lesson plan and classify UNSUPPORTED items explicitly."""
    results: list[MathVerificationResult] = []
    for act in plan.activities:
        for tier in act.tiers:
            if tier.verification is None:
                results.append(
                    MathVerificationResult(
                        status="UNSUPPORTED",
                        problem_type="unsupported",
                        activity_id=act.id,
                        tier=tier.tier,
                        reason=(
                            f"Nhiệm vụ tầng '{tier.tier}' của hoạt động '{act.id}' không có "
                            "cấu trúc verification được hỗ trợ; cần giáo viên/Critic rà soát thủ công."
                        ),
                        elapsed_ms=0.0,
                    )
                )
            else:
                res = verify_math(tier.verification, timeout_ms=timeout_ms)
                results.append(
                    res.model_copy(update={"activity_id": act.id, "tier": tier.tier})
                )
    return results


def render_problem_text(spec: MathVerificationSpec) -> str:
    """Render a deterministic Vietnamese problem statement directly from a verified spec."""
    if isinstance(spec, QuadraticVertexSpec):
        poly = _format_quadratic_poly(_to_rational(spec.a), _to_rational(spec.b), _to_rational(spec.c))
        return f"Tìm tọa độ đỉnh của parabol y = {poly}."

    if isinstance(spec, QuadraticRootsSpec):
        poly = _format_quadratic_poly(_to_rational(spec.a), _to_rational(spec.b), _to_rational(spec.c))
        return f"Tìm tập nghiệm thực của phương trình {poly} = 0."

    if isinstance(spec, CombinatoricsSpec):
        if spec.operation == "C":
            return f"Tính số tổ hợp chập {spec.k} của {spec.n} phần tử: C({spec.n}, {spec.k})."
        if spec.operation == "A":
            return f"Tính số chỉnh hợp chập {spec.k} của {spec.n} phần tử: A({spec.n}, {spec.k})."
        return f"Tính số hoán vị của {spec.n} phần tử: P({spec.n})."

    if isinstance(spec, NumericExpressionSpec):
        return f"Tính giá trị của biểu thức số học: {spec.expression.strip()}."

    if isinstance(spec, FiniteSetSpec):
        op_map = {
            "union": ("hợp", "∪"),
            "intersection": ("giao", "∩"),
            "difference": ("hiệu", "\\"),
        }
        vi_name, symbol = op_map[spec.operation]
        a_str = "{" + ", ".join(str(x) for x in spec.set_a) + "}"
        b_str = "{" + ", ".join(str(x) for x in spec.set_b) + "}"
        return f"Cho A = {a_str} và B = {b_str}. Tìm tập {vi_name} A {symbol} B."

    if isinstance(spec, BinomialTermSpec):
        a = _to_rational(spec.coeff_a)
        b = _to_rational(spec.coeff_b)
        b_str = f" + {b}" if b >= 0 else f" - {abs(b)}"
        return (
            f"Tìm hệ số của số hạng thứ k = {spec.k} (ứng với a^(n-k)*b^k) trong khai triển "
            f"({a}x{b_str})^{spec.n}."
        )

    if isinstance(spec, SampleStatsSpec):
        metric_vi = "số trung bình cộng" if spec.metric == "mean" else "trung vị"
        vals = ", ".join(str(v) for v in spec.values)
        return f"Tính {metric_vi} của mẫu số liệu: [{vals}]."

    if isinstance(spec, ClassicalProbabilitySpec):
        return (
            f"Trong phép thử có {spec.total} kết quả đồng khả năng và {spec.favorable} kết quả thuận lợi, "
            "tính xác suất của biến cố."
        )

    if isinstance(spec, LinearInequalityPointSpec):
        lhs = _format_linear_2var(_to_rational(spec.a), _to_rational(spec.b))
        c = _to_rational(spec.c)
        return (
            f"Kiểm tra điểm M({spec.x}; {spec.y}) có thuộc miền nghiệm của bất phương trình "
            f"{lhs} {spec.relation} {c} hay không."
        )

    raise ValueError(f"Unsupported spec type for rendering: {type(spec).__name__}")


def _replace_latex_frac(match: re.Match[str]) -> str:
    raw_num = match.group(1) or match.group(2)
    raw_den = match.group(3) or match.group(4)
    if not raw_num or not raw_den:
        return match.group(0)
    try:
        num = _to_rational(raw_num)
        den = _to_rational(raw_den)
        if den == 0:
            return match.group(0)
        return _format_rational(num / den)
    except ValueError:
        return match.group(0)


def _normalize_latex_math(text: str) -> str:
    """Normalize common LaTeX fraction/delimiter notation into plain rational tokens."""
    normalized = text.replace("\u2212", "-")
    normalized = normalized.replace(r"\left(", "(").replace(r"\right)", ")")
    normalized = normalized.replace(r"\left[", "[").replace(r"\right]", "]")
    normalized = normalized.replace(r"\left\{", "{").replace(r"\right\}", "}")
    normalized = normalized.replace(r"\{", "{").replace(r"\}", "}")
    normalized = normalized.replace(r"\cdot", "*").replace(r"\times", "*")
    normalized = normalized.replace(r"\%", "%")
    normalized = _LATEX_FRAC_RE.sub(_replace_latex_frac, normalized)
    normalized = re.sub(r"-\s*-(\d)", r"+\1", normalized)
    normalized = re.sub(r"\+\s*-(\d)", r"-\1", normalized)
    return normalized


def _extract_numeric_tokens(
    text: str,
    *,
    include_coeff_var: bool = False,
    include_percent: bool = False,
) -> list[Rational]:
    """Extract exact Rational numeric tokens (including LaTeX \\frac/\\dfrac/\\tfrac and Vietnamese decimals)."""
    norm = _normalize_latex_math(text)
    tokens: list[Rational] = []
    for match in _NUMERIC_TOKEN_RE.finditer(norm):
        try:
            tokens.append(_to_rational(match.group(1)))
        except ValueError:
            continue
    for match in _VI_DECIMAL_TOKEN_RE.finditer(norm):
        try:
            tokens.append(_to_rational(f"{match.group(1)}.{match.group(2)}"))
        except ValueError:
            continue
    if include_coeff_var:
        for match in _COEFF_VAR_TOKEN_RE.finditer(norm):
            try:
                tokens.append(_to_rational(match.group(1)))
            except ValueError:
                continue
        for match in _VI_COEFF_VAR_TOKEN_RE.finditer(norm):
            try:
                tokens.append(_to_rational(f"{match.group(1)}.{match.group(2)}"))
            except ValueError:
                continue
    if include_percent:
        for match in _PERCENT_TOKEN_RE.finditer(norm):
            try:
                tokens.append(_to_rational(match.group(1)) / Rational(100))
            except ValueError:
                continue
        for match in _VI_PERCENT_TOKEN_RE.finditer(norm):
            try:
                tokens.append(_to_rational(f"{match.group(1)}.{match.group(2)}") / Rational(100))
            except ValueError:
                continue
    return tokens


def _parse_coeff_token(raw: str | None, default_sign: int = 1) -> Rational | None:
    if raw is None:
        return Rational(0)
    cleaned = raw.replace(" ", "").replace("*", "").replace("(", "").replace(")", "")
    if cleaned in ("", "+"):
        return Rational(default_sign)
    if cleaned == "-":
        return Rational(-1)
    try:
        return _to_rational(cleaned)
    except ValueError:
        return None


def _extract_quadratic_coeffs(text: str) -> list[tuple[Rational, Rational, Rational]]:
    norm = _normalize_latex_math(text)
    found: list[tuple[Rational, Rational, Rational]] = []
    for match in _QUADRATIC_POLY_RE.finditer(norm):
        a = _parse_coeff_token(match.group(1))
        b = _parse_coeff_token(match.group(2)) if match.group(2) is not None else Rational(0)
        c = _parse_coeff_token(match.group(3)) if match.group(3) is not None else Rational(0)
        if a is None or b is None or c is None or a == 0:
            continue
        found.append((a, b, c))
    return found


def _canonicalize_set_element_for_text(item: int | str) -> tuple[str, Any]:
    if isinstance(item, int) and not isinstance(item, bool):
        return ("num", Rational(item))
    if isinstance(item, str):
        cleaned = _normalize_latex_math(item).strip().strip("'\"")
        try:
            return ("num", _to_rational(cleaned))
        except ValueError:
            return ("str", cleaned)
    return ("str", str(item))


def _extract_brace_sets(text: str) -> list[set[tuple[str, Any]]]:
    norm = _normalize_latex_math(text)
    extracted: list[set[tuple[str, Any]]] = []
    for match in _BRACE_SET_RE.finditer(norm):
        body = match.group(1).strip()
        if any(marker in body for marker in ("|", ":", "\\in", "∈", "∀", "∃")):
            continue
        if not body:
            extracted.append(set())
            continue
        elems: set[tuple[str, Any]] = set()
        for raw_part in re.split(r"[;,]", body):
            token = raw_part.strip().strip("'\"")
            if not token:
                continue
            elems.add(_canonicalize_set_element_for_text(token))
        if elems:
            extracted.append(elems)
    return extracted


def _detect_set_operations(text: str) -> set[str]:
    lower = text.lower()
    ops: set[str] = set()
    if "∪" in text or r"\cup" in lower or re.search(r"(?<!\w)hợp(?!\w)", lower):
        ops.add("union")
    if "∩" in text or r"\cap" in lower or re.search(r"(?<!\w)giao(?!\w)", lower):
        ops.add("intersection")
    if (
        r"\setminus" in lower
        or re.search(r"(?<!\w)hiệu(?!\w)", lower)
        or re.search(r"\b[A-Z]\s*\\\s*[A-Z]\b", text)
    ):
        ops.add("difference")
    return ops


_VIETNAMESE_COUNTS = {
    "một": 1, "hai": 2, "ba": 3, "bốn": 4, "năm": 5, "sáu": 6, "bảy": 7, "tám": 8, "chín": 9, "mười": 10,
}
_COUNT_WORD_RE = re.compile(rf"(?<!\w)(?:{'|'.join(_VIETNAMESE_COUNTS)})(?!\w)", re.IGNORECASE)
_COUNT_CONDITION_RE = re.compile(
    r"(?<!\w)(?:có\s+cả|ít\s+nhất|nhiều\s+nhất|tối\s+thiểu|tối\s+đa|không\s+quá|cạnh\s+nhau|xen\s+kẽ)(?!\w)",
    re.IGNORECASE,
)
_SECOND_QUESTION_RE = re.compile(r"(?<!\w)Câu\s*2(?!\d)", re.IGNORECASE)
_QUESTION_LABEL_RE = re.compile(r"(?<!\w)Câu\s*\d+", re.IGNORECASE)


def _counting_story_warning(task: str, spec: CombinatoricsSpec) -> str | None:
    """Check that one C/A/P formula can describe a counting task written in words.

    SymPy only recomputes the declared formula. If that formula is not the task, a wrong answer would still PASS.
    """
    story = _QUESTION_LABEL_RE.sub(" ", task)
    digits = [int(value) for value in _extract_numeric_tokens(story) if value.is_integer and value >= 0]
    numbers = digits + [_VIETNAMESE_COUNTS[word.lower()] for word in _COUNT_WORD_RE.findall(story)]
    # n may be given, be a total ("6 nam và 4 nữ"), or be the length of a list ("các chữ số 1, 3, 5, 7").
    totals = {*numbers, len(digits), *(sum(group) for size in (2, 3) for group in combinations(numbers[:12], size))}
    if spec.n not in totals or (spec.k is not None and spec.k not in numbers):
        return (
            f"Đề không có dữ kiện ứng với công thức kiểm chứng ({spec.operation}, n={spec.n}, k={spec.k}); "
            "kết quả SymPy có thể thuộc một bài toán khác."
        )
    if _COUNT_CONDITION_RE.search(_SECOND_QUESTION_RE.split(task, maxsplit=1)[0]):
        return (
            f"Đề có điều kiện chọn hoặc xếp, nhưng kiểm chứng chỉ dùng một công thức "
            f"({spec.operation}, n={spec.n}, k={spec.k})."
        )
    return None


def counting_formula_warning(tier: TierTask) -> str | None:
    """Say why the declared C/A/P formula does not describe the task, whatever result it gives."""
    spec = tier.verification
    if not isinstance(spec, CombinatoricsSpec):
        return None
    norm_task = _normalize_latex_math(tier.task)
    calls: list[tuple[str, int, int | None]] = []
    for op, raw_n, raw_k in _COMBINATORICS_CALL_RE.findall(norm_task):
        if op in ("C", "A") and raw_k:
            calls.append((op, int(raw_n), int(raw_k)))
        elif op == "P" and not raw_k:
            calls.append((op, int(raw_n), None))
    for m in _COMBINATORICS_LATEX_RE.finditer(norm_task):
        if m.group(1):
            calls.append((m.group(1), int(m.group(2)), int(m.group(3))))
        elif m.group(4):
            calls.append((m.group(4), int(m.group(6)), int(m.group(5))))
        elif m.group(7):
            calls.append(("P", int(m.group(8)), None))
    if not calls:
        return _counting_story_warning(norm_task, spec)
    if any(op == spec.operation and n == spec.n and k == spec.k for op, n, k in calls):
        return None
    return (
        f"Biểu thức tổ hợp trong đề {calls} không khớp với verification "
        f"({spec.operation}, n={spec.n}, k={spec.k})."
    )


def check_tier_spec_consistency(tier: TierTask) -> list[str]:
    """Detect clear numeric contradictions between tier.task / tier.answer and tier.verification."""
    spec = tier.verification
    if spec is None:
        return []

    warnings: list[str] = []
    norm_task = _normalize_latex_math(tier.task)
    norm_answer = _normalize_latex_math(tier.answer)

    if isinstance(spec, (QuadraticVertexSpec, QuadraticRootsSpec)):
        sa = _to_rational(spec.a)
        sb = _to_rational(spec.b)
        sc = _to_rational(spec.c)
        polys = _extract_quadratic_coeffs(norm_task)
        if polys:
            if isinstance(spec, QuadraticVertexSpec):
                matched = any(a == sa and b == sb and c == sc for a, b, c in polys)
            else:
                matched = any(
                    (b * sa == sb * a) and (c * sa == sc * a)
                    for a, b, c in polys
                )
            if not matched:
                warnings.append(
                    f"Đa thức bậc hai trong nội dung nhiệm vụ ({polys}) không khớp với tham số "
                    f"verification (a={sa}, b={sb}, c={sc})."
                )

    if isinstance(spec, QuadraticVertexSpec):
        exp_x = _to_rational(spec.expected_x)
        exp_y = _to_rational(spec.expected_y)
        vertex_matches = _VERTEX_COORD_RE.findall(norm_answer)
        if vertex_matches:
            parsed_vertices: list[tuple[Rational, Rational]] = []
            for raw_x, raw_y in vertex_matches:
                try:
                    parsed_vertices.append((_to_rational(raw_x), _to_rational(raw_y)))
                except ValueError:
                    continue
            if parsed_vertices and not any(vx == exp_x and vy == exp_y for vx, vy in parsed_vertices):
                warnings.append(
                    f"Tọa độ đỉnh ghi trong đáp án {parsed_vertices} không khớp với expected=({exp_x}; {exp_y})."
                )

    elif isinstance(spec, QuadraticRootsSpec):
        expected_roots = {_to_rational(val) for val in spec.expected_roots}
        ans_lower = norm_answer.lower()
        says_no_root = ("vô nghiệm" in ans_lower) or ("không có nghiệm" in ans_lower)
        ans_nums = set(_extract_numeric_tokens(norm_answer))
        if expected_roots:
            if says_no_root:
                warnings.append(
                    f"Đáp án ghi phương trình vô nghiệm nhưng verification khai báo nghiệm {sorted(expected_roots)}."
                )
            elif ans_nums and not expected_roots.issubset(ans_nums):
                warnings.append(
                    f"Các giá trị số trong đáp án ({sorted(ans_nums)}) không chứa đầy đủ tập nghiệm "
                    f"verification ({sorted(expected_roots)})."
                )
        else:
            explicit_roots: list[Rational] = []
            for raw_r in _QUAD_ROOT_ASSIGN_RE.findall(norm_answer):
                try:
                    explicit_roots.append(_to_rational(raw_r))
                except ValueError:
                    continue
            if explicit_roots and not says_no_root:
                warnings.append(
                    f"Đáp án liệt kê nghiệm {explicit_roots} nhưng verification khai báo tập nghiệm rỗng []."
                )

    elif isinstance(spec, CombinatoricsSpec):
        if formula_warning := counting_formula_warning(tier):
            warnings.append(formula_warning)
        ans_nums = set(_extract_numeric_tokens(norm_answer))
        if ans_nums and Rational(spec.expected_value) not in ans_nums:
            warnings.append(
                f"Đáp án tổ hợp ({sorted(ans_nums)}) không chứa giá trị verification ({spec.expected_value})."
            )

    elif isinstance(spec, NumericExpressionSpec):
        expr_nums = {abs(v) for v in _extract_numeric_tokens(spec.expression)}
        task_nums = {abs(v) for v in _extract_numeric_tokens(norm_task)}
        if expr_nums and task_nums and expr_nums.isdisjoint(task_nums):
            warnings.append(
                f"Các số hạng trong đề bài không trùng với biểu thức verification '{spec.expression}'."
            )
        expected_val = _to_rational(spec.expected_value)
        ans_nums = set(_extract_numeric_tokens(norm_answer))
        if ans_nums and expected_val not in ans_nums:
            warnings.append(
                f"Giá trị trong đáp án ({sorted(ans_nums)}) không khớp với expected_value={expected_val}."
            )

    elif isinstance(spec, FiniteSetSpec):
        detected_ops = _detect_set_operations(norm_task)
        if detected_ops and spec.operation not in detected_ops:
            warnings.append(
                f"Phép toán tập hợp trong đề ({sorted(detected_ops)}) không khớp với verification ('{spec.operation}')."
            )

        spec_a = {_canonicalize_set_element_for_text(x) for x in spec.set_a}
        spec_b = {_canonicalize_set_element_for_text(x) for x in spec.set_b}
        task_sets = _extract_brace_sets(norm_task)
        if task_sets and (spec_a or spec_b):
            matches_any = any(s == spec_a or s == spec_b for s in task_sets)
            if not matches_any:
                warnings.append(
                    "Các tập hợp liệt kê trong đề bài không khớp với set_a / set_b trong verification."
                )

        spec_exp = {_canonicalize_set_element_for_text(x) for x in spec.expected_set}
        ans_sets = _extract_brace_sets(norm_answer)
        ans_lower = norm_answer.lower()
        says_empty = any(tok in ans_lower for tok in ("rỗng", "∅", r"\emptyset", r"\varnothing")) or any(
            len(s) == 0 for s in ans_sets
        )
        if not spec_exp:
            non_empty_ans_sets = [s for s in ans_sets if s]
            if non_empty_ans_sets and not says_empty:
                warnings.append(
                    "Đáp án liệt kê tập khác rỗng nhưng verification khai báo expected_set = []."
                )
        else:
            if ans_sets:
                if not any(s == spec_exp for s in ans_sets):
                    warnings.append(
                        f"Tập kết quả trong đáp án không khớp với expected_set={spec.expected_set}."
                    )
            elif says_empty:
                warnings.append(
                    f"Đáp án ghi tập rỗng nhưng verification khai báo expected_set={spec.expected_set}."
                )
            else:
                exp_nums = {val for kind, val in spec_exp if kind == "num"}
                ans_nums = set(_extract_numeric_tokens(norm_answer))
                if exp_nums and ans_nums and not exp_nums.issubset(ans_nums):
                    warnings.append(
                        f"Các phần tử số trong đáp án không chứa đầy đủ expected_set={spec.expected_set}."
                    )

    elif isinstance(spec, BinomialTermSpec):
        powers = [int(g1 or g2) for g1, g2 in _BINOMIAL_POWER_RE.findall(norm_task)]
        if powers and spec.n not in powers:
            warnings.append(
                f"Số mũ nhị thức trong đề ({powers}) không khớp với verification n={spec.n}."
            )
        ks = [int(k_str) for k_str in _BINOMIAL_K_RE.findall(norm_task)]
        if ks and spec.k not in ks:
            warnings.append(
                f"Chỉ số k trong đề ({ks}) không khớp với verification k={spec.k}."
            )
        expected_coeff = _to_rational(spec.expected_coeff)
        ans_nums = set(_extract_numeric_tokens(norm_answer, include_coeff_var=True))
        if ans_nums and expected_coeff not in ans_nums:
            warnings.append(
                f"Hệ số trong đáp án ({sorted(ans_nums)}) không khớp với expected_coeff={expected_coeff}."
            )

    elif isinstance(spec, SampleStatsSpec):
        task_lower = norm_task.lower()
        detected_metrics: set[str] = set()
        if "trung bình" in task_lower or r"\bar{x}" in task_lower:
            detected_metrics.add("mean")
        if (
            "trung vị" in task_lower
            or re.search(r"(?<![A-Za-z_])m_?e(?![A-Za-z_])", task_lower)
        ):
            detected_metrics.add("median")
        if detected_metrics and spec.metric not in detected_metrics:
            warnings.append(
                f"Đại lượng thống kê trong đề ({sorted(detected_metrics)}) không khớp với verification ('{spec.metric}')."
            )

        spec_vals = {_to_rational(v) for v in spec.values}
        bracket_lists = _BRACKET_LIST_RE.findall(norm_task)
        checked_sample = False
        for raw_list in bracket_lists:
            list_nums = set(_extract_numeric_tokens(raw_list))
            if len(list_nums) >= 2:
                checked_sample = True
                if not spec_vals.issubset(list_nums):
                    warnings.append(
                        f"Mẫu số liệu trong đề ({sorted(list_nums)}) không khớp với values trong verification."
                    )
                break
        if not checked_sample:
            task_nums = set(_extract_numeric_tokens(norm_task))
            if len(task_nums) >= len(spec_vals) and not spec_vals.issubset(task_nums):
                warnings.append(
                    "Các giá trị số liệu trong đề bài không chứa đầy đủ values trong verification."
                )

        expected_stat = _to_rational(spec.expected_value)
        ans_nums = set(_extract_numeric_tokens(norm_answer))
        if ans_nums and expected_stat not in ans_nums:
            warnings.append(
                f"Giá trị thống kê trong đáp án ({sorted(ans_nums)}) không khớp với expected_value={expected_stat}."
            )

    elif isinstance(spec, ClassicalProbabilitySpec):
        omega_totals = [int(v) for v in _PROB_TOTAL_OMEGA_RE.findall(norm_task)]
        vi_totals = [int(v) for v in _PROB_TOTAL_VI_RE.findall(norm_task)]
        detected_totals = omega_totals + vi_totals
        if detected_totals and spec.total not in detected_totals:
            warnings.append(
                f"Số phần tử không gian mẫu trong đề ({detected_totals}) không khớp với verification total={spec.total}."
            )
        vi_favs = [int(v) for v in _PROB_FAV_VI_RE.findall(norm_task)]
        if vi_favs and spec.favorable not in vi_favs:
            warnings.append(
                f"Số kết quả thuận lợi trong đề ({vi_favs}) không khớp với verification favorable={spec.favorable}."
            )

        expected_prob = _to_rational(spec.expected_probability)
        ans_nums = set(_extract_numeric_tokens(norm_answer, include_percent=True))
        if ans_nums and expected_prob not in ans_nums:
            warnings.append(
                f"Giá trị xác suất trong đáp án ({sorted(ans_nums)}) không khớp với expected_probability={expected_prob}."
            )

    elif isinstance(spec, LinearInequalityPointSpec):
        sx = _to_rational(spec.x)
        sy = _to_rational(spec.y)
        point_matches = _POINT_COORD_RE.findall(norm_task)
        if point_matches:
            parsed_points: list[tuple[Rational, Rational]] = []
            for raw_x, raw_y in point_matches:
                try:
                    parsed_points.append((_to_rational(raw_x), _to_rational(raw_y)))
                except ValueError:
                    continue
            if parsed_points and not any(px == sx and py == sy for px, py in parsed_points):
                warnings.append(
                    f"Tọa độ điểm trong đề {parsed_points} không khớp với verification ({sx}; {sy})."
                )
        has_neg = bool(_INEQ_NEG_RE.search(norm_answer))
        has_pos = bool(_INEQ_POS_RE.search(norm_answer))
        if spec.expected_in_region and has_neg and not has_pos:
            warnings.append(
                "Đáp án kết luận điểm không thuộc miền nghiệm nhưng verification khai báo expected_in_region=True."
            )
        elif not spec.expected_in_region and has_pos and not has_neg:
            warnings.append(
                "Đáp án kết luận điểm thuộc miền nghiệm nhưng verification khai báo expected_in_region=False."
            )

    return warnings
