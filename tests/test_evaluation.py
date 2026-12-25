"""Comprehensive unit and offline integration tests for TV5 evaluation & benchmark suite."""

from __future__ import annotations

import json
import math
from functools import partial
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from backend.agents._shared import PROMPT_VERSION_TAG
from backend.agents.critic import REVIEW_CRITERIA
from backend.agents.designer import LESSON_OUTPUT_REQUIREMENTS
from backend.ingest import DEFAULT_CHUNKS_PATH, DEFAULT_SYLLABUS_PATH, load_chunks, load_syllabus
from backend.llm_client import LLMError
from backend.schemas import (
    Activity,
    ActivityPatch,
    BloomAssessmentItem,
    ClassroomProfile,
    CurriculumSpec,
    Issue,
    LessonPlan,
    LessonSyllabus,
    MathVerificationResult,
    PlanPatch,
    RetrievedContext,
    ReviewResult,
    SyllabusObjective,
    TextbookChunk,
    TierTask,
    TokenUsage,
    VersionSnapshot,
)
from evaluation.analyze_results import (
    analyze_all,
    cohens_kappa,
    compute_agreement_metrics,
    mean_std,
    percentile,
    render_markdown_report,
    spearman_rho,
)
from evaluation.baselines import (
    BaselineDependencies,
    BaselineRunResult,
    compare_full_rewrite_vs_local_patch,
    fallback_verify_plan_math,
    run_b1_no_rag,
    run_b2_flat_rag,
    run_b3_scoped_self_refine,
    run_b4_multi_agent_no_repair,
    run_b5_full_v4,
    run_baseline,
)
from evaluation.judge import (
    EXPECTED_CRITERION_IDS,
    AnswerCheck,
    BlindJudgeRecord,
    CriterionVerdict,
    EnvStructuredLLMClient,
    LLMJudgeOutput,
    QAJudgeOutput,
    anonymize_and_shuffle_runs,
    enforce_objective_findings,
    export_human_blind_packet,
    judge_runs_blind,
    load_rubric_text,
)
from evaluation.run_benchmark import DEFAULT_PRICING_SNAPSHOT, _run_single_qa_case, run_benchmark_suite
from tests.fixtures.mock_llm_client import FIXTURES_DIR, MockLLMClient, confirmed_answers, matching_solutions


def _load_fixture_chunks() -> list[TextbookChunk]:
    return [
        TextbookChunk.model_validate_json(line)
        for line in (FIXTURES_DIR / "mock_chunks.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _load_fixture_syllabus() -> dict[str, LessonSyllabus]:
    raw = json.loads((FIXTURES_DIR / "mock_syllabus_index.json").read_text(encoding="utf-8"))
    return {row["lesson_id"]: LessonSyllabus.model_validate(row) for row in raw}


def _load_fixture_plan() -> LessonPlan:
    return LessonPlan.model_validate_json(
        (FIXTURES_DIR / "mock_lesson_plan.json").read_text(encoding="utf-8")
    )


def _profile_b() -> ClassroomProfile:
    return ClassroomProfile(
        duration_min=45,
        class_size=40,
        support_pct=30,
        standard_pct=50,
        extension_pct=20,
        equipment="Bảng và máy chiếu",
        learning_gap="Đọc tọa độ điểm trên mặt phẳng Oxy",
    )


def _make_support_hint_patch(
    plan: LessonPlan,
    extra_hints: list[str],
    reason: str,
) -> PlanPatch:
    """Create a field-scoped PlanPatch targeting only activities[2].tiers[0].hints."""
    practice = next(activity for activity in plan.activities if activity.id == "practice")
    support, *other_tiers = practice.tiers
    updated_support = support.model_copy(update={"hints": [*support.hints, *extra_hints]})
    return PlanPatch(
        patches=[ActivityPatch(activity_id="practice", tiers=[updated_support, *other_tiers])],
        reason=reason,
    )


def _make_judge_output(score_override: dict[str, int] | None = None, *, oos: bool = False) -> LLMJudgeOutput:
    ov = score_override or {}
    return LLMJudgeOutput(
        criteria=[
            CriterionVerdict(
                criterion_id=cid,  # type: ignore[arg-type]
                score=ov.get(cid, 1),  # type: ignore[arg-type]
                evidence=f"Evidence {cid}",
            )
            for cid in EXPECTED_CRITERION_IDS
        ],
        confirmed_out_of_scope=oos,
        math_sample_correct=True,
    )


# ---------------------------------------------------------------------------
# 1. Rubric & Baseline Execution Tests (B1-B5)
# ---------------------------------------------------------------------------


def test_rubric_contains_all_15_criterion_ids():
    rubric = load_rubric_text()
    for cid in EXPECTED_CRITERION_IDS:
        assert f"`{cid}`" in rubric


def test_b1_b2_b3_b4_b5_execution_and_scope_behavior():
    chunks = _load_fixture_chunks()
    syllabus = _load_fixture_syllabus()
    deps = BaselineDependencies(corpus_chunks=chunks, syllabus=syllabus)
    profile = _profile_b()

    # B1: zero RAG chunks
    b1_res = run_b1_no_rag(
        lesson_id="B16", profile=profile, profile_id="B", llm=MockLLMClient(), deps=deps
    )
    assert b1_res.status == "COMPLETED"
    assert b1_res.retrieved_chunk_ids == []
    assert b1_res.plan is not None

    # B2: flat RAG over all chunks can pull future B17 chunk when query overlaps
    b2_res = run_b2_flat_rag(
        lesson_id="B16",
        profile=profile,
        profile_id="B",
        llm=MockLLMClient(),
        deps=deps,
        flat_k=8,
    )
    assert "T2_B17_DEF01" in b2_res.retrieved_chunk_ids
    assert "B17" not in b2_res.allowed_lesson_ids

    # B3: scoped RAG (no B17 leak) + self-refine rounds
    passing_review = ReviewResult(
        passed=True,
        blocking_count=0,
        quality_score=90.0,
        perspective_notes={"support": "ok", "standard": "ok", "extension": "ok", "teacher": "ok"},
        issues=[],
        answer_checks=confirmed_answers(_load_fixture_plan()),
    )
    b3_llm = MockLLMClient(
        queued_responses=[
            _load_fixture_plan(),  # draft
            json.loads((FIXTURES_DIR / "mock_review_result.json").read_text(encoding="utf-8")),  # critique r1
            _load_fixture_plan(),  # revise r1
            passing_review,  # critique r2
        ]
    )
    b3_res = run_b3_scoped_self_refine(
        lesson_id="B16", profile=profile, profile_id="B", llm=b3_llm, deps=deps, max_refine_rounds=2
    )
    assert "T2_B17_DEF01" not in b3_res.retrieved_chunk_ids
    assert len(b3_res.agent_traces) == 4
    assert "llm_calls=4" in b3_res.compute_budget_note

    # B4: Curriculum + Designer only (no Critic / no repair)
    b4_res = run_b4_multi_agent_no_repair(
        lesson_id="B16", profile=profile, profile_id="B", llm=MockLLMClient(), deps=deps
    )
    assert b4_res.spec is not None
    assert len(b4_res.versions) == 1
    assert [t.agent_name for t in b4_res.agent_traces] == ["curriculum", "designer_draft"]

    # B5: Full V4 with surgical patch + mandatory final re-review
    b5_llm = MockLLMClient(
        queued_responses=[
            None,  # unused placeholder? No, MockLLMClient pops left sequentially:
        ][1:]
    )
    # Build explicit sequence: Curriculum -> Designer -> Critic(fail) -> Patch -> Critic(pass)
    fixture_plan = _load_fixture_plan()
    b5_llm = MockLLMClient(
        queued_responses=[
            MockLLMClient()._default_for_schema(CurriculumSpec),
            fixture_plan,
            json.loads((FIXTURES_DIR / "mock_review_result.json").read_text(encoding="utf-8")),
            _make_support_hint_patch(
                fixture_plan,
                ["Bổ sung ví dụ mẫu đổi dấu -(-4) = 4 cho nhóm Hỗ trợ."],
                "Khắc phục lỗi gợi ý dấu.",
            ),
            passing_review,
        ]
    )
    b5_res = run_b5_full_v4(
        lesson_id="B16", profile=profile, profile_id="B", llm=b5_llm, deps=deps, max_repair_attempts=2
    )
    assert b5_res.status == "VERIFIED"
    assert len(b5_res.versions) == 2
    assert b5_res.versions[-1].review is not None
    assert b5_res.versions[-1].patched_activity_ids == ["practice"]
    assert b5_res.plan is not None
    assert any("đổi dấu -(-4) = 4" in hint for hint in b5_res.plan.activities[2].tiers[0].hints)


def test_b5_marks_needs_review_when_blocking_issues_persist_after_max_attempts():
    chunks = _load_fixture_chunks()
    syllabus = _load_fixture_syllabus()
    deps = BaselineDependencies(corpus_chunks=chunks, syllabus=syllabus)
    failing_review = ReviewResult.model_validate_json(
        (FIXTURES_DIR / "mock_review_result.json").read_text(encoding="utf-8")
    )
    # v0 + 2 patches = 3 evaluations, all fail
    fixture_plan = _load_fixture_plan()
    llm = MockLLMClient(
        queued_responses=[
            MockLLMClient()._default_for_schema(CurriculumSpec),
            fixture_plan,
            failing_review,  # v0 critic
            _make_support_hint_patch(fixture_plan, ["Sửa lần 1"], "r1"),
            failing_review,  # v1 critic
            _make_support_hint_patch(fixture_plan, ["Sửa lần 1", "Sửa lần 2"], "r2"),
            failing_review,  # v2 critic (mandatory final validation & critic!)
        ]
    )
    res = run_b5_full_v4(
        lesson_id="B16",
        profile=_profile_b(),
        profile_id="B",
        llm=llm,
        deps=deps,
        max_repair_attempts=2,
    )
    assert res.status == "NEEDS_REVIEW"
    assert len(res.versions) == 3
    assert res.plan is not None and res.plan.review_status == "NEEDS_REVIEW"
    assert len(res.plan.warnings) >= 1


# ---------------------------------------------------------------------------
# 2. Ablation & Math Verifier Fallback Tests
# ---------------------------------------------------------------------------


def test_compare_full_rewrite_vs_local_patch_measures_out_of_patch_mutation():
    chunks = _load_fixture_chunks()
    syllabus = _load_fixture_syllabus()
    deps = BaselineDependencies(corpus_chunks=chunks, syllabus=syllabus)
    plan_v0 = _load_fixture_plan()
    spec = MockLLMClient()._default_for_schema(CurriculumSpec)
    ctx = RetrievedContext(
        lesson_id="B16",
        current_lesson_chunks=[c for c in chunks if c.lesson_id == "B16"],
        background_chunks=[c for c in chunks if c.lesson_id == "B15"],
        allowed_lesson_ids=["B15", "B16"],
    )
    failing_review = ReviewResult.model_validate_json(
        (FIXTURES_DIR / "mock_review_result.json").read_text(encoding="utf-8")
    )
    passing_review = ReviewResult(
        passed=True,
        blocking_count=0,
        quality_score=92.0,
        perspective_notes={"support": "ok", "standard": "ok", "extension": "ok", "teacher": "ok"},
        issues=[],
        answer_checks=confirmed_answers(_load_fixture_plan()),
    )

    # Full rewrite mutates warmup & theory unnecessarily
    rewritten_plan = plan_v0.model_copy(
        update={
            "activities": [
                act.model_copy(update={"description": f"[REWRITTEN] {act.description}"})
                for act in plan_v0.activities
            ]
        }
    )

    local_llm = MockLLMClient(
        queued_responses=[
            _make_support_hint_patch(plan_v0, ["Sửa cục bộ practice"], "fix"),
            passing_review,
        ]
    )
    rewrite_llm = MockLLMClient(queued_responses=[rewritten_plan, passing_review])

    cmp = compare_full_rewrite_vs_local_patch(
        initial_plan=plan_v0,
        spec=spec,
        context=ctx,
        initial_hard_issues=[],
        initial_review=failing_review,
        local_patch_llm=local_llm,
        full_rewrite_llm=rewrite_llm,
        deps=deps,
        max_attempts=2,
    )
    assert cmp["local_patch"]["passed"] is True
    assert cmp["local_patch"]["out_of_patch_change_rate"] == 0.0
    assert cmp["full_rewrite"]["out_of_patch_change_rate"] > 0.0


def test_math_verifier_fallback_distinguishes_pass_fail_and_unsupported():
    plan = _load_fixture_plan()
    # Add an UNSUPPORTED task (verification=None) and a FAIL task
    bad_tier = TierTask(
        tier="extension",
        task="Chứng minh tính chất tổng quát.",
        answer="Lời giải mở.",
        verification=None,
    )
    wrong_tier = TierTask(
        tier="support",
        task="Tính C(5, 2).",
        answer="12",
        verification={"problem_type": "combinatorics", "operation": "C", "n": 5, "k": 2, "expected_value": 12},
    )
    mutated = plan.model_copy(
        update={
            "activities": [
                *plan.activities[:-1],
                plan.activities[-1].model_copy(update={"tiers": [bad_tier, wrong_tier]}),
            ]
        }
    )
    results = fallback_verify_plan_math(mutated)
    statuses = [r.status for r in results]
    assert statuses.count("PASS") == 3
    assert statuses.count("UNSUPPORTED") == 1
    assert statuses.count("FAIL") == 1


# ---------------------------------------------------------------------------
# 3. Blind Judge & Human Packet Tests
# ---------------------------------------------------------------------------


def test_blind_judge_strips_method_labels_and_shuffles_deterministically(tmp_path: Path):
    plan = _load_fixture_plan()
    runs = [
        BaselineRunResult(run_id="r1", baseline="B1", lesson_id="B16", profile_id="B", plan=plan),
        BaselineRunResult(run_id="r2", baseline="B5", lesson_id="B16", profile_id="B", plan=plan),
    ]
    items_1, key_1 = anonymize_and_shuffle_runs(runs, seed=99)
    items_2, key_2 = anonymize_and_shuffle_runs(runs, seed=99)
    assert [i.blind_id for i in items_1] == [i.blind_id for i in items_2] == ["BLIND_001", "BLIND_002"]
    assert key_1 == key_2

    judge_llm = MockLLMClient(
        queued_responses=[_make_judge_output(), _make_judge_output({"P5": 0})]
    )
    records, _ = judge_runs_blind(runs, judge_llm, judge_model="mock-judge", seed=99)
    assert len(records) == 2
    # Ensure prompt sent to Judge never leaks baseline IDs or run_ids
    for call in judge_llm.calls:
        assert '"B1"' not in call.user_prompt
        assert '"B5"' not in call.user_prompt
        assert '"r1"' not in call.user_prompt
        assert '"r2"' not in call.user_prompt
        assert "review_status" not in call.user_prompt

    # Human blind packet export
    hp = export_human_blind_packet(runs, tmp_path / "hp", sample_size=2, seed=42)
    packet_txt = hp["packet"].read_text(encoding="utf-8")
    assert "BLIND_001" in packet_txt
    assert "B1-" not in packet_txt and "B5-" not in packet_txt


# ---------------------------------------------------------------------------
# 4. Benchmark CLI & All 10 Metric Groups + Agreement Tests
# ---------------------------------------------------------------------------


def test_offline_benchmark_cli_and_analyze_results(tmp_path: Path):
    out_dir = tmp_path / "bench"
    pilot = run_benchmark_suite(
        mode="pilot",
        output_dir=out_dir,
        mock=True,
        max_cases=4,
        with_judge=True,
        export_human_packet_flag=True,
    )
    assert pilot["manifest"]["run_count"] == 4
    assert (out_dir / "runs.jsonl").is_file()
    assert (out_dir / "judgments.jsonl").is_file()
    assert (out_dir / "blind_key.json").is_file()
    assert (out_dir / "human_packet" / "human_blind_packet.md").is_file()

    qa = run_benchmark_suite(
        mode="qa",
        output_dir=out_dir,
        mock=True,
        max_cases=8,
        with_judge=True,
    )
    assert qa["manifest"]["qa_count"] == 8
    assert (out_dir / "qa_runs.jsonl").is_file()
    assert (out_dir / "qa_judgments.jsonl").is_file()


def test_analyze_all_10_metric_groups_and_agreement_stats():
    chunks = _load_fixture_chunks()
    plan_v0 = _load_fixture_plan()
    plan_v1 = plan_v0.model_copy(
        update={
            "version": 1,
            "activities": [
                plan_v0.activities[0],
                plan_v0.activities[1],
                plan_v0.activities[2].model_copy(update={"description": "Patched practice"}),
                plan_v0.activities[3],
            ],
        }
    )

    # Run with B2 scope leak + regex warning + UNSUPPORTED math + repair success
    r_b2 = BaselineRunResult(
        run_id="run-b2",
        baseline="B2",
        lesson_id="B16",
        profile_id="B",
        plan=plan_v0,
        retrieved_chunk_ids=["T2_B16_DEF01", "T2_B17_DEF01"],
        allowed_lesson_ids=["B15", "B16"],
        final_hard_issues=[
            Issue(
                severity="major",
                source="validator",
                code="SCOPE_KEYWORD_WARNING",
                activity_id="practice",
                evidence="Keyword signal",
                suggestion="Check context",
            )
        ],
        final_math_results=[
            MathVerificationResult(status="PASS", problem_type="quadratic_vertex"),
            MathVerificationResult(status="FAIL", problem_type="quadratic_roots"),
            MathVerificationResult(status="UNSUPPORTED", problem_type="unsupported"),
        ],
        total_latency_ms=100,
        token_usage=TokenUsage(prompt_tokens=100, completion_tokens=50, total_tokens=150),
    )

    v0_snap = VersionSnapshot(
        version=0,
        plan=plan_v0.model_copy(update={"version": 0}),
        hard_issues=[
            Issue(
                severity="critical",
                source="validator",
                code="CITATION_NOT_FOUND",
                activity_id="practice",
                evidence="bad",
                suggestion="fix",
            )
        ],
    )
    v1_snap = VersionSnapshot(
        version=1,
        plan=plan_v1,
        hard_issues=[],
        patched_activity_ids=["practice"],
    )
    r_b5 = BaselineRunResult(
        run_id="run-b5",
        baseline="B5",
        lesson_id="B16",
        profile_id="B",
        plan=plan_v1,
        retrieved_chunk_ids=["T2_B16_DEF01", "T2_B16_THM01"],
        allowed_lesson_ids=["B15", "B16"],
        versions=[v0_snap, v1_snap],
        final_hard_issues=[],
        final_math_results=[
            MathVerificationResult(status="PASS", problem_type="quadratic_vertex"),
            MathVerificationResult(status="UNSUPPORTED", problem_type="unsupported"),
        ],
        total_latency_ms=300,
        token_usage=TokenUsage(prompt_tokens=400, completion_tokens=100, total_tokens=500),
    )

    judgments = [
        BlindJudgeRecord(
            blind_id="BLIND_001",
            run_id="run-b2",
            baseline="B2",
            lesson_id="B16",
            profile_id="B",
            judge_model="judge-x",
            verdict=_make_judge_output({"A3": 0}, oos=False),  # regex flagged, judge says NOT confirmed oos
            alignment_score=4,
            differentiation_score=5,
            practicality_score=5,
            total_score=14,
        ),
        BlindJudgeRecord(
            blind_id="BLIND_002",
            run_id="run-b5",
            baseline="B5",
            lesson_id="B16",
            profile_id="B",
            judge_model="judge-x",
            verdict=_make_judge_output(),
            alignment_score=5,
            differentiation_score=5,
            practicality_score=5,
            total_score=15,
        ),
    ]

    qa_runs = [
        {
            "case_id": "Q1",
            "qa_type": "in_scope",
            "expected_abstain": False,
            "expected_source_lesson_ids": ["B16"],
            "answer": {"answer": "x = -b/(2a)", "abstained": False, "citations": [{"chunk_id": "T2_B16_THM01", "lesson_id": "B16"}]},
        },
        {
            "case_id": "Q2",
            "qa_type": "out_of_scope",
            "expected_abstain": True,
            "expected_source_lesson_ids": [],
            "answer": {"answer": "Ngoài phạm vi.", "abstained": True, "citations": []},
        },
    ]

    summary = analyze_all(
        [r_b2, r_b5],
        judgments=judgments,
        qa_runs=qa_runs,
        chunks=chunks,
        expected_objectives_by_lesson={"B16": ["B16_O1", "B16_O2", "B16_O3"]},
    )

    # Check B2 metrics
    b2 = summary["by_baseline"]["B2"]
    assert b2["rag"]["scope_leakage_chunk_rate"] == 0.5
    assert b2["rag"]["scope_leakage_run_rate"] == 1.0
    assert b2["scope"]["regex_scope_flag_rate"] == 1.0
    assert b2["scope"]["confirmed_out_of_scope_rate"] == 0.0
    # UNSUPPORTED MUST NOT count as PASS: 1 PASS / (1 PASS + 1 FAIL) = 0.5
    assert b2["math"]["verified_answer_correctness"] == 0.5
    assert math.isclose(b2["math"]["unsupported_rate"], 1 / 3, rel_tol=1e-5)

    # Check B5 repair metrics
    b5 = summary["by_baseline"]["B5"]
    assert b5["rag"]["scope_leakage_run_rate"] == 0.0
    assert b5["repair"]["repair_success_rate"] == 1.0
    assert b5["repair"]["regression_rate"] == 0.0
    assert b5["repair"]["out_of_patch_change_rate"]["mean"] == 0.0

    # Check Q&A metrics
    assert summary["qa"]["qa_abstention_accuracy"] == 1.0
    assert summary["qa"]["qa_abstention_f1"] == 1.0

    # Check Markdown report renders cleanly
    md = render_markdown_report(summary)
    assert "| B2 |" in md and "| B5 |" in md


def test_statistical_primitives_cohens_kappa_and_spearman_rho():
    ms = mean_std([2, 4, 4, 4, 5, 5, 7, 9])
    assert ms["n"] == 8 and ms["mean"] == 5.0
    assert percentile([10, 20, 30, 40], 50) == 25.0

    assert cohens_kappa([1, 0, 1, 0], [1, 0, 1, 0]) == 1.0
    # po = 0.7, p_a1 = 0.6, p_b1 = 0.5 -> pe = 0.3 + 0.2 = 0.5 -> kappa = (0.7 - 0.5) / 0.5 = 0.4
    assert math.isclose(
        cohens_kappa([1, 1, 1, 1, 1, 1, 0, 0, 0, 0], [1, 1, 1, 1, 0, 0, 1, 0, 0, 0]),
        0.4,
        abs_tol=1e-6,
    )

    assert spearman_rho([10, 20, 30, 40], [1, 2, 3, 4]) == 1.0
    assert spearman_rho([10, 20, 30, 40], [4, 3, 2, 1]) == -1.0
    # Tied ranks check
    rho_tied = spearman_rho([10, 10, 20, 30], [1, 2, 3, 4])
    assert rho_tied is not None and rho_tied > 0.9

    ag = compute_agreement_metrics(
        [{"blind_id": "B1", "criteria": {cid: 1 for cid in EXPECTED_CRITERION_IDS}}],
        [{"blind_id": "B1", "criteria": {cid: 1 for cid in EXPECTED_CRITERION_IDS}}],
    )
    assert ag["paired_n"] == 1
    assert ag["binary_cohens_kappa"] == 1.0


# ---------------------------------------------------------------------------
# 5. Week 3 Integration Tests: Real TV1/TV2/TV3 Stack & Pilot Diagnostics
# ---------------------------------------------------------------------------


def test_week3_pilot_diagnostics_and_auto_analyze_uses_confirmed_objectives(tmp_path: Path):
    out_dir = tmp_path / "pilot_w3"
    result = run_benchmark_suite(
        mode="pilot",
        output_dir=out_dir,
        mock=True,
        max_cases=8,
        with_judge=True,
        auto_analyze=True,
    )
    assert result["manifest"]["used_corpus_fallback"] is False
    assert (out_dir / "summary.json").is_file()
    assert (out_dir / "summary.md").is_file()

    summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
    diag = summary["pilot_diagnostics"]
    gates = diag["prompt_lock_gates"]
    assert gates["zero_technical_errors"] is True
    assert gates["zero_b5_scope_leak"] is True
    assert gates["dataset_hash_consistent"] is True

    # Confirm B5 received confirmed objectives from TV1's data/syllabus_index.json
    runs = [
        BaselineRunResult.model_validate_json(line)
        for line in (out_dir / "runs.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    b5_runs = [r for r in runs if r.baseline == "B5"]
    assert len(b5_runs) >= 1
    for r in b5_runs:
        assert r.spec is not None
        assert all(obj.status == "confirmed" for obj in r.spec.confirmed_objectives)

    md = (out_dir / "summary.md").read_text(encoding="utf-8")
    assert "## 4. Chẩn đoán lỗi Pilot & Cổng khóa Prompt (Tuần 3)" in md


def test_week3_b5_full_v4_runs_with_real_tv1_tv2_tv3_stack():
    """Verify run_b5_full_v4 executes end-to-end with TV1 retrieval, TV2 agents, and TV3 SymPy validators."""
    from backend.ingest import DEFAULT_CHUNKS_PATH, DEFAULT_SYLLABUS_PATH, load_chunks, load_syllabus

    chunks = load_chunks(DEFAULT_CHUNKS_PATH)
    syllabus = load_syllabus(DEFAULT_SYLLABUS_PATH)
    deps = BaselineDependencies(corpus_chunks=chunks, syllabus=syllabus)
    confirmed_objs = [o for o in syllabus["B16"].objectives if o.status == "confirmed"]
    valid_obj_ids = [o.id for o in confirmed_objs]
    b16_cids = {c.chunk_id for c in chunks if c.lesson_id == "B16"}

    raw_plan = _load_fixture_plan()
    cleaned_activities = []
    for act in raw_plan.activities:
        kept_oids = [oid for oid in act.objective_ids if oid in set(valid_obj_ids)]
        if act.id == "practice":
            kept_oids = list(valid_obj_ids)
        elif not kept_oids:
            kept_oids = valid_obj_ids[:1]
        cleaned_activities.append(
            act.model_copy(
                update={
                    "objective_ids": kept_oids,
                    "source_chunk_ids": [cid for cid in act.source_chunk_ids if cid in b16_cids],
                    "tiers": [
                        t.model_copy(
                            update={"source_chunk_ids": [cid for cid in t.source_chunk_ids if cid in b16_cids]}
                        )
                        for t in act.tiers
                    ],
                }
            )
        )
    plan = raw_plan.model_copy(
        update={
            "objectives": [o.text for o in confirmed_objs],
            "source_chunk_ids": [cid for cid in raw_plan.source_chunk_ids if cid in b16_cids],
            "activities": cleaned_activities,
        }
    )
    spec = CurriculumSpec(
        lesson_id="B16",
        title=syllabus["B16"].title,
        periods=1,
        duration_min=45,
        buffer_min=5,
        confirmed_objectives=confirmed_objs,
        allowed_chunk_ids=list(plan.source_chunk_ids),
        forbidden_concepts=syllabus["B16"].forbidden_future_concepts,
        time_allocation={"warmup": 5, "theory": 12, "practice": 15, "review": 8},
    )
    passing_review = ReviewResult(
        passed=True,
        blocking_count=0,
        quality_score=91.0,
        perspective_notes={"support": "ok", "standard": "ok", "extension": "ok", "teacher": "ok"},
        issues=[],
        answer_checks=confirmed_answers(_load_fixture_plan()),
    )
    llm = MockLLMClient(queued_responses=[spec, plan, passing_review])
    res = run_b5_full_v4(
        lesson_id="B16",
        profile=plan.profile,
        profile_id="B",
        llm=llm,
        deps=deps,
        objectives=confirmed_objs,
        dataset_hash="w3-real-stack-hash",
    )
    assert res.status == "VERIFIED", (res.technical_error, res.final_hard_issues)
    assert len(res.final_math_results) == 3
    assert all(m.status == "PASS" for m in res.final_math_results)
    assert all(call.dataset_hash == "w3-real-stack-hash" for call in llm.calls)
    assert all(call.prompt_version.endswith(f"-{PROMPT_VERSION_TAG}") for call in llm.calls)


def test_week3_b5_patch_rejection_rolls_back_to_reviewed_v0():
    """Parity with backend.graph._repair: invalid patch rejection rolls back to best reviewed v0 (NEEDS_REVIEW)."""
    from backend.ingest import DEFAULT_CHUNKS_PATH, DEFAULT_SYLLABUS_PATH, load_chunks, load_syllabus

    chunks = load_chunks(DEFAULT_CHUNKS_PATH)
    syllabus = load_syllabus(DEFAULT_SYLLABUS_PATH)
    deps = BaselineDependencies(corpus_chunks=chunks, syllabus=syllabus)
    confirmed_objs = [o for o in syllabus["B16"].objectives if o.status == "confirmed"]
    b16_cids = {c.chunk_id for c in chunks if c.lesson_id == "B16"}

    raw_plan = _load_fixture_plan()
    # Trigger a critical TIME_BUDGET_EXCEEDED error on v0, then return a patch targeting an unflagged field
    over_time_activities = []
    for act in raw_plan.activities:
        kept_oids = [oid for oid in act.objective_ids if oid in {o.id for o in confirmed_objs}] or [confirmed_objs[0].id]
        if act.id == "practice":
            kept_oids = [o.id for o in confirmed_objs]
        over_time_activities.append(
            act.model_copy(
                update={
                    "minutes": act.minutes + (15 if act.id == "practice" else 0),
                    "objective_ids": kept_oids,
                    "source_chunk_ids": [cid for cid in act.source_chunk_ids if cid in b16_cids],
                    "tiers": [
                        t.model_copy(
                            update={"source_chunk_ids": [cid for cid in t.source_chunk_ids if cid in b16_cids]}
                        )
                        for t in act.tiers
                    ],
                }
            )
        )
    bad_plan = raw_plan.model_copy(
        update={
            "objectives": [o.text for o in confirmed_objs],
            "source_chunk_ids": [cid for cid in raw_plan.source_chunk_ids if cid in b16_cids],
            "activities": over_time_activities,
        }
    )
    spec = CurriculumSpec(
        lesson_id="B16",
        title=syllabus["B16"].title,
        periods=1,
        duration_min=45,
        buffer_min=5,
        confirmed_objectives=confirmed_objs,
        allowed_chunk_ids=list(bad_plan.source_chunk_ids),
        forbidden_concepts=syllabus["B16"].forbidden_future_concepts,
        time_allocation={"warmup": 5, "theory": 12, "practice": 15, "review": 8},
    )
    review_v0 = ReviewResult(
        passed=False,
        blocking_count=1,
        quality_score=70.0,
        perspective_notes={"support": "ok", "standard": "ok", "extension": "ok", "teacher": "Quá thời lượng."},
        issues=[],
    )
    illegal_patch = PlanPatch(
        patches=[ActivityPatch(activity_id="warmup", description="Sửa trường không được phép")]
    )
    llm = MockLLMClient(queued_responses=[spec, bad_plan, review_v0, illegal_patch])
    res = run_b5_full_v4(
        lesson_id="B16",
        profile=bad_plan.profile,
        profile_id="B",
        llm=llm,
        deps=deps,
        objectives=confirmed_objs,
        dataset_hash="w3-rollback-hash",
    )
    assert res.status == "NEEDS_REVIEW"
    assert res.technical_error is None
    assert res.plan is not None
    assert any(t.agent_name.startswith("patch_merge_error") and t.error for t in res.agent_traces)


# ---------------------------------------------------------------------------
# 6. Fair comparison of B1-B5
# ---------------------------------------------------------------------------

ALL_BASELINES = ("B1", "B2", "B3", "B4", "B5")


@pytest.fixture(scope="module")
def real_deps() -> BaselineDependencies:
    return BaselineDependencies(
        corpus_chunks=load_chunks(DEFAULT_CHUNKS_PATH), syllabus=load_syllabus(DEFAULT_SYLLABUS_PATH),
    )


def _passing_review() -> ReviewResult:
    return ReviewResult(
        passed=True, quality_score=90.0,
        perspective_notes=dict.fromkeys(("support", "standard", "extension", "teacher"), "ok"),
    )


def _spec_for(deps: BaselineDependencies, profile: ClassroomProfile) -> CurriculumSpec:
    entry = deps.syllabus["B16"]
    return CurriculumSpec(
        lesson_id="B16", title=entry.title, duration_min=profile.duration_min, buffer_min=5,
        confirmed_objectives=entry.objectives, time_allocation={"warmup": 5, "theory": 12, "practice": 15, "review": 8},
    )


def _run_same_plan(baseline: str, plan: LessonPlan, deps: BaselineDependencies):
    """Let every method's LLM return the very same plan, so any difference comes from our own harness."""
    profile = _profile_b()
    spec, review = _spec_for(deps, profile), _passing_review()
    queue = {
        "B1": [plan], "B2": [plan], "B3": [plan, review], "B4": [spec, plan], "B5": [spec, plan, review, review],
    }[baseline]
    llm = MockLLMClient(queue)
    result = run_baseline(
        baseline, lesson_id="B16", profile=profile, llm=llm, deps=deps, profile_id="B",
        objectives=deps.syllabus["B16"].objectives,
    )
    return result, llm


def _flawed_plan(deps: BaselineDependencies) -> LessonPlan:
    """Miss two objectives, mention a forbidden concept, invent one source and return another class profile."""
    plan = _load_fixture_plan()
    lesson_chunks = [chunk.chunk_id for chunk in deps.corpus_chunks if chunk.lesson_id == "B16"]
    forbidden = deps.syllabus["B16"].forbidden_future_concepts[0]
    activities = [
        activity.model_copy(update={
            "objective_ids": ["B16_O1", "B16_O2"], "source_chunk_ids": lesson_chunks[:1],
            "tiers": [tier.model_copy(update={"source_chunk_ids": []}) for tier in activity.tiers],
        })
        for activity in plan.activities
    ]
    activities[0] = activities[0].model_copy(update={
        "description": f"Giới thiệu {forbidden}.", "source_chunk_ids": ["T2_B16_DEF99"],
    })
    return plan.model_copy(update={
        "activities": activities, "source_chunk_ids": lesson_chunks[:1],
        "profile": plan.profile.model_copy(update={"class_size": 11}),
    })


def test_same_plan_gets_the_same_verdict_from_every_baseline(real_deps):
    plan = _flawed_plan(real_deps)
    citation_codes = {"MISSING_CITATIONS", "CITATION_NOT_FOUND", "CITATION_OUT_OF_SCOPE"}
    verdicts = {}
    for baseline in ALL_BASELINES:
        result, _ = _run_same_plan(baseline, plan, real_deps)
        assert result.status != "FAILED", (baseline, result.technical_error)
        assert result.plan.profile == result.input_profile == _profile_b()
        verdicts[baseline] = sorted(
            (issue.code, issue.evidence) for issue in result.final_hard_issues if issue.code not in citation_codes
        )
    codes = {code for code, _ in verdicts["B1"]}
    assert {"UNCOVERED_OBJECTIVE", "SCOPE_KEYWORD_WARNING"} <= codes
    assert all(verdicts[baseline] == verdicts["B1"] for baseline in ALL_BASELINES)


def test_every_baseline_receives_the_same_output_requirements(real_deps):
    plan = _flawed_plan(real_deps)
    for baseline in ALL_BASELINES:
        _, llm = _run_same_plan(baseline, plan, real_deps)
        drafts = [call.system_prompt for call in llm.calls if call.operation == "lesson_draft"]
        reviews = [call.system_prompt for call in llm.calls if call.operation == "lesson_review"]
        assert drafts and all(LESSON_OUTPUT_REQUIREMENTS in prompt for prompt in drafts)
        assert bool(reviews) == (baseline in ("B3", "B5"))
        assert all(REVIEW_CRITERIA in prompt for prompt in reviews)


def test_b2_shows_as_many_excerpts_as_b4_and_shortens_them_on_413(real_deps):
    plan = _flawed_plan(real_deps)
    _, b4 = _run_same_plan("B4", plan, real_deps)
    context = json.loads(b4.calls[-1].user_prompt)["context"]
    shown_by_b4 = len(context["current_lesson_chunks"]) + len(context["background_chunks"])

    llm = MockLLMClient([LLMError("api_error", status_code=413), plan])
    result = run_b2_flat_rag(lesson_id="B16", profile=_profile_b(), llm=llm, deps=real_deps)
    first, second = [call.user_prompt for call in llm.calls]
    assert result.status == "COMPLETED"
    assert first.count("[chunk_id=") == second.count("[chunk_id=") == shown_by_b4
    assert len(second) < len(first)


def test_wrong_exit_ticket_answer_is_handled_by_both_repairing_baselines(real_deps):
    question = BloomAssessmentItem(
        id="ET1", question="Hệ số của $x^2$ trong $(x+3)^5$ là?", options=["A. 90", "B. 270"], answer="A. 90",
    )
    chunk_ids = [chunk.chunk_id for chunk in real_deps.corpus_chunks if chunk.lesson_id == "B16"][:1]
    objective_ids = [objective.id for objective in real_deps.syllabus["B16"].objectives]
    plan = _load_fixture_plan()
    plan = plan.model_copy(update={
        "exit_ticket": [question],
        "source_chunk_ids": chunk_ids,
        "activities": [
            activity.model_copy(update={
                "objective_ids": objective_ids, "source_chunk_ids": chunk_ids,
                "tiers": [tier.model_copy(update={"source_chunk_ids": chunk_ids}) for tier in activity.tiers],
            })
            for activity in plan.activities
        ],
    })
    right = plan.model_copy(update={"exit_ticket": [question.model_copy(update={"answer": "B. 270"})]})
    agreeing = _passing_review().model_copy(update={"answer_checks": confirmed_answers(right)})
    disagreeing = agreeing.model_copy(update={"answer_checks": [
        check.model_copy(update={"correct": check.id != "ET1", "result": "270"}) for check in agreeing.answer_checks
    ]})
    run = partial(
        run_baseline, lesson_id="B16", profile=_profile_b(), deps=real_deps, profile_id="B",
        objectives=real_deps.syllabus["B16"].objectives,
    )

    b3 = run("B3", llm=MockLLMClient([plan, disagreeing, right, agreeing]))
    assert [trace.agent_name for trace in b3.agent_traces][:3] == ["single_llm_draft", "self_critique_r1", "self_revise_r1"]
    assert b3.versions[0].review.issues[-1].code == "ANSWER_INCORRECT"
    assert b3.plan.exit_ticket[0].answer == "B. 270"

    fix = {"exit_ticket": [{"id": "ET1", "answer": "B. 270"}]}
    solved = matching_solutions(right)
    b5 = run("B5", llm=MockLLMClient([_spec_for(real_deps, _profile_b()), plan, solved, agreeing, fix, solved, agreeing]))
    assert [trace.agent_name for trace in b5.agent_traces] == [
        "curriculum", "designer_draft", "teaching_coach", "critic_a0", "designer_patch_a1", "critic_a1",
    ], b5.technical_error
    assert b5.plan.exit_ticket[0].answer == "B. 270" and b5.status == "VERIFIED"
    assert b5.versions[1].diff_summary == ["Updated plan field 'exit_ticket'"]


@pytest.mark.parametrize("baseline", ["B3", "B5"])
def test_a_failed_revision_keeps_the_draft_in_both_repairing_baselines(real_deps, baseline):
    plan, spec = _flawed_plan(real_deps), _spec_for(real_deps, _profile_b())
    review = ReviewResult(
        passed=False, quality_score=40.0, blocking_count=1,
        perspective_notes=dict.fromkeys(("support", "standard", "extension", "teacher"), "ok"),
        issues=[_issue("WEAK_SCAFFOLDING", activity_id="practice")],
    )
    too_large = [LLMError("api_error", status_code=413)] * 2
    llm = MockLLMClient([plan, review, *too_large] if baseline == "B3" else [spec, plan, review, *too_large])
    result = run_baseline(
        baseline, lesson_id="B16", profile=_profile_b(), llm=llm, deps=real_deps, profile_id="B",
        objectives=real_deps.syllabus["B16"].objectives,
    )
    assert result.status != "FAILED" and result.plan is not None
    assert any(trace.error for trace in result.agent_traces)
    report = render_markdown_report(analyze_all([result]))
    assert f"giữ bản chưa sửa ({baseline}: 1 lượt)" in report


def _run(baseline="B1", plan=None, **updates) -> BaselineRunResult:
    return BaselineRunResult(
        run_id=uuid4().hex, baseline=baseline, lesson_id="B16", profile_id="B",
        plan=plan, status="COMPLETED" if plan else "FAILED", **updates,
    )


def _issue(code: str, severity: str = "critical", activity_id: str | None = None) -> Issue:
    return Issue(severity=severity, code=code, activity_id=activity_id, evidence="e", suggestion="s")


@pytest.mark.parametrize(("code", "metric"), [
    ("INSUFFICIENT_BUFFER", "time_pass_rate"),
    ("MISSING_DIFFERENTIATED_ACTIVITY", "profile_tiers_pass_rate"),
    ("UNKNOWN_OBJECTIVE_ID", "objective_ids_pass_rate"),
    ("MISSING_CITATIONS", "citation_ids_pass_rate"),
])
def test_validator_codes_lower_the_matching_pass_rate(code, metric):
    run = _run(plan=_load_fixture_plan(), final_hard_issues=[_issue(code)])
    hard = analyze_all([run])["by_baseline"]["B1"]["hard"]
    assert hard[metric] == 0.0 and hard["constraint_pass_rate"] == 0.0
    assert hard["constraint_pass_rate_excluding_citations"] == (1.0 if code == "MISSING_CITATIONS" else 0.0)


def test_failed_runs_count_as_zero_and_unknown_prices_are_not_free():
    ok = _run("B5", _load_fixture_plan(), model="some-new-model", token_usage=TokenUsage(prompt_tokens=9, total_tokens=9))
    judgment = BlindJudgeRecord(
        blind_id="BLIND_001", run_id=ok.run_id, baseline="B5", lesson_id="B16", profile_id="B",
        judge_model="j", verdict=_make_judge_output(), total_score=15,
    )
    summary = analyze_all([ok, _run("B5", model="some-new-model")], judgments=[judgment])
    metrics = summary["by_baseline"]["B5"]
    assert metrics["pedagogical"]["total"]["mean"] == 15.0
    assert metrics["pedagogical"]["total_with_failures_as_zero"]["mean"] == 7.5
    assert metrics["cost_latency"]["api_cost_usd_total"] is None
    text = render_markdown_report(summary)
    assert "some-new-model" in text and "N/A |" in text
    assert "$0.0000" not in text
    assert DEFAULT_PRICING_SNAPSHOT["openai/gpt-oss-120b"]["output_per_1m"] > 0


def test_out_of_patch_rate_uses_findings_not_the_patch_itself():
    plan = _load_fixture_plan()
    warmup = plan.activities[0].model_copy(update={"description": "Bị sửa lan."})
    changed = plan.model_copy(update={"version": plan.version + 1, "activities": [warmup, *plan.activities[1:]]})
    versions = [
        VersionSnapshot(version=0, plan=plan, hard_issues=[_issue("MATH_VERIFICATION_FAILED", activity_id="practice")]),
        VersionSnapshot(version=1, plan=changed, patched_activity_ids=["warmup"]),
    ]
    repair = analyze_all([_run("B5", changed, versions=versions)])["by_baseline"]["B5"]["repair"]
    assert math.isclose(repair["out_of_patch_change_rate"]["mean"], 1 / 3, abs_tol=1e-6)


def test_qa_provider_errors_do_not_count_as_answers():
    answered = {
        "case_id": "Q1", "expected_abstain": True, "answer": {"answer": "Ngoài phạm vi.", "abstained": True, "citations": []},
    }
    crashed = {
        "case_id": "Q2", "expected_abstain": True, "error": "HTTP 429",
        "answer": {"answer": "", "abstained": False, "citations": []},
    }
    qa = analyze_all([], qa_runs=[answered, crashed])["qa"]
    assert (qa["n_qa"], qa["n_errors"], qa["qa_abstention_accuracy"]) == (1, 1, 1.0)


def test_judge_sees_the_requested_profile_and_the_same_textbook_for_all_methods():
    chunks = {chunk.chunk_id: chunk for chunk in _load_fixture_chunks()}
    plan = _load_fixture_plan()
    no_sources = plan.model_copy(update={
        "source_chunk_ids": [],
        "activities": [
            activity.model_copy(update={
                "source_chunk_ids": [],
                "tiers": [tier.model_copy(update={"source_chunk_ids": []}) for tier in activity.tiers],
            })
            for activity in plan.activities
        ],
        "profile": plan.profile.model_copy(update={"class_size": 11}),
    })
    runs = [
        _run("B1", no_sources, input_profile=_profile_b()),
        _run("B2", no_sources, input_profile=_profile_b(), retrieved_chunk_ids=["T2_B17_DEF01"]),
    ]
    items, _ = anonymize_and_shuffle_runs(runs, chunks_by_id=chunks)
    assert all(item.profile.class_size == 40 for item in items)
    assert items[0].source_chunks == items[1].source_chunks
    assert {chunk["lesson_id"] for chunk in items[0].source_chunks} == {"B16"}


def test_judge_scores_cannot_contradict_its_own_checks_or_missing_citations():
    verdict = _make_judge_output()
    assert verdict.total_score == 15
    wrong = verdict.model_copy(update={"answer_checks": [
        AnswerCheck(question="Câu 1", own_solution="x = 2", plan_answer_correct=True),
        AnswerCheck(question="Câu 2", own_solution="Mệnh đề đảo đúng.", plan_answer_correct=False),
    ]})
    scored = enforce_objective_findings(wrong, has_citations=False)
    assert (scored.criteria_map["A2"], scored.criteria_map["A4"], scored.total_score) == (0, 0, 13)
    assert scored.math_sample_correct is False
    assert enforce_objective_findings(verdict, has_citations=True) == verdict

    leaked = enforce_objective_findings(verdict, has_citations=True, answer_leaks=["exit_ticket[0]: Đáp án: B"])
    assert (leaked.criteria_map["P4"], leaked.total_score) == (0, verdict.total_score - 1)
    # A judge that mistakes the teacher's answer field for the student sheet is corrected in the other direction.
    assert enforce_objective_findings(leaked, has_citations=True, answer_leaks=[]).criteria_map["P4"] == 1


def test_human_packet_contains_what_the_rubric_asks_about(tmp_path: Path, real_deps):
    plan = LessonPlan.model_validate({
        **_load_fixture_plan().model_dump(),
        "pivot_rules": ["Nếu chậm 5 phút thì bỏ câu mở rộng."],
        "exit_ticket": [{
            "id": "ET1", "bloom_level": "remember", "question": "Hệ số a của y = 2x^2?",
            "options": ["A. 2", "B. 1", "C. 0", "D. -2"], "answer": "A.", "source_chunk_ids": ["T2_B16_THM01"],
        }],
    })
    chunks = {chunk.chunk_id: chunk for chunk in real_deps.corpus_chunks}
    objectives = {"B16": real_deps.syllabus["B16"].objectives}
    paths = export_human_blind_packet(
        [_run("B5", plan)], tmp_path, sample_size=1, chunks_by_id=chunks, objectives_by_lesson=objectives,
    )
    text = paths["packet"].read_text(encoding="utf-8")
    practice = plan.activities[2]
    for expected in (
        plan.pivot_rules[0], "ET1", practice.teacher_action, practice.student_action, practice.tiers[0].hints[0],
        objectives["B16"][0].text, "`T2_B16_THM01`", "T2_B16_DEF01",
    ):
        assert expected in text
    assert plan.id not in text


def test_judge_uses_temperature_zero_and_adapts_when_the_model_refuses_it():
    bodies = []
    good = {"choices": [{"message": {"content": '{"correct": true, "citation_supported": true, "appropriate_abstention": true}'}}]}

    def send(request):
        bodies.append(json.loads(request.content))
        if "temperature" in bodies[-1] and len(bodies) == 2:
            return httpx.Response(400, json={"error": {"message": "temperature is not supported"}})
        return httpx.Response(200, json=good)

    client = EnvStructuredLLMClient(model="m", api_key="k", temperature=0, transport=httpx.MockTransport(send))
    for _ in range(2):
        client.complete(system_prompt="s", user_prompt="u", schema=QAJudgeOutput, operation="o", prompt_version="v")
    client.close()
    assert [body.get("temperature") for body in bodies] == [0, 0, None]


def test_live_benchmark_waits_longer_than_the_interactive_app(monkeypatch):
    import evaluation.run_benchmark as bench
    from evaluation.judge import build_judge_llm_client_from_env

    for name, value in {
        "LLM_API_KEY": "test", "LLM_MODEL": "m", "LLM_BASE_URL": "http://127.0.0.1:9/v1", "LLM_TIMEOUT_SECONDS": "20",
        "LLM_MAX_RETRIES": "2", "LLM_MAX_RETRY_WAIT_SECONDS": "8", "JUDGE_LLM_API_KEY": "", "JUDGE_LLM_MODEL": "",
        "BENCHMARK_LLM_API_KEY": "", "BENCHMARK_LLM_MODEL": "", "BENCHMARK_LLM_BASE_URL": "",
    }.items():
        monkeypatch.setenv(name, value)
    client, model = bench._build_live_gen_client_from_env()
    judge, _ = build_judge_llm_client_from_env()
    assert model == "m"
    assert (client.settings.max_retries, client.settings.timeout_seconds) == (5, 60)
    assert client.settings.max_retry_wait_seconds == judge._max_retry_wait_seconds == 65
    assert judge._max_retries == 5
    client.close()
    judge.close()


def test_follow_up_questions_reach_the_model_with_their_history(real_deps):
    from backend.schemas import ChatAnswer

    llm = MockLLMClient([ChatAnswer(answer="Không đủ căn cứ.", abstained=True)])
    case = {
        "case_id": "FU", "qa_type": "follow_up", "scoped_lesson_id": "B16", "question": "Còn khi a < 0 thì sao?",
        "conversation_history": [{"role": "user", "content": "Bề lõm parabol khi a > 0 quay hướng nào?"}],
    }
    _run_single_qa_case(case, llm=llm, deps=real_deps, mock_mode=False)
    assert "Bề lõm parabol khi a > 0" in llm.calls[0].user_prompt


def test_resume_reruns_results_from_another_prompt_version_and_keeps_a_copy(tmp_path: Path):
    options = dict(mode="pilot", output_dir=tmp_path, mock=True, max_cases=2)
    run_benchmark_suite(**options)
    path = tmp_path / "runs.jsonl"
    before = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    run_benchmark_suite(**options, resume=True)
    assert [json.loads(line)["run_id"] for line in path.read_text(encoding="utf-8").splitlines()] == [
        row["run_id"] for row in before
    ]

    before[0]["prompt_version"] = "old"
    path.write_text("\n".join(json.dumps(row) for row in before) + "\n", encoding="utf-8")
    run_benchmark_suite(**options, resume=True)
    after = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert after[0]["run_id"] != before[0]["run_id"] and after[1]["run_id"] == before[1]["run_id"]
    assert len(list(tmp_path.glob("runs.2*.jsonl"))) == 1


def test_interrupted_resume_keeps_the_cached_runs_it_had_not_reached(tmp_path: Path, monkeypatch):
    import evaluation.run_benchmark as bench

    options = dict(mode="pilot", output_dir=tmp_path, mock=True, max_cases=3)
    run_benchmark_suite(**options)
    path = tmp_path / "runs.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    path.write_text("".join(json.dumps(row) + "\n" for row in [rows[2]]), encoding="utf-8")

    original, calls = bench.run_baseline, []

    def stop_at_second_run(*args, **kwargs):
        calls.append(args)
        if len(calls) == 2:
            raise KeyboardInterrupt
        return original(*args, **kwargs)

    monkeypatch.setattr(bench, "run_baseline", stop_at_second_run)
    with pytest.raises(KeyboardInterrupt):
        run_benchmark_suite(**options, resume=True)
    saved = [json.loads(line)["run_id"] for line in path.read_text(encoding="utf-8").splitlines()]
    assert len(saved) == 2 and rows[2]["run_id"] in saved


def test_manifest_names_the_embedding_model_and_judging_keeps_it(tmp_path: Path, monkeypatch, capsys):
    import evaluation.run_benchmark as bench
    from backend.ingest import DeterministicTextEmbedder

    monkeypatch.setattr(bench, "create_default_embedder", DeterministicTextEmbedder)
    offline = bench._embedding_model_in_use()
    assert offline.startswith("deterministic") and "EMBEDDING_API_KEY" in capsys.readouterr().err

    path = tmp_path / "manifest.json"
    run_benchmark_suite(mode="heldout", output_dir=tmp_path, mock=True, max_cases=1)
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "embedding_model": "kept"}), encoding="utf-8")
    run_benchmark_suite(mode="judge", output_dir=tmp_path, mock=True)
    assert json.loads(path.read_text(encoding="utf-8"))["embedding_model"] == "kept"


def test_starting_over_keeps_a_copy_of_earlier_results(tmp_path: Path):
    options = dict(output_dir=tmp_path, mock=True, max_cases=1)
    for mode, pattern in (("pilot", "runs.2*.jsonl"), ("qa", "qa_runs.2*.jsonl")):
        run_benchmark_suite(mode=mode, **options)
        assert not list(tmp_path.glob(pattern))
        run_benchmark_suite(mode=mode, **options)
        assert len(list(tmp_path.glob(pattern))) == 1


def test_pilot_and_fallback_include_every_baseline():
    from evaluation.run_benchmark import MODE_DEFAULT_BASELINES

    for mode in ("pilot", "main", "heldout", "fallback", "full"):
        assert MODE_DEFAULT_BASELINES[mode] == list(ALL_BASELINES)


def test_heldout_lessons_are_exactly_those_not_used_for_tuning():
    from evaluation.run_benchmark import DEFAULT_TEST_CASES_PATH, load_test_cases, select_lesson_cases_for_mode

    cases = load_test_cases(DEFAULT_TEST_CASES_PATH)
    lessons = {
        mode: [row["lesson_id"] for row in select_lesson_cases_for_mode(cases, mode)[0]]
        for mode in ("main", "heldout", "full")
    }
    assert sorted(lessons["heldout"]) == ["B01", "B04", "B12", "B15", "B16", "B18", "B23", "B27"]
    assert sorted(lessons["main"] + lessons["heldout"]) == sorted(lessons["full"])


def test_exhausted_quota_stops_the_benchmark_and_resume_continues(tmp_path: Path, monkeypatch, capsys):
    """B3 keeps its draft when a revision fails, so a run cut short by the daily limit would look finished."""
    import evaluation.run_benchmark as bench

    run_benchmark_suite(mode="pilot", output_dir=tmp_path / "mock", mock=True, max_cases=5)
    finished = {
        run.baseline: run
        for run in map(
            BaselineRunResult.model_validate_json,
            (tmp_path / "mock" / "runs.jsonl").read_text(encoding="utf-8").splitlines(),
        )
    }

    class Provider:
        out_of_quota = True

        def complete(self, **_kwargs):
            if self.out_of_quota:
                raise LLMError("api_error", status_code=429)

    def recovering_baseline(baseline, *, llm, **_kwargs):
        if baseline == "B3":
            try:
                llm.complete()
            except LLMError:
                pass
        return finished[baseline]

    provider = Provider()
    monkeypatch.setattr(bench, "_build_live_gen_client_from_env", lambda: (provider, "mock-model"))
    monkeypatch.setattr(bench, "run_baseline", recovering_baseline)
    path = tmp_path / "live" / "runs.jsonl"
    args = ["--mode", "pilot", "--max-cases", "5", "--output-dir", str(path.parent)]

    assert bench.main(args) == 3
    assert "--resume" in capsys.readouterr().err
    assert [json.loads(line)["baseline"] for line in path.read_text(encoding="utf-8").splitlines()] == ["B1", "B2"]

    provider.out_of_quota = False
    assert bench.main([*args, "--resume"]) == 0
    assert "CACHED" in capsys.readouterr().err
    assert len(path.read_text(encoding="utf-8").splitlines()) == 5


def test_exhausted_quota_stops_the_question_benchmark_before_saving(tmp_path: Path, monkeypatch):
    import evaluation.run_benchmark as bench

    class Provider:
        def complete(self, **_kwargs):
            raise LLMError("insufficient_quota", status_code=429)

    monkeypatch.setattr(bench, "_build_live_gen_client_from_env", lambda: (Provider(), "m"))
    with pytest.raises(bench.QuotaExhausted):
        run_benchmark_suite(mode="qa", output_dir=tmp_path, mock=False, max_cases=3)
    path = tmp_path / "qa_runs.jsonl"
    assert not path.exists() or not path.read_text(encoding="utf-8").strip()


def test_one_failed_question_is_recorded_and_the_question_benchmark_continues(tmp_path: Path, monkeypatch):
    import evaluation.run_benchmark as bench

    original, calls = bench._run_single_qa_case, []

    def fail_once(*args, **kwargs):
        calls.append(args)
        if len(calls) == 1:
            raise LLMError("timeout")
        return original(*args, **kwargs)

    monkeypatch.setattr(bench, "_run_single_qa_case", fail_once)
    run_benchmark_suite(mode="qa", output_dir=tmp_path, mock=True, max_cases=3, with_judge=True, auto_analyze=True)
    rows = [json.loads(line) for line in (tmp_path / "qa_runs.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [bool(row.get("error")) for row in rows] == [True, False, False]
    assert "lỗi gọi API, đã loại: 1" in (tmp_path / "summary.md").read_text(encoding="utf-8")


def test_profiles_can_be_run_one_after_the_other(tmp_path: Path):
    options = dict(mode="pilot", output_dir=tmp_path, mock=True)
    path = tmp_path / "runs.jsonl"

    def rows():
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    run_benchmark_suite(**options, profiles=["A"])
    first = rows()
    assert len(first) == 15 and {row["profile_id"] for row in first} == {"A"}
    assert len({row["lesson_id"] for row in first}) == 3

    run_benchmark_suite(**options, profiles=["A", "B"], resume=True)
    both = rows()
    assert len(both) == 30 and {row["run_id"] for row in first} <= {row["run_id"] for row in both}

    with pytest.raises(ValueError, match="no profile"):
        run_benchmark_suite(**options, profiles=["C"])


def test_dataset_hash_does_not_depend_on_line_endings(tmp_path: Path):
    import evaluation.run_benchmark as bench

    hashes = []
    for folder, content in (("lf", b"a\nb\n"), ("crlf", b"a\r\nb\r\n"), ("other", b"a\nc\n")):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "data.jsonl").write_bytes(content)
        hashes.append(bench.compute_dataset_hash(tmp_path / folder / "data.jsonl"))
    assert hashes[0] == hashes[1] != hashes[2]


def test_lessons_split_between_people_can_be_merged(tmp_path: Path):
    halves = (["B01", "B04", "B12", "B15"], ["B16", "B18", "B23", "B27"])
    parts = []
    for number, lessons in enumerate(halves):
        run_benchmark_suite(
            mode="heldout", output_dir=tmp_path / str(number), mock=True, profiles=["A"], lessons=lessons,
        )
        parts.append((tmp_path / str(number) / "runs.jsonl").read_text(encoding="utf-8"))
        assert {json.loads(line)["lesson_id"] for line in parts[-1].splitlines()} == set(lessons)

    merged = tmp_path / "merged"
    merged.mkdir()
    (merged / "runs.jsonl").write_text("".join(parts), encoding="utf-8")
    manifest = run_benchmark_suite(
        mode="heldout", output_dir=merged, mock=True, profiles=["A"], resume=True,
    )["manifest"]
    ids = [json.loads(line)["run_id"] for line in (merged / "runs.jsonl").read_text(encoding="utf-8").splitlines()]
    assert manifest["run_count"] == 40
    assert sorted(ids) == sorted(json.loads(line)["run_id"] for part in parts for line in part.splitlines())

    with pytest.raises(ValueError, match="B02"):
        run_benchmark_suite(mode="heldout", output_dir=tmp_path / "x", mock=True, lessons=["B01", "B02"])


def test_objective_codes_are_shown_to_the_baselines_without_brackets():
    """Live runs of B25 and B26: B2 copied "[B25_O1]" from its prompt and lost points for an unknown objective."""
    from backend.schemas import SyllabusObjective
    from evaluation.baselines import _format_objectives_summary

    summary = _format_objectives_summary([SyllabusObjective(id="B25_O1", text="Khai triển nhị thức.", status="confirmed")])
    assert summary.startswith("- B25_O1: Khai triển nhị thức.")
    assert "[" not in summary
