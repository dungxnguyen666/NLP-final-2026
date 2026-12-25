"""Unit tests for deterministic SymPy math verifier (TV3 Step 2)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from pydantic import ValidationError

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

    # Degenerate a=0, b=0 is not a valid 2-variable linear inequality -> ERROR
    res_degenerate = verify_math(
        LinearInequalityPointSpec(
            a=0, b=0, c=3, relation="<=", x=1, y=1, expected_in_region=True
        )
    )
    assert res_degenerate.status == "ERROR"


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


# ---------------------------------------------------------------------------
# 4. P2 Consistency Hardening: All 9 Specs & LaTeX Fraction Parsing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "case_name,tier",
    [
        (
            "quadratic_vertex_clean",
            TierTask(
                tier="support",
                task=r"Tìm tọa độ đỉnh của parabol y = \frac{1}{2}x^2 - \dfrac{3}{2}x + 2.",
                answer=r"Đỉnh I\left(\frac{3}{2}; \dfrac{7}{8}\right).",
                verification=QuadraticVertexSpec(
                    a="1/2", b="-3/2", c=2, expected_x="3/2", expected_y="7/8"
                ),
            ),
        ),
        (
            "quadratic_roots_clean_latex",
            TierTask(
                tier="standard",
                task=r"Giải phương trình bậc hai 2x^2 - 5x + 2 = 0.",
                answer=r"Phương trình có 2 nghiệm x_1 = \frac{1}{2} và x_2 = 2.",
                verification=QuadraticRootsSpec(a=2, b=-5, c=2, expected_roots=["1/2", 2]),
            ),
        ),
        (
            "combinatorics_clean_latex",
            TierTask(
                tier="standard",
                task=r"Tính số tổ hợp C_{5}^{2}.",
                answer="Kết quả là 10.",
                verification=CombinatoricsSpec(operation="C", n=5, k=2, expected_value=10),
            ),
        ),
        (
            "numeric_expression_clean_latex",
            TierTask(
                tier="support",
                task=r"Tính giá trị biểu thức \frac{1}{3} + \dfrac{1}{6}.",
                answer=r"Giá trị biểu thức bằng \frac{1}{2}.",
                verification=NumericExpressionSpec(expression="1/3 + 1/6", expected_value="1/2"),
            ),
        ),
        (
            "finite_set_clean_latex",
            TierTask(
                tier="standard",
                task=r"Cho A = \{\frac{1}{2}; 2; 3\} và B = \{2; 3; 4\}. Tìm tập giao A \cap B.",
                answer=r"Tập giao A \cap B = \{2; 3\}.",
                verification=FiniteSetSpec(
                    operation="intersection",
                    set_a=["0.5", 2, 3],
                    set_b=[2, 3, 4],
                    expected_set=[2, 3],
                ),
            ),
        ),
        (
            "binomial_term_clean_latex",
            TierTask(
                tier="extension",
                task=r"Tìm hệ số số hạng ứng với k = 0 trong khai triển \left(\frac{1}{2}x - 2\right)^3.",
                answer=r"Số hạng là \dfrac{1}{8}x^3.",
                verification=BinomialTermSpec(
                    n=3, k=0, coeff_a="1/2", coeff_b=-2, expected_coeff="1/8"
                ),
            ),
        ),
        (
            "sample_stats_clean_latex",
            TierTask(
                tier="standard",
                task="Tính số trung bình cộng của mẫu số liệu: [1, 2, 4].",
                answer=r"Số trung bình cộng \bar{x} = \dfrac{7}{3}.",
                verification=SampleStatsSpec(values=[1, 2, 4], metric="mean", expected_value="7/3"),
            ),
        ),
        (
            "classical_probability_clean_latex",
            TierTask(
                tier="standard",
                task="Gieo một con xúc xắc cân đối đồng chất. Tính xác suất xuất hiện mặt chẵn.",
                answer=r"Xác suất của biến cố là P(A) = \frac{3}{6} = \dfrac{1}{2}.",
                verification=ClassicalProbabilitySpec(
                    favorable=3, total=6, expected_probability="1/2"
                ),
            ),
        ),
        (
            "linear_inequality_clean_latex",
            TierTask(
                tier="support",
                task=r"Kiểm tra điểm M\left(\frac{1}{2}; \dfrac{1}{3}\right) có thuộc miền nghiệm 2x - y <= 3 hay không.",
                answer=r"Thay tọa độ điểm M(\frac{1}{2}; \frac{1}{3}) ta thấy điểm thuộc miền nghiệm.",
                verification=LinearInequalityPointSpec(
                    a=2, b=-1, c=3, relation="<=", x="1/2", y="1/3", expected_in_region=True
                ),
            ),
        ),
    ],
)
def test_check_tier_spec_consistency_all_9_specs_clean_with_latex_fractions(
    case_name: str, tier: TierTask
):
    assert verify_math(tier.verification).status == "PASS"
    assert check_tier_spec_consistency(tier) == []


@pytest.mark.parametrize(
    "case_name,tier",
    [
        (
            "quadratic_vertex_wrong_vertex_latex",
            TierTask(
                tier="support",
                task=r"Tìm đỉnh parabol y = \frac{1}{2}x^2 - \dfrac{3}{2}x + 2.",
                answer=r"Đỉnh I\left(\frac{1}{2}; \dfrac{7}{8}\right).",
                verification=QuadraticVertexSpec(
                    a="1/2", b="-3/2", c=2, expected_x="3/2", expected_y="7/8"
                ),
            ),
        ),
        (
            "quadratic_roots_wrong_answer_roots",
            TierTask(
                tier="standard",
                task="Giải phương trình x^2 - 4x + 3 = 0.",
                answer="Phương trình có 2 nghiệm x = -1 và x = -3.",
                verification=QuadraticRootsSpec(a=1, b=-4, c=3, expected_roots=[1, 3]),
            ),
        ),
        (
            "quadratic_roots_empty_vs_listed_root",
            TierTask(
                tier="standard",
                task="Giải phương trình x^2 + x + 1 = 0.",
                answer="Phương trình có nghiệm x = 1.",
                verification=QuadraticRootsSpec(a=1, b=1, c=1, expected_roots=[]),
            ),
        ),
        (
            "combinatorics_wrong_answer_and_latex",
            TierTask(
                tier="standard",
                task=r"Tính C_{6}^{2}.",
                answer="Kết quả là 15.",
                verification=CombinatoricsSpec(operation="C", n=5, k=2, expected_value=10),
            ),
        ),
        (
            "numeric_expression_wrong_answer",
            TierTask(
                tier="support",
                task=r"Tính giá trị \frac{1}{3} + \frac{1}{6}.",
                answer=r"Kết quả bằng \frac{2}{3}.",
                verification=NumericExpressionSpec(expression="1/3 + 1/6", expected_value="1/2"),
            ),
        ),
        (
            "finite_set_wrong_op_and_answer",
            TierTask(
                tier="standard",
                task="Cho A = {1; 2; 3} và B = {2; 3; 4}. Tìm hợp A ∪ B.",
                answer="Kết quả là {1; 2; 3; 4}.",
                verification=FiniteSetSpec(
                    operation="intersection",
                    set_a=[1, 2, 3],
                    set_b=[2, 3, 4],
                    expected_set=[2, 3],
                ),
            ),
        ),
        (
            "binomial_term_wrong_power_and_coeff",
            TierTask(
                tier="extension",
                task="Tìm hệ số trong khai triển (x + 2)^5 với k = 2.",
                answer="Hệ số là 80.",
                verification=BinomialTermSpec(
                    n=4, k=2, coeff_a=1, coeff_b=2, expected_coeff=24
                ),
            ),
        ),
        (
            "sample_stats_wrong_metric_and_value",
            TierTask(
                tier="standard",
                task="Tính trung vị của mẫu số liệu [1, 2, 4].",
                answer="Trung vị bằng 2.",
                verification=SampleStatsSpec(values=[1, 2, 4], metric="mean", expected_value="7/3"),
            ),
        ),
        (
            "classical_probability_wrong_fraction",
            TierTask(
                tier="standard",
                task="Trong phép thử có 10 kết quả đồng khả năng và 3 kết quả thuận lợi, tính xác suất.",
                answer=r"P(A) = \frac{3}{10}.",
                verification=ClassicalProbabilitySpec(
                    favorable=3, total=6, expected_probability="1/2"
                ),
            ),
        ),
        (
            "linear_inequality_wrong_membership_conclusion",
            TierTask(
                tier="support",
                task=r"Kiểm tra điểm M(\frac{1}{2}; 0) có thuộc miền nghiệm 2x - y <= 3 hay không.",
                answer="Điểm M không thuộc miền nghiệm.",
                verification=LinearInequalityPointSpec(
                    a=2, b=-1, c=3, relation="<=", x="1/2", y=0, expected_in_region=True
                ),
            ),
        ),
    ],
)
def test_check_tier_spec_consistency_all_9_specs_flag_contradictions(
    case_name: str, tier: TierTask
):
    warnings = check_tier_spec_consistency(tier)
    assert len(warnings) >= 1


def test_kntt_unbraced_tfrac_and_vietnamese_decimal_commas_regression():
    # Clean KNTT unbraced TeX fractions (\tfrac12, \tfrac92, \tfrac32, \tfrac{27}2)
    clean_vertex = TierTask(
        tier="standard",
        task="Tìm đỉnh parabol $y = -2x^2 - 2x + 4$.",
        answer=r"Đỉnh $I(-\tfrac12; \tfrac92)$.",
        verification=QuadraticVertexSpec(a=-2, b=-2, c=4, expected_x="-1/2", expected_y="9/2"),
    )
    assert verify_math(clean_vertex.verification).status == "PASS"
    assert check_tier_spec_consistency(clean_vertex) == []

    # Contradictory vertex using unbraced \tfrac MUST now be caught
    bad_vertex = clean_vertex.model_copy(update={"answer": r"Đỉnh $I(\tfrac12; \tfrac92)$."})
    assert len(check_tier_spec_consistency(bad_vertex)) >= 1

    clean_roots = TierTask(
        tier="standard",
        task=r"Tìm nghiệm của tam thức $f(x) = -\tfrac32 x^2 + 9x - \tfrac{27}2$.",
        answer="Tam thức có nghiệm kép $x_0 = 3$.",
        verification=QuadraticRootsSpec(a="-3/2", b=9, c="-27/2", expected_roots=[3]),
    )
    assert verify_math(clean_roots.verification).status == "PASS"
    assert check_tier_spec_consistency(clean_roots) == []

    # Clean Vietnamese decimal commas (2,53 + 0,01 = 2,54 and 12,5% probability)
    clean_vi_num = TierTask(
        tier="support",
        task="Tính cận trên của số gần đúng: $2,53 + 0,01$.",
        answer="Cận trên là $2,54$.",
        verification=NumericExpressionSpec(expression="2.53 + 0.01", expected_value="2.54"),
    )
    assert verify_math(clean_vi_num.verification).status == "PASS"
    assert check_tier_spec_consistency(clean_vi_num) == []

    bad_vi_num = clean_vi_num.model_copy(update={"answer": "Cận trên là $2,55$."})
    assert len(check_tier_spec_consistency(bad_vi_num)) >= 1

    clean_vi_prob = TierTask(
        tier="standard",
        task="Gieo 3 đồng xu ($n(\\Omega) = 8$), tính xác suất cả 3 mặt sấp (1 kết quả thuận lợi).",
        answer="Xác suất là $12,5\\%$.",
        verification=ClassicalProbabilitySpec(favorable=1, total=8, expected_probability="1/8"),
    )
    assert verify_math(clean_vi_prob.verification).status == "PASS"
    assert check_tier_spec_consistency(clean_vi_prob) == []


@pytest.mark.parametrize(("expression", "expected"), [
    ("C(9,4) - C(5,4)", 121),
    (r"$C_{9}^{4} - C^4_5$", 121),
    ("A(5, 2) + 3!", 26),
    (r"6 \times 5 + 2 \cdot 3", 36),
    ("P_5 / 2", 60),
])
def test_numeric_expression_accepts_school_counting_notation(expression, expected):
    assert verify_math(NumericExpressionSpec(expression=expression, expected_value=expected)).status == "PASS"
    assert verify_math(NumericExpressionSpec(expression=expression, expected_value=expected + 1)).status == "FAIL"


@pytest.mark.parametrize("expression", ["C(3,5)", "C(200,3)", "P(101)", "5(3)", "P(100)*P(100)*P(100)*P(100)*P(100)"])
def test_numeric_expression_counting_stays_within_bounds(expression):
    assert verify_math(NumericExpressionSpec(expression=expression, expected_value=1)).status in {"ERROR", "FAIL"}


@pytest.mark.parametrize("expression", ["D(5,2)", "C(5)", "P(5,2)", "C(a,2)", "C(C(5,2),1)", "abs(3)", "C.__class__"])
def test_numeric_expression_rejects_any_other_name_or_call(expression):
    with pytest.raises(ValidationError):
        NumericExpressionSpec(expression=expression, expected_value=1)
    unsafe = NumericExpressionSpec.model_construct(
        problem_type="numeric_expression", expression=expression, expected_value=1,
    )
    assert verify_math(unsafe).status == "ERROR"


@pytest.mark.parametrize(("set_a", "set_b", "expected"), [
    (["(-2,3]"], ["[1,5)"], ["(-2,5)"]),
    (["(-2;3]"], ["[1;5)"], []),
    (["-2 < x <= 3"], ["1 <= x < 5"], ["1 < x <= 3"]),
    (["(1;3)"], ["(2;5)"], ["(1;5)"]),
    ([r"(-\\infty;2)"], [1, 2], [1]),
])
def test_interval_written_as_a_set_element_is_left_to_the_teacher(set_a, set_b, expected):
    """Live runs of B02: correct unions of intervals were reported as wrong answers."""
    spec = FiniteSetSpec(operation="union", set_a=set_a, set_b=set_b, expected_set=expected)
    result = verify_math(spec)
    assert result.status == "UNSUPPORTED"
    assert "khoảng" in result.reason


def test_points_and_names_are_still_ordinary_set_elements():
    points = FiniteSetSpec(operation="intersection", set_a=["(1;3)", "(2;4)"], set_b=["(2;4)"], expected_set=["(2;4)"])
    names = FiniteSetSpec(operation="difference", set_a=["An", "Bình"], set_b=["An"], expected_set=["Bình"])
    assert verify_math(points).status == verify_math(names).status == "PASS"
    assert verify_math(names.model_copy(update={"expected_set": ["An"]})).status == "FAIL"


@pytest.mark.parametrize(("expression", "declared", "status"), [
    ("3.155-1.5*0.765", 2.007, "PASS"),  # live run of B14: 2.0075 written with three digits
    ("1/3", 0.33, "PASS"),
    ("1/3", "0.34", "FAIL"),
    ("7/2", 3.4, "FAIL"),
    ("7/2", 4, "FAIL"),
    ("1/3", "33/100", "FAIL"),
])
def test_only_a_correctly_rounded_decimal_counts_as_equal(expression, declared, status):
    assert verify_math(NumericExpressionSpec(expression=expression, expected_value=declared)).status == status


def test_rounded_mean_and_probability_are_accepted():
    mean = SampleStatsSpec(metric="mean", values=[1, 2, 2], expected_value=1.67)
    probability = ClassicalProbabilitySpec(favorable=1, total=6, expected_probability=0.17)
    assert verify_math(mean).status == verify_math(probability).status == "PASS"
    assert verify_math(mean.model_copy(update={"expected_value": 1.66})).status == "FAIL"
