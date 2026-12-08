"""Deterministic SymPy verification for whitelisted math problems (TV3 Step 2)."""

from __future__ import annotations

import ast
import concurrent.futures
import re
import time
from typing import Any

from sympy import Rational, binomial, factorial, ff, simplify, sqrt

from .schemas import (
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

_NUMERIC_EXPR_RE = re.compile(r"^[0-9+\-*/().\s]+$")
_MAX_EXPR_LENGTH = 120
_MAX_AST_NODES = 128
_MAX_POW_EXPONENT = 20
_MAX_POW_BASE_BITS = 256
_MAX_RATIONAL_BITS = 10000

_QUADRATIC_POLY_RE = re.compile(
    r"(?<![A-Za-z_])([+-]?\s*(?:\d+(?:/\d+|\.\d+)?\s*\*?\s*)?)x\s*(?:\^2|\*\*2|²)"
    r"(?:\s*([+-]\s*(?:\d+(?:/\d+|\.\d+)?\s*\*?\s*)?)x(?![\w\^]))?"
    r"(?:\s*([+-]\s*\d+(?:/\d+|\.\d+)?))?",
    re.UNICODE,
)
_VERTEX_COORD_RE = re.compile(
    r"(?:đỉnh(?:\s+[A-Z])?|(?<![A-Za-z_])I)\s*\(\s*([+-]?\d+(?:/\d+|\.\d+)?)\s*[;,]\s*([+-]?\d+(?:/\d+|\.\d+)?)\s*\)",
    re.IGNORECASE | re.UNICODE,
)
_COMBINATORICS_CALL_RE = re.compile(
    r"(?<![A-Za-z_])([CAP])\s*\(\s*(\d+)\s*(?:,\s*(\d+)\s*)?\)"
)
_POINT_COORD_RE = re.compile(
    r"(?:điểm\s+[A-Z]|(?<![A-Za-z_])[MNP])\s*\(\s*([+-]?\d+(?:/\d+|\.\d+)?)\s*[;,]\s*([+-]?\d+(?:/\d+|\.\d+)?)\s*\)",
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

    raise ValueError(f"Unsupported AST node: {type(node).__name__}")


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
    if not (0 <= n <= 100):
        raise ValueError("Parameter 'n' must satisfy 0 <= n <= 100.")

    if spec.operation == "C":
        if k is None or not (0 <= k <= n):
            raise ValueError("Operation 'C' requires 0 <= k <= n.")
        computed = int(binomial(n, k))
        expr_label = f"C({n}, {k})"
    elif spec.operation == "A":
        if k is None or not (0 <= k <= n):
            raise ValueError("Operation 'A' requires 0 <= k <= n.")
        computed = int(ff(n, k))
        expr_label = f"A({n}, {k})"
    elif spec.operation == "P":
        if k is not None and k != n:
            raise ValueError("Operation 'P' requires k to be omitted or equal to n.")
        computed = int(factorial(n))
        expr_label = f"P({n})"
    else:
        raise ValueError(f"Unsupported combinatorics operation: {spec.operation!r}")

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
    passed = simplify(computed - expected) == 0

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


def _verify_finite_set(spec: FiniteSetSpec) -> MathVerificationResult:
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

    passed = simplify(computed - expected) == 0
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
    passed = simplify(computed - expected) == 0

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


def _parse_coeff_token(raw: str | None, default_sign: int = 1) -> Rational | None:
    if raw is None:
        return Rational(0)
    cleaned = raw.replace(" ", "").replace("*", "")
    if cleaned in ("", "+"):
        return Rational(default_sign)
    if cleaned == "-":
        return Rational(-1)
    try:
        return _to_rational(cleaned)
    except ValueError:
        return None


def _extract_quadratic_coeffs(text: str) -> list[tuple[Rational, Rational, Rational]]:
    found: list[tuple[Rational, Rational, Rational]] = []
    for match in _QUADRATIC_POLY_RE.finditer(text):
        a = _parse_coeff_token(match.group(1))
        b = _parse_coeff_token(match.group(2)) if match.group(2) is not None else Rational(0)
        c = _parse_coeff_token(match.group(3)) if match.group(3) is not None else Rational(0)
        if a is None or b is None or c is None or a == 0:
            continue
        found.append((a, b, c))
    return found


def check_tier_spec_consistency(tier: TierTask) -> list[str]:
    """Detect clear numeric contradictions between tier.task / tier.answer and tier.verification."""
    spec = tier.verification
    if spec is None:
        return []

    warnings: list[str] = []

    if isinstance(spec, (QuadraticVertexSpec, QuadraticRootsSpec)):
        sa = _to_rational(spec.a)
        sb = _to_rational(spec.b)
        sc = _to_rational(spec.c)
        polys = _extract_quadratic_coeffs(tier.task)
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
        vertex_matches = _VERTEX_COORD_RE.findall(tier.answer)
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

    elif isinstance(spec, CombinatoricsSpec):
        calls: list[tuple[str, int, int | None]] = []
        for op, raw_n, raw_k in _COMBINATORICS_CALL_RE.findall(tier.task):
            if op in ("C", "A") and raw_k:
                calls.append((op, int(raw_n), int(raw_k)))
            elif op == "P" and not raw_k:
                calls.append((op, int(raw_n), None))
        if calls and not any(
            op == spec.operation and n == spec.n and k == spec.k
            for op, n, k in calls
        ):
            warnings.append(
                f"Biểu thức tổ hợp trong đề {calls} không khớp với verification "
                f"({spec.operation}, n={spec.n}, k={spec.k})."
            )

    elif isinstance(spec, LinearInequalityPointSpec):
        sx = _to_rational(spec.x)
        sy = _to_rational(spec.y)
        point_matches = _POINT_COORD_RE.findall(tier.task)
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

    return warnings
