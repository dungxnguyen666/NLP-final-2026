"""Unit tests for deterministic SymPy math verifier (TV3 Step 2)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from backend import math_verifier
from backend.math_verifier import (
    check_tier_spec_consistency,
    render_problem_text,
    verify_math,
    verify_plan_math,
)
from backend.schemas import (
    BinomialTermSpec,
    ClassicalProbabilitySpec,
    CombinatoricsSpec,
    FiniteSetSpec,
    LessonPlan,
    LinearInequalityPointSpec,
    NumericExpressionSpec,
    QuadraticRootsSpec,
    QuadraticVertexSpec,
    SampleStatsSpec,
    TierTask,
)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
MATH_VERIFIER_PATH = Path(__file__).resolve().parent.parent / "backend" / "math_verifier.py"


def _load_mock_plan() -> LessonPlan:
    return LessonPlan.model_validate_json(
        (FIXTURES_DIR / "mock_lesson_plan.json").read_text(encoding="utf-8")
    )


# ---------------------------------------------------------------------------
# 1. P0 Math Specs (4 types)
# ---------------------------------------------------------------------------


def test_quadratic_vertex_pass_fail_and_fractions():
    res_pass = verify_math(
        QuadraticVertexSpec(a=1, b=-4, c=3, expected_x=2, expected_y=-1)
    )
    assert res_pass.status == "PASS"
    assert res_pass.computed_answer == {"x": "2", "y": "-1"}
    assert res_pass.elapsed_ms >= 0.0

    # Fractional rational equivalence: y = 2x^2 - 3x + 1 -> x_v = 3/4, y_v = -1/8
    res_frac = verify_math(
        QuadraticVertexSpec(a=2, b=-3, c=1, expected_x="0.75", expected_y="-1/8")
    )
    assert res_frac.status == "PASS"
    assert res_frac.computed_answer == {"x": "3/4", "y": "-1/8"}

    # Negative a & wrong sign FAIL
    res_fail = verify_math(
        QuadraticVertexSpec(a=-1, b=4, c=-5, expected_x=-2, expected_y=-1)
    )
    assert res_fail.status == "FAIL"
    assert res_fail.computed_answer == {"x": "2", "y": "-1"}
    assert res_fail.expected_answer == {"x": "-2", "y": "-1"}


def test_quadratic_roots_delta_cases_and_order_independence():
    # delta < 0 -> empty root set
    res_neg = verify_math(QuadraticRootsSpec(a=1, b=1, c=1, expected_roots=[]))
    assert res_neg.status == "PASS"
    assert res_neg.computed_answer == []

    res_neg_fail = verify_math(QuadraticRootsSpec(a=1, b=1, c=1, expected_roots=[0]))
    assert res_neg_fail.status == "FAIL"

    # delta == 0 -> single distinct root; both [1] and [1, 1] normalize to [1]
    res_zero_single = verify_math(QuadraticRootsSpec(a=1, b=-2, c=1, expected_roots=[1]))
    assert res_zero_single.status == "PASS"
    assert res_zero_single.computed_answer == ["1"]

    res_zero_dup = verify_math(QuadraticRootsSpec(a=1, b=-2, c=1, expected_roots=[1, 1]))
    assert res_zero_dup.status == "PASS"

    res_zero_fail = verify_math(QuadraticRootsSpec(a=1, b=-2, c=1, expected_roots=[2]))
    assert res_zero_fail.status == "FAIL"

    # delta > 0 -> order-independent comparison + rational equivalence
    res_pos = verify_math(
        QuadraticRootsSpec(a=2, b=-5, c=2, expected_roots=[2, "0.5"])
    )
    assert res_pos.status == "PASS"
    assert res_pos.computed_answer == ["1/2", "2"]

    # Irrational roots computed via exact SymPy sqrt
    res_irrat_fail = verify_math(
        QuadraticRootsSpec(a=1, b=0, c=-2, expected_roots=[1, -1])
    )
    assert res_irrat_fail.status == "FAIL"
    assert "-sqrt(2)" in res_irrat_fail.computed_answer
    assert "sqrt(2)" in res_irrat_fail.computed_answer


def test_combinatorics_pass_fail_and_boundaries():
    assert verify_math(CombinatoricsSpec(operation="C", n=5, k=2, expected_value=10)).status == "PASS"
    assert verify_math(CombinatoricsSpec(operation="C", n=5, k=0, expected_value=1)).status == "PASS"
    assert verify_math(CombinatoricsSpec(operation="C", n=5, k=5, expected_value=1)).status == "PASS"
    assert verify_math(CombinatoricsSpec(operation="A", n=5, k=2, expected_value=20)).status == "PASS"
    assert verify_math(CombinatoricsSpec(operation="A", n=5, k=0, expected_value=1)).status == "PASS"
    assert verify_math(CombinatoricsSpec(operation="P", n=0, expected_value=1)).status == "PASS"
    assert verify_math(CombinatoricsSpec(operation="P", n=5, expected_value=120)).status == "PASS"

    res_fail = verify_math(CombinatoricsSpec(operation="C", n=5, k=2, expected_value=20))
    assert res_fail.status == "FAIL"
    assert res_fail.computed_answer == 10


def test_numeric_expression_exact_rationals_errors_and_dos_guards():
    # Exact rational arithmetic (no 0.1 + 0.2 float drift)
    res_exact = verify_math(
        NumericExpressionSpec(expression="(1/3 + 1/6) * 2 + (0.1 + 0.2)", expected_value="13/10")
    )
    assert res_exact.status == "PASS"
    assert res_exact.computed_answer == "13/10"

    # Unary ops and small bounded power
    res_pow = verify_math(
        NumericExpressionSpec(expression="-(2**3) + +5", expected_value=-3)
    )
    assert res_pow.status == "PASS"

    # Wrong answer -> FAIL
    res_fail = verify_math(
        NumericExpressionSpec(expression="(2 + 3) * 4 / 5", expected_value=5)
    )
    assert res_fail.status == "FAIL"
    assert res_fail.computed_answer == "4"

    # Division by zero -> ERROR
    res_div0 = verify_math(
        NumericExpressionSpec(expression="1 / (2 - 2)", expected_value=0)
    )
    assert res_div0.status == "ERROR"

    # Anti-DoS: giant exponent tower / exponent > 20 / nested large base -> ERROR
    assert verify_math(NumericExpressionSpec(expression="9**9**9", expected_value=1)).status == "ERROR"
    assert verify_math(NumericExpressionSpec(expression="2**21", expected_value=1)).status == "ERROR"
    assert verify_math(NumericExpressionSpec(expression="(((9**20)**20)**20)", expected_value=1)).status == "ERROR"

    # Unsupported operator '//' and syntax error -> ERROR
    assert verify_math(NumericExpressionSpec(expression="5 // 2", expected_value=2)).status == "ERROR"
    assert verify_math(NumericExpressionSpec(expression="(1 + 2", expected_value=3)).status == "ERROR"

    # Malicious injection constructed via model_construct -> ERROR
    unsafe_spec = NumericExpressionSpec.model_construct(
        problem_type="numeric_expression",
        expression="__import__('os').system('echo pwned')",
        expected_value=0,
    )
    assert verify_math(unsafe_spec).status == "ERROR"


# ---------------------------------------------------------------------------
# 2. P1 Math Specs (5 types)
# ---------------------------------------------------------------------------


def test_finite_set_operations_order_and_type_distinction():
    res_union = verify_math(
        FiniteSetSpec(
            operation="union",
            set_a=[3, 1, 1],
            set_b=[2, 3],
            expected_set=[2, 3, 1],
        )
    )
    assert res_union.status == "PASS"
    assert res_union.computed_answer == [1, 2, 3]

    res_inter = verify_math(
        FiniteSetSpec(
            operation="intersection",
            set_a=[1, 2, 3],
            set_b=[4, 5],
            expected_set=[],
        )
    )
    assert res_inter.status == "PASS"

    res_diff = verify_math(
        FiniteSetSpec(
            operation="difference",
            set_a=[1, 2, 3],
            set_b=[2, 4],
            expected_set=[1, 3],
        )
    )
    assert res_diff.status == "PASS"

    # Type distinction: int 1 vs str "1"
    res_type_fail = verify_math(
        FiniteSetSpec(
            operation="intersection",
            set_a=[1, 2],
            set_b=[1, 3],
            expected_set=["1"],
        )
    )
    assert res_type_fail.status == "FAIL"


def test_binomial_term_convention_and_edges():
    # Contract fixture: n=4, k=2, a=1, b=2 -> C(4,2)*1^2*2^2 = 24
    res_contract = verify_math(
        BinomialTermSpec(n=4, k=2, coeff_a=1, coeff_b=2, expected_coeff=24)
    )
    assert res_contract.status == "PASS"

    # Asymmetric check confirming C(n, k) * a^(n-k) * b^k: C(4,1) * 2^3 * 3^1 = 96
    res_asym = verify_math(
        BinomialTermSpec(n=4, k=1, coeff_a=2, coeff_b=3, expected_coeff=96)
    )
    assert res_asym.status == "PASS"

    # Boundary k=0 and k=n with negative/rational coefficients
    assert verify_math(
        BinomialTermSpec(n=3, k=0, coeff_a="1/2", coeff_b=-2, expected_coeff="1/8")
    ).status == "PASS"
    assert verify_math(
        BinomialTermSpec(n=3, k=3, coeff_a="1/2", coeff_b=-2, expected_coeff=-8)
    ).status == "PASS"

    assert verify_math(
        BinomialTermSpec(n=4, k=1, coeff_a=2, coeff_b=3, expected_coeff=54)
    ).status == "FAIL"


def test_sample_stats_mean_and_median_odd_even():
    res_mean = verify_math(
        SampleStatsSpec(values=[1, 2, 4], metric="mean", expected_value="7/3")
    )
    assert res_mean.status == "PASS"
    assert res_mean.computed_answer == "7/3"

    # Unsorted odd sample -> median = 5
    res_med_odd = verify_math(
        SampleStatsSpec(values=[9, 1, 5, 7, 3], metric="median", expected_value=5)
    )
    assert res_med_odd.status == "PASS"

    # Unsorted even sample -> median = (4 + 7) / 2 = 11/2
    res_med_even = verify_math(
        SampleStatsSpec(values=[10, 2, 7, 4], metric="median", expected_value="5.5")
    )
    assert res_med_even.status == "PASS"
    assert res_med_even.computed_answer == "11/2"

    assert verify_math(
        SampleStatsSpec(values=[2, 4, 6, 8], metric="mean", expected_value=6)
    ).status == "FAIL"


def test_classical_probability_exact_equivalence_and_bounds():
    assert verify_math(
        ClassicalProbabilitySpec(favorable=2, total=6, expected_probability="1/3")
    ).status == "PASS"
    assert verify_math(
        ClassicalProbabilitySpec(favorable=3, total=6, expected_probability=0.5)
    ).status == "PASS"
    assert verify_math(
        ClassicalProbabilitySpec(favorable=0, total=5, expected_probability=0)
    ).status == "PASS"
    assert verify_math(
        ClassicalProbabilitySpec(favorable=5, total=5, expected_probability=1)
    ).status == "PASS"

    res_fail = verify_math(
        ClassicalProbabilitySpec(favorable=2, total=6, expected_probability="1/2")
    )
    assert res_fail.status == "FAIL"
    assert res_fail.computed_answer == "1/3"


def test_linear_inequality_point_boundary_and_relations():
    # Boundary: 2*1 + (-1)*(-1) = 3 == c
    for rel, expected in (("<", False), ("<=", True), (">", False), (">=", True)):
        res = verify_math(
            LinearInequalityPointSpec(
                a=2, b=-1, c=3, relation=rel, x=1, y=-1, expected_in_region=expected
            )
        )
        assert res.status == "PASS"

    # Strict interior with rationals
    res_frac = verify_math(
        LinearInequalityPointSpec(
            a="1/2", b="1/3", c=1, relation="<", x=1, y="1/2", expected_in_region=True
        )
    )
    assert res_frac.status == "PASS"

    res_fail = verify_math(
        LinearInequalityPointSpec(
            a=2, b=-1, c=3, relation="<", x=1, y=-1, expected_in_region=True
        )
    )
    assert res_fail.status == "FAIL"
    assert res_fail.computed_answer is False


# ---------------------------------------------------------------------------
# 3. Rendering, Consistency, Plan Verification, Timeout & Safety
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "spec,expected_fragment",
    [
        (QuadraticVertexSpec(a=1, b=-4, c=3, expected_x=2, expected_y=-1), "x^2 - 4x + 3"),
        (QuadraticRootsSpec(a=1, b=-4, c=3, expected_roots=[1, 3]), "= 0"),
        (CombinatoricsSpec(operation="C", n=5, k=2, expected_value=10), "C(5, 2)"),
        (NumericExpressionSpec(expression="2 + 3", expected_value=5), "2 + 3"),
        (FiniteSetSpec(operation="union", set_a=[1], set_b=[2], expected_set=[1, 2]), "∪"),
        (BinomialTermSpec(n=4, k=2, coeff_a=1, coeff_b=2, expected_coeff=24), "k = 2"),
        (SampleStatsSpec(values=[1, 3], metric="mean", expected_value=2), "trung bình"),
        (ClassicalProbabilitySpec(favorable=1, total=2, expected_probability="1/2"), "xác suất"),
        (LinearInequalityPointSpec(a=2, b=-1, c=3, relation="<=", x=1, y=0, expected_in_region=True), "M(1; 0)"),
    ],
)
def test_render_problem_text_for_all_9_specs(spec, expected_fragment):
    text = render_problem_text(spec)
    assert isinstance(text, str) and text.strip()
    assert expected_fragment in text


def test_verify_plan_math_on_mock_plan_and_unsupported_tiers():
    plan = _load_mock_plan()
    results = verify_plan_math(plan)
    assert len(results) == 3
    assert all(r.status == "PASS" for r in results)
    assert [r.tier for r in results] == ["support", "standard", "extension"]
    assert all(r.activity_id == "practice" for r in results)

    # Tier with verification=None MUST return UNSUPPORTED (never PASS)
    unsupported_plan = LessonPlan.model_validate(plan.model_dump())
    unsupported_plan.activities[2].tiers[1].verification = None
    res_unsup = verify_plan_math(unsupported_plan)
    assert res_unsup[1].status == "UNSUPPORTED"
    assert res_unsup[1].problem_type == "unsupported"
    assert res_unsup[1].activity_id == "practice"
    assert res_unsup[1].tier == "standard"


def test_check_tier_spec_consistency_clean_on_mock_and_flags_contradictions():
    plan = _load_mock_plan()
    for tier in plan.activities[2].tiers:
        assert check_tier_spec_consistency(tier) == []

    # Contradictory polynomial in task vs QuadraticVertexSpec
    bad_poly_tier = TierTask(
        tier="support",
        task="Tìm đỉnh của hàm số y = x^2 + 6x + 5.",
        answer="Đỉnh I(2; -1).",
        verification=QuadraticVertexSpec(a=1, b=-4, c=3, expected_x=2, expected_y=-1),
    )
    assert len(check_tier_spec_consistency(bad_poly_tier)) == 1

    # Contradictory vertex coordinate in answer vs QuadraticVertexSpec
    bad_ans_tier = TierTask(
        tier="support",
        task="Tìm đỉnh của hàm số y = x^2 - 4x + 3.",
        answer="Đỉnh I(-2; 15).",
        verification=QuadraticVertexSpec(a=1, b=-4, c=3, expected_x=2, expected_y=-1),
    )
    assert len(check_tier_spec_consistency(bad_ans_tier)) == 1

    # Contradictory combinatorics call in task
    bad_comb_tier = TierTask(
        tier="standard",
        task="Tính giá trị C(6, 2).",
        answer="10",
        verification=CombinatoricsSpec(operation="C", n=5, k=2, expected_value=10),
    )
    assert len(check_tier_spec_consistency(bad_comb_tier)) == 1


def test_verify_math_timeout_returns_error_promptly(monkeypatch):
    spec = QuadraticVertexSpec(a=1, b=-4, c=3, expected_x=2, expected_y=-1)

    # Non-positive timeout_ms immediately returns ERROR
    res_zero = verify_math(spec, timeout_ms=0)
    assert res_zero.status == "ERROR"

    # Real ThreadPoolExecutor timeout triggered via delayed worker
    def slow_worker(_spec):
        time.sleep(0.35)
        return math_verifier.MathVerificationResult(
            status="PASS", problem_type="quadratic_vertex"
        )

    monkeypatch.setattr(math_verifier, "_verify_quadratic_vertex", slow_worker)
    start = time.perf_counter()
    res_timeout = verify_math(spec, timeout_ms=30)
    wall_ms = (time.perf_counter() - start) * 1000.0

    assert res_timeout.status == "ERROR"
    assert "thời gian" in res_timeout.reason
    assert wall_ms < 250.0


def test_math_verifier_has_no_dynamic_eval_exec_or_sympify():
    source = MATH_VERIFIER_PATH.read_text(encoding="utf-8")
    for forbidden in ("eval(", "exec(", "sympify("):
        assert forbidden not in source
