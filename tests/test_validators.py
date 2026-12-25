"""Unit tests for deterministic non-LLM lesson-plan validators (TV3 Step 1)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.schemas import (
    Activity,
    ClassroomProfile,
    CurriculumSpec,
    LessonPlan,
    LessonSyllabus,
    QuadraticVertexSpec,
    RetrievedContext,
    TextbookChunk,
    TierTask,
)
from backend.validators import map_citation_pages, run_validators

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def _load_chunks() -> list[TextbookChunk]:
    lines = (FIXTURES_DIR / "mock_chunks.jsonl").read_text(encoding="utf-8").splitlines()
    return [TextbookChunk.model_validate_json(line) for line in lines if line.strip()]


def _load_b16_syllabus() -> LessonSyllabus:
    raw = json.loads((FIXTURES_DIR / "mock_syllabus_index.json").read_text(encoding="utf-8"))
    for entry in raw:
        if entry["lesson_id"] == "B16":
            return LessonSyllabus.model_validate(entry)
    raise AssertionError("B16 syllabus fixture not found.")


def _build_b16_spec(chunks: list[TextbookChunk] | None = None) -> CurriculumSpec:
    chunks = chunks or _load_chunks()
    b16 = _load_b16_syllabus()
    allowed_ids = [c.chunk_id for c in chunks if c.lesson_id in ("B15", "B16")]
    return CurriculumSpec(
        lesson_id=b16.lesson_id,
        title=b16.title,
        periods=1,
        duration_min=45,
        buffer_min=5,
        confirmed_objectives=b16.objectives,
        prerequisite_summary=b16.prerequisite_concepts,
        allowed_chunk_ids=allowed_ids,
        forbidden_concepts=b16.forbidden_future_concepts,
        time_allocation={"warmup": 5, "theory": 12, "practice": 15, "review": 8},
    )


def _build_b16_context(chunks: list[TextbookChunk] | None = None) -> RetrievedContext:
    chunks = chunks or _load_chunks()
    return RetrievedContext(
        lesson_id="B16",
        current_lesson_chunks=[c for c in chunks if c.lesson_id == "B16"],
        background_chunks=[c for c in chunks if c.lesson_id == "B15"],
        allowed_lesson_ids=["B15", "B16"],
    )


def _load_mock_plan() -> LessonPlan:
    return LessonPlan.model_validate_json(
        (FIXTURES_DIR / "mock_lesson_plan.json").read_text(encoding="utf-8")
    )


def _load_hard_error_scenarios() -> dict[str, dict]:
    raw = json.loads((FIXTURES_DIR / "mock_hard_errors.json").read_text(encoding="utf-8"))
    return {item["scenario_id"]: item for item in raw["scenarios"]}


def _clone_plan(plan: LessonPlan) -> LessonPlan:
    return LessonPlan.model_validate(plan.model_dump())


def _assert_matches_expected_issue(issues, expected: dict) -> None:
    matching = [
        issue
        for issue in issues
        if issue.code == expected["code"]
        and issue.severity == expected["severity"]
        and issue.source == expected["source"]
        and issue.activity_id == expected["activity_id"]
        and issue.field_path == expected["field_path"]
    ]
    assert matching, (
        f"Expected issue {(expected['severity'], expected['source'], expected['code'], expected['activity_id'], expected['field_path'])} "
        f"not found in {[i.model_dump() for i in issues]}"
    )


# ---------------------------------------------------------------------------
# 1. Clean Fixture Baseline & Metadata Page Mapping
# ---------------------------------------------------------------------------


def test_mock_lesson_plan_returns_zero_issues_and_maps_metadata_pages():
    chunks = _load_chunks()
    plan = _load_mock_plan()
    spec = _build_b16_spec(chunks)
    context = _build_b16_context(chunks)

    issues = run_validators(plan, spec=spec, context=context)
    assert issues == []

    page_map = map_citation_pages(plan, context)
    assert page_map == {
        "T2_B15_DEF01": 6,
        "T2_B16_DEF01": 11,
        "T2_B16_THM01": 12,
        "T2_B16_EX01": 11,
        "T2_B16_EX02": 13,
        "T2_B16_ACT01": 14,
        "T2_B16_EXR01": 15,
    }


def test_run_validators_without_spec_and_context_runs_cleanly():
    plan = _load_mock_plan()
    issues = run_validators(plan)
    assert issues == []


# ---------------------------------------------------------------------------
# 2. All 5 Non-Math Scenarios from mock_hard_errors.json
# ---------------------------------------------------------------------------


def test_hard_error_time_overflow():
    scenarios = _load_hard_error_scenarios()
    scenario = scenarios["time_overflow"]
    mutated = scenario["mutated_fields"]

    plan = _clone_plan(_load_mock_plan())
    plan.profile.duration_min = mutated["duration_min"]
    plan.buffer_min = mutated["buffer_min"]
    for act in plan.activities:
        act.minutes = mutated["activity_minutes"][act.id]

    spec = _build_b16_spec()
    context = _build_b16_context()

    issues = run_validators(plan, spec=spec, context=context)
    _assert_matches_expected_issue(issues, scenario["expected_issue"])


def test_hard_error_hallucinated_citation():
    scenarios = _load_hard_error_scenarios()
    scenario = scenarios["hallucinated_citation"]
    mutated = scenario["mutated_fields"]

    plan = _clone_plan(_load_mock_plan())
    for act in plan.activities:
        if act.id == mutated["activity_id"]:
            act.source_chunk_ids = list(mutated["source_chunk_ids"])

    spec = _build_b16_spec()
    context = _build_b16_context()

    issues = run_validators(plan, spec=spec, context=context)
    _assert_matches_expected_issue(issues, scenario["expected_issue"])


def test_hard_error_future_lesson_leak():
    scenarios = _load_hard_error_scenarios()
    scenario = scenarios["future_lesson_leak"]
    mutated = scenario["mutated_fields"]

    plan = _clone_plan(_load_mock_plan())
    for act in plan.activities:
        if act.id == mutated["activity_id"]:
            act.source_chunk_ids = list(mutated["source_chunk_ids"])

    spec = _build_b16_spec()
    context = _build_b16_context()

    issues = run_validators(plan, spec=spec, context=context)
    _assert_matches_expected_issue(issues, scenario["expected_issue"])


def test_hard_error_missing_extension_tier():
    scenarios = _load_hard_error_scenarios()
    scenario = scenarios["missing_extension_tier"]
    mutated = scenario["mutated_fields"]

    plan = _clone_plan(_load_mock_plan())
    present = set(mutated["present_tiers"])
    for act in plan.activities:
        if act.id == mutated["activity_id"]:
            act.tiers = [t for t in act.tiers if t.tier in present]

    spec = _build_b16_spec()
    context = _build_b16_context()

    issues = run_validators(plan, spec=spec, context=context)
    _assert_matches_expected_issue(issues, scenario["expected_issue"])


def test_hard_error_forbidden_scope_keyword():
    scenarios = _load_hard_error_scenarios()
    scenario = scenarios["forbidden_scope_keyword"]
    mutated = scenario["mutated_fields"]

    plan = _clone_plan(_load_mock_plan())
    for act in plan.activities:
        if act.id == mutated["activity_id"]:
            for tier in act.tiers:
                if tier.tier == mutated["tier"]:
                    tier.task = mutated["task_snippet"]

    spec = _build_b16_spec()
    context = _build_b16_context()

    issues = run_validators(plan, spec=spec, context=context)
    _assert_matches_expected_issue(issues, scenario["expected_issue"])
    scope_issues = [i for i in issues if i.code == "SCOPE_KEYWORD_WARNING"]
    assert all(i.severity == "major" for i in scope_issues)


# ---------------------------------------------------------------------------
# 3. Edge Cases Across All 6 Validator Groups
# ---------------------------------------------------------------------------


def test_schema_structure_catches_empty_activities_and_duplicates():
    base = _load_mock_plan()

    empty_plan = base.model_copy(update={"activities": []})
    issues_empty = run_validators(empty_plan)
    assert any(i.code == "EMPTY_ACTIVITIES" and i.severity == "critical" for i in issues_empty)

    dup_act_plan = _clone_plan(base)
    dup_act_plan.activities[1].id = dup_act_plan.activities[0].id
    issues_dup_act = run_validators(dup_act_plan)
    assert any(
        i.code == "DUPLICATE_ACTIVITY_ID"
        and i.severity == "critical"
        and i.activity_id == dup_act_plan.activities[0].id
        and i.field_path == "activities[1].id"
        for i in issues_dup_act
    )

    dup_tier_plan = _clone_plan(base)
    practice = dup_tier_plan.activities[2]
    practice.tiers.append(TierTask.model_validate(practice.tiers[0].model_dump()))
    issues_dup_tier = run_validators(dup_tier_plan)
    assert any(
        i.code == "DUPLICATE_TIER"
        and i.severity == "critical"
        and i.activity_id == "practice"
        and i.field_path == "activities[2].tiers[3].tier"
        for i in issues_dup_tier
    )


def test_time_parallel_tiers_zero_buffer_bypass_and_90min_threshold():
    plan = _clone_plan(_load_mock_plan())
    spec = _build_b16_spec()
    context = _build_b16_context()

    # Practice has 3 parallel tiers and minutes=15; total sequential = 40, buffer = 5 -> 0 issues
    assert sum(a.minutes for a in plan.activities) == 40
    assert len(plan.activities[2].tiers) == 3
    assert run_validators(plan, spec=spec, context=context) == []

    # Setting buffer_min=0 when total=45 must NOT bypass TIME_BUDGET_EXCEEDED
    bypass_plan = _clone_plan(plan)
    bypass_plan.activities[2].minutes = 20  # 5 + 12 + 20 + 8 = 45
    bypass_plan.buffer_min = 0
    bypass_issues = run_validators(bypass_plan, spec=spec, context=context)
    codes = {i.code: i.severity for i in bypass_issues}
    assert codes.get("INSUFFICIENT_BUFFER") == "major"
    assert codes.get("TIME_BUDGET_EXCEEDED") == "critical"

    # 90-minute lesson requires buffer_min >= ceil(0.1 * 90) = 9
    plan_90 = _clone_plan(plan)
    plan_90.profile.duration_min = 90
    plan_90.activities[1].minutes = 30
    plan_90.activities[2].minutes = 38  # 5 + 30 + 38 + 8 = 81
    plan_90.buffer_min = 8
    spec_90 = CurriculumSpec(
        **{**spec.model_dump(), "duration_min": 90, "buffer_min": 0}
    )
    issues_8 = run_validators(plan_90, spec=spec_90, context=context)
    assert any(
        i.code == "INSUFFICIENT_BUFFER" and i.severity == "major" and i.field_path == "buffer_min"
        for i in issues_8
    )

    plan_90.buffer_min = 9
    assert run_validators(plan_90, spec=spec_90, context=context) == []


def test_profile_invalid_missing_differentiation_and_stigmatizing_label():
    base = _load_mock_plan()
    bad_profile = ClassroomProfile.model_construct(
        duration_min=45,
        class_size=40,
        support_pct=30,
        standard_pct=50,
        extension_pct=10,
        equipment="Bảng lớp",
        learning_gap="",
        learning_gaps=[],
        equipment_items=[],
    )
    invalid_profile_plan = base.model_copy(update={"profile": bad_profile})
    issues_prof = run_validators(invalid_profile_plan)
    assert any(i.code == "PROFILE_INVALID" and i.severity == "critical" for i in issues_prof)
    assert any(i.code == "SCHEMA_INVALID" and i.severity == "critical" for i in issues_prof)

    no_diff_plan = _clone_plan(base)
    no_diff_plan.activities[2].tiers = []
    issues_no_diff = run_validators(no_diff_plan)
    assert any(
        i.code == "MISSING_DIFFERENTIATED_ACTIVITY"
        and i.severity == "critical"
        and i.field_path == "activities"
        for i in issues_no_diff
    )

    stigma_plan = _clone_plan(base)
    stigma_plan.activities[0].teacher_action = "Chia nhóm yếu lên bảng làm bài."
    issues_stigma = run_validators(stigma_plan)
    assert any(
        i.code == "STIGMATIZING_LABEL"
        and i.severity == "major"
        and i.activity_id == "warmup"
        and i.field_path == "activities[0].teacher_action"
        for i in issues_stigma
    )


def test_objectives_missing_uncovered_and_unknown():
    spec = _build_b16_spec()
    context = _build_b16_context()

    empty_obj_plan = _clone_plan(_load_mock_plan())
    empty_obj_plan.objectives = []
    issues_empty = run_validators(empty_obj_plan, spec=spec, context=context)
    assert any(
        i.code == "MISSING_OBJECTIVES" and i.severity == "critical" and i.field_path == "objectives"
        for i in issues_empty
    )

    uncovered_plan = _clone_plan(_load_mock_plan())
    for act in uncovered_plan.activities:
        act.objective_ids = [oid for oid in act.objective_ids if oid != "B16_O3"]
    issues_uncovered = run_validators(uncovered_plan, spec=spec, context=context)
    assert any(
        i.code == "UNCOVERED_OBJECTIVE" and i.severity == "critical" and i.field_path == "activities"
        for i in issues_uncovered
    )

    unknown_plan = _clone_plan(_load_mock_plan())
    unknown_plan.activities[0].objective_ids.append("B16_O99")
    issues_unknown = run_validators(unknown_plan, spec=spec, context=context)
    assert any(
        i.code == "UNKNOWN_OBJECTIVE_ID"
        and i.severity == "major"
        and i.activity_id == "warmup"
        and i.field_path == "activities[0].objective_ids"
        for i in issues_unknown
    )


def test_citations_at_plan_and_tier_levels_and_page_mismatch():
    chunks = _load_chunks()
    spec = _build_b16_spec(chunks)
    context = _build_b16_context(chunks)

    # Plan-level hallucination & tier-level out-of-scope leak
    bad_cite_plan = _clone_plan(_load_mock_plan())
    bad_cite_plan.source_chunk_ids.append("T2_B16_GHOST01")
    bad_cite_plan.activities[2].tiers[0].source_chunk_ids.append("T2_B17_DEF01")

    issues = run_validators(bad_cite_plan, spec=spec, context=context)
    assert any(
        i.code == "CITATION_NOT_FOUND"
        and i.severity == "critical"
        and i.activity_id is None
        and i.field_path == "source_chunk_ids"
        for i in issues
    )
    assert any(
        i.code == "CITATION_OUT_OF_SCOPE"
        and i.severity == "critical"
        and i.activity_id == "practice"
        and i.field_path == "activities[2].tiers[0].source_chunk_ids"
        for i in issues
    )

    # Out-of-scope chunk physically present in context.background_chunks is still caught
    leaked_ctx = RetrievedContext(
        lesson_id="B16",
        current_lesson_chunks=[c for c in chunks if c.lesson_id == "B16"],
        background_chunks=[c for c in chunks if c.lesson_id in ("B15", "B17")],
        allowed_lesson_ids=["B15", "B16"],
    )
    leak_plan = _clone_plan(_load_mock_plan())
    leak_plan.activities[1].source_chunk_ids.append("T2_B17_DEF01")
    leak_issues = run_validators(leak_plan, spec=spec, context=leaked_ctx)
    assert any(
        i.code == "CITATION_OUT_OF_SCOPE"
        and i.severity == "critical"
        and i.activity_id == "theory"
        for i in leak_issues
    )

    # context=None falls back to spec.allowed_chunk_ids
    spec_only_issues = run_validators(bad_cite_plan, spec=spec, context=None)
    assert any(i.code == "CITATION_NOT_FOUND" and i.field_path == "source_chunk_ids" for i in spec_only_issues)
    assert any(
        i.code == "CITATION_OUT_OF_SCOPE" and i.field_path == "activities[2].tiers[0].source_chunk_ids"
        for i in spec_only_issues
    )

    # Claimed page mismatch vs actual metadata pages
    page_mismatch_plan = _clone_plan(_load_mock_plan())
    page_mismatch_plan.source = "Toán 10 · Tập 2 · Bài 16 · tr. 99"
    mismatch_issues = run_validators(page_mismatch_plan, spec=spec, context=context)
    mismatch = [i for i in mismatch_issues if i.code == "CITATION_PAGE_MISMATCH"]
    assert len(mismatch) == 1
    assert mismatch[0].severity == "major"
    assert mismatch[0].field_path == "source"
    assert "11" in mismatch[0].suggestion and "15" in mismatch[0].suggestion

    # Valid page range passes cleanly
    valid_page_plan = _clone_plan(_load_mock_plan())
    valid_page_plan.source = "Toán 10 · Tập 2 · Bài 16 · tr. 11-15"
    assert run_validators(valid_page_plan, spec=spec, context=context) == []


def test_scope_keyword_unicode_word_boundaries_and_negation_guard():
    spec = _build_b16_spec()
    context = _build_b16_context()

    # Non-boundary substring must NOT trigger a false positive
    non_boundary_plan = _clone_plan(_load_mock_plan())
    non_boundary_plan.activities[0].description = "Ký hiệu mẫu xđạo hàmy trong thử nghiệm không phải từ khóa."
    assert run_validators(non_boundary_plan, spec=spec, context=context) == []

    # Negated prohibition ("không dùng đạo hàm") must NOT trigger a false positive
    negated_plan = _clone_plan(_load_mock_plan())
    negated_plan.activities[2].tiers[2].hints = ["Giải bằng tách bình phương, không dùng đạo hàm."]
    assert run_validators(negated_plan, spec=spec, context=context) == []

    # Affirmative mention must emit major (never critical)
    affirmative_plan = _clone_plan(_load_mock_plan())
    affirmative_plan.activities[2].tiers[2].task = "Tính đạo hàm để tìm cực trị của parabol."
    issues = run_validators(affirmative_plan, spec=spec, context=context)
    scope_issues = [i for i in issues if i.code == "SCOPE_KEYWORD_WARNING"]
    assert len(scope_issues) == 1
    assert scope_issues[0].severity == "major"
    assert scope_issues[0].activity_id == "practice"
    assert scope_issues[0].field_path == "activities[2].tiers[2].task"


# ---------------------------------------------------------------------------
# 4. Group 7: SymPy Math Verifier Integration & wrong_quadratic_vertex
# ---------------------------------------------------------------------------


def test_hard_error_wrong_quadratic_vertex():
    scenarios = _load_hard_error_scenarios()
    scenario = scenarios["wrong_quadratic_vertex"]
    mutated = scenario["mutated_verification"]

    plan = _clone_plan(_load_mock_plan())
    plan.activities[2].tiers[0].verification = QuadraticVertexSpec.model_validate(mutated)

    spec = _build_b16_spec()
    context = _build_b16_context()

    issues = run_validators(plan, spec=spec, context=context)
    _assert_matches_expected_issue(issues, scenario["expected_issue"])


def test_validators_math_error_unsupported_and_mismatch():
    spec = _build_b16_spec()
    context = _build_b16_context()

    # UNSUPPORTED tier (verification=None) -> minor MATH_VERIFICATION_UNSUPPORTED
    unsup_plan = _clone_plan(_load_mock_plan())
    unsup_plan.activities[2].tiers[1].verification = None
    unsup_issues = run_validators(unsup_plan, spec=spec, context=context)
    assert any(
        i.severity == "minor"
        and i.source == "math_verifier"
        and i.code == "MATH_VERIFICATION_UNSUPPORTED"
        and i.activity_id == "practice"
        and i.field_path == "activities[2].tiers[1].verification"
        for i in unsup_issues
    )

    # ERROR from zero-division or invalid constructed spec -> critical MATH_VERIFICATION_ERROR
    err_plan = _clone_plan(_load_mock_plan())
    err_plan.activities[2].tiers[0].verification = QuadraticVertexSpec.model_construct(
        problem_type="quadratic_vertex",
        a=0,
        b=2,
        c=1,
        expected_x=0,
        expected_y=1,
    )
    err_issues = run_validators(err_plan, spec=spec, context=context)
    assert any(
        i.severity == "critical"
        and i.source == "math_verifier"
        and i.code == "MATH_VERIFICATION_ERROR"
        and i.activity_id == "practice"
        and i.field_path == "activities[2].tiers[0].verification"
        for i in err_issues
    )

    # Task/spec contradiction -> minor MATH_TASK_SPEC_MISMATCH
    mismatch_plan = _clone_plan(_load_mock_plan())
    mismatch_plan.activities[2].tiers[0].task = "Tìm tọa độ đỉnh hàm số y = x^2 + 6x + 5."
    mismatch_issues = run_validators(mismatch_plan, spec=spec, context=context)
    assert any(
        i.severity == "minor"
        and i.source == "math_verifier"
        and i.code == "MATH_TASK_SPEC_MISMATCH"
        and i.activity_id == "practice"
        and i.field_path == "activities[2].tiers[0].task"
        for i in mismatch_issues
    )


# ---------------------------------------------------------------------------
# 5. P1 Audit Regression Tests (Chapter-Review Chunks, Partial Buffer, Citations)
# ---------------------------------------------------------------------------

REAL_CHAPTER_REVIEW_CHUNKS = [
    ("T1_C01_EX01", 1, "C01", "C01_REV"),
    ("T1_C01_EXR01", 1, "C01", "C01_REV"),
    ("T1_C02_EXR01", 1, "C02", "C02_REV"),
    ("T1_C02_EXR02", 1, "C02", "C02_REV"),
    ("T1_C05_EXR01", 1, "C05", "C05_REV"),
    ("T1_C05_EXR02", 1, "C05", "C05_REV"),
    ("T2_C06_EXR01", 2, "C06", "C06_REV"),
    ("T2_C08_EXR01", 2, "C08", "C08_REV"),
    ("T2_C09_EXR01", 2, "C09", "C09_REV"),
    ("T2_C09_ACT01", 2, "C09", "C09_REV"),
    ("T2_C06_REV01", 2, "C06", "C06_REV"),
    ("T2_C06_REV_01", 2, "C06", "C06_REV"),
]


@pytest.mark.parametrize("chunk_id,volume,chapter,lesson_id", REAL_CHAPTER_REVIEW_CHUNKS)
def test_chapter_review_chunk_ids_in_scope_pass_and_future_out_of_scope(
    chunk_id: str, volume: int, chapter: str, lesson_id: str
):
    chunks = _load_chunks()
    spec = _build_b16_spec(chunks)
    context = _build_b16_context(chunks)

    # 1. Future-scope leak (chunk not in B15/B16 context) MUST emit CITATION_OUT_OF_SCOPE (not CITATION_NOT_FOUND)
    future_plan = _clone_plan(_load_mock_plan())
    future_plan.activities[1].source_chunk_ids.append(chunk_id)
    future_issues = run_validators(future_plan, spec=spec, context=context)
    cite_issues = [i for i in future_issues if i.field_path == "activities[1].source_chunk_ids"]
    assert len(cite_issues) == 1
    assert cite_issues[0].code == "CITATION_OUT_OF_SCOPE"
    assert cite_issues[0].severity == "critical"
    assert lesson_id in cite_issues[0].evidence

    # Also verify spec-only path (context=None) maps to CITATION_OUT_OF_SCOPE
    spec_only_issues = run_validators(future_plan, spec=spec, context=None)
    spec_cite_issues = [i for i in spec_only_issues if i.field_path == "activities[1].source_chunk_ids"]
    assert len(spec_cite_issues) == 1
    assert spec_cite_issues[0].code == "CITATION_OUT_OF_SCOPE"

    # 2. In-scope chapter-review chunk MUST pass cleanly (both with context and spec-only)
    rev_chunk = TextbookChunk(
        chunk_id=chunk_id,
        volume=volume,
        chapter=chapter,
        lesson_id=lesson_id,
        lesson_order=20,
        block_type="exercise",
        printed_page=15,
        content_md=f"Bài tập ôn tập chương {chapter}.",
    )
    in_scope_ctx = RetrievedContext(
        lesson_id="B16",
        current_lesson_chunks=[c for c in chunks if c.lesson_id == "B16"],
        background_chunks=[*[c for c in chunks if c.lesson_id == "B15"], rev_chunk],
        allowed_lesson_ids=["B15", "B16", lesson_id],
    )
    in_scope_spec = spec.model_copy(
        update={"allowed_chunk_ids": [*spec.allowed_chunk_ids, chunk_id]}
    )
    in_scope_plan = _clone_plan(_load_mock_plan())
    in_scope_plan.activities[1].source_chunk_ids.append(chunk_id)
    assert run_validators(in_scope_plan, spec=in_scope_spec, context=in_scope_ctx) == []
    assert run_validators(in_scope_plan, spec=in_scope_spec, context=None) == []


def test_time_partial_insufficient_buffer_emits_single_critical_budget_exceeded():
    spec = _build_b16_spec()
    context = _build_b16_context()

    # duration=45, min_buffer=5, total=44, buffer_min=1 -> used=45 <= 45,
    # yet total + max(1, 5) = 49 > 45 -> MUST emit both INSUFFICIENT_BUFFER and TIME_BUDGET_EXCEEDED
    partial_plan = _clone_plan(_load_mock_plan())
    partial_plan.profile.duration_min = 45
    partial_plan.buffer_min = 1
    partial_plan.activities[0].minutes = 5
    partial_plan.activities[1].minutes = 12
    partial_plan.activities[2].minutes = 19
    partial_plan.activities[3].minutes = 8  # sum = 44

    issues = run_validators(partial_plan, spec=spec, context=context)
    budget_issues = [i for i in issues if i.code == "TIME_BUDGET_EXCEEDED"]
    buffer_issues = [i for i in issues if i.code == "INSUFFICIENT_BUFFER"]
    assert len(budget_issues) == 1
    assert budget_issues[0].severity == "critical"
    assert len(buffer_issues) == 1
    assert buffer_issues[0].severity == "major"

    # Direct overflow with partial buffer (total=45, buffer_min=1 -> used=46 > 45) must NOT duplicate TIME_BUDGET_EXCEEDED
    overflow_plan = _clone_plan(partial_plan)
    overflow_plan.activities[2].minutes = 20  # sum = 45
    overflow_issues = run_validators(overflow_plan, spec=spec, context=context)
    assert len([i for i in overflow_issues if i.code == "TIME_BUDGET_EXCEEDED"]) == 1
    assert len([i for i in overflow_issues if i.code == "INSUFFICIENT_BUFFER"]) == 1


def test_citations_zero_citations_and_mixed_hallucinated_pages():
    chunks = _load_chunks()
    spec = _build_b16_spec(chunks)
    context = _build_b16_context(chunks)

    # Zero citations across all 3 levels -> MISSING_CITATIONS (both with context and spec-only)
    empty_cite_plan = _clone_plan(_load_mock_plan())
    empty_cite_plan.source_chunk_ids = []
    for act in empty_cite_plan.activities:
        act.source_chunk_ids = []
        for tier in act.tiers:
            tier.source_chunk_ids = []

    issues_ctx = run_validators(empty_cite_plan, spec=spec, context=context)
    missing_ctx = [i for i in issues_ctx if i.code == "MISSING_CITATIONS"]
    assert len(missing_ctx) == 1
    assert missing_ctx[0].severity == "critical"
    assert missing_ctx[0].field_path == "source_chunk_ids"

    issues_spec_only = run_validators(empty_cite_plan, spec=spec, context=None)
    assert any(i.code == "MISSING_CITATIONS" and i.severity == "critical" for i in issues_spec_only)

    # Without context or spec, zero citations does not falsely error
    assert run_validators(empty_cite_plan, spec=None, context=None) == []

    # Mixed valid + hallucinated page ("tr. 11, 999") MUST emit CITATION_PAGE_MISMATCH
    mixed_page_plan = _clone_plan(_load_mock_plan())
    mixed_page_plan.source = "Toán 10 · Tập 2 · Bài 16 · tr. 11, 999"
    mixed_issues = run_validators(mixed_page_plan, spec=spec, context=context)
    mixed_mismatch = [i for i in mixed_issues if i.code == "CITATION_PAGE_MISMATCH"]
    assert len(mixed_mismatch) == 1
    assert mixed_mismatch[0].severity == "major"
    assert "999" in mixed_mismatch[0].evidence

    # Hallucinated range endpoint ("tr. 11-999") MUST also emit CITATION_PAGE_MISMATCH
    bad_range_plan = _clone_plan(_load_mock_plan())
    bad_range_plan.source = "Toán 10 · Tập 2 · Bài 16 · tr. 11-999"
    bad_range_issues = run_validators(bad_range_plan, spec=spec, context=context)
    assert any(i.code == "CITATION_PAGE_MISMATCH" and "999" in i.evidence for i in bad_range_issues)

    # Legitimate range ("tr. 11-12") where both endpoints exist in cited metadata passes cleanly
    valid_range_plan = _clone_plan(_load_mock_plan())
    valid_range_plan.source = "Toán 10 · Tập 2 · Bài 16 · tr. 11-12"
    assert run_validators(valid_range_plan, spec=spec, context=context) == []


def _counting_tier(task: str, answer: str, **spec) -> TierTask:
    return TierTask(tier="standard", task=task, answer=answer, verification={"problem_type": "combinatorics", **spec})


# Live run of B24: the answer 96 was right, but the declared check was only C(10, 3) = 120.
LIVE_COUNTING_TASK = (
    "Câu 1 [Áp dụng]: Tính số cách chọn 1 nam và 2 nữ.\nCâu 2 [Áp dụng]: Tính số cách chọn 2 nam và 1 nữ.\n"
    "Câu 3 [Áp dụng]: Tổng hợp hai kết quả để có số cách chọn nhóm 3 có cả nam và nữ."
)


@pytest.mark.parametrize(
    ("task", "spec"),
    [
        (LIVE_COUNTING_TASK, {"operation": "C", "n": 10, "k": 3, "expected_value": 120}),
        (
            "Tổ có 6 nam và 4 nữ. Tính số cách chọn 3 học sinh trong 10 bạn sao cho có cả nam và nữ.",
            {"operation": "C", "n": 10, "k": 3, "expected_value": 120},
        ),
    ],
)
def test_formula_that_is_not_the_counting_task_needs_review(task, spec):
    from backend.math_verifier import check_tier_spec_consistency

    assert check_tier_spec_consistency(_counting_tier(task, "Kết quả: $C_{10}^3 = 120$ cách.", **spec))


@pytest.mark.parametrize(
    ("task", "answer", "spec"),
    [
        ("Có bao nhiêu cách chọn 3 học sinh từ 10 học sinh?", "120", ("C", 10, 3, 120)),
        ("Tổ có 6 nam và 4 nữ. Chọn ba bạn bất kì, có bao nhiêu cách?", "120", ("C", 10, 3, 120)),
        ("Nhóm có 4 nam và 4 nữ. Có bao nhiêu cách chọn 2 bạn?", "28", ("C", 8, 2, 28)),
        ("Từ các chữ số 1, 3, 5, 7 lập được bao nhiêu số có 2 chữ số khác nhau?", "12", ("A", 4, 2, 12)),
        ("Có bao nhiêu cách xếp năm bạn vào một hàng dọc?", "120", ("P", 5, None, 120)),
        (
            "Câu 1: Chọn 2 bạn từ 7 bạn, có bao nhiêu cách?\nCâu 2: Có bao nhiêu cách nếu có ít nhất 1 nữ?",
            "21", ("C", 7, 2, 21),
        ),
    ],
)
def test_formula_that_matches_the_counting_task_is_accepted(task, answer, spec):
    from backend.math_verifier import check_tier_spec_consistency

    operation, n, k, value = spec
    tier = _counting_tier(task, f"Kết quả là {answer}.", operation=operation, n=n, k=k, expected_value=value)
    assert check_tier_spec_consistency(tier) == []


def test_failed_check_with_the_wrong_formula_does_not_offer_its_result_as_the_answer():
    """Live run of B24: told that the answer "must be 120", the model replaced the correct answer 96."""
    plan = LessonPlan.model_validate_json((FIXTURES_DIR / "mock_lesson_plan.json").read_text(encoding="utf-8"))
    practice = next(activity for activity in plan.activities if activity.tiers)
    from backend.validators import run_validators_with_math

    def suggestion(task):
        practice.tiers[1] = _counting_tier(task, "Kết quả: 96.", operation="C", n=10, k=3, expected_value=96)
        issues, _ = run_validators_with_math(plan, None, None)
        return next(i.suggestion for i in issues if i.code == "MATH_VERIFICATION_FAILED")

    wrong_formula = suggestion(LIVE_COUNTING_TASK)
    assert "KHÔNG lấy 120" in wrong_formula and "phải là 120" not in wrong_formula
    assert "phải là 120" in suggestion("Có bao nhiêu cách chọn 3 học sinh từ 10 học sinh?")
