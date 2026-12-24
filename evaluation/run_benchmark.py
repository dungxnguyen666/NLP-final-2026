"""Pilot, main/fallback/full benchmark, Q&A, and blind-judge runner."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, TypeVar

from dotenv import dotenv_values
from pydantic import BaseModel

from backend import qa as backend_qa
from backend.ingest import create_default_embedder
from backend.llm_client import LLMClient, LLMError, LLMSettings, StructuredLLMClient
from backend.schemas import (
    SCHEMA_VERSION,
    Activity,
    ChatAnswer,
    ChatCitation,
    ClassroomProfile,
    CurriculumSpec,
    LessonPlan,
    LessonSyllabus,
    PlanPatch,
    RetrievedContext,
    ReviewResult,
    SyllabusObjective,
    TextbookChunk,
    TierTask,
    TokenUsage,
)
from tests.fixtures.mock_llm_client import FIXTURES_DIR, MockLLMClient

from .baselines import (
    DEFAULT_PROMPT_VERSION,
    BaselineDependencies,
    BaselineId,
    BaselineRunResult,
    hybrid_flat_retrieve,
    resolve_allowed_lessons_fallback,
    run_baseline,
    scoped_rag_retrieve,
)
from .judge import (
    EXPECTED_CRITERION_IDS,
    AnswerCheck,
    BlindJudgeRecord,
    CitationSupportVerdict,
    CriterionVerdict,
    LLMJudgeOutput,
    ObjectiveCoverageVerdict,
    QABlindJudgeRecord,
    QAJudgeOutput,
    build_judge_llm_client_from_env,
    export_human_blind_packet,
    judge_qa_answer,
    judge_runs_blind,
    patient_limits,
)

SchemaT = TypeVar("SchemaT", bound=BaseModel)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TEST_CASES_PATH = REPO_ROOT / "data" / "test_cases.jsonl"
DEFAULT_CHUNKS_PATH = REPO_ROOT / "data" / "chunks.jsonl"
DEFAULT_SYLLABUS_PATH = REPO_ROOT / "data" / "syllabus_index.json"

BenchmarkMode = Literal["smoke", "pilot", "main", "heldout", "fallback", "full", "qa", "judge"]

MODE_DEFAULT_BASELINES: dict[str, list[BaselineId]] = {
    "smoke": ["B5"],
    "pilot": ["B1", "B2", "B3", "B4", "B5"],
    "main": ["B1", "B2", "B3", "B4", "B5"],
    "heldout": ["B1", "B2", "B3", "B4", "B5"],
    "fallback": ["B1", "B2", "B3", "B4", "B5"],
    "full": ["B1", "B2", "B3", "B4", "B5"],
}

# List prices in USD per 1M tokens, read on 2026-12-24 from console.groq.com/docs/models and OpenAI's pricing page
# (gpt-4.1, gpt-4o and gpt-4o-mini were not rechecked; gpt-oss-120b on Cerebras comes from a third-party list). Free-tier calls cost nothing, but list prices keep the methods
# comparable. A model missing here is reported as N/A, so add its price before a paid run.
DEFAULT_PRICING_SNAPSHOT: dict[str, dict[str, float]] = {
    "openai/gpt-oss-120b": {"input_per_1m": 0.33, "output_per_1m": 0.71},
    "gpt-oss-120b": {"input_per_1m": 0.35, "output_per_1m": 0.75},
    "openai/gpt-oss-20b": {"input_per_1m": 0.17, "output_per_1m": 0.36},
    "gpt-4.1-mini": {"input_per_1m": 0.40, "output_per_1m": 1.60},
    "gpt-4.1": {"input_per_1m": 2.00, "output_per_1m": 8.00},
    "gpt-4o-mini": {"input_per_1m": 0.15, "output_per_1m": 0.60},
    "gpt-4o": {"input_per_1m": 2.50, "output_per_1m": 10.00},
    "mock-model": {"input_per_1m": 0.0, "output_per_1m": 0.0},
}


# ---------------------------------------------------------------------------
# Dataset, Corpus & Hash Loaders
# ---------------------------------------------------------------------------


def compute_dataset_hash(*paths: Path | str) -> str:
    """Compute a deterministic SHA-256 hex digest over existing non-empty dataset files."""
    h = hashlib.sha256()
    for p in sorted(str(Path(x)) for x in paths):
        path = Path(p)
        h.update(path.name.encode("utf-8"))
        if path.is_file():
            # Git may store the same file with other line endings on another computer.
            h.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()[:16]


def load_test_cases(path: Path | str = DEFAULT_TEST_CASES_PATH) -> dict[str, list[dict[str, Any]]]:
    """Load structured test cases grouped by case_type."""
    grouped: dict[str, list[dict[str, Any]]] = {
        "profiles": [],
        "lessons": [],
        "qa": [],
        "ui_scenarios": [],
    }
    type_map = {
        "classroom_profile": "profiles",
        "lesson_plan": "lessons",
        "qa": "qa",
        "ui_scenario": "ui_scenarios",
    }
    raw_lines = Path(path).read_text(encoding="utf-8").splitlines()
    for line in raw_lines:
        stripped = line.strip()
        if not stripped:
            continue
        row = json.loads(stripped)
        bucket = type_map.get(row.get("case_type", ""))
        if bucket is not None:
            grouped[bucket].append(row)
    return grouped


def load_corpus_and_syllabus(
    *,
    chunks_path: Path | str = DEFAULT_CHUNKS_PATH,
    syllabus_path: Path | str = DEFAULT_SYLLABUS_PATH,
    test_cases_path: Path | str = DEFAULT_TEST_CASES_PATH,
    allow_mock_fallback: bool = True,
) -> tuple[list[TextbookChunk], dict[str, LessonSyllabus], bool]:
    """Load real chunks/syllabus if populated; otherwise fall back to Step 0 fixtures + test_cases."""
    c_path = Path(chunks_path)
    s_path = Path(syllabus_path)
    used_fallback = False

    chunks: list[TextbookChunk] = []
    if c_path.is_file() and c_path.stat().st_size > 0:
        for line in c_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                chunks.append(TextbookChunk.model_validate_json(line))
    elif allow_mock_fallback:
        used_fallback = True
        mock_c = FIXTURES_DIR / "mock_chunks.jsonl"
        for line in mock_c.read_text(encoding="utf-8").splitlines():
            if line.strip():
                chunks.append(TextbookChunk.model_validate_json(line))

    syllabus: dict[str, LessonSyllabus] = {}
    if s_path.is_file() and s_path.stat().st_size > 10:
        raw_syl = json.loads(s_path.read_text(encoding="utf-8"))
        entries = raw_syl.values() if isinstance(raw_syl, dict) else raw_syl
        for entry in entries:
            item = LessonSyllabus.model_validate(entry)
            syllabus[item.lesson_id] = item
    elif allow_mock_fallback:
        used_fallback = True
        mock_s = FIXTURES_DIR / "mock_syllabus_index.json"
        for entry in json.loads(mock_s.read_text(encoding="utf-8")):
            item = LessonSyllabus.model_validate(entry)
            syllabus[item.lesson_id] = item

    # Ensure every lesson in test_cases has at least a draft syllabus + placeholder chunk in mock mode
    if allow_mock_fallback and Path(test_cases_path).is_file():
        cases = load_test_cases(test_cases_path)
        existing_chunk_lessons = {c.lesson_id for c in chunks}
        for lp in cases["lessons"]:
            lid = lp["lesson_id"]
            if lid not in syllabus:
                used_fallback = True
                syllabus[lid] = LessonSyllabus(
                    lesson_id=lid,
                    volume=lp["volume"],
                    chapter=lp["chapter"],
                    track=lp["track"],
                    lesson_order=lp["lesson_order"],
                    title=lp["title"],
                    objectives=[SyllabusObjective.model_validate(o) for o in lp.get("objectives", [])],
                    prerequisite_lessons=list(lp.get("prerequisite_lessons", [])),
                    forbidden_future_concepts=list(lp.get("forbidden_future_concepts", [])),
                )
            if lid not in existing_chunk_lessons and not lp.get("is_review"):
                used_fallback = True
                vol = lp["volume"]
                # Stable ID format T{1|2}_B{dd}_DEF01
                if re.fullmatch(r"B\d{2}", lid):
                    cid = f"T{vol}_{lid}_DEF01"
                else:
                    cid = f"T{vol}_B{lp['lesson_order']:02d}_REV01"
                chunks.append(
                    TextbookChunk(
                        chunk_id=cid,
                        volume=vol,
                        chapter=lp["chapter"],
                        lesson_id=lid,
                        lesson_order=lp["lesson_order"],
                        block_type="definition",
                        printed_page=None,
                        pdf_page_index=None,
                        content_md=(
                            f"Nội dung mẫu phục vụ chạy thử ngoại tuyến cho {lid} — {lp['title']} "
                            f"(chưa có bản SGK rà soát từ TV1)."
                        ),
                    )
                )
                existing_chunk_lessons.add(lid)

    return chunks, syllabus, used_fallback


# ---------------------------------------------------------------------------
# Offline Mock Client Supporting Arbitrary Lessons, Profiles & Judge Schemas
# ---------------------------------------------------------------------------


def _select_active_objectives(entry: LessonSyllabus | None) -> list[SyllabusObjective]:
    """Match backend.graph._syllabus_spec: prefer confirmed -> reviewed -> all objectives."""
    if entry is None or not entry.objectives:
        return []
    confirmed = [o for o in entry.objectives if o.status == "confirmed"]
    if confirmed:
        return confirmed
    reviewed = [o for o in entry.objectives if o.status == "reviewed"]
    if reviewed:
        return reviewed
    return list(entry.objectives)


class BenchmarkMockLLMClient(MockLLMClient):
    """Extended offline MockLLMClient supporting all 16 lessons, 90-min profiles, Judge & Q&A."""

    def __init__(
        self,
        *,
        syllabus: dict[str, LessonSyllabus],
        chunks: list[TextbookChunk],
        profiles_by_id: dict[str, ClassroomProfile],
    ) -> None:
        super().__init__()
        self._syllabus = syllabus
        self._chunks = chunks
        self._profiles = profiles_by_id
        self._current_lesson_id: str = "B16"
        self._current_profile: ClassroomProfile = next(iter(profiles_by_id.values()))
        self._current_baseline: str = "B5"

    def set_context(self, *, lesson_id: str, profile: ClassroomProfile, baseline: str) -> None:
        self._current_lesson_id = lesson_id
        self._current_profile = profile
        self._current_baseline = baseline

    def _default_for_schema(self, schema: type[SchemaT]) -> SchemaT:
        if schema is LLMJudgeOutput:
            # Deterministic offline judge output over all 15 criteria
            verdicts = [
                CriterionVerdict(
                    criterion_id=cid,  # type: ignore[arg-type]
                    score=1,
                    evidence=f"Mock judge đánh giá đạt tiêu chí {cid}.",
                )
                for cid in EXPECTED_CRITERION_IDS
            ]
            questions = json.loads(self.calls[-1].user_prompt.split("\n", 1)[0])["questions_to_check"]
            out = LLMJudgeOutput(
                answer_checks=[
                    AnswerCheck(
                        question_id=item["question_id"], question=item["question"],
                        own_solution="Mock.", plan_answer_correct=True,
                    )
                    for item in questions
                ],
                criteria=verdicts,
                citation_judgments=[],
                objective_judgments=[],
                confirmed_out_of_scope=False,
                math_sample_correct=True,
                overall_notes="Mock blind evaluation completed offline.",
            )
            return schema.model_validate(out.model_dump())

        if schema is QAJudgeOutput:
            out = QAJudgeOutput(
                correct=True,
                citation_supported=True,
                appropriate_abstention=True,
                evidence="Mock Q&A judge verdict.",
            )
            return schema.model_validate(out.model_dump())

        if schema is CurriculumSpec:
            lid = self._current_lesson_id
            entry = self._syllabus.get(lid)
            if entry is None:
                return super()._default_for_schema(schema)
            active_objs = _select_active_objectives(entry)
            dur = self._current_profile.duration_min
            buf = math.ceil(0.1 * dur)
            avail = dur - buf
            w = max(4, avail // 8)
            t = max(8, avail // 3)
            p = max(10, avail // 3)
            r = max(4, avail - w - t - p)
            allowed = set(resolve_allowed_lessons_fallback(self._syllabus, lid))
            allowed_cids = [c.chunk_id for c in self._chunks if c.lesson_id in allowed]
            spec = CurriculumSpec(
                lesson_id=lid,
                title=entry.title,
                periods=2 if dur >= 80 else 1,
                duration_min=dur,
                buffer_min=buf,
                confirmed_objectives=active_objs,
                prerequisite_summary=entry.prerequisite_concepts,
                allowed_chunk_ids=allowed_cids,
                forbidden_concepts=entry.forbidden_future_concepts,
                time_allocation={"warmup": w, "theory": t, "practice": p, "review": r},
            )
            return schema.model_validate(spec.model_dump())

        if schema is LessonPlan:
            lid = self._current_lesson_id
            prof = self._current_profile
            entry = self._syllabus.get(lid)
            active_objs = _select_active_objectives(entry)
            if lid == "B16" and prof.duration_min == 45:
                plan = LessonPlan.model_validate(
                    json.loads((FIXTURES_DIR / "mock_lesson_plan.json").read_text(encoding="utf-8"))
                )
                b16_cids = {c.chunk_id for c in self._chunks if c.lesson_id == "B16"}
                valid_obj_ids = [o.id for o in active_objs] if active_objs else ["B16_O1", "B16_O2"]
                valid_obj_set = set(valid_obj_ids)

                def _keep_cids(cids: list[str]) -> list[str]:
                    if self._current_baseline == "B1":
                        return []
                    kept = [cid for cid in cids if cid in b16_cids]
                    return kept if kept else sorted(b16_cids)[:1]

                new_activities: list[Activity] = []
                for act in plan.activities:
                    kept_oids = [oid for oid in act.objective_ids if oid in valid_obj_set]
                    if act.id == "practice":
                        kept_oids = list(valid_obj_ids)
                    elif not kept_oids:
                        kept_oids = valid_obj_ids[:1]
                    new_tiers = [
                        t.model_copy(update={"source_chunk_ids": _keep_cids(list(t.source_chunk_ids))})
                        for t in act.tiers
                    ]
                    new_activities.append(
                        act.model_copy(
                            update={
                                "objective_ids": kept_oids,
                                "source_chunk_ids": _keep_cids(list(act.source_chunk_ids)),
                                "tiers": new_tiers,
                            }
                        )
                    )
                plan = plan.model_copy(
                    update={
                        "profile": prof,
                        "objectives": [o.text for o in active_objs] if active_objs else plan.objectives,
                        "source_chunk_ids": _keep_cids(list(plan.source_chunk_ids)),
                        "activities": new_activities,
                    }
                )
                return schema.model_validate(plan.model_dump())

            title = entry.title if entry else f"Bài {lid}"
            objs = active_objs if active_objs else [SyllabusObjective(id=f"{lid}_O1", text=title, status="draft")]
            obj_ids = [o.id for o in objs]
            allowed = set(resolve_allowed_lessons_fallback(self._syllabus, lid))
            lesson_cids = [c.chunk_id for c in self._chunks if c.lesson_id == lid]
            if not lesson_cids:
                lesson_cids = [c.chunk_id for c in self._chunks if c.lesson_id in allowed][:2]

            # For B1 (no RAG), omit citations intentionally to mirror zero-RAG behavior
            cids_for_plan = [] if self._current_baseline == "B1" else lesson_cids
            # For B2 (flat RAG), pull any chunk if needed; simulate minor risk of ungrounded/time issue
            dur = prof.duration_min
            buf = math.ceil(0.1 * dur)
            avail = dur - buf
            m_warmup = max(4, avail // 8)
            m_theory = max(8, avail // 3)
            m_practice = max(10, avail // 3)
            m_review = max(4, avail - m_warmup - m_theory - m_practice)

            tiers = [
                TierTask(
                    tier="support",
                    task=f"Hoàn thành câu hỏi gợi mở từng bước cho {title}.",
                    hints=["Xem lại định nghĩa trọng tâm trước khi tính toán."],
                    answer="Kết quả mẫu tầng Hỗ trợ.",
                    source_chunk_ids=cids_for_plan[:1],
                ),
                TierTask(
                    tier="standard",
                    task=f"Giải bài tập trọng tâm của {title} và trình bày các bước.",
                    hints=["Áp dụng trực tiếp công thức chuẩn SGK."],
                    answer="Kết quả mẫu tầng Tiêu chuẩn.",
                    source_chunk_ids=cids_for_plan[:1],
                ),
                TierTask(
                    tier="extension",
                    task=f"Mở rộng và so sánh trường hợp tổng quát của {title} trong phạm vi Toán 10.",
                    hints=["Không sử dụng kiến thức vượt khung Toán 10."],
                    answer="Kết quả mẫu tầng Mở rộng.",
                    source_chunk_ids=cids_for_plan[:1],
                ),
            ]
            plan = LessonPlan(
                id=f"mock-{lid.lower()}",
                lesson_id=lid,
                title=title,
                source=f"Toán 10 · Kết nối tri thức · {lid}",
                profile=prof,
                objectives=[o.text for o in objs],
                buffer_min=buf,
                shared_core_task=f"Cả lớp cùng giải quyết nhiệm vụ trọng tâm của {title}.",
                source_chunk_ids=cids_for_plan,
                activities=[
                    Activity(
                        id="warmup",
                        phase="Khởi động",
                        title=f"Kết nối kiến thức nền ({title})",
                        minutes=m_warmup,
                        description="Hoạt động khởi động và nhắc kiến thức nền phù hợp hồ sơ lớp.",
                        objective_ids=obj_ids[:1],
                        source_chunk_ids=cids_for_plan[:1],
                        teacher_action="Đặt câu hỏi gợi mở đầu tiết.",
                        student_action="Thảo luận nhanh và trả lời.",
                        expected_product="Nhắc lại kiến thức tiền đề.",
                    ),
                    Activity(
                        id="theory",
                        phase="Hình thành kiến thức",
                        title=f"Khám phá nội dung cốt lõi {title}",
                        minutes=m_theory,
                        description="Hình thành khái niệm và ví dụ chuẩn từ học liệu SGK.",
                        objective_ids=obj_ids,
                        source_chunk_ids=cids_for_plan[:1],
                        teacher_action="Hướng dẫn ví dụ mẫu và chốt công thức.",
                        student_action="Ghi chép và đặt câu hỏi.",
                        expected_product="Khung kiến thức trọng tâm.",
                    ),
                    Activity(
                        id="practice",
                        phase="Luyện tập phân hóa",
                        title="Shared Core: Thực hành theo 3 mức",
                        minutes=m_practice,
                        description="Ba nhóm thực hiện song song trên cùng nhiệm vụ trọng tâm.",
                        objective_ids=obj_ids,
                        source_chunk_ids=cids_for_plan[:1],
                        teacher_action="Phát phiếu phân hóa và hỗ trợ nhóm A.",
                        student_action="Hoàn thành nhiệm vụ theo mức được giao.",
                        expected_product="Phiếu học tập hoàn chỉnh.",
                        shared_core=f"Nhiệm vụ chung về {title}.",
                        tiers=tiers,
                    ),
                    Activity(
                        id="review",
                        phase="Vận dụng & củng cố",
                        title="Chốt kiến thức và kiểm tra nhanh",
                        minutes=m_review,
                        description="Tổng kết chung cả lớp và dặn dò.",
                        objective_ids=obj_ids[-1:],
                        source_chunk_ids=cids_for_plan[:1],
                        teacher_action="Chữa bài đại diện và chốt điểm trọng tâm.",
                        student_action="Đối chiếu đáp án.",
                        expected_product="Bản tổng kết cuối tiết.",
                    ),
                ],
                worksheet=[
                    f"Hỗ trợ — {tiers[0].task}",
                    f"Tiêu chuẩn — {tiers[1].task}",
                    f"Mở rộng — {tiers[2].task}",
                ],
                answer="Đáp án mẫu dành cho giáo viên cho cả 3 tầng.",
                pivot_rules=[
                    "Nếu lớp chậm tiến độ 5 phút: giữ nhiệm vụ trọng tâm, chuyển phần mở rộng về nhà.",
                    "Nếu nhóm Hỗ trợ gặp vướng: dành 2 phút chữa mẫu trên bảng lớp.",
                ],
                review_status="DRAFT",
                version=0,
            )
            return schema.model_validate(plan.model_dump())

        if schema is ReviewResult:
            out = ReviewResult(
                passed=True,
                blocking_count=0,
                quality_score=86.0,
                perspective_notes={
                    "support": "Có gợi ý từng bước rõ ràng.",
                    "standard": "Đáp ứng đủ mục tiêu bài học.",
                    "extension": "Có chiều sâu và đúng phạm vi Toán 10.",
                    "teacher": "Phân bổ thời lượng khả thi cho 1 giáo viên.",
                },
                issues=[],
            )
            return schema.model_validate(out.model_dump())

        return super()._default_for_schema(schema)


# ---------------------------------------------------------------------------
# Case Selection & Q&A Execution
# ---------------------------------------------------------------------------


def select_lesson_cases_for_mode(
    cases: dict[str, list[dict[str, Any]]],
    mode: BenchmarkMode,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Return (lesson_records, profile_ids) matching V4.0 Section 12.1 splits."""
    lessons = cases["lessons"]
    if mode == "pilot":
        return [x for x in lessons if x.get("split") == "pilot"], ["A", "B"]
    if mode == "main":
        return [x for x in lessons if x.get("split") == "main"], ["A", "B", "C"]
    if mode == "heldout":
        # The prompts and repair steps were improved on the "main" lessons, so final scores come from the others.
        return [x for x in lessons if x.get("split") in ("pilot", "full_only")], ["A", "B", "C"]
    if mode == "fallback":
        return [x for x in lessons if x.get("in_fallback") is True], ["A", "B", "C"]
    if mode == "full":
        return [x for x in lessons if not x.get("is_review") and x.get("periods", 1) == 1], ["A", "B", "C"]
    if mode == "smoke":
        return [x for x in lessons if x.get("in_smoke") is True], ["B"]
    raise ValueError(f"Mode '{mode}' does not select lesson-plan cases.")


def _backup_before_overwrite(path: Path, reason: str) -> None:
    """Results cost API money: keep a dated copy whenever a run is about to drop some of them."""
    backup = path.with_name(f"{path.stem}.{datetime.now(timezone.utc):%Y%m%dT%H%M%S%f}{path.suffix}")
    backup.write_bytes(path.read_bytes())
    print(f"{reason}; previous results kept in {backup.name}.", file=sys.stderr)


def _answer_case(qa_case: dict[str, Any], lesson_id: str | None) -> ChatAnswer:
    """Ask the production Q&A pipeline, including earlier turns for follow-up questions."""
    history = qa_case.get("conversation_history") or []
    if history:
        return backend_qa.answer_qa_with_history(qa_case["question"], history=history, lesson_id=lesson_id)
    return backend_qa.answer_qa(qa_case["question"], lesson_id=lesson_id, context=None)


def _run_single_qa_case(
    qa_case: dict[str, Any],
    *,
    llm: StructuredLLMClient,
    deps: BaselineDependencies,
    mock_mode: bool,
) -> dict[str, Any]:
    lid = qa_case.get("scoped_lesson_id") or qa_case.get("lesson_id")
    question = qa_case["question"]

    if mock_mode:
        abstain = bool(qa_case.get("expected_abstain", False))
        if abstain:
            mock_ans = ChatAnswer(
                answer="Tài liệu SGK Toán 10 được hỗ trợ chưa đủ căn cứ hoặc câu hỏi nằm ngoài phạm vi.",
                abstained=True,
                citations=[],
                scoped_lesson_id=lid,
            )
        else:
            expected_lids = qa_case.get("expected_source_lesson_ids", [])
            matching_chunks = [c for c in deps.corpus_chunks if c.lesson_id in set(expected_lids)]
            citations = [
                ChatCitation(
                    chunk_id=c.chunk_id,
                    lesson_id=c.lesson_id,
                    printed_page=c.printed_page,
                    quote=c.content_md[:120],
                )
                for c in matching_chunks[:2]
            ]
            mock_ans = ChatAnswer(
                answer=qa_case.get("reference_answer", ""),
                abstained=False,
                citations=citations,
                scoped_lesson_id=lid,
            )

        # Exercise TV1's real backend.qa.answer_qa() with an injected MockLLMClient when available
        override_cm = getattr(backend_qa, "qa_llm_override", None)
        if callable(override_cm):
            try:
                with override_cm(MockLLMClient(queued_responses=[mock_ans])):
                    ans = _answer_case(qa_case, lid)
                return {
                    "case_id": qa_case["case_id"],
                    "qa_type": qa_case["qa_type"],
                    "expected_abstain": abstain,
                    "expected_source_lesson_ids": qa_case.get("expected_source_lesson_ids", []),
                    "answer": ans.model_dump(),
                    "error": None,
                }
            except NotImplementedError:
                pass

        return {
            "case_id": qa_case["case_id"],
            "qa_type": qa_case["qa_type"],
            "expected_abstain": abstain,
            "expected_source_lesson_ids": qa_case.get("expected_source_lesson_ids", []),
            "answer": mock_ans.model_dump(),
            "error": None,
        }

    # Live mode: prefer TV1's real backend.qa.answer_qa() with the active live LLM client
    override_cm = getattr(backend_qa, "qa_llm_override", None)
    try:
        if callable(override_cm):
            with override_cm(llm):
                ans = _answer_case(qa_case, lid)
        else:
            ans = _answer_case(qa_case, lid)
        return {
            "case_id": qa_case["case_id"],
            "qa_type": qa_case["qa_type"],
            "expected_abstain": qa_case.get("expected_abstain", False),
            "expected_source_lesson_ids": qa_case.get("expected_source_lesson_ids", []),
            "answer": ans.model_dump(),
            "error": None,
        }
    except NotImplementedError:
        pass

    # Live LLM fallback when TV1 qa.py is not yet merged
    context_chunks = (
        scoped_rag_retrieve(
            lesson_id=lid,
            profile=ClassroomProfile(
                duration_min=45, class_size=40, support_pct=30, standard_pct=50, extension_pct=20
            ),
            syllabus=deps.syllabus,
            chunks=deps.corpus_chunks,
            deps=deps,
        ).all_chunks()
        if lid
        else deps.corpus_chunks[:8]
    )
    ans = llm.complete(
        system_prompt=(
            "Trả lời câu hỏi SGK Toán 10 KNTT dựa trên ngữ cảnh được cấp. "
            "Nếu câu hỏi vượt khung (Hình học chương III/IV/VII, lớp 11/12) hoặc thiếu nguồn, đặt abstained=true."
        ),
        user_prompt=json.dumps(
            {
                "question": question,
                "scoped_lesson_id": lid,
                "conversation_history": qa_case.get("conversation_history", []),
                "chunks": [c.model_dump() for c in context_chunks],
            },
            ensure_ascii=False,
        ),
        schema=ChatAnswer,
        operation="qa_benchmark",
        prompt_version=DEFAULT_PROMPT_VERSION,
    )
    return {
        "case_id": qa_case["case_id"],
        "qa_type": qa_case["qa_type"],
        "expected_abstain": qa_case.get("expected_abstain", False),
        "expected_source_lesson_ids": qa_case.get("expected_source_lesson_ids", []),
        "answer": ans.model_dump(),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Benchmark Orchestrator & CLI
# ---------------------------------------------------------------------------


class QuotaExhausted(RuntimeError):
    """The provider stopped serving requests; the finished runs are saved and --resume continues from them."""


class _QuotaWatch:
    """Notice an exhausted quota even when a baseline recovers from the failed call.

    B3 and B5 keep their last draft after a failed revision, so without this a run cut short by the daily limit
    would be stored as finished and lower the score of exactly these two methods.
    """

    def __init__(self, client: StructuredLLMClient) -> None:
        self._client = client
        self.exhausted = False

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)

    def complete(self, **kwargs: Any) -> Any:
        try:
            return self._client.complete(**kwargs)
        except LLMError as exc:
            # The client already waited out per-minute limits, so a final 429 means the daily quota is gone.
            self.exhausted = self.exhausted or exc.status_code in (402, 429) or exc.reason == "insufficient_quota"
            raise

    def stop_if_exhausted(self, position: str) -> None:
        if self.exhausted:
            raise QuotaExhausted(
                f"Dừng ở {position}: nhà cung cấp LLM báo hết hạn mức. Lượt này không được lưu, các lượt trước đã lưu. "
                "Khi hạn mức hồi lại, chạy đúng lệnh cũ và thêm --resume."
            )


def _embedding_model_in_use() -> str:
    """Name the embedding model, because it decides which textbook excerpts the methods receive."""
    name = create_default_embedder().model_name
    if name.startswith("deterministic"):
        print(
            f"CẢNH BÁO: đang dùng embedding offline ({name}) vì thiếu EMBEDDING_API_KEY. "
            "Kết quả không so sánh được với các lần đo dùng text-embedding-3-large.",
            file=sys.stderr, flush=True,
        )
    return name


def _build_live_gen_client_from_env() -> tuple[StructuredLLMClient, str]:
    """Use the app's own LLM client, with retry limits suited to an unattended batch."""
    env_file = REPO_ROOT / ".env"
    # A separate key lets the benchmark run without using up the quota of the app that is shown to people.
    settings = LLMSettings.from_env(env_file, prefix="BENCHMARK_LLM") or LLMSettings.from_env(env_file)
    if settings is None:
        raise RuntimeError(
            "LLM_API_KEY and LLM_MODEL must be set in environment or .env when running without --mock."
        )
    file_values = dotenv_values(env_file, interpolate=False) if env_file.is_file() else {}

    def get(name: str, default: str) -> str:
        return str(os.environ.get(name, file_values.get(name)) or default).strip()

    return LLMClient(settings.model_copy(update=patient_limits(get))), settings.model


def run_benchmark_suite(
    *,
    mode: BenchmarkMode,
    output_dir: Path | str,
    mock: bool = True,
    baselines: Sequence[BaselineId] | None = None,
    profiles: Sequence[str] | None = None,
    lessons: Sequence[str] | None = None,
    seeds: Sequence[int] = (42,),
    max_cases: int | None = None,
    with_judge: bool = False,
    export_human_packet_flag: bool = False,
    auto_analyze: bool = False,
    resume: bool = False,
    test_cases_path: Path | str = DEFAULT_TEST_CASES_PATH,
    chunks_path: Path | str = DEFAULT_CHUNKS_PATH,
    syllabus_path: Path | str = DEFAULT_SYLLABUS_PATH,
) -> dict[str, Any]:
    """Execute benchmark runs (and optional blind judging) and write JSON/JSONL artifacts."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    cases = load_test_cases(test_cases_path)
    profiles_by_id: dict[str, ClassroomProfile] = {
        row["profile_id"]: ClassroomProfile.model_validate(row["profile"])
        for row in cases["profiles"]
    }
    chunks, syllabus, used_corpus_fallback = load_corpus_and_syllabus(
        chunks_path=chunks_path,
        syllabus_path=syllabus_path,
        test_cases_path=test_cases_path,
        allow_mock_fallback=True,
    )
    chunks_by_id = {c.chunk_id: c for c in chunks}
    objectives_by_lesson = {lid: entry.objectives for lid, entry in syllabus.items()}
    dataset_hash = compute_dataset_hash(test_cases_path, chunks_path, syllabus_path)

    if mock:
        # Keep --mock strictly in-memory so offline runs never clobber real OpenAI FAISS files on disk.
        def _mock_scoped_retrieve(
            lesson_id: str,
            profile: ClassroomProfile,
            *,
            token_budget: int = 4000,
        ) -> RetrievedContext:
            allowed_ids = resolve_allowed_lessons_fallback(syllabus, lesson_id)
            allowed_set = set(allowed_ids)
            current = [c for c in chunks if c.lesson_id == lesson_id]
            bg = [c for c in chunks if c.lesson_id in allowed_set and c.lesson_id != lesson_id][:5]
            return RetrievedContext(
                lesson_id=lesson_id,
                current_lesson_chunks=current,
                background_chunks=bg,
                allowed_lesson_ids=allowed_ids,
                token_budget=token_budget,
                truncated=False,
                scope_note="In-memory two-tier scoped retrieval (--mock mode).",
            )

        deps = BaselineDependencies(
            corpus_chunks=chunks,
            syllabus=syllabus,
            retrieve_context_fn=_mock_scoped_retrieve,
        )
    else:
        deps = BaselineDependencies(
            corpus_chunks=chunks, syllabus=syllabus, flat_retrieve_fn=hybrid_flat_retrieve
        )

    gen_llm: StructuredLLMClient
    quota: _QuotaWatch | None = None
    gen_model_name: str
    if mock:
        gen_llm = BenchmarkMockLLMClient(
            syllabus=syllabus,
            chunks=chunks,
            profiles_by_id=profiles_by_id,
        )
        gen_model_name = "mock-model"
    else:
        live_client, gen_model_name = _build_live_gen_client_from_env()
        gen_llm = quota = _QuotaWatch(live_client)

    if mode == "judge":
        # Judging may happen on another computer; keep what the generating run recorded.
        previous = out_dir / "manifest.json"
        embedding_model = (
            json.loads(previous.read_text(encoding="utf-8")).get("embedding_model") if previous.is_file() else None
        )
    else:
        embedding_model = None if mock else _embedding_model_in_use()

    judge_llm: StructuredLLMClient | None = None
    judge_model_name = ""
    if with_judge or mode == "judge":
        if mock:
            judge_llm = BenchmarkMockLLMClient(
                syllabus=syllabus,
                chunks=chunks,
                profiles_by_id=profiles_by_id,
            )
            judge_model_name = "mock-judge-model"
        else:
            judge_llm, judge_model_name = build_judge_llm_client_from_env()
            if judge_llm is None:
                raise RuntimeError(
                    "Judge LLM credentials are missing (set JUDGE_LLM_* or LLM_* in .env), or pass --mock."
                )

    artifacts: dict[str, Any] = {"output_dir": str(out_dir)}
    runs: list[BaselineRunResult] = []
    qa_runs: list[dict[str, Any]] = []
    selected_baselines: list[BaselineId] = []
    omitted_baselines: list[BaselineId] = []

    if mode == "qa":
        qa_cases = cases["qa"][:max_cases] if max_cases else cases["qa"]
        qa_path = out_dir / "qa_runs.jsonl"
        # Answers from another model, prompt or dataset must not be mixed into this run.
        qa_config = {
            "model": gen_model_name, "prompt_version": backend_qa.QA_PROMPT_VERSION, "dataset_hash": dataset_hash,
        }
        cached_qa: dict[str, dict[str, Any]] = {}
        wanted_ids = {qc["case_id"] for qc in qa_cases}
        unused = 0
        if qa_path.is_file():
            for line in qa_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                prev_q = json.loads(line)
                if prev_q.get("error"):
                    continue
                if resume and prev_q["case_id"] in wanted_ids and prev_q.get("config") == qa_config:
                    cached_qa[prev_q["case_id"]] = prev_q
                else:
                    unused += 1
        if unused:
            _backup_before_overwrite(qa_path, f"{unused} old answers are not reused by this run")

        def save_qa() -> None:
            done = {r["case_id"] for r in qa_runs}
            rows = [*qa_runs, *(row for cid, row in cached_qa.items() if cid not in done)]
            qa_path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")

        total_qa = len(qa_cases)
        for idx_q, qc in enumerate(qa_cases, start=1):
            cid = qc["case_id"]
            if cid in cached_qa:
                qa_runs.append(cached_qa[cid])
                if not mock:
                    print(f"[QA {idx_q}/{total_qa}] {cid} -> CACHED", file=sys.stderr, flush=True)
                continue
            try:
                qr = _run_single_qa_case(qc, llm=gen_llm, deps=deps, mock_mode=mock)
            except Exception as exc:
                qr = {
                    "case_id": cid,
                    "qa_type": qc["qa_type"],
                    "expected_abstain": bool(qc.get("expected_abstain", False)),
                    "expected_source_lesson_ids": qc.get("expected_source_lesson_ids", []),
                    "answer": ChatAnswer(
                        answer="(Không có câu trả lời vì lỗi gọi API)",
                        abstained=False,
                        citations=[],
                        scoped_lesson_id=qc.get("scoped_lesson_id") or qc.get("lesson_id"),
                    ).model_dump(),
                    "error": str(exc),
                }
            if quota is not None:
                quota.stop_if_exhausted(f"câu hỏi {idx_q}/{total_qa} ({cid})")
            qr["config"] = qa_config
            qa_runs.append(qr)
            save_qa()
            if not mock:
                status_lbl = f"ERR={qr['error']}" if qr.get("error") else f"abstained={qr['answer'].get('abstained')}"
                print(f"[QA {idx_q}/{total_qa}] {cid} -> {status_lbl}", file=sys.stderr, flush=True)

        save_qa()
        artifacts["qa_runs"] = str(qa_path)

        if with_judge and judge_llm is not None:
            qa_by_id = {qc["case_id"]: qc for qc in qa_cases}
            qa_judgments: list[QABlindJudgeRecord] = []
            for idx, qr in enumerate(qa_runs, start=1):
                if qr.get("error"):
                    continue
                ans = ChatAnswer.model_validate(qr["answer"])
                qa_judgments.append(
                    judge_qa_answer(
                        qa_by_id[qr["case_id"]],
                        ans,
                        judge_llm,
                        judge_model=judge_model_name,
                        blind_id=f"QA_{idx:03d}",
                    )
                )
            qj_path = out_dir / "qa_judgments.jsonl"
            qj_path.write_text(
                "\n".join(r.model_dump_json() for r in qa_judgments) + ("\n" if qa_judgments else ""),
                encoding="utf-8",
            )
            artifacts["qa_judgments"] = str(qj_path)

    elif mode == "judge":
        runs_path = out_dir / "runs.jsonl"
        if not runs_path.is_file():
            raise FileNotFoundError(f"Expected existing runs file at {runs_path} for --mode judge.")
        runs = [
            BaselineRunResult.model_validate_json(line)
            for line in runs_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
    else:
        selected_baselines = list(baselines) if baselines else list(MODE_DEFAULT_BASELINES[mode])
        all_baselines: list[BaselineId] = ["B1", "B2", "B3", "B4", "B5"]
        omitted_baselines = [b for b in all_baselines if b not in selected_baselines]

        lesson_rows, profile_ids = select_lesson_cases_for_mode(cases, mode)
        if profiles is not None:
            profile_ids = [pid for pid in profile_ids if pid in profiles]
            if not profile_ids:
                raise ValueError(f"Mode '{mode}' has no profile in {list(profiles)}.")
        if lessons is not None:
            unknown = sorted(set(lessons) - {lrow["lesson_id"] for lrow in lesson_rows})
            if unknown:
                raise ValueError(f"Mode '{mode}' does not include lessons {unknown}.")
            lesson_rows = [lrow for lrow in lesson_rows if lrow["lesson_id"] in lessons]
        scheduled: list[tuple[dict[str, Any], str, BaselineId, int]] = []
        for seed in seeds:
            for lrow in lesson_rows:
                # Use 90-min matching profile for multi-period smoke cases
                active_pids = (
                    [f"{pid}_90" if f"{pid}_90" in profiles_by_id else pid for pid in profile_ids]
                    if lrow.get("periods", 1) == 2
                    else profile_ids
                )
                for pid in active_pids:
                    for b in selected_baselines:
                        scheduled.append((lrow, pid, b, seed))
        if max_cases is not None:
            scheduled = scheduled[:max_cases]

        runs_path = out_dir / "runs.jsonl"
        cached_ok: dict[tuple[str, str, str, int], BaselineRunResult] = {}
        wanted_keys = {(b, lrow["lesson_id"], pid, seed) for lrow, pid, b, seed in scheduled}
        unused = 0
        if runs_path.is_file():
            for line in runs_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                prev = BaselineRunResult.model_validate_json(line)
                if prev.status == "FAILED":
                    continue
                key = (prev.baseline, prev.lesson_id, prev.profile_id, prev.seed)
                # Runs from another model, prompt or dataset must not be mixed into this one.
                same_setup = (prev.model, prev.prompt_version, prev.dataset_hash) == (
                    gen_model_name, DEFAULT_PROMPT_VERSION, dataset_hash,
                )
                if resume and same_setup and key in wanted_keys:
                    cached_ok[key] = prev
                else:
                    unused += 1
        if unused:
            _backup_before_overwrite(runs_path, f"{unused} old runs are not reused by this run")

        def save_runs() -> None:
            # Include cached runs the loop has not reached yet, or an interrupted resume would lose them.
            done = {(r.baseline, r.lesson_id, r.profile_id, r.seed) for r in runs}
            rows = [*runs, *(run for key, run in cached_ok.items() if key not in done)]
            runs_path.write_text("".join(r.model_dump_json() + "\n" for r in rows), encoding="utf-8")

        total_cases = len(scheduled)
        for idx_case, (lrow, pid, b, seed) in enumerate(scheduled, start=1):
            lid = lrow["lesson_id"]
            cache_key = (b, lid, pid, seed)
            if cache_key in cached_ok:
                runs.append(cached_ok[cache_key])
                if not mock:
                    print(
                        f"[{idx_case}/{total_cases}] {b} {lid} {pid} -> CACHED ({cached_ok[cache_key].status})",
                        file=sys.stderr,
                        flush=True,
                    )
                continue
            prof = profiles_by_id[pid]
            # Prefer confirmed objectives from TV1's locked syllabus_index.json (matching backend.graph._syllabus_spec)
            if lid in syllabus and syllabus[lid].objectives:
                objs = _select_active_objectives(syllabus[lid])
            else:
                objs = [SyllabusObjective.model_validate(o) for o in lrow.get("objectives", [])]
            if isinstance(gen_llm, BenchmarkMockLLMClient):
                gen_llm.set_context(lesson_id=lid, profile=prof, baseline=b)
            res = run_baseline(
                b,
                lesson_id=lid,
                profile=prof,
                llm=gen_llm,
                deps=deps,
                profile_id=pid,
                objectives=objs,
                seed=seed,
                prompt_version=DEFAULT_PROMPT_VERSION,
                dataset_hash=dataset_hash,
                model_name=gen_model_name,
            )
            if quota is not None:
                quota.stop_if_exhausted(f"lượt {idx_case}/{total_cases} ({b} {lid} {pid})")
            runs.append(res)
            # Incremental checkpoint flush so completed API calls are never lost on interruption
            save_runs()
            if not mock:
                err_suffix = f" err={res.technical_error}" if res.technical_error else ""
                print(
                    f"[{idx_case}/{total_cases}] {b} {lid} {pid} -> {res.status} "
                    f"({res.total_latency_ms / 1000:.1f}s, {res.token_usage.total_tokens} tok){err_suffix}",
                    file=sys.stderr,
                    flush=True,
                )

        save_runs()
        artifacts["runs"] = str(runs_path)

    if (with_judge or mode == "judge") and runs and judge_llm is not None:
        judgments: list[BlindJudgeRecord]
        judgments, blind_key = judge_runs_blind(
            runs,
            judge_llm,
            judge_model=judge_model_name,
            chunks_by_id=chunks_by_id,
            objectives_by_lesson=objectives_by_lesson,
            seed=seeds[0] if seeds else 42,
        )
        j_path = out_dir / "judgments.jsonl"
        k_path = out_dir / "blind_key.json"
        j_path.write_text(
            "\n".join(j.model_dump_json() for j in judgments) + ("\n" if judgments else ""),
            encoding="utf-8",
        )
        k_path.write_text(json.dumps(blind_key, ensure_ascii=False, indent=2), encoding="utf-8")
        artifacts["judgments"] = str(j_path)
        artifacts["blind_key"] = str(k_path)

    if export_human_packet_flag and runs:
        hp = export_human_blind_packet(
            runs,
            out_dir / "human_packet",
            sample_size=min(20, len(runs)),
            seed=seeds[0] if seeds else 42,
            chunks_by_id=chunks_by_id,
            objectives_by_lesson=objectives_by_lesson,
        )
        artifacts["human_packet"] = {k: str(v) for k, v in hp.items()}

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "mode": mode,
        "mock_mode": mock,
        "used_corpus_fallback": used_corpus_fallback,
        "baselines": selected_baselines,
        "omitted_baselines": omitted_baselines,
        "seeds": list(seeds),
        "model": gen_model_name,
        "judge_model": judge_model_name,
        "embedding_model": embedding_model,
        "prompt_version": DEFAULT_PROMPT_VERSION,
        "dataset_hash": dataset_hash,
        "run_count": len(runs),
        "qa_count": len(qa_runs),
        "pricing_snapshot": DEFAULT_PRICING_SNAPSHOT,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    artifacts["manifest"] = str(manifest_path)

    if auto_analyze and (runs or qa_runs):
        from .analyze_results import analyze_all, render_markdown_report

        runs_loaded = (
            runs
            if runs
            else (
                [
                    BaselineRunResult.model_validate_json(line)
                    for line in (out_dir / "runs.jsonl").read_text(encoding="utf-8").splitlines()
                    if line.strip()
                ]
                if (out_dir / "runs.jsonl").is_file()
                else []
            )
        )
        qa_runs_loaded = (
            qa_runs
            if qa_runs
            else (
                [
                    json.loads(line)
                    for line in (out_dir / "qa_runs.jsonl").read_text(encoding="utf-8").splitlines()
                    if line.strip()
                ]
                if (out_dir / "qa_runs.jsonl").is_file()
                else []
            )
        )
        judgments_loaded = (
            [
                BlindJudgeRecord.model_validate_json(line)
                for line in (out_dir / "judgments.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            if (out_dir / "judgments.jsonl").is_file()
            else []
        )
        qa_judgments_loaded = (
            [
                QABlindJudgeRecord.model_validate_json(line)
                for line in (out_dir / "qa_judgments.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            # Judgments on disk belong to earlier answers unless this Q&A run was judged too.
            if (out_dir / "qa_judgments.jsonl").is_file() and (mode != "qa" or with_judge)
            else []
        )
        expected_obj_ids = {
            lid: [o.id for o in _select_active_objectives(entry)]
            for lid, entry in syllabus.items()
        }
        summary = analyze_all(
            runs_loaded,
            judgments=judgments_loaded,
            qa_runs=qa_runs_loaded,
            qa_judgments=qa_judgments_loaded,
            chunks=chunks,
            expected_objectives_by_lesson=expected_obj_ids,
            pricing_snapshot=DEFAULT_PRICING_SNAPSHOT,
            manifest=manifest,
        )
        sum_json = out_dir / "summary.json"
        sum_md = out_dir / "summary.md"
        sum_json.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        sum_md.write_text(render_markdown_report(summary), encoding="utf-8")
        artifacts["summary_json"] = str(sum_json)
        artifacts["summary_md"] = str(sum_md)

    close_gen = getattr(gen_llm, "close", None)
    if callable(close_gen):
        close_gen()
    close_judge = getattr(judge_llm, "close", None)
    if callable(close_judge):
        close_judge()

    return {"manifest": manifest, "artifacts": artifacts}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run V4.0 Multi-Agent Math 10 Benchmark.")
    parser.add_argument(
        "--mode",
        choices=["smoke", "pilot", "main", "heldout", "fallback", "full", "qa", "judge"],
        default="pilot",
        help="Benchmark execution mode.",
    )
    parser.add_argument("--output-dir", default="outputs/benchmark", help="Directory for output artifacts.")
    parser.add_argument("--mock", action="store_true", help="Run offline using BenchmarkMockLLMClient.")
    parser.add_argument("--baselines", nargs="+", choices=["B1", "B2", "B3", "B4", "B5"], default=None)
    parser.add_argument(
        "--profiles", nargs="+", choices=["A", "B", "C"], default=None,
        help="Only these class profiles, e.g. A first and later A B with --resume when the quota is small.",
    )
    parser.add_argument(
        "--lessons", nargs="+", default=None, metavar="ID",
        help="Only these lessons of the mode, to split one measurement between people. Merge the parts by joining "
        "their runs.jsonl files and running the full command once with --resume.",
    )
    parser.add_argument("--seeds", nargs="+", type=int, default=[42])
    parser.add_argument("--max-cases", type=int, default=None, help="Cap number of scheduled cases.")
    parser.add_argument("--with-judge", action="store_true", help="Run independent blind LLM judge.")
    parser.add_argument("--export-human-packet", action="store_true", help="Export stratified human blind packet.")
    parser.add_argument("--auto-analyze", action="store_true", help="Automatically write summary.json and summary.md.")
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Reuse already-completed non-FAILED runs from existing runs.jsonl in --output-dir.",
    )
    args = parser.parse_args(argv)

    try:
        result = run_benchmark_suite(
            mode=args.mode,
            output_dir=args.output_dir,
            mock=args.mock,
            baselines=args.baselines,
            profiles=args.profiles,
            lessons=args.lessons,
            seeds=args.seeds,
            max_cases=args.max_cases,
            with_judge=args.with_judge,
            export_human_packet_flag=args.export_human_packet,
            auto_analyze=args.auto_analyze,
            resume=args.resume,
        )
    except QuotaExhausted as exc:
        print(exc, file=sys.stderr)
        return 3
    print(json.dumps(result["manifest"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
