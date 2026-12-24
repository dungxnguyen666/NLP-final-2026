"""Unit, API, validator, and exporter tests for Bloom's Taxonomy & Formative Diagnostic Loop."""

from __future__ import annotations

import io
import json
import zipfile

import pymupdf
import pytest
from docx import Document
from fastapi.testclient import TestClient

from backend import api, bloom, diagnostic, exporter, validators
from backend.schemas import (
    BloomAssessmentItem,
    ClassroomProfile,
    CurriculumSpec,
    DiagnosticCalibrationRequest,
    LessonPlan,
    RetrievedContext,
    SyllabusObjective,
    TextbookChunk,
    TierTask,
)
from tests.fixtures.mock_llm_client import FIXTURES_DIR


def _load_fixture_plan() -> LessonPlan:
    return LessonPlan.model_validate_json(
        (FIXTURES_DIR / "mock_lesson_plan.json").read_text(encoding="utf-8")
    )


def _extract_docx_text_and_xml(raw: bytes) -> tuple[str, str]:
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
        raw_xml = zf.read("word/document.xml").decode("utf-8")
    doc = Document(io.BytesIO(raw))
    parts = [p.text for p in doc.paragraphs]
    for tbl in doc.tables:
        for row in tbl.rows:
            for cell in row.cells:
                parts.append(cell.text)
    return "\n".join(parts), raw_xml


def _extract_pdf_text(raw: bytes) -> str:
    with pymupdf.open(stream=raw, filetype="pdf") as pdf:
        return "\n".join(page.get_text("text") for page in pdf)


# ---------------------------------------------------------------------------
# 1. Bloom Normalization, Matrix & Rubric Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("remember", "remember"),
        ("REMEMBER", "remember"),
        ("Nhận biết", "remember"),
        ("Nhớ", "remember"),
        ("Bloom 1", "remember"),
        ("Thông hiểu", "understand"),
        ("Hiểu", "understand"),
        ("understand", "understand"),
        ("Vận dụng", "apply"),
        ("apply", "apply"),
        ("Vận dụng cao", "analyze"),
        ("Vận dụng cao (Bloom 4 · Phân tích)", "analyze"),
        ("Vận dụng (Bloom 3)", "apply"),
        ("Phân tích", "analyze"),
        ("Đánh giá", "evaluate"),
        ("Sáng tạo", "create"),
        ("   ", None),
        (None, None),
    ],
)
def test_normalize_bloom_level_aliases(raw, expected):
    assert bloom.normalize_bloom_level(raw) == expected


def test_tier_task_and_assessment_item_normalize_vietnamese_bloom_labels():
    task = TierTask(
        tier="support",
        bloom_level="Nhận biết",
        task="Câu 1: Xác định hệ số a, b, c.\nCâu 2: Tìm trục đối xứng.",
        answer="Câu 1: a = 1, b = -4, c = 3.\nCâu 2: x = 2.",
    )
    assert task.bloom_level == "remember"

    item = BloomAssessmentItem(
        id="ET1",
        bloom_level="Vận dụng",
        question="Tính tọa độ đỉnh của $y = x^2 - 2x$.",
        options=["A. (1; -1)", "B. (-1; 1)", "C. (1; 0)", "D. (2; 0)"],
        answer="A. Vì $x_I = 1, y_I = -1$.",
    )
    assert item.bloom_level == "apply"


def test_bloom_matrix_and_rubric_are_deterministic_and_aligned():
    plan = _load_fixture_plan().model_copy(
        update={
            "exit_ticket": [
                BloomAssessmentItem(
                    id="ET1",
                    bloom_level="remember",
                    question="Công thức hoành độ đỉnh của parabol là gì?",
                    options=["A. $-b/(2a)$", "B. $b/(2a)$", "C. $-b/a$", "D. $c/a$"],
                    answer="A. Đúng công thức SGK.",
                )
            ]
        }
    )
    matrix = bloom.build_bloom_matrix(plan)
    assert len(matrix) == len(plan.objectives) + 1
    assert any("Exit Ticket" in row["objective"] for row in matrix)

    rubric = bloom.build_bloom_rubric(plan)
    assert len(rubric) == 3
    assert "30%" in rubric[0]["criteria"]
    assert "50%" in rubric[1]["criteria"]
    assert "20%" in rubric[2]["criteria"]


# ---------------------------------------------------------------------------
# 2. Diagnostic Pre-check Generator & Zero-PII Calibration Tests
# ---------------------------------------------------------------------------


def test_diagnostic_quiz_deterministic_and_unknown_lesson():
    quiz = diagnostic.generate_diagnostic_quiz("B16", llm=None)
    assert quiz.lesson_id == "B16"
    assert quiz.source_mode == "deterministic"
    assert len(quiz.questions) == 4
    assert [q.bloom_level for q in quiz.questions] == ["remember", "understand", "understand", "apply"]
    assert all(len(q.options) == 4 for q in quiz.questions)
    assert all(q.source_chunk_ids for q in quiz.questions)

    with pytest.raises(KeyError):
        diagnostic.generate_diagnostic_quiz("UNKNOWN_99", llm=None)


def test_diagnostic_quiz_llm_filters_out_of_scope_citations():
    class FakeDiagnosticLLM:
        def complete(
            self,
            *,
            system_prompt,
            user_prompt,
            schema,
            operation,
            prompt_version,
            dataset_hash=None,
        ):
            return schema(
                questions=[
                    BloomAssessmentItem(
                        id="D1",
                        bloom_level="Nhận biết",
                        question="Hệ số a của $y = 2x^2 - 4x + 1$ là?",
                        options=["A. 2", "B. -4", "C. 1", "D. 0"],
                        answer="A. Hệ số của $x^2$ là 2.",
                        source_chunk_ids=["T2_B17_DEF01"],  # out of scope for B16!
                    ),
                    BloomAssessmentItem(
                        id="D2",
                        bloom_level="Thông hiểu",
                        question="Trục đối xứng của $y = x^2 - 4x + 3$ là?",
                        options=["A. $x = 2$", "B. $x = -2$", "C. $x = 4$", "D. $x = 1$"],
                        answer="A. $x = -(-4)/(2\\cdot 1) = 2$.",
                        source_chunk_ids=[],
                    ),
                    BloomAssessmentItem(
                        id="D3",
                        bloom_level="Vận dụng",
                        question="Tọa độ đỉnh của $y = x^2 - 2x + 3$ là?",
                        options=["A. (1; 2)", "B. (-1; 6)", "C. (2; 3)", "D. (0; 3)"],
                        answer="A. $x_I = 1, y_I = 2$.",
                        source_chunk_ids=["T2_B16_DEF01"],
                    ),
                    BloomAssessmentItem(
                        id="D4",
                        bloom_level="Vận dụng",
                        question="Giá trị nhỏ nhất của $y = x^2 - 2x + 3$ là?",
                        options=["A. 2", "B. 3", "C. 1", "D. 0"],
                        answer="A. Đạt tại $x = 1$.",
                        source_chunk_ids=[],
                    ),
                ]
            )

    quiz = diagnostic.generate_diagnostic_quiz("B16", llm=FakeDiagnosticLLM())
    assert quiz.source_mode == "llm"
    assert len(quiz.questions) == 4
    # Invalid citations are dropped, and no other chunk is presented as the source instead.
    assert [q.source_chunk_ids for q in quiz.questions] == [[], [], ["T2_B16_DEF01"], []]


@pytest.mark.parametrize("counts", [(1, 1, 1), (7, 11, 13), (0, 0, 10), (12, 20, 8), (33, 33, 34)])
def test_calibrate_classroom_profile_always_sums_to_100(counts):
    low, mid, high = counts
    res = diagnostic.calibrate_classroom_profile(
        DiagnosticCalibrationRequest(
            lesson_id="B16",
            low_count=low,
            mid_count=mid,
            high_count=high,
            missed_misconceptions=["Nhầm dấu trừ trong $-b/(2a)$", "  " + "A" * 400],
        )
    )
    assert res.class_size == low + mid + high
    assert res.support_pct + res.standard_pct + res.extension_pct == 100
    assert len(res.learning_gap_text) <= 350


# ---------------------------------------------------------------------------
# 3. API Endpoint Tests
# ---------------------------------------------------------------------------


def test_api_diagnostic_and_calibration_endpoints():
    client = TestClient(api.app)

    res_ok = client.post("/api/lessons/B16/diagnostic")
    assert res_ok.status_code == 200
    body = res_ok.json()
    assert body["lesson_id"] == "B16"
    assert len(body["questions"]) >= 3

    res_404 = client.post("/api/lessons/NO_SUCH_LESSON/diagnostic")
    assert res_404.status_code == 404

    cal_ok = client.post(
        "/api/diagnostic/calibrate",
        json={
            "lesson_id": "B16",
            "low_count": 10,
            "mid_count": 21,
            "high_count": 9,
            "missed_misconceptions": ["Nhầm chiều bề lõm parabol"],
        },
    )
    assert cal_ok.status_code == 200
    cal = cal_ok.json()
    assert cal["class_size"] == 40
    assert cal["support_pct"] + cal["standard_pct"] + cal["extension_pct"] == 100
    assert "Nhầm chiều bề lõm parabol" in cal["learning_gap_text"]

    cal_bad = client.post(
        "/api/diagnostic/calibrate",
        json={"lesson_id": "B16", "low_count": 0, "mid_count": 0, "high_count": 0},
    )
    assert cal_bad.status_code == 422


# ---------------------------------------------------------------------------
# 4. Validator Coverage & Zero-Leakage Export Tests (Bloom + Exit Ticket)
# ---------------------------------------------------------------------------


def test_validators_check_exit_ticket_citations_and_stigmatizing_labels():
    base = _load_fixture_plan()
    bad_plan = base.model_copy(
        update={
            "exit_ticket": [
                BloomAssessmentItem(
                    id="ET1",
                    bloom_level="remember",
                    question="Câu hỏi dành riêng cho học sinh yếu kém?",
                    options=["A. Đúng", "B. Sai"],
                    answer="A. Giải thích mẫu.",
                    source_chunk_ids=["T2_B17_DEF01"],
                )
            ]
        }
    )
    ctx = RetrievedContext(
        lesson_id="B16",
        current_lesson_chunks=[
            TextbookChunk(
                chunk_id="T2_B16_DEF01",
                volume=2,
                chapter="VI",
                lesson_id="B16",
                lesson_order=16,
                block_type="definition",
                printed_page=11,
                content_md="Hàm số bậc hai có dạng y = ax^2 + bx + c.",
            )
        ],
        allowed_lesson_ids=["B16"],
    )
    spec = CurriculumSpec(
        lesson_id="B16",
        title="Hàm số bậc hai",
        duration_min=45,
        buffer_min=5,
        confirmed_objectives=[SyllabusObjective(id="B16_O1", text="Mục tiêu 1", status="confirmed")],
        allowed_chunk_ids=["T2_B16_DEF01"],
    )
    issues = validators.run_validators(bad_plan, spec, ctx)
    codes = {i.code for i in issues}
    assert "CITATION_OUT_OF_SCOPE" in codes
    assert "STIGMATIZING_LABEL" in codes


def test_exports_bloom_matrix_rubric_and_exit_ticket_zero_student_leakage():
    base = _load_fixture_plan()
    secret_et_answer = "SECRET_EXIT_ANSWER_42"
    plan = base.model_copy(
        update={
            "exit_ticket": [
                BloomAssessmentItem(
                    id="ET1",
                    bloom_level="remember",
                    question="Xác định hệ số a của hàm số $y = -2x^2 + 4x + 1$.",
                    options=["A. $a = -2$", "B. $a = 4$", "C. $a = 1$", "D. $a = 2$"],
                    answer=secret_et_answer,
                    source_chunk_ids=["T2_B16_DEF01"],
                ),
                BloomAssessmentItem(
                    id="ET2",
                    bloom_level="understand",
                    question="Trục đối xứng của $y = x^2 - 6x + 5$ là gì?",
                    options=["A. $x = 3$", "B. $x = -3$", "C. $x = 6$", "D. $x = 5$"],
                    answer="SECRET_ET2_AXIS_3",
                    source_chunk_ids=["T2_B16_THM01"],
                ),
            ]
        }
    )

    # Markdown
    t_md = exporter.export_plan(plan, fmt="md", include_answers=True)
    s_md = exporter.export_plan(plan, fmt="md", include_answers=False)
    assert "Ma trận mục tiêu × Thang đo Bloom" in t_md
    assert "Rubric đánh giá nhanh theo 3 mức" in t_md
    assert secret_et_answer in t_md
    assert "ET1" in s_md
    assert secret_et_answer not in s_md
    assert "SECRET_ET2_AXIS_3" not in s_md
    assert "đáp án" not in s_md.lower()
    assert "Rubric đánh giá nhanh" not in s_md

    # DOCX
    t_docx = exporter.export_plan(plan, fmt="docx", include_answers=True)
    s_docx = exporter.export_plan(plan, fmt="docx", include_answers=False)
    t_text, _ = _extract_docx_text_and_xml(t_docx)
    s_text, s_xml = _extract_docx_text_and_xml(s_docx)
    assert "Ma trận mục tiêu × Thang đo Bloom" in t_text
    assert "Rubric đánh giá nhanh" in t_text
    assert secret_et_answer in t_text
    assert "PHIẾU KIỂM TRA NHANH CUỐI GIỜ (EXIT TICKET)" in s_text
    assert secret_et_answer not in s_text and secret_et_answer not in s_xml
    assert "SECRET_ET2_AXIS_3" not in s_text and "SECRET_ET2_AXIS_3" not in s_xml
    assert "đáp án" not in s_text.lower() and "đáp án" not in s_xml.lower()
    assert "ma trận mục tiêu" not in s_text.lower()
    assert "rubric đánh giá" not in s_text.lower()

    # PDF
    t_pdf = exporter.export_plan(plan, fmt="pdf", include_answers=True)
    s_pdf = exporter.export_plan(plan, fmt="pdf", include_answers=False)
    t_pdf_txt = _extract_pdf_text(t_pdf)
    s_pdf_txt = _extract_pdf_text(s_pdf)
    assert "Ma trận mục tiêu" in t_pdf_txt
    assert "Rubric đánh giá nhanh" in t_pdf_txt
    assert secret_et_answer in t_pdf_txt
    assert "EXIT TICKET" in s_pdf_txt
    assert secret_et_answer not in s_pdf_txt
    assert "SECRET_ET2_AXIS_3" not in s_pdf_txt
    assert "đáp án" not in s_pdf_txt.lower()
    assert "ma trận mục tiêu" not in s_pdf_txt.lower()


def test_grounded_offline_plan_has_bloom_multiquestion_tiers_and_exit_ticket():
    profile = ClassroomProfile(
        duration_min=45,
        class_size=40,
        support_pct=30,
        standard_pct=50,
        extension_pct=20,
        equipment="Bảng và máy chiếu",
    )
    plan = api._build_grounded_plan(profile, lesson_id="B16")
    practice = next(a for a in plan.activities if a.id == "practice")
    assert len(practice.tiers) == 3
    for task in practice.tiers:
        assert task.bloom_level is not None
        assert "Câu 1" in task.task and "Câu 2" in task.task
        assert "Câu 1" in task.answer and "Câu 2" in task.answer
    assert len(plan.exit_ticket) == 3
    assert [et.bloom_level for et in plan.exit_ticket] == ["remember", "understand", "apply"]


def test_exporter_strips_latex_big_delimiters_cleanly():
    assert exporter._normalize_latex_expr(r"I\big(-\frac{b}{2a}; -\frac{\Delta}{4a}\big)") == "I(-b/2a; -Δ/4a)"
    assert exporter._normalize_latex_expr(r"\Bigl[0; 10\Bigr]") == "[0; 10]"


def test_draft_lesson_plan_canonicalizes_wrong_llm_volume_source():
    from backend.agents.designer import draft_lesson_plan
    from tests.fixtures.mock_llm_client import MockLLMClient

    profile = ClassroomProfile(
        duration_min=45,
        class_size=30,
        support_pct=30,
        standard_pct=50,
        extension_pct=20,
        equipment="Bảng và máy chiếu",
    )
    chunk_b12 = TextbookChunk(
        chunk_id="T1_B12_DEF01",
        volume=1,
        chapter="V",
        lesson_id="B12",
        lesson_order=12,
        block_type="definition",
        printed_page=73,
        content_md="Số gần đúng và sai số tuyệt đối.",
    )
    ctx = RetrievedContext(
        lesson_id="B12",
        current_lesson_chunks=[chunk_b12],
        allowed_lesson_ids=["B12"],
    )
    spec = CurriculumSpec(
        lesson_id="B12",
        title="Số gần đúng và sai số",
        duration_min=45,
        buffer_min=5,
        confirmed_objectives=[SyllabusObjective(id="B12_O1", text="Hiểu số gần đúng.", status="confirmed")],
        allowed_chunk_ids=["T1_B12_DEF01"],
        time_allocation={"warmup": 5, "theory": 15, "practice": 15, "review": 5},
    )
    hallucinated_plan = _load_fixture_plan().model_copy(
        update={
            "lesson_id": "B12",
            "title": "Số gần đúng và sai số",
            "source": "Toán 10 · Kết nối tri thức với cuộc sống · Tập 2 · Chương V · Bài 12",
            "source_chunk_ids": ["T1_B12_DEF01"],
            "activities": [
                _load_fixture_plan().activities[0].model_copy(
                    update={"source_chunk_ids": ["T1_B12_DEF01"], "objective_ids": ["B12_O1"], "tiers": []}
                )
            ],
            "exit_ticket": [],
        }
    )
    drafted = draft_lesson_plan(spec, ctx, profile, llm=MockLLMClient([hallucinated_plan]))
    assert "Tập 1" in drafted.source
    assert "Chương V" in drafted.source
    assert "Bài 12" in drafted.source
    assert "Tập 2" not in drafted.source


def _quiz_item(number, **changes):
    data = {
        "id": f"D{number}",
        "bloom_level": "apply",
        "question": f"Tính giá trị của $x^2$ khi $x = {number}$.",
        "options": [f"{letter}. {value}" for letter, value in zip("ABCD", (number**2, -1, -2, -3))],
        "answer": f"A. $x^2 = {number**2}$.",
    }
    return BloomAssessmentItem(**{**data, **changes})


class _QuizLLM:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.prompts = []

    def complete(self, *, user_prompt, schema, **_kwargs):
        self.prompts.append(user_prompt)
        return schema(questions=self.answers.pop(0))


# Seen in a live run: the quiz asked students to sort other students into tiers.
GROUPING_QUESTION = {
    "question": "Học sinh tính đúng đỉnh nhưng nhầm chiều mở. Phân nhóm học sinh:",
    "options": ["A. Hỗ trợ", "B. Tiêu chuẩn", "C. Mở rộng", "D. Không xếp lớp"],
}


def test_diagnostic_asks_again_when_a_question_is_not_for_students():
    good = [_quiz_item(n) for n in range(1, 5)]
    llm = _QuizLLM([*good[:3], _quiz_item(4, **GROUPING_QUESTION)], good)
    quiz = diagnostic.generate_diagnostic_quiz("B16", llm=llm)
    assert [q.question for q in quiz.questions] == [q.question for q in good]
    assert "D4" in json.loads(llm.prompts[1])["fix_previous_errors"][0]
    assert "fix_previous_errors" not in llm.prompts[0]


def test_diagnostic_replaces_only_the_question_that_stays_invalid():
    bad = [*[_quiz_item(n) for n in range(1, 4)], _quiz_item(4, **GROUPING_QUESTION)]
    quiz = diagnostic.generate_diagnostic_quiz("B16", llm=_QuizLLM(bad, bad))
    prepared = diagnostic.generate_diagnostic_quiz("B16", llm=None)
    assert [q.question for q in quiz.questions[:3]] == [q.question for q in bad[:3]]
    assert quiz.questions[3].question == prepared.questions[3].question


def test_every_prepared_diagnostic_question_passes_the_same_checks():
    for lesson_id in diagnostic.load_syllabus(diagnostic.DEFAULT_SYLLABUS_PATH):
        for item in diagnostic.generate_diagnostic_quiz(lesson_id, llm=None).questions:
            assert diagnostic._question_problem(item) is None, (lesson_id, item.id)


@pytest.mark.parametrize(
    "changes",
    [
        {"options": ["A. 1", "B. 2", "C. 3"]},
        {"options": ["1", "2", "3", "4"]},
        {"options": ["A. 1", "B. 2", "C. 2", "D. 3"]},
        {"answer": "Vì bình phương luôn không âm."},
    ],
)
def test_diagnostic_rejects_unusable_options_and_answers(changes):
    assert diagnostic._question_problem(_quiz_item(1)) is None
    assert diagnostic._question_problem(_quiz_item(1, **changes)) is not None


def test_activity_phase_is_shown_in_vietnamese():
    from backend.schemas import Activity

    assert Activity(id="a", phase="warmup", title="t", minutes=5).phase == "Khởi động"
    assert Activity(id="a", phase="Warm-up", title="t", minutes=5).phase == "Khởi động"
    assert Activity(id="a", phase="Luyện tập phân hóa", title="t", minutes=5).phase == "Luyện tập phân hóa"
