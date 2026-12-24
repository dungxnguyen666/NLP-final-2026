"""Session, lesson-plan version, and run-log storage (TV4: JSON CLI + SQLite).

Privacy & immutability guarantees:
- Stores only group-level ``ClassroomProfile`` metadata; never stores student PII.
- Version snapshots are append-only/immutable per ``(session_id, plan_id)``.
- Rollback creates a new version copied from the target snapshot without altering history.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from time import sleep
from typing import Any, Sequence
from uuid import uuid4

from pydantic import TypeAdapter

from .schemas import (
    Issue,
    LessonPlan,
    MathVerificationResult,
    ReviewResult,
    RunMetadata,
    VersionSnapshot,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB_PATH = REPO_ROOT / "outputs" / "storage.sqlite3"
WAL_SWITCH_ATTEMPTS = 100
SESSION_ID_REGEX = re.compile(r"^[A-Za-z0-9_-]{1,128}$")

_ISSUES_ADAPTER = TypeAdapter(list[Issue])
_MATH_RESULTS_ADAPTER = TypeAdapter(list[MathVerificationResult])
_STR_LIST_ADAPTER = TypeAdapter(list[str])

_DEFAULT_STORE_LOCK = RLock()
_DEFAULT_STORE: SQLitePlanStore | JSONPlanStore | None = None


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validate_session_id(session_id: str) -> str:
    value = session_id.strip() if isinstance(session_id, str) else ""
    if not SESSION_ID_REGEX.fullmatch(value):
        raise ValueError(
            "Invalid session_id: must be 1-128 ASCII alphanumeric, '_' or '-' characters."
        )
    return value


def _resolve_db_path(db_path: Path | str | None = None) -> Path | str:
    if db_path is not None:
        if isinstance(db_path, str) and db_path == ":memory:":
            return ":memory:"
        return Path(db_path)
    env_path = os.getenv("STORAGE_DB_PATH", "").strip()
    if env_path:
        return ":memory:" if env_path == ":memory:" else Path(env_path)
    return DEFAULT_DB_PATH


def compute_plan_diff(
    previous: LessonPlan,
    current: LessonPlan,
) -> tuple[list[str], list[str]]:
    """Compute changed activity IDs and concise Vietnamese diff lines between two plans."""
    prev_by_id = {act.id: act for act in previous.activities}
    curr_by_id = {act.id: act for act in current.activities}

    patched_activity_ids: list[str] = []
    diff_summary: list[str] = []

    watched_fields: tuple[tuple[str, str], ...] = (
        ("title", "tiêu đề"),
        ("phase", "giai đoạn"),
        ("minutes", "thời lượng"),
        ("description", "mô tả"),
        ("teacher_action", "hoạt động GV"),
        ("student_action", "hoạt động HS"),
        ("expected_product", "sản phẩm dự kiến"),
        ("shared_core", "nhiệm vụ chung"),
        ("objective_ids", "mục tiêu liên kết"),
        ("source_chunk_ids", "nguồn SGK"),
        ("tiers", "phiếu phân hóa 3 tầng"),
    )

    for act in current.activities:
        old = prev_by_id.get(act.id)
        if old is None:
            patched_activity_ids.append(act.id)
            diff_summary.append(f"Thêm hoạt động '{act.id}' ({act.title}).")
            continue

        changed_labels: list[str] = []
        for field_name, label in watched_fields:
            if getattr(old, field_name) != getattr(act, field_name):
                changed_labels.append(label)
        if changed_labels:
            patched_activity_ids.append(act.id)
            diff_summary.append(
                f"Cập nhật hoạt động '{act.id}': {', '.join(changed_labels)}."
            )

    for old in previous.activities:
        if old.id not in curr_by_id:
            patched_activity_ids.append(old.id)
            diff_summary.append(f"Xóa hoạt động '{old.id}' ({old.title}).")

    if previous.objectives != current.objectives:
        diff_summary.append("Cập nhật danh sách mục tiêu bài học.")
    if previous.profile != current.profile:
        diff_summary.append("Cập nhật hồ sơ lớp học.")
    if previous.pivot_rules != current.pivot_rules:
        diff_summary.append("Cập nhật phương án điều phối (Live Pivot).")
    if previous.worksheet != current.worksheet:
        diff_summary.append("Cập nhật nội dung phiếu học tập.")
    if previous.answer != current.answer:
        diff_summary.append("Cập nhật đáp án giáo viên.")

    return patched_activity_ids, diff_summary


class SQLitePlanStore:
    """Thread-safe SQLite store for sessions, immutable plan snapshots, and run logs."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        resolved = _resolve_db_path(db_path)
        self._is_memory = resolved == ":memory:"
        self.db_path: Path | str = resolved
        if not self._is_memory:
            assert isinstance(resolved, Path)
            resolved.parent.mkdir(parents=True, exist_ok=True)

        self._lock = RLock()
        self._conn = sqlite3.connect(
            ":memory:" if self._is_memory else str(resolved),
            check_same_thread=False,
        )
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys = ON")
            if not self._is_memory:
                self._enable_wal()
            self._init_schema()

    def _enable_wal(self) -> None:
        """Switch to WAL, waiting briefly when another process is opening or closing the same file.

        When several connections switch together, SQLite reports "database is locked" at once instead of using
        the busy timeout.
        """
        for attempt in range(WAL_SWITCH_ATTEMPTS):
            try:
                self._conn.execute("PRAGMA journal_mode = WAL")
                return
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc) or attempt == WAL_SWITCH_ATTEMPTS - 1:
                    raise
                sleep(0.05)

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS plan_versions (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                plan_id TEXT NOT NULL,
                root_plan_id TEXT NOT NULL,
                parent_id TEXT,
                lesson_id TEXT,
                version INTEGER NOT NULL,
                review_status TEXT NOT NULL,
                plan_json TEXT NOT NULL,
                hard_issues_json TEXT NOT NULL,
                math_results_json TEXT NOT NULL,
                review_json TEXT,
                patched_activity_ids_json TEXT NOT NULL,
                diff_summary_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(session_id, plan_id),
                FOREIGN KEY(session_id) REFERENCES sessions(session_id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_plan_versions_session_seq
                ON plan_versions(session_id, seq DESC);

            CREATE INDEX IF NOT EXISTS idx_plan_versions_lineage
                ON plan_versions(session_id, root_plan_id, seq DESC);

            CREATE TABLE IF NOT EXISTS run_logs (
                run_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                plan_id TEXT,
                schema_version TEXT NOT NULL,
                model TEXT NOT NULL,
                prompt_version TEXT NOT NULL,
                dataset_hash TEXT NOT NULL,
                latency_ms INTEGER NOT NULL,
                retries INTEGER NOT NULL,
                token_usage_json TEXT NOT NULL,
                metadata_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(session_id) REFERENCES sessions(session_id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_run_logs_session
                ON run_logs(session_id, created_at DESC);
            """
        )
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> SQLitePlanStore:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _ensure_session(self, session_id: str, now_iso: str) -> None:
        self._conn.execute(
            """
            INSERT INTO sessions (session_id, created_at, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(session_id) DO UPDATE SET updated_at = excluded.updated_at
            """,
            (session_id, now_iso, now_iso),
        )

    @staticmethod
    def _row_to_snapshot(row: sqlite3.Row) -> VersionSnapshot:
        review_raw = row["review_json"]
        return VersionSnapshot(
            version=row["version"],
            plan=LessonPlan.model_validate_json(row["plan_json"]),
            hard_issues=_ISSUES_ADAPTER.validate_json(row["hard_issues_json"]),
            math_results=_MATH_RESULTS_ADAPTER.validate_json(row["math_results_json"]),
            review=ReviewResult.model_validate_json(review_raw) if review_raw else None,
            patched_activity_ids=_STR_LIST_ADAPTER.validate_json(
                row["patched_activity_ids_json"]
            ),
            diff_summary=_STR_LIST_ADAPTER.validate_json(row["diff_summary_json"]),
        )

    def _resolve_parent_and_root(
        self,
        session_id: str,
        plan: LessonPlan,
    ) -> tuple[LessonPlan | None, str]:
        if plan.parent_id:
            row = self._conn.execute(
                """
                SELECT root_plan_id, plan_json
                FROM plan_versions
                WHERE session_id = ? AND plan_id = ?
                """,
                (session_id, plan.parent_id),
            ).fetchone()
            if row is not None:
                return LessonPlan.model_validate_json(row["plan_json"]), row["root_plan_id"]
        return None, plan.id

    def save_version(self, session_id: str, snapshot: VersionSnapshot) -> VersionSnapshot:
        """Persist an immutable reviewed VersionSnapshot under ``session_id``."""
        sid = _validate_session_id(session_id)
        validated = VersionSnapshot.model_validate(snapshot)

        with self._lock:
            existing = self._conn.execute(
                "SELECT 1 FROM plan_versions WHERE session_id = ? AND plan_id = ?",
                (sid, validated.plan.id),
            ).fetchone()
            if existing is not None:
                raise ValueError(
                    f"Version with plan_id '{validated.plan.id}' already exists in session '{sid}'. "
                    "Create a new plan version instead of overwriting an existing snapshot."
                )

            parent_plan, root_plan_id = self._resolve_parent_and_root(sid, validated.plan)
            patched_ids = list(validated.patched_activity_ids)
            diff_lines = list(validated.diff_summary)
            if parent_plan is not None and not diff_lines:
                auto_patched, auto_diff = compute_plan_diff(parent_plan, validated.plan)
                if not patched_ids:
                    patched_ids = auto_patched
                diff_lines = auto_diff

            final_snapshot = validated.model_copy(
                update={
                    "patched_activity_ids": patched_ids,
                    "diff_summary": diff_lines,
                }
            )
            now_iso = _utc_now_iso()
            self._ensure_session(sid, now_iso)
            self._conn.execute(
                """
                INSERT INTO plan_versions (
                    session_id,
                    plan_id,
                    root_plan_id,
                    parent_id,
                    lesson_id,
                    version,
                    review_status,
                    plan_json,
                    hard_issues_json,
                    math_results_json,
                    review_json,
                    patched_activity_ids_json,
                    diff_summary_json,
                    created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    final_snapshot.plan.id,
                    root_plan_id,
                    final_snapshot.plan.parent_id,
                    final_snapshot.plan.lesson_id,
                    final_snapshot.version,
                    final_snapshot.plan.review_status,
                    final_snapshot.plan.model_dump_json(),
                    _ISSUES_ADAPTER.dump_json(final_snapshot.hard_issues).decode("utf-8"),
                    _MATH_RESULTS_ADAPTER.dump_json(final_snapshot.math_results).decode("utf-8"),
                    final_snapshot.review.model_dump_json() if final_snapshot.review else None,
                    json.dumps(final_snapshot.patched_activity_ids, ensure_ascii=False),
                    json.dumps(final_snapshot.diff_summary, ensure_ascii=False),
                    now_iso,
                ),
            )
            self._conn.commit()
            return final_snapshot

    def save_plan(
        self,
        session_id: str,
        plan: LessonPlan,
        *,
        hard_issues: Sequence[Issue] = (),
        math_results: Sequence[MathVerificationResult] = (),
        review: ReviewResult | None = None,
        patched_activity_ids: Sequence[str] = (),
        diff_summary: Sequence[str] = (),
    ) -> VersionSnapshot:
        """Save a LessonPlan with auto-incremented session version number."""
        sid = _validate_session_id(session_id)
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM plan_versions WHERE session_id = ?",
                (sid,),
            ).fetchone()
            next_version = int(row["cnt"]) + 1
            versioned_plan = plan.model_copy(update={"version": next_version})
            snapshot = VersionSnapshot(
                version=next_version,
                plan=versioned_plan,
                hard_issues=list(hard_issues),
                math_results=list(math_results),
                review=review,
                patched_activity_ids=list(patched_activity_ids),
                diff_summary=list(diff_summary),
            )
            return self.save_version(sid, snapshot)

    def get_snapshot(self, session_id: str, plan_id: str) -> VersionSnapshot | None:
        sid = _validate_session_id(session_id)
        with self._lock:
            row = self._conn.execute(
                """
                SELECT * FROM plan_versions
                WHERE session_id = ? AND plan_id = ?
                """,
                (sid, plan_id),
            ).fetchone()
            return self._row_to_snapshot(row) if row is not None else None

    def get_plan(self, session_id: str, plan_id: str) -> LessonPlan | None:
        snapshot = self.get_snapshot(session_id, plan_id)
        return snapshot.plan if snapshot is not None else None

    def list_snapshots(
        self,
        session_id: str,
        *,
        plan_id: str | None = None,
        ascending: bool = False,
    ) -> list[VersionSnapshot]:
        sid = _validate_session_id(session_id)
        order_sql = "ASC" if ascending else "DESC"
        with self._lock:
            if plan_id is not None:
                root_row = self._conn.execute(
                    """
                    SELECT root_plan_id FROM plan_versions
                    WHERE session_id = ? AND plan_id = ?
                    """,
                    (sid, plan_id),
                ).fetchone()
                if root_row is None:
                    return []
                rows = self._conn.execute(
                    f"""
                    SELECT * FROM plan_versions
                    WHERE session_id = ? AND root_plan_id = ?
                    ORDER BY seq {order_sql}
                    """,
                    (sid, root_row["root_plan_id"]),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    f"""
                    SELECT * FROM plan_versions
                    WHERE session_id = ?
                    ORDER BY seq {order_sql}
                    """,
                    (sid,),
                ).fetchall()
            return [self._row_to_snapshot(row) for row in rows]

    def list_plans(self, session_id: str) -> list[LessonPlan]:
        return [snap.plan for snap in self.list_snapshots(session_id, ascending=False)]

    def rollback(self, session_id: str, target_plan_id: str) -> VersionSnapshot:
        """Create a new version restoring content from ``target_plan_id`` without mutating history."""
        sid = _validate_session_id(session_id)
        with self._lock:
            target_row = self._conn.execute(
                """
                SELECT * FROM plan_versions
                WHERE session_id = ? AND plan_id = ?
                """,
                (sid, target_plan_id),
            ).fetchone()
            if target_row is None:
                raise KeyError(
                    f"Plan '{target_plan_id}' not found in session '{sid}'."
                )

            target_snapshot = self._row_to_snapshot(target_row)
            root_plan_id = target_row["root_plan_id"]
            latest_lineage = self._conn.execute(
                """
                SELECT plan_id FROM plan_versions
                WHERE session_id = ? AND root_plan_id = ?
                ORDER BY seq DESC
                LIMIT 1
                """,
                (sid, root_plan_id),
            ).fetchone()
            latest_parent_id = latest_lineage["plan_id"] if latest_lineage else target_plan_id

            max_ver_row = self._conn.execute(
                """
                SELECT COALESCE(MAX(version), 0) AS max_ver
                FROM plan_versions
                WHERE session_id = ?
                """,
                (sid,),
            ).fetchone()
            next_version = int(max_ver_row["max_ver"]) + 1

            restored_plan = target_snapshot.plan.model_copy(
                update={
                    "id": uuid4().hex,
                    "parent_id": latest_parent_id,
                    "version": next_version,
                }
            )
            restored_snapshot = VersionSnapshot(
                version=next_version,
                plan=restored_plan,
                hard_issues=list(target_snapshot.hard_issues),
                math_results=list(target_snapshot.math_results),
                review=target_snapshot.review,
                patched_activity_ids=[],
                diff_summary=[
                    f"Khôi phục về phiên bản v{target_snapshot.version} ({target_snapshot.plan.id})"
                ],
            )
            return self.save_version(sid, restored_snapshot)

    def save_run_log(
        self,
        session_id: str,
        metadata: RunMetadata,
        *,
        plan_id: str | None = None,
    ) -> RunMetadata:
        """Persist workflow/LLM RunMetadata without secrets or student PII."""
        sid = _validate_session_id(session_id)
        validated = RunMetadata.model_validate(metadata)
        now_iso = _utc_now_iso()
        with self._lock:
            self._ensure_session(sid, now_iso)
            self._conn.execute(
                """
                INSERT INTO run_logs (
                    run_id,
                    session_id,
                    plan_id,
                    schema_version,
                    model,
                    prompt_version,
                    dataset_hash,
                    latency_ms,
                    retries,
                    token_usage_json,
                    metadata_json,
                    created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    plan_id = excluded.plan_id,
                    latency_ms = excluded.latency_ms,
                    retries = excluded.retries,
                    token_usage_json = excluded.token_usage_json,
                    metadata_json = excluded.metadata_json
                """,
                (
                    validated.run_id,
                    sid,
                    plan_id,
                    validated.schema_version,
                    validated.model,
                    validated.prompt_version,
                    validated.dataset_hash,
                    validated.latency_ms,
                    validated.retries,
                    validated.token_usage.model_dump_json(),
                    validated.model_dump_json(),
                    validated.created_at.isoformat(),
                ),
            )
            self._conn.commit()
            return validated

    def list_run_logs(
        self,
        session_id: str,
        *,
        plan_id: str | None = None,
    ) -> list[RunMetadata]:
        sid = _validate_session_id(session_id)
        with self._lock:
            if plan_id is not None:
                rows = self._conn.execute(
                    """
                    SELECT metadata_json FROM run_logs
                    WHERE session_id = ? AND plan_id = ?
                    ORDER BY created_at DESC
                    """,
                    (sid, plan_id),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT metadata_json FROM run_logs
                    WHERE session_id = ?
                    ORDER BY created_at DESC
                    """,
                    (sid,),
                ).fetchall()
            return [RunMetadata.model_validate_json(row["metadata_json"]) for row in rows]


class JSONPlanStore:
    """File-backed JSON storage for CLI runs and offline inspection (Week 1)."""

    def __init__(self, base_dir: Path | str) -> None:
        self.base_dir = Path(base_dir)
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self._lock = RLock()

    def _session_dir(self, session_id: str) -> Path:
        sid = _validate_session_id(session_id)
        path = (self.base_dir / sid).resolve()
        if self.base_dir.resolve() not in path.parents:
            raise ValueError(f"Unsafe session path for session_id '{session_id}'.")
        return path

    @staticmethod
    def _atomic_write_json(path: Path, payload: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(path.suffix + ".tmp")
        tmp_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(tmp_path, path)

    def _load_records(self, session_id: str) -> list[dict[str, Any]]:
        versions_file = self._session_dir(session_id) / "versions.json"
        if not versions_file.is_file():
            return []
        return json.loads(versions_file.read_text(encoding="utf-8"))

    def _save_records(self, session_id: str, records: list[dict[str, Any]]) -> None:
        versions_file = self._session_dir(session_id) / "versions.json"
        self._atomic_write_json(versions_file, records)

    def save_version(self, session_id: str, snapshot: VersionSnapshot) -> VersionSnapshot:
        sid = _validate_session_id(session_id)
        validated = VersionSnapshot.model_validate(snapshot)
        with self._lock:
            records = self._load_records(sid)
            if any(rec["plan_id"] == validated.plan.id for rec in records):
                raise ValueError(
                    f"Version with plan_id '{validated.plan.id}' already exists in session '{sid}'."
                )

            parent_record = (
                next((rec for rec in records if rec["plan_id"] == validated.plan.parent_id), None)
                if validated.plan.parent_id
                else None
            )
            root_plan_id = parent_record["root_plan_id"] if parent_record else validated.plan.id

            patched_ids = list(validated.patched_activity_ids)
            diff_lines = list(validated.diff_summary)
            if parent_record is not None and not diff_lines:
                parent_plan = LessonPlan.model_validate(parent_record["snapshot"]["plan"])
                auto_patched, auto_diff = compute_plan_diff(parent_plan, validated.plan)
                if not patched_ids:
                    patched_ids = auto_patched
                diff_lines = auto_diff

            final_snapshot = validated.model_copy(
                update={
                    "patched_activity_ids": patched_ids,
                    "diff_summary": diff_lines,
                }
            )
            records.append(
                {
                    "plan_id": final_snapshot.plan.id,
                    "root_plan_id": root_plan_id,
                    "created_at": _utc_now_iso(),
                    "snapshot": final_snapshot.model_dump(mode="json"),
                }
            )
            self._save_records(sid, records)
            return final_snapshot

    def save_plan(
        self,
        session_id: str,
        plan: LessonPlan,
        *,
        hard_issues: Sequence[Issue] = (),
        math_results: Sequence[MathVerificationResult] = (),
        review: ReviewResult | None = None,
        patched_activity_ids: Sequence[str] = (),
        diff_summary: Sequence[str] = (),
    ) -> VersionSnapshot:
        sid = _validate_session_id(session_id)
        with self._lock:
            records = self._load_records(sid)
            next_version = len(records) + 1
            versioned_plan = plan.model_copy(update={"version": next_version})
            snapshot = VersionSnapshot(
                version=next_version,
                plan=versioned_plan,
                hard_issues=list(hard_issues),
                math_results=list(math_results),
                review=review,
                patched_activity_ids=list(patched_activity_ids),
                diff_summary=list(diff_summary),
            )
            return self.save_version(sid, snapshot)

    def get_snapshot(self, session_id: str, plan_id: str) -> VersionSnapshot | None:
        sid = _validate_session_id(session_id)
        with self._lock:
            for rec in self._load_records(sid):
                if rec["plan_id"] == plan_id:
                    return VersionSnapshot.model_validate(rec["snapshot"])
            return None

    def get_plan(self, session_id: str, plan_id: str) -> LessonPlan | None:
        snap = self.get_snapshot(session_id, plan_id)
        return snap.plan if snap is not None else None

    def list_snapshots(
        self,
        session_id: str,
        *,
        plan_id: str | None = None,
        ascending: bool = False,
    ) -> list[VersionSnapshot]:
        sid = _validate_session_id(session_id)
        with self._lock:
            records = self._load_records(sid)
            if plan_id is not None:
                target = next((rec for rec in records if rec["plan_id"] == plan_id), None)
                if target is None:
                    return []
                root_id = target["root_plan_id"]
                records = [rec for rec in records if rec["root_plan_id"] == root_id]
            ordered = records if ascending else list(reversed(records))
            return [VersionSnapshot.model_validate(rec["snapshot"]) for rec in ordered]

    def list_plans(self, session_id: str) -> list[LessonPlan]:
        return [snap.plan for snap in self.list_snapshots(session_id, ascending=False)]

    def rollback(self, session_id: str, target_plan_id: str) -> VersionSnapshot:
        sid = _validate_session_id(session_id)
        with self._lock:
            records = self._load_records(sid)
            target_rec = next((rec for rec in records if rec["plan_id"] == target_plan_id), None)
            if target_rec is None:
                raise KeyError(f"Plan '{target_plan_id}' not found in session '{sid}'.")

            target_snapshot = VersionSnapshot.model_validate(target_rec["snapshot"])
            root_id = target_rec["root_plan_id"]
            lineage = [rec for rec in records if rec["root_plan_id"] == root_id]
            latest_parent_id = lineage[-1]["plan_id"] if lineage else target_plan_id
            next_version = max((int(rec["snapshot"]["version"]) for rec in records), default=0) + 1

            restored_plan = target_snapshot.plan.model_copy(
                update={
                    "id": uuid4().hex,
                    "parent_id": latest_parent_id,
                    "version": next_version,
                }
            )
            restored_snapshot = VersionSnapshot(
                version=next_version,
                plan=restored_plan,
                hard_issues=list(target_snapshot.hard_issues),
                math_results=list(target_snapshot.math_results),
                review=target_snapshot.review,
                patched_activity_ids=[],
                diff_summary=[
                    f"Khôi phục về phiên bản v{target_snapshot.version} ({target_snapshot.plan.id})"
                ],
            )
            return self.save_version(sid, restored_snapshot)

    def save_run_log(
        self,
        session_id: str,
        metadata: RunMetadata,
        *,
        plan_id: str | None = None,
    ) -> RunMetadata:
        sid = _validate_session_id(session_id)
        validated = RunMetadata.model_validate(metadata)
        logs_file = self._session_dir(sid) / "run_logs.json"
        with self._lock:
            logs: list[dict[str, Any]] = (
                json.loads(logs_file.read_text(encoding="utf-8"))
                if logs_file.is_file()
                else []
            )
            logs = [entry for entry in logs if entry["metadata"]["run_id"] != validated.run_id]
            logs.append({"plan_id": plan_id, "metadata": validated.model_dump(mode="json")})
            self._atomic_write_json(logs_file, logs)
            return validated

    def list_run_logs(
        self,
        session_id: str,
        *,
        plan_id: str | None = None,
    ) -> list[RunMetadata]:
        sid = _validate_session_id(session_id)
        logs_file = self._session_dir(sid) / "run_logs.json"
        with self._lock:
            if not logs_file.is_file():
                return []
            logs = json.loads(logs_file.read_text(encoding="utf-8"))
            if plan_id is not None:
                logs = [entry for entry in logs if entry.get("plan_id") == plan_id]
            return [
                RunMetadata.model_validate(entry["metadata"])
                for entry in reversed(logs)
            ]


def get_default_store() -> SQLitePlanStore | JSONPlanStore:
    """Return the process-wide default storage backend (lazy SQLite singleton)."""
    global _DEFAULT_STORE
    with _DEFAULT_STORE_LOCK:
        if _DEFAULT_STORE is None:
            _DEFAULT_STORE = SQLitePlanStore()
        return _DEFAULT_STORE


def set_default_store(store: SQLitePlanStore | JSONPlanStore | None) -> None:
    """Override or reset the default storage backend (useful for CLI/tests)."""
    global _DEFAULT_STORE
    with _DEFAULT_STORE_LOCK:
        _DEFAULT_STORE = store


def save_version(session_id: str, snapshot: VersionSnapshot) -> VersionSnapshot:
    """Persist a reviewed lesson-plan snapshot (locked Step 0 bridge contract)."""
    return get_default_store().save_version(session_id, snapshot)


class PlanHistory:
    """SQLite-backed lesson-plan history compatible with the FastAPI web app."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self._store = SQLitePlanStore(db_path=db_path)

    def save(self, session: str, plan: LessonPlan) -> LessonPlan:
        return self._store.save_plan(session, plan).plan

    def save_version(self, session: str, snapshot: VersionSnapshot) -> VersionSnapshot:
        return self._store.save_version(session, snapshot)

    def get(self, session: str, plan_id: str) -> LessonPlan | None:
        return self._store.get_plan(session, plan_id)

    def get_snapshot(self, session: str, plan_id: str) -> VersionSnapshot | None:
        return self._store.get_snapshot(session, plan_id)

    def list(self, session: str) -> list[LessonPlan]:
        return self._store.list_plans(session)

    def list_snapshots(
        self,
        session: str,
        *,
        plan_id: str | None = None,
        ascending: bool = False,
    ) -> list[VersionSnapshot]:
        return self._store.list_snapshots(session, plan_id=plan_id, ascending=ascending)

    def rollback(self, session: str, target_plan_id: str) -> VersionSnapshot:
        return self._store.rollback(session, target_plan_id)

    def save_run_log(
        self,
        session: str,
        metadata: RunMetadata,
        *,
        plan_id: str | None = None,
    ) -> RunMetadata:
        return self._store.save_run_log(session, metadata, plan_id=plan_id)

    def list_run_logs(
        self,
        session: str,
        *,
        plan_id: str | None = None,
    ) -> list[RunMetadata]:
        return self._store.list_run_logs(session, plan_id=plan_id)

    def close(self) -> None:
        self._store.close()
