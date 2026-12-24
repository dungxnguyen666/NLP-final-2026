"""Unit and TV3->TV2 integration contract tests for deterministic plotting (TV3 Step 3)."""

from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

from backend.math_verifier import verify_plan_math
from backend.plotter import render_number_line_interval, render_plot
from backend.schemas import (
    BinomialTermSpec,
    ClassicalProbabilitySpec,
    CombinatoricsSpec,
    CurriculumSpec,
    FiniteSetSpec,
    LessonPlan,
    LessonSyllabus,
    LinearInequalityPointSpec,
    NumericExpressionSpec,
    QuadraticRootsSpec,
    QuadraticVertexSpec,
    RetrievedContext,
    SampleStatsSpec,
    TextbookChunk,
)
from backend.validators import run_validators

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
ROOT_DIR = Path(__file__).resolve().parent.parent
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def _assert_valid_png(data: bytes) -> None:
    assert isinstance(data, bytes)
    assert data.startswith(PNG_MAGIC)
    assert len(data) > 1000


def _load_chunks() -> list[TextbookChunk]:
    lines = (FIXTURES_DIR / "mock_chunks.jsonl").read_text(encoding="utf-8").splitlines()
    return [TextbookChunk.model_validate_json(line) for line in lines if line.strip()]


def _load_b16_syllabus() -> LessonSyllabus:
    raw = json.loads((FIXTURES_DIR / "mock_syllabus_index.json").read_text(encoding="utf-8"))
    for entry in raw:
        if entry["lesson_id"] == "B16":
            return LessonSyllabus.model_validate(entry)
    raise AssertionError("B16 syllabus fixture not found.")


# ---------------------------------------------------------------------------
# 1. Supported Spec Rendering Tests (4 Groups / 5 Spec Types)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "spec",
    [
        QuadraticVertexSpec(a=1, b=-4, c=3, expected_x=2, expected_y=-1),
        QuadraticVertexSpec(a=-1, b=4, c=-5, expected_x=2, expected_y=-1),
        QuadraticVertexSpec(a="1/2", b="-3/2", c=2, expected_x="3/2", expected_y="7/8"),
    ],
)
def test_render_quadratic_vertex_produces_valid_png(spec: QuadraticVertexSpec):
    png = render_plot(spec)
    _assert_valid_png(png)


@pytest.mark.parametrize(
    "case_name,spec",
    [
        ("delta_gt_0", QuadraticRootsSpec(a=1, b=-4, c=3, expected_roots=[1, 3])),
        ("delta_eq_0", QuadraticRootsSpec(a=1, b=-2, c=1, expected_roots=[1])),
        ("delta_lt_0", QuadraticRootsSpec(a=-1, b=2, c=-5, expected_roots=[])),
    ],
)
def test_render_quadratic_roots_all_discriminant_cases(case_name: str, spec: QuadraticRootsSpec):
    png = render_plot(spec)
    _assert_valid_png(png)


@pytest.mark.parametrize(
    "spec",
    [
        FiniteSetSpec(
            operation="union",
            set_a=[-2, 0, 2],
            set_b=[0, 2, 4],
            expected_set=[-2, 0, 2, 4],
        ),
        FiniteSetSpec(
            operation="intersection",
            set_a=["-3", "1/2", 2],
            set_b=["0.5", 2, 5],
            expected_set=["1/2", 2],
        ),
        FiniteSetSpec(
            operation="difference",
            set_a=[1, 2],
            set_b=[1, 2, 3],
            expected_set=[],
        ),
    ],
)
def test_render_finite_set_numeric_number_line(spec: FiniteSetSpec):
    png = render_plot(spec)
    _assert_valid_png(png)


@pytest.mark.parametrize(
    "spec",
    [
        SampleStatsSpec(values=[2, 4, 4, 6, 8, 8, 8, 10], metric="mean", expected_value="25/4"),
        SampleStatsSpec(values=[1, 3, 5, 7, 9], metric="median", expected_value=5),
        SampleStatsSpec(values=[10, 2, 4, 8], metric="median", expected_value=6),
        SampleStatsSpec(values=[5], metric="mean", expected_value=5),
        SampleStatsSpec(values=list(range(1, 21)), metric="mean", expected_value="21/2"),
    ],
)
def test_render_sample_stats_mean_and_median(spec: SampleStatsSpec):
    png = render_plot(spec)
    _assert_valid_png(png)


@pytest.mark.parametrize(
    "spec",
    [
        LinearInequalityPointSpec(a=2, b=-1, c=3, relation="<=", x=1, y=0, expected_in_region=True),
        LinearInequalityPointSpec(a=2, b=-1, c=3, relation=">=", x=0, y=0, expected_in_region=False),
        LinearInequalityPointSpec(a=1, b=1, c=2, relation="<", x=0, y=0, expected_in_region=True),
        LinearInequalityPointSpec(a=1, b=1, c=2, relation=">", x=1, y=1, expected_in_region=False),
        LinearInequalityPointSpec(a=2, b=0, c=4, relation="<=", x=1, y=3, expected_in_region=True),
        LinearInequalityPointSpec(a=0, b=-3, c=-6, relation=">", x=2, y=1, expected_in_region=True),
    ],
)
def test_render_linear_inequality_solid_dashed_and_axis_aligned(spec: LinearInequalityPointSpec):
    png = render_plot(spec)
    _assert_valid_png(png)


# ---------------------------------------------------------------------------
# 2. Interval Number-Line Helper & Output Path Persistence Tests
# ---------------------------------------------------------------------------


def test_render_number_line_interval_variants(tmp_path: Path):
    out_file = tmp_path / "intervals" / "b02_intervals.png"
    png = render_number_line_interval(
        [
            {"start": -2, "end": 3, "left_closed": False, "right_closed": False},
            {"start": 0, "end": 5, "left_closed": True, "right_closed": True},
            {"start": -1, "end": 4, "left_closed": True, "right_closed": False},
            {"start": None, "end": 2, "right_closed": True},
            {"start": 1, "end": "+inf", "left_closed": True},
            {"start": "-inf", "end": "+inf"},
        ],
        title="Các khoảng, đoạn và nửa khoảng trên trục số",
        output_path=out_file,
    )
    _assert_valid_png(png)
    assert out_file.exists()
    assert out_file.read_bytes() == png


@pytest.mark.parametrize(
    "bad_intervals",
    [
        [],
        [{"start": 5, "end": 2, "left_closed": True, "right_closed": True}],
        [{"start": 3, "end": 3, "left_closed": False, "right_closed": True}],
    ],
)
def test_render_number_line_interval_rejects_invalid_inputs(bad_intervals):
    with pytest.raises(ValueError):
        render_number_line_interval(bad_intervals)


def test_render_plot_writes_output_path_and_creates_parents(tmp_path: Path):
    spec = QuadraticVertexSpec(a=1, b=-4, c=3, expected_x=2, expected_y=-1)
    target = tmp_path / "nested" / "plots" / "parabola.png"
    png = render_plot(spec, output_path=target)

    _assert_valid_png(png)
    assert target.exists()
    assert target.read_bytes() == png


# ---------------------------------------------------------------------------
# 3. Out-of-Scope Rejection & Safety Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "unsupported_spec",
    [
        CombinatoricsSpec(operation="C", n=5, k=2, expected_value=10),
        NumericExpressionSpec(expression="(2 + 3) * 4", expected_value=20),
        BinomialTermSpec(n=4, k=2, coeff_a=1, coeff_b=2, expected_coeff=24),
        ClassicalProbabilitySpec(favorable=3, total=6, expected_probability="1/2"),
        FiniteSetSpec(
            operation="union",
            set_a=["a", "b"],
            set_b=["b", "c"],
            expected_set=["a", "b", "c"],
        ),
        LinearInequalityPointSpec(
            a=0,
            b=0,
            c=1,
            relation="<=",
            x=0,
            y=0,
            expected_in_region=True,
        ),
        {"problem_type": "freeform_geometry", "code": "plt.plot([1, 2])"},
        "plt.figure()",
        None,
    ],
)
def test_render_plot_rejects_out_of_scope_and_invalid_specs(unsupported_spec):
    with pytest.raises(ValueError):
        render_plot(unsupported_spec)  # type: ignore[arg-type]


def test_plotter_source_has_no_dynamic_code_execution_and_keeps_step0_signature():
    source = (ROOT_DIR / "backend" / "plotter.py").read_text(encoding="utf-8")
    assert "eval(" not in source
    assert "exec(" not in source
    assert "import matplotlib.pyplot" not in source

    sig = inspect.signature(render_plot)
    assert tuple(sig.parameters.keys()) == ("spec", "output_path")


# ---------------------------------------------------------------------------
# 4. TV3 -> TV2 End-to-End Integration Contract Test
# ---------------------------------------------------------------------------


def test_tv3_full_pipeline_contract_for_graph(tmp_path: Path):
    chunks = _load_chunks()
    b16 = _load_b16_syllabus()
    plan = LessonPlan.model_validate_json(
        (FIXTURES_DIR / "mock_lesson_plan.json").read_text(encoding="utf-8")
    )

    spec = CurriculumSpec(
        lesson_id=b16.lesson_id,
        title=b16.title,
        periods=1,
        duration_min=45,
        buffer_min=5,
        confirmed_objectives=b16.objectives,
        prerequisite_summary=b16.prerequisite_concepts,
        allowed_chunk_ids=[c.chunk_id for c in chunks if c.lesson_id in ("B15", "B16")],
        forbidden_concepts=b16.forbidden_future_concepts,
        time_allocation={"warmup": 5, "theory": 12, "practice": 15, "review": 8},
    )
    context = RetrievedContext(
        lesson_id="B16",
        current_lesson_chunks=[c for c in chunks if c.lesson_id == "B16"],
        background_chunks=[c for c in chunks if c.lesson_id == "B15"],
        allowed_lesson_ids=["B15", "B16"],
    )

    issues = run_validators(plan, spec, context)
    assert issues == []

    math_results = verify_plan_math(plan)
    assert len(math_results) == 3
    assert all(res.status == "PASS" for res in math_results)

    practice = next(act for act in plan.activities if act.id == "practice")
    assert len(practice.tiers) == 3
    for tier in practice.tiers:
        assert tier.verification is not None
        out_path = tmp_path / f"b16_{tier.tier}.png"
        png = render_plot(tier.verification, output_path=out_path)
        _assert_valid_png(png)
        assert out_path.read_bytes() == png


# ---------------------------------------------------------------------------
# 5. P2 Robustness Guard: Non-Finite / Overflow Bound Rejection
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "case_name,spec",
    [
        (
            "quadratic_vertex_huge_rational",
            QuadraticVertexSpec(
                a="1" + "0" * 400,
                b=0,
                c=0,
                expected_x=0,
                expected_y=0,
            ),
        ),
        (
            "quadratic_roots_y_overflow",
            QuadraticRootsSpec(
                a="1" + "0" * 308,
                b="1" + "0" * 308,
                c=0,
                expected_roots=[0, -1],
            ),
        ),
        (
            "finite_set_overflow_span",
            FiniteSetSpec(
                operation="union",
                set_a=["-" + "1" + "0" * 308],
                set_b=["1" + "0" * 308],
                expected_set=["-" + "1" + "0" * 308, "1" + "0" * 308],
            ),
        ),
        (
            "sample_stats_overflow_rational",
            SampleStatsSpec(
                values=["1" + "0" * 400, 1],
                metric="mean",
                expected_value=1,
            ),
        ),
        (
            "linear_inequality_overflow_denom",
            LinearInequalityPointSpec(
                a="1" + "0" * 200,
                b="1" + "0" * 200,
                c=1,
                relation="<=",
                x=0,
                y=0,
                expected_in_region=True,
            ),
        ),
    ],
)
def test_render_plot_rejects_non_finite_and_overflow_bounds(case_name: str, spec):
    with pytest.raises(ValueError):
        render_plot(spec)


@pytest.mark.parametrize(
    "bad_intervals",
    [
        [{"start": "1" + "0" * 400, "end": "2" + "0" * 400, "left_closed": True, "right_closed": True}],
        [{"start": "-" + "1" + "0" * 308, "end": "1" + "0" * 308, "left_closed": False, "right_closed": False}],
    ],
)
def test_render_number_line_interval_rejects_overflow_bounds(bad_intervals):
    with pytest.raises(ValueError):
        render_number_line_interval(bad_intervals)
