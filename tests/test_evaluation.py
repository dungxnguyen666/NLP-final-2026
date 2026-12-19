"""Comprehensive unit and offline integration tests for TV5 evaluation & benchmark suite."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from backend.schemas import (
    Activity,
    ActivityPatch,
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
)
from evaluation.judge import (
    EXPECTED_CRITERION_IDS,
    BlindJudgeRecord,
    CriterionVerdict,
    LLMJudgeOutput,
    QAJudgeOutput,
    anonymize_and_shuffle_runs,
    export_human_blind_packet,
    judge_runs_blind,
    load_rubric_text,
)
from evaluation.run_benchmark import run_benchmark_suite
from tests.fixtures.mock_llm_client import FIXTURES_DIR, MockLLMClient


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
    assert all(call.prompt_version.endswith("-v3") for call in llm.calls)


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


