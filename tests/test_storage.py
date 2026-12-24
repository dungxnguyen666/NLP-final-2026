"""Unit tests for TV4 JSON & SQLite storage, versioning, diffing, run logs, and rollback."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest

from backend import storage
from backend.schemas import (
    Issue,
    LessonPlan,
    MathVerificationResult,
    ReviewResult,
    RunMetadata,
    TokenUsage,
    VersionSnapshot,
)
from tests.fixtures.mock_llm_client import FIXTURES_DIR


def _load_fixture_plan(*, plan_id: str | None = None, parent_id: str | None = None, version: int = 0) -> LessonPlan:
    plan = LessonPlan.model_validate_json(
        (FIXTURES_DIR / "mock_lesson_plan.json").read_text(encoding="utf-8")
    )
    return plan.model_copy(
        update={
            "id": plan_id or uuid4().hex,
            "parent_id": parent_id,
            "version": version,
        }
    )


def _load_fixture_review() -> ReviewResult:
    return ReviewResult.model_validate_json(
        (FIXTURES_DIR / "mock_review_result.json").read_text(encoding="utf-8")
    )


def _sample_issue() -> Issue:
    return Issue(
        severity="critical",
        source="validator",
        code="TIME_OVERFLOW",
        activity_id="practice",
        field_path="activities[2].minutes",
        evidence="Tổng thời lượng 48 phút vượt ngân sách 45 phút.",
        suggestion="Giảm thời lượng hoạt động practice xuống 12 phút.",
    )


def _sample_math_result() -> MathVerificationResult:
    return MathVerificationResult(
        status="PASS",
        problem_type="quadratic_vertex",
        activity_id="practice",
        tier="support",
        computed_answer={"x": 2, "y": -1},
        expected_answer={"x": 2, "y": -1},
        elapsed_ms=1.2,
    )


def _sample_run_metadata(run_id: str = "run-001") -> RunMetadata:
    return RunMetadata(
        run_id=run_id,
        model="mock-llm",
        prompt_version="v4.0",
        dataset_hash="abc123",
        latency_ms=850,
        retries=1,
        token_usage=TokenUsage(prompt_tokens=500, completion_tokens=200, total_tokens=700),
    )


def test_sqlite_persists_v0_v1_v2_issues_diffs_and_run_logs_across_reopen(tmp_path: Path):
    db_file = tmp_path / "plans.sqlite3"
    session_id = "teacher_session_01"

    plan_v0 = _load_fixture_plan(plan_id="plan-v0", version=0)
    plan_v1 = plan_v0.model_copy(
        update={
            "id": "plan-v1",
            "parent_id": "plan-v0",
            "version": 1,
            "activities": [
                act.model_copy(update={"description": "Cập nhật gợi ý đổi dấu -(-4) = 4 cho nhóm hỗ trợ."})
                if act.id == "practice"
                else act
                for act in plan_v0.activities
            ],
        }
    )
    plan_v2 = plan_v1.model_copy(
        update={
            "id": "plan-v2",
            "parent_id": "plan-v1",
            "version": 2,
            "review_status": "VERIFIED",
            "pivot_rules": [*plan_v1.pivot_rules, "Nếu lớp làm nhanh, bổ sung bài tập mở rộng từ Bài 16."],
        }
    )

    with storage.SQLitePlanStore(db_file) as store:
        snap0 = store.save_version(
            session_id,
            VersionSnapshot(
                version=0,
                plan=plan_v0,
                hard_issues=[_sample_issue()],
                math_results=[_sample_math_result()],
                review=_load_fixture_review(),
            ),
        )
        snap1 = store.save_version(
            session_id,
            VersionSnapshot(
                version=1,
                plan=plan_v1,
                hard_issues=[],
                math_results=[_sample_math_result()],
                review=_load_fixture_review(),
            ),
        )
        snap2 = store.save_version(
            session_id,
            VersionSnapshot(
                version=2,
                plan=plan_v2,
                hard_issues=[],
                math_results=[_sample_math_result()],
                review=ReviewResult(passed=True, blocking_count=0, quality_score=94.0),
            ),
        )
        store.save_run_log(session_id, _sample_run_metadata("run-v2"), plan_id="plan-v2")

        assert snap0.version == 0
        assert snap1.patched_activity_ids == ["practice"]
        assert any("practice" in line for line in snap1.diff_summary)
        assert any("Live Pivot" in line for line in snap2.diff_summary)

    # Reopen from disk to prove persistence across server restarts
    with storage.SQLitePlanStore(db_file) as reopened:
        snapshots = reopened.list_snapshots(session_id, plan_id="plan-v2", ascending=True)
        assert [s.version for s in snapshots] == [0, 1, 2]
        assert snapshots[0].hard_issues[0].code == "TIME_OVERFLOW"
        assert snapshots[0].math_results[0].status == "PASS"
        assert snapshots[1].patched_activity_ids == ["practice"]
        assert snapshots[2].review is not None and snapshots[2].review.passed is True

        logs = reopened.list_run_logs(session_id, plan_id="plan-v2")
        assert len(logs) == 1
        assert logs[0].run_id == "run-v2"
        assert logs[0].token_usage.total_tokens == 700


def test_sqlite_session_isolation_immutability_and_rollback(tmp_path: Path):
    db_file = tmp_path / "isolation.sqlite3"
    with storage.SQLitePlanStore(db_file) as store:
        plan_v1 = _load_fixture_plan(plan_id="p1", version=1)
        snap_v1 = store.save_version("session_a", VersionSnapshot(version=1, plan=plan_v1))

        # Immutability: saving duplicate (session_id, plan_id) is rejected
        with pytest.raises(ValueError, match="already exists"):
            store.save_version("session_a", snap_v1)

        # Create v2 mutating warmup
        plan_v2 = plan_v1.model_copy(
            update={
                "id": "p2",
                "parent_id": "p1",
                "version": 2,
                "activities": [
                    act.model_copy(update={"description": "Khởi động đã chỉnh sửa ở v2"})
                    if act.id == "warmup"
                    else act
                    for act in plan_v1.activities
                ],
            }
        )
        store.save_version("session_a", VersionSnapshot(version=2, plan=plan_v2))

        # Session B cannot read, list, or rollback Session A's plans
        assert store.get_plan("session_b", "p1") is None
        assert store.list_plans("session_b") == []
        with pytest.raises(KeyError):
            store.rollback("session_b", "p1")

        # Rollback Session A from v2 back to v1 creates immutable v3
        restored = store.rollback("session_a", "p1")
        assert restored.version == 3
        assert restored.plan.id not in {"p1", "p2"}
        assert restored.plan.parent_id == "p2"
        assert restored.plan.activities[0].description == plan_v1.activities[0].description
        assert any("v1" in line and "p1" in line for line in restored.diff_summary)

        # Original v1 and v2 remain intact
        fetched_v1 = store.get_plan("session_a", "p1")
        fetched_v2 = store.get_plan("session_a", "p2")
        assert fetched_v1 is not None and fetched_v1.activities[0].description == plan_v1.activities[0].description
        assert fetched_v2 is not None and fetched_v2.activities[0].description == "Khởi động đã chỉnh sửa ở v2"


def test_sqlite_lineage_filtering_separates_multiple_plans_in_same_session(tmp_path: Path):
    with storage.SQLitePlanStore(tmp_path / "lineage.sqlite3") as store:
        a_v1 = _load_fixture_plan(plan_id="a-v1", version=1)
        a_v2 = a_v1.model_copy(update={"id": "a-v2", "parent_id": "a-v1", "version": 2})
        b_v1 = _load_fixture_plan(plan_id="b-v1", version=1).model_copy(update={"lesson_id": "B23", "title": "Quy tắc đếm"})

        store.save_version("sess-1", VersionSnapshot(version=1, plan=a_v1))
        store.save_version("sess-1", VersionSnapshot(version=2, plan=a_v2))
        store.save_version("sess-1", VersionSnapshot(version=1, plan=b_v1))

        lineage_a = store.list_snapshots("sess-1", plan_id="a-v2", ascending=True)
        lineage_b = store.list_snapshots("sess-1", plan_id="b-v1", ascending=True)

        assert [s.plan.id for s in lineage_a] == ["a-v1", "a-v2"]
        assert [s.plan.id for s in lineage_b] == ["b-v1"]
        assert len(store.list_snapshots("sess-1")) == 3


def test_json_cli_store_roundtrip_rollback_logs_and_path_traversal_guard(tmp_path: Path):
    cli_dir = tmp_path / "cli_store"
    store = storage.JSONPlanStore(cli_dir)

    plan_v0 = _load_fixture_plan(plan_id="cli-v0", version=0)
    plan_v1 = plan_v0.model_copy(
        update={
            "id": "cli-v1",
            "parent_id": "cli-v0",
            "version": 1,
            "answer": "Đáp án mới sau chỉnh sửa.",
        }
    )

    store.save_version("cli_session", VersionSnapshot(version=0, plan=plan_v0))
    saved_v1 = store.save_version("cli_session", VersionSnapshot(version=1, plan=plan_v1))
    assert any("đáp án" in line.lower() for line in saved_v1.diff_summary)

    store.save_run_log("cli_session", _sample_run_metadata("cli-run-1"), plan_id="cli-v1")

    # Reload via fresh JSONPlanStore instance
    reloaded = storage.JSONPlanStore(cli_dir)
    assert [s.plan.id for s in reloaded.list_snapshots("cli_session", ascending=True)] == ["cli-v0", "cli-v1"]
    assert reloaded.list_run_logs("cli_session")[0].run_id == "cli-run-1"

    restored = reloaded.rollback("cli_session", "cli-v0")
    assert restored.version == 2
    assert restored.plan.answer == plan_v0.answer

    # Reject unsafe session IDs (path traversal / invalid chars)
    for bad_id in ("../escape", "a/b", "sess with space", ""):
        with pytest.raises(ValueError, match="Invalid session_id"):
            reloaded.save_version(bad_id, VersionSnapshot(version=0, plan=_load_fixture_plan()))


def test_module_level_save_version_bridge_and_plan_history_compatibility(tmp_path: Path):
    db_file = tmp_path / "bridge.sqlite3"
    custom_store = storage.SQLitePlanStore(db_file)
    previous_default = storage._DEFAULT_STORE
    try:
        storage.set_default_store(custom_store)
        plan = _load_fixture_plan(plan_id="bridge-v0", version=0)
        saved = storage.save_version("bridge_session", VersionSnapshot(version=0, plan=plan))
        assert saved.plan.id == "bridge-v0"
        assert custom_store.get_plan("bridge_session", "bridge-v0") is not None
    finally:
        storage.set_default_store(previous_default)
        custom_store.close()

    # PlanHistory backwards-compatible interface backed by SQLite
    history = storage.PlanHistory(db_path=tmp_path / "history.sqlite3")
    try:
        v1 = history.save("browser_1", _load_fixture_plan(plan_id="h1", version=0))
        v2 = history.save("browser_1", v1.model_copy(update={"id": "h2", "parent_id": "h1", "answer": "Đáp án v2"}))
        assert v1.version == 1
        assert v2.version == 2
        assert [p.version for p in history.list("browser_1")] == [2, 1]

        v3_snap = history.rollback("browser_1", "h1")
        assert v3_snap.version == 3
        assert v3_snap.plan.answer == v1.answer
        assert [p.version for p in history.list("browser_1")] == [3, 2, 1]
    finally:
        history.close()


def test_sqlite_can_be_opened_by_several_connections_at_the_same_moment(tmp_path: Path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    workers = 8
    for round_no in range(6):
        db_path = tmp_path / f"new_{round_no}.sqlite3"
        start = Barrier(workers)

        def open_store(_index: int) -> str:
            start.wait()
            with storage.SQLitePlanStore(db_path) as store:
                return store._conn.execute("PRAGMA journal_mode").fetchone()[0]

        with ThreadPoolExecutor(workers) as pool:
            assert set(pool.map(open_store, range(workers))) == {"wal"}
