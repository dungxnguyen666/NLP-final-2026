"""Offline Mock LLM client producing schema-validated structured outputs from Step 0 fixtures."""

from __future__ import annotations

import json
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel

from backend.schemas import (
    ActivityPatch,
    ChatAnswer,
    ChatCitation,
    CurriculumSpec,
    LessonPlan,
    LessonSyllabus,
    PlanPatch,
    ReviewResult,
    RouteDecision,
    TextbookChunk,
    TokenUsage,
)

SchemaT = TypeVar("SchemaT", bound=BaseModel)
FIXTURES_DIR = Path(__file__).resolve().parent


@dataclass
class MockLLMCall:
    operation: str
    schema_name: str
    prompt_version: str
    dataset_hash: str | None
    system_prompt: str
    user_prompt: str


class MockLLMClient:
    """Drop-in offline substitute for StructuredLLMClient used in unit & integration tests."""

    def __init__(
        self,
        queued_responses: list[BaseModel | dict[str, Any] | Exception] | None = None,
        *,
        fixtures_dir: Path = FIXTURES_DIR,
    ) -> None:
        self._queue: deque[BaseModel | dict[str, Any] | Exception] = deque(queued_responses or [])
        self._fixtures_dir = fixtures_dir
        self.calls: list[MockLLMCall] = []
        self.token_usage = TokenUsage()

    def close(self) -> None:
        """No-op close to mirror real HTTP-backed LLMClient."""

    def complete(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        schema: type[SchemaT],
        operation: str,
        prompt_version: str,
        dataset_hash: str | None = None,
    ) -> SchemaT:
        self.calls.append(
            MockLLMCall(
                operation=operation,
                schema_name=schema.__name__,
                prompt_version=prompt_version,
                dataset_hash=dataset_hash,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
            )
        )
        # Simulate deterministic lightweight token accounting
        prompt_tokens = max(1, (len(system_prompt) + len(user_prompt)) // 4)
        completion_tokens = 64
        self.token_usage = TokenUsage(
            prompt_tokens=self.token_usage.prompt_tokens + prompt_tokens,
            completion_tokens=self.token_usage.completion_tokens + completion_tokens,
            total_tokens=self.token_usage.total_tokens + prompt_tokens + completion_tokens,
        )

        if self._queue:
            item = self._queue.popleft()
            if isinstance(item, Exception):
                raise item
            if isinstance(item, schema):
                return item
            if isinstance(item, BaseModel):
                return schema.model_validate(item.model_dump())
            return schema.model_validate(item)

        return self._default_for_schema(schema)

    def _default_for_schema(self, schema: type[SchemaT]) -> SchemaT:
        if schema is LessonPlan:
            data = json.loads((self._fixtures_dir / "mock_lesson_plan.json").read_text(encoding="utf-8"))
            return schema.model_validate(data)

        if schema is ReviewResult:
            data = json.loads((self._fixtures_dir / "mock_review_result.json").read_text(encoding="utf-8"))
            return schema.model_validate(data)

        if schema is CurriculumSpec:
            syllabus_rows = json.loads(
                (self._fixtures_dir / "mock_syllabus_index.json").read_text(encoding="utf-8")
            )
            b16 = next(
                LessonSyllabus.model_validate(row) for row in syllabus_rows if row["lesson_id"] == "B16"
            )
            chunk_lines = (self._fixtures_dir / "mock_chunks.jsonl").read_text(encoding="utf-8").splitlines()
            allowed_ids = [
                TextbookChunk.model_validate_json(line).chunk_id
                for line in chunk_lines
                if line.strip() and TextbookChunk.model_validate_json(line).lesson_id in ("B15", "B16")
            ]
            spec = CurriculumSpec(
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
            return schema.model_validate(spec.model_dump())

        if schema is PlanPatch:
            plan = LessonPlan.model_validate_json(
                (self._fixtures_dir / "mock_lesson_plan.json").read_text(encoding="utf-8")
            )
            practice = next(activity for activity in plan.activities if activity.id == "practice")
            support, *other_tiers = practice.tiers
            support = support.model_copy(update={"hints": [*support.hints, "Đổi dấu: -(-4) = 4."]})
            patch = PlanPatch(
                patches=[
                    ActivityPatch(
                        activity_id="practice",
                        tiers=[support, *other_tiers],
                    )
                ],
                requires_replan=False,
                reason="Surgical patch khắc phục SCAFFOLDING_HINT_GAP ở hoạt động practice.",
            )
            return schema.model_validate(patch.model_dump(exclude_unset=True))

        if schema is ActivityPatch:
            patch = ActivityPatch(
                activity_id="practice",
                description="Cập nhật gợi ý nhóm hỗ trợ về phép đổi dấu -b/(2a).",
            )
            return schema.model_validate(patch.model_dump())

        if schema is RouteDecision:
            return schema.model_validate({"action": "create", "activity_id": None, "message": None})

        if schema is ChatAnswer:
            answer = ChatAnswer(
                answer="Đồ thị hàm số bậc hai y = ax^2 + bx + c (a != 0) có đỉnh I(-b/(2a); -Delta/(4a)) và trục đối xứng x = -b/(2a).",
                abstained=False,
                citations=[
                    ChatCitation(
                        chunk_id="T2_B16_THM01",
                        lesson_id="B16",
                        printed_page=12,
                        quote="Đồ thị hàm số bậc hai có đỉnh I(-b/(2a); -Delta/(4a)).",
                    )
                ],
                scoped_lesson_id="B16",
            )
            return schema.model_validate(answer.model_dump())

        raise ValueError(
            f"MockLLMClient has no default fixture for schema '{schema.__name__}'. "
            "Pass queued_responses explicitly."
        )
