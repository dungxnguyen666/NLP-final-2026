"""Session and lesson-plan version storage (TV4 interface + in-memory demo store)."""

from __future__ import annotations

from threading import Lock

from .schemas import LessonPlan, VersionSnapshot


def save_version(session_id: str, snapshot: VersionSnapshot) -> VersionSnapshot:
    """Persist a reviewed lesson-plan snapshot (JSON in Week 1, SQLite in P1)."""
    raise NotImplementedError("TV4 (feat/ui-export) implements save_version.")


class PlanHistory:
    """Keep demo versions for each browser while the server is running."""

    def __init__(self):
        self._sessions: dict[str, dict[str, LessonPlan]] = {}
        self._lock = Lock()

    def save(self, session: str, plan: LessonPlan) -> LessonPlan:
        with self._lock:
            plans = self._sessions.setdefault(session, {})
            version = plan.model_copy(update={"version": len(plans) + 1})
            plans[version.id] = version
            return version

    def get(self, session: str, plan_id: str) -> LessonPlan | None:
        with self._lock:
            return self._sessions.get(session, {}).get(plan_id)

    def list(self, session: str) -> list[LessonPlan]:
        with self._lock:
            return list(reversed(self._sessions.get(session, {}).values()))
