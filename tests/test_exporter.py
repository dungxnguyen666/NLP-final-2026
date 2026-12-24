"""Strict unit tests for TV4 DOCX and Markdown exporter (zero answer leakage & layout)."""

from __future__ import annotations

import io
import zipfile

import matplotlib
import pymupdf
import pytest
from docx import Document

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from backend import exporter, validators  # noqa: E402
from backend.graph import build_demo_plan  # noqa: E402
from backend.schemas import (  # noqa: E402
    ClassroomProfile,
    CombinatoricsSpec,
    FiniteSetSpec,
    LessonPlan,
    LinearInequalityPointSpec,
    QuadraticVertexSpec,
    RetrievedContext,
    SampleStatsSpec,
    TierTask,
)
from tests.fixtures.export_text import is_hidden, shown  # noqa: E402
from tests.fixtures.mock_llm_client import FIXTURES_DIR  # noqa: E402


def _load_v4_plan() -> LessonPlan:
    return LessonPlan.model_validate_json(
        (FIXTURES_DIR / "mock_lesson_plan.json").read_text(encoding="utf-8")
    )


_W_T_TAG = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t"
_M_T_TAG = "{http://schemas.openxmlformats.org/officeDocument/2006/math}t"


def _paragraph_visible_text(paragraph) -> str:
    """Extract visible text from both Word runs (<w:t>) and OMML equations (<m:t>)."""
    return "".join(
        el.text or ""
        for el in paragraph._p.iter()
        if el.tag in (_W_T_TAG, _M_T_TAG)
    )


def _extract_docx_all_text(raw_docx: bytes) -> tuple[Document, str, str]:
    """Open DOCX bytes and return (Document, visible_text, raw_document_xml)."""
    assert raw_docx.startswith(b"PK\x03\x04"), "DOCX output must be a valid OOXML ZIP archive."
    with zipfile.ZipFile(io.BytesIO(raw_docx), "r") as zf:
        raw_xml = zf.read("word/document.xml").decode("utf-8")
    doc = Document(io.BytesIO(raw_docx))
    parts: list[str] = [_paragraph_visible_text(p) for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                parts.append("\n".join(_paragraph_visible_text(p) for p in cell.paragraphs))
    return doc, "\n".join(parts), raw_xml


def _make_sample_png_bytes() -> bytes:
    fig, ax = plt.subplots(figsize=(3, 2))
    ax.plot([0, 1, 2, 3, 4], [3, 0, -1, 0, 3])
    ax.set_title("y = x^2 - 4x + 3")
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=100)
    plt.close(fig)
    return buf.getvalue()


def test_teacher_docx_contains_full_structure_page_breaks_answers_and_citations():
    plan = _load_v4_plan()
    raw = exporter.export_plan(plan, fmt="docx", include_answers=True)
    assert isinstance(raw, bytes)

    doc, text, raw_xml = _extract_docx_all_text(raw)

    # Cover, profile, objectives, shared core
    assert "KẾ HOẠCH BÀI DẠY: HÀM SỐ BẬC HAI" in text
    assert "40 học sinh" in text
    assert "Hỗ trợ: 30%" in text
    assert shown(plan.objectives[0]) in text
    assert shown(plan.shared_core_task) in text

    # Progress table (4 columns) + teacher/student/product content
    assert any(len(table.columns) == 4 for table in doc.tables)
    assert shown(plan.activities[0].teacher_action) in text
    assert shown(plan.activities[2].student_action) in text
    assert shown(plan.activities[3].expected_product) in text

    # Live Pivot rules
    assert shown(plan.pivot_rules[0]) in text

    # 3 differentiated worksheet pages separated by page breaks
    assert "PHIẾU HỌC TẬP — MỨC A (HỖ TRỢ)" in text
    assert "PHIẾU HỌC TẬP — MỨC B (TIÊU CHUẨN)" in text
    assert "PHIẾU HỌC TẬP — MỨC C (MỞ RỘNG)" in text
    # At least 4 page breaks: 3 worksheets + 1 separate answer key page
    assert raw_xml.count('w:type="page"') >= 4

    # Separate Teacher Answer Key includes plan.answer AND every tier.answer
    assert "ĐÁP ÁN DÀNH CHO GIÁO VIÊN" in text
    assert shown(plan.answer) in text
    practice = next(act for act in plan.activities if act.id == "practice")
    for tier_task in practice.tiers:
        assert shown(tier_task.answer) in text

    # Citations table resolves printed pages from corpus metadata
    assert "Danh mục nguồn trích dẫn SGK" in text
    assert "T2_B16_THM01" in text
    assert "Trang " in text


def test_student_docx_strictly_prevents_any_answer_or_teacher_note_leakage():
    plan = _load_v4_plan()
    raw = exporter.export_plan(plan, fmt="docx", include_answers=False)
    assert isinstance(raw, bytes)

    _, text, raw_xml = _extract_docx_all_text(raw)
    lower_text = text.lower()
    lower_xml = raw_xml.lower()

    # All 3 tiers tasks and hints ARE present with page breaks between worksheets
    assert "PHIẾU HỌC TẬP — MỨC A (HỖ TRỢ)" in text
    assert "PHIẾU HỌC TẬP — MỨC B (TIÊU CHUẨN)" in text
    assert "PHIẾU HỌC TẬP — MỨC C (MỞ RỘNG)" in text
    assert raw_xml.count('w:type="page"') >= 2

    practice = next(act for act in plan.activities if act.id == "practice")
    for tier_task in practice.tiers:
        assert shown(tier_task.task) in text
        for hint in tier_task.hints:
            assert shown(hint) in text
        # STRICT: NO tier answer anywhere in visible text or raw XML
        assert is_hidden(tier_task.answer, text)
        assert is_hidden(tier_task.answer, raw_xml)

    # STRICT: NO overall answer, NO answer headings, NO verification payloads, NO teacher-only sections
    assert is_hidden(plan.answer, text)
    assert is_hidden(plan.answer, raw_xml)
    assert "đáp án" not in lower_text
    assert "đáp án" not in lower_xml
    assert "expected_roots" not in lower_xml
    assert "expected_x" not in lower_xml
    assert "live pivot" not in lower_text
    assert "bảng tiến trình" not in lower_text
    assert plan.pivot_rules[0] not in text


def test_needs_review_and_warnings_appear_in_teacher_docx_and_markdown():
    plan = _load_v4_plan().model_copy(
        update={
            "review_status": "NEEDS_REVIEW",
            "warnings": ["Cần rà soát lại thời lượng hoạt động luyện tập."],
        }
    )

    teacher_md = exporter.export_plan(plan, fmt="md", include_answers=True)
    assert isinstance(teacher_md, str)
    assert "CẦN GIÁO VIÊN RÀ SOÁT" in teacher_md
    assert "Cần rà soát lại thời lượng hoạt động luyện tập." in teacher_md

    raw_docx = exporter.export_plan(plan, fmt="docx", include_answers=True)
    assert isinstance(raw_docx, bytes)
    _, docx_text, _ = _extract_docx_all_text(raw_docx)
    assert "CẦN GIÁO VIÊN RÀ SOÁT" in docx_text
    assert "Cần rà soát lại thời lượng hoạt động luyện tập." in docx_text


def test_markdown_preserves_latex_and_hides_all_tier_answers_in_student_mode():
    plan = _load_v4_plan()
    # Inject LaTeX formula into shared_core_task and check it survives verbatim
    latex_formula = r"$y = x^2 - 4x + 3 = (x - 2)^2 - 1$"
    plan = plan.model_copy(update={"shared_core_task": f"Khảo sát {latex_formula}."})

    teacher_md = exporter.export_plan(plan, fmt="md", include_answers=True)
    student_md = exporter.export_plan(plan, fmt="md", include_answers=False)
    assert isinstance(teacher_md, str) and isinstance(student_md, str)

    assert latex_formula in teacher_md
    assert latex_formula in student_md
    assert "Đáp án dành cho giáo viên" in teacher_md
    assert "Đáp án dành cho giáo viên" not in student_md
    assert is_hidden(plan.answer, student_md)

    practice = next(act for act in plan.activities if act.id == "practice")
    for tier_task in practice.tiers:
        assert tier_task.answer in teacher_md
        assert is_hidden(tier_task.answer, student_md)
        assert tier_task.task in student_md


def test_demo_plan_without_structured_tiers_exports_cleanly_in_both_modes():
    profile = ClassroomProfile(
        duration_min=45,
        class_size=40,
        support_pct=30,
        standard_pct=50,
        extension_pct=20,
        equipment="Bảng và máy chiếu",
    )
    demo = build_demo_plan(profile)

    teacher_raw = exporter.export_plan(demo, fmt="docx", include_answers=True)
    student_raw = exporter.export_plan(demo, fmt="docx", include_answers=False)
    assert isinstance(teacher_raw, bytes) and isinstance(student_raw, bytes)

    _, teacher_text, _ = _extract_docx_all_text(teacher_raw)
    _, student_text, student_xml = _extract_docx_all_text(student_raw)

    assert demo.answer in teacher_text
    assert is_hidden(demo.answer, student_text)
    assert is_hidden(demo.answer, student_xml)
    assert "đáp án" not in student_text.lower()
    assert demo.worksheet[0] in student_text


def test_export_docx_embeds_plot_images_hook():
    plan = _load_v4_plan()
    png_bytes = _make_sample_png_bytes()

    teacher_raw = exporter.export_docx(
        plan,
        include_answers=True,
        plot_images=[("Đồ thị parabol y = x^2 - 4x + 3", png_bytes)],
    )
    doc, text, _ = _extract_docx_all_text(teacher_raw)
    assert len(doc.inline_shapes) == 1
    assert shown("Đồ thị parabol y = x^2 - 4x + 3") in text


def test_build_export_filename_and_format_error_handling():
    plan_t2 = _load_v4_plan().model_copy(update={"lesson_id": "B16", "version": 2})
    plan_t1 = _load_v4_plan().model_copy(update={"lesson_id": "B03", "version": 1, "source": "Toán 10 · Tập 1"})

    assert exporter.build_export_filename(plan_t2, "docx", include_answers=True) == "Toan10_T2_B16_Giao_an_v2.docx"
    assert exporter.build_export_filename(plan_t2, "docx", include_answers=False) == "Toan10_T2_B16_Phieu_hoc_tap_v2.docx"
    assert exporter.build_export_filename(plan_t2, "pdf", include_answers=True) == "Toan10_T2_B16_Giao_an_v2.pdf"
    assert exporter.build_export_filename(plan_t2, "pdf", include_answers=False) == "Toan10_T2_B16_Phieu_hoc_tap_v2.pdf"
    assert exporter.build_export_filename(plan_t1, "md", include_answers=True) == "Toan10_T1_B03_Giao_an_v1.md"

    with pytest.raises(ValueError, match="Unsupported export format"):
        exporter.export_plan(plan_t2, fmt="html", include_answers=True)  # type: ignore[arg-type]


def test_teacher_pdf_renders_vietnamese_structure_plots_and_answers():
    plan = _load_v4_plan()
    raw_pdf = exporter.export_plan(plan, fmt="pdf", include_answers=True)
    assert isinstance(raw_pdf, bytes)
    assert raw_pdf.startswith(b"%PDF-")

    doc = pymupdf.open(stream=raw_pdf, filetype="pdf")
    try:
        assert len(doc) >= 5
        total_images = sum(len(page.get_images()) for page in doc)
        assert total_images == 2
        text = "\n".join(page.get_text() for page in doc)
    finally:
        doc.close()

    norm_text = " ".join(text.split())
    assert "KẾ HOẠCH BÀI DẠY: HÀM SỐ BẬC HAI" in norm_text
    assert "ĐÁP ÁN DÀNH CHO GIÁO VIÊN" in norm_text
    assert shown(" ".join(plan.objectives[0].split())) in norm_text
    assert shown(" ".join(plan.answer.split())) in norm_text
    assert "T2_B16_THM01" in norm_text
    practice = next(act for act in plan.activities if act.id == "practice")
    for tier_task in practice.tiers:
        assert shown(" ".join(tier_task.answer.split())) in norm_text


def test_student_pdf_strictly_prevents_answer_and_plot_leakage():
    plan = _load_v4_plan()
    raw_pdf = exporter.export_plan(plan, fmt="pdf", include_answers=False)
    assert isinstance(raw_pdf, bytes)
    assert raw_pdf.startswith(b"%PDF-")

    doc = pymupdf.open(stream=raw_pdf, filetype="pdf")
    try:
        assert len(doc) >= 3
        assert sum(len(page.get_images()) for page in doc) == 0
        text = "\n".join(page.get_text() for page in doc)
    finally:
        doc.close()

    norm_text = " ".join(text.split())
    lower_text = norm_text.lower()
    assert "PHIẾU HỌC TẬP — MỨC A (HỖ TRỢ)" in norm_text
    assert "PHIẾU HỌC TẬP — MỨC B (TIÊU CHUẨN)" in norm_text
    assert "PHIẾU HỌC TẬP — MỨC C (MỞ RỘNG)" in norm_text
    assert is_hidden(" ".join(plan.answer.split()), norm_text)
    assert "đáp án" not in lower_text
    assert "live pivot" not in lower_text
    practice = next(act for act in plan.activities if act.id == "practice")
    for tier_task in practice.tiers:
        assert shown(" ".join(tier_task.task.split())) in norm_text
        assert is_hidden(" ".join(tier_task.answer.split()), norm_text)


def test_pdf_export_handles_math_angle_brackets_safely():
    plan = _load_v4_plan().model_copy(
        update={
            "shared_core_task": "Xét dấu a < 0 và giải bất phương trình x^2 - 4x + 3 <= 0 với x > 2."
        }
    )
    raw_pdf = exporter.export_plan(plan, fmt="pdf", include_answers=True)
    doc = pymupdf.open(stream=raw_pdf, filetype="pdf")
    try:
        text = "\n".join(page.get_text() for page in doc)
    finally:
        doc.close()

    assert "a < 0" in text
    assert "x > 2" in text
    assert shown("x^2 - 4x + 3 <= 0") in text


def test_teacher_docx_auto_renders_and_deduplicates_plotter_images_while_student_has_zero():
    plan = _load_v4_plan()

    # Teacher DOCX auto-renders 2 unique parabolas (x^2 - 4x + 3 deduplicated, plus -x^2 + 4x - 5)
    teacher_raw = exporter.export_plan(plan, fmt="docx", include_answers=True)
    assert isinstance(teacher_raw, bytes)
    teacher_doc, teacher_text, _ = _extract_docx_all_text(teacher_raw)
    assert len(teacher_doc.inline_shapes) == 2
    assert "Hình vẽ / Đồ thị minh họa" in teacher_text
    assert "Đồ thị hàm số bậc hai (Parabol)" in teacher_text

    # Student DOCX MUST NOT auto-embed solution-annotated plots or leak answers
    student_raw = exporter.export_plan(plan, fmt="docx", include_answers=False)
    assert isinstance(student_raw, bytes)
    student_doc, student_text, student_xml = _extract_docx_all_text(student_raw)
    assert len(student_doc.inline_shapes) == 0
    assert "Hình vẽ / Đồ thị minh họa" not in student_text
    assert is_hidden(plan.answer, student_xml)


def test_render_plan_plot_images_covers_all_4_families_and_skips_non_plottable():
    base = _load_v4_plan()
    practice = next(act for act in base.activities if act.id == "practice")
    synthetic_tiers = [
        TierTask(
            tier="support",
            task="Tìm đỉnh parabol y = x^2 - 2x - 3.",
            answer="I(1; -4)",
            verification=QuadraticVertexSpec(a=1, b=-2, c=-3, expected_x=1, expected_y=-4),
        ),
        TierTask(
            tier="standard",
            task="Tìm giao của A = {1, 2, 3} và B = {2, 3, 4}.",
            answer="{2, 3}",
            verification=FiniteSetSpec(
                operation="intersection",
                set_a=[1, 2, 3],
                set_b=[2, 3, 4],
                expected_set=[2, 3],
            ),
        ),
        TierTask(
            tier="extension",
            task="Tính trung bình và trung vị mẫu 5, 6, 7, 8, 9.",
            answer="Mean=7, Median=7",
            verification=SampleStatsSpec(
                values=[5, 6, 7, 8, 9],
                metric="median",
                expected_value=7,
            ),
        ),
    ]
    extra_act = practice.model_copy(
        update={
            "id": "extra_plots",
            "title": "Biểu diễn miền nghiệm & tổ hợp",
            "tiers": [
                TierTask(
                    tier="support",
                    task="Kiểm tra điểm (1; 1) có thuộc miền nghiệm 2x + y <= 4 không.",
                    answer="Có",
                    verification=LinearInequalityPointSpec(
                        a=2, b=1, c=4, relation="<=", x=1, y=1, expected_in_region=True
                    ),
                ),
                TierTask(
                    tier="standard",
                    task="Tính số chỉnh hợp A_5^2.",
                    answer="20",
                    verification=CombinatoricsSpec(operation="A", n=5, k=2, expected_value=20),
                ),
            ],
        }
    )
    updated_activities = [
        act.model_copy(update={"tiers": synthetic_tiers}) if act.id == "practice" else act
        for act in base.activities
    ] + [extra_act]
    multi_plan = base.model_copy(update={"activities": updated_activities})

    plots = exporter.render_plan_plot_images(multi_plan)
    assert len(plots) == 4
    for caption, png_bytes in plots:
        assert caption
        assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")


def test_export_docx_survives_plotter_failure_gracefully(monkeypatch):
    plan = _load_v4_plan()

    def _boom(_spec):
        raise ValueError("bad params")

    monkeypatch.setattr(exporter, "render_plot", _boom)
    raw = exporter.export_plan(plan, fmt="docx", include_answers=True)
    assert isinstance(raw, bytes)
    doc, text, _ = _extract_docx_all_text(raw)
    assert len(doc.inline_shapes) == 0
    assert "KẾ HOẠCH BÀI DẠY" in text


def test_exporters_delegate_printed_pages_to_validators_map_citation_pages(monkeypatch):
    plan = _load_v4_plan()
    calls: list[tuple[str, int]] = []

    def _spy_map_citation_pages(p: LessonPlan, context: RetrievedContext) -> dict[str, int]:
        calls.append((p.lesson_id, len(context.all_chunks())))
        return {cid: 999 for cid in exporter._collect_source_chunk_ids(p)}

    monkeypatch.setattr(exporter, "map_citation_pages", _spy_map_citation_pages)

    md_teacher = exporter.export_markdown(plan, include_answers=True)
    assert len(calls) == 1
    assert "Trang 999" in md_teacher

    docx_teacher = exporter.export_docx(plan, include_answers=True)
    assert len(calls) == 2
    _, docx_text, _ = _extract_docx_all_text(docx_teacher)
    assert "Trang 999" in docx_text

    pdf_teacher = exporter.export_pdf(plan, include_answers=True)
    assert len(calls) == 3
    pdf_doc = pymupdf.open(stream=pdf_teacher, filetype="pdf")
    try:
        pdf_text = " ".join("\n".join(page.get_text() for page in pdf_doc).split())
    finally:
        pdf_doc.close()
    assert "Trang 999" in pdf_text

    # Student worksheets must not invoke map_citation_pages or leak source page refs
    md_student = exporter.export_markdown(plan, include_answers=False)
    docx_student = exporter.export_docx(plan, include_answers=False)
    pdf_student = exporter.export_pdf(plan, include_answers=False)
    assert len(calls) == 3
    assert "Trang 999" not in md_student
    _, docx_student_text, _ = _extract_docx_all_text(docx_student)
    assert "Trang 999" not in docx_student_text
    pdf_student_doc = pymupdf.open(stream=pdf_student, filetype="pdf")
    try:
        pdf_student_text = " ".join("\n".join(page.get_text() for page in pdf_student_doc).split())
    finally:
        pdf_student_doc.close()
    assert "Trang 999" not in pdf_student_text


def test_exporter_citation_pages_match_validators_on_real_corpus():
    plan = _load_v4_plan()
    lookup = exporter.load_chunk_lookup()
    expected = validators.map_citation_pages(
        plan,
        RetrievedContext(lesson_id=plan.lesson_id, current_lesson_chunks=list(lookup.values())),
    )
    assert expected, "Expected at least one cited chunk with a verified printed_page."

    md_text = exporter.export_plan(plan, fmt="md", include_answers=True)
    assert isinstance(md_text, str)

    docx_bytes = exporter.export_plan(plan, fmt="docx", include_answers=True)
    assert isinstance(docx_bytes, bytes)
    _, docx_text, _ = _extract_docx_all_text(docx_bytes)

    pdf_bytes = exporter.export_plan(plan, fmt="pdf", include_answers=True)
    assert isinstance(pdf_bytes, bytes)
    pdf_doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        pdf_text = " ".join("\n".join(page.get_text() for page in pdf_doc).split())
    finally:
        pdf_doc.close()

    for cid, page in expected.items():
        page_label = f"Trang {page}"
        assert cid in md_text and page_label in md_text
        assert cid in docx_text and page_label in docx_text
        assert cid in pdf_text and page_label in pdf_text


def test_resolve_citation_page_map_handles_empty_lesson_id():
    lookup = exporter.load_chunk_lookup()
    sample_cid, sample_chunk = next(
        (cid, chunk) for cid, chunk in lookup.items() if chunk.printed_page is not None
    )
    plan = _load_v4_plan().model_copy(
        update={
            "lesson_id": "",
            "source_chunk_ids": [sample_cid],
            "activities": [],
        }
    )

    page_map = exporter._resolve_citation_page_map(plan, lookup)
    assert page_map == {sample_cid: sample_chunk.printed_page}

    md_out = exporter.export_plan(plan, fmt="md", include_answers=True)
    assert isinstance(md_out, str)
    assert sample_cid in md_out
    assert f"Trang {sample_chunk.printed_page}" in md_out


def test_week4_smoke_all_22_lessons_export_md_docx_pdf_teacher_and_student():
    """Smoke-test all 22 syllabus entries (16 core + 6 reviews) across MD/DOCX/PDF x Teacher/Student = 132 exports."""
    from fastapi.testclient import TestClient

    from backend.api import app
    from backend.ingest import DEFAULT_SYLLABUS_PATH, load_syllabus

    syllabus = load_syllabus(DEFAULT_SYLLABUS_PATH)
    assert len(syllabus) == 22

    lookup = exporter.load_chunk_lookup()
    base_profile = {
        "class_size": 40,
        "support_pct": 30,
        "standard_pct": 50,
        "extension_pct": 20,
        "equipment": "Bảng và máy chiếu",
        "learning_gap": "Ôn kiến thức trọng tâm trước đó",
    }
    ninety_min_lessons = {"B04", "B16", "B27"}

    export_count = 0
    with TestClient(app) as client:
        app.state.llm_client = None
        for lesson_id, entry in syllabus.items():
            duration = 90 if lesson_id in ninety_min_lessons else 45
            res = client.post(
                "/api/plans",
                json={**base_profile, "duration_min": duration, "lesson_id": lesson_id},
            )
            assert res.status_code == 201, f"Failed creating plan for {lesson_id}: {res.text}"
            plan = LessonPlan.model_validate(res.json())
            assert plan.lesson_id == lesson_id

            expected_vol_prefix = f"Toan10_T{entry.volume}_"
            expected_pages = validators.map_citation_pages(
                plan,
                RetrievedContext(lesson_id=plan.lesson_id, current_lesson_chunks=list(lookup.values())),
            )
            norm_title = " ".join(plan.title.split())
            norm_answer = " ".join((plan.answer or "").split())
            tier_answers = [
                " ".join(task.answer.split())
                for act in plan.activities
                for task in act.tiers
                if task.answer and task.answer.strip()
            ]

            for fmt in ("md", "docx", "pdf"):
                teacher_name = exporter.build_export_filename(plan, fmt, include_answers=True)
                student_name = exporter.build_export_filename(plan, fmt, include_answers=False)
                assert teacher_name.startswith(expected_vol_prefix), (lesson_id, fmt, teacher_name)
                assert student_name.startswith(expected_vol_prefix), (lesson_id, fmt, student_name)

                teacher_out = exporter.export_plan(plan, fmt=fmt, include_answers=True)
                student_out = exporter.export_plan(plan, fmt=fmt, include_answers=False)
                export_count += 2

                if fmt == "md":
                    assert isinstance(teacher_out, str) and isinstance(student_out, str)
                    t_norm = " ".join(teacher_out.split())
                    s_norm = " ".join(student_out.split())
                elif fmt == "docx":
                    assert isinstance(teacher_out, bytes) and isinstance(student_out, bytes)
                    _, t_raw, _ = _extract_docx_all_text(teacher_out)
                    s_doc, s_raw, _ = _extract_docx_all_text(student_out)
                    assert len(s_doc.inline_shapes) == 0, f"Image leaked in student DOCX for {lesson_id}"
                    t_norm = " ".join(t_raw.split())
                    s_norm = " ".join(s_raw.split())
                else:
                    assert isinstance(teacher_out, bytes) and teacher_out.startswith(b"%PDF-")
                    assert isinstance(student_out, bytes) and student_out.startswith(b"%PDF-")
                    t_pdf = pymupdf.open(stream=teacher_out, filetype="pdf")
                    try:
                        t_raw = "\n".join(page.get_text("text", sort=True) for page in t_pdf)
                    finally:
                        t_pdf.close()
                    s_pdf = pymupdf.open(stream=student_out, filetype="pdf")
                    try:
                        assert sum(len(page.get_images()) for page in s_pdf) == 0, (
                            f"Image leaked in student PDF for {lesson_id}"
                        )
                        s_raw = "\n".join(page.get_text("text", sort=True) for page in s_pdf)
                    finally:
                        s_pdf.close()
                    t_norm = " ".join(t_raw.split())
                    s_norm = " ".join(s_raw.split())

                assert norm_title in t_norm, f"Missing title in teacher {fmt} for {lesson_id}"
                if norm_answer:
                    expected_ans = (
                        norm_answer
                        if fmt == "md"
                        else " ".join("".join(v for _, v in exporter._tokenize_rich_math(norm_answer)).split())
                    )
                    if fmt in ("docx", "pdf"):
                        # OMML <m:rad> and KaTeX SVG radicals omit literal "√"/outer parens and may insert U+200B.
                        def _cmp_key(s: str) -> str:
                            return (
                                s.replace("\u200b", "")
                                .replace("√", "")
                                .replace("(", "")
                                .replace(")", "")
                                .replace(" ", "")
                            )

                        assert _cmp_key(expected_ans) in _cmp_key(t_norm), (
                            f"Missing answer in teacher {fmt} for {lesson_id}"
                        )
                        assert _cmp_key(expected_ans) not in _cmp_key(s_norm), (
                            f"Formatted answer leaked in student {fmt} for {lesson_id}"
                        )
                    else:
                        assert expected_ans in t_norm, f"Missing answer in teacher {fmt} for {lesson_id}"
                        assert expected_ans not in s_norm, f"Formatted answer leaked in student {fmt} for {lesson_id}"
                    assert is_hidden(norm_answer, s_norm), f"Answer leaked in student {fmt} for {lesson_id}"
                for cid, page in expected_pages.items():
                    assert cid in t_norm and f"Trang {page}" in t_norm, (
                        f"Citation mismatch ({cid} Trang {page}) in teacher {fmt} for {lesson_id}"
                    )

                s_lower = s_norm.lower()
                assert "đáp án" not in s_lower, f"'đáp án' leaked in student {fmt} for {lesson_id}"
                assert "live pivot" not in s_lower, f"'live pivot' leaked in student {fmt} for {lesson_id}"
                for t_ans in tier_answers:
                    assert t_ans not in s_norm, f"Tier answer leaked in student {fmt} for {lesson_id}"

    assert export_count == 132


def test_week4_pdf_embeds_all_4_plotter_families_for_teacher_only():
    base = _load_v4_plan()
    practice = next(act for act in base.activities if act.id == "practice")
    synthetic_tiers = [
        TierTask(
            tier="support",
            task="Tìm đỉnh parabol y = x^2 - 2x - 3.",
            answer="I(1; -4)",
            verification=QuadraticVertexSpec(a=1, b=-2, c=-3, expected_x=1, expected_y=-4),
        ),
        TierTask(
            tier="standard",
            task="Tìm giao của A = {1, 2, 3} và B = {2, 3, 4}.",
            answer="{2, 3}",
            verification=FiniteSetSpec(
                operation="intersection",
                set_a=[1, 2, 3],
                set_b=[2, 3, 4],
                expected_set=[2, 3],
            ),
        ),
        TierTask(
            tier="extension",
            task="Tính trung vị mẫu 5, 6, 7, 8, 9.",
            answer="Median=7",
            verification=SampleStatsSpec(
                values=[5, 6, 7, 8, 9],
                metric="median",
                expected_value=7,
            ),
        ),
    ]
    extra_act = practice.model_copy(
        update={
            "id": "extra_plots_pdf",
            "title": "Biểu diễn miền nghiệm & tổ hợp",
            "tiers": [
                TierTask(
                    tier="support",
                    task="Kiểm tra điểm (1; 1) có thuộc miền nghiệm 2x + y <= 4 không.",
                    answer="Có",
                    verification=LinearInequalityPointSpec(
                        a=2, b=1, c=4, relation="<=", x=1, y=1, expected_in_region=True
                    ),
                ),
                TierTask(
                    tier="standard",
                    task="Tính số chỉnh hợp A_5^2.",
                    answer="20",
                    verification=CombinatoricsSpec(operation="A", n=5, k=2, expected_value=20),
                ),
            ],
        }
    )
    updated_activities = [
        act.model_copy(update={"tiers": synthetic_tiers}) if act.id == "practice" else act
        for act in base.activities
    ] + [extra_act]
    multi_plan = base.model_copy(update={"activities": updated_activities})

    teacher_pdf = exporter.export_pdf(multi_plan, include_answers=True)
    t_doc = pymupdf.open(stream=teacher_pdf, filetype="pdf")
    try:
        assert sum(len(page.get_images()) for page in t_doc) == 4
    finally:
        t_doc.close()

    student_pdf = exporter.export_pdf(multi_plan, include_answers=False)
    s_doc = pymupdf.open(stream=student_pdf, filetype="pdf")
    try:
        assert sum(len(page.get_images()) for page in s_doc) == 0
    finally:
        s_doc.close()


def test_docx_and_pdf_format_latex_math_cleanly_while_markdown_preserves_raw_latex():
    base = _load_v4_plan()
    math_plan = base.model_copy(
        update={
            "shared_core_task": (
                r"Tính tổ hợp $C_5^3 = \frac{5!}{3!2!} = 10$ và chỉnh hợp \(A_n^k = \frac{n!}{(n-k)!}\). "
                r"Xét $\Delta = b^2 - 4ac \ge 0$ với $\forall x \in \mathbb{R}$. "
                "Dạng ngắn C_5^3 và bất phương trình thường x^2 - 4x + 3 <= 0."
            ),
            "answer": r"Kết quả: $C_5^3 = 10$, $\Delta \ge 0$, $\forall x \in \mathbb{R}$.",
        }
    )

    # 1. Markdown stays raw LaTeX
    md_out = exporter.export_plan(math_plan, fmt="md", include_answers=True)
    assert isinstance(md_out, str)
    assert r"$C_5^3 = \frac{5!}{3!2!} = 10$" in md_out
    assert r"\(A_n^k = \frac{n!}{(n-k)!}\)" in md_out

    # 2. DOCX renders native Word OMML equations + superscript/subscript for bare math
    docx_bytes = exporter.export_plan(math_plan, fmt="docx", include_answers=True)
    assert isinstance(docx_bytes, bytes)
    _, docx_text, docx_xml = _extract_docx_all_text(docx_bytes)
    assert "<m:oMath" in docx_xml
    assert "<m:f>" in docx_xml
    assert 'w:vertAlign w:val="superscript"' in docx_xml
    assert 'w:vertAlign w:val="subscript"' in docx_xml
    for bad in (r"\frac", r"\ge", r"\forall", r"\mathbb", "$"):
        assert bad not in docx_text
    for sym in ("≥", "Δ", "∀", "∈", "ℝ"):
        assert sym in docx_text
    assert shown("x^2 - 4x + 3 <= 0") in docx_text

    # 3. PDF renders real KaTeX math fonts (or clean Unicode fallback) & preserves ASCII inequalities
    pdf_bytes = exporter.export_plan(math_plan, fmt="pdf", include_answers=True)
    assert isinstance(pdf_bytes, bytes)
    pdf_doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        pdf_text = "\n".join(page.get_text() for page in pdf_doc)
        has_katex_fonts = any(
            "KaTeX" in f[3] for page in pdf_doc for f in page.get_fonts()
        )
    finally:
        pdf_doc.close()
    for bad in (r"\frac", r"\ge", r"\forall", r"\mathbb", "$"):
        assert bad not in pdf_text
    for sym in ("≥", "Δ", "∀", "∈"):
        assert sym in pdf_text
    if has_katex_fonts:
        assert "R" in pdf_text
    else:
        assert "ℝ" in pdf_text
    assert shown("x^2 - 4x + 3 <= 0") in pdf_text


def test_exporter_moet_5512_layout_summarizes_warnings_and_cleans_meta_answer():
    base = _load_v4_plan()
    noisy_warnings = [
        "Giáo án chưa qua đầy đủ kiểm định và cần giáo viên rà soát.",
        *[
            f"MATH_VERIFICATION_UNSUPPORTED: Nhiệm vụ tầng 'support' của hoạt động 'A{i}' không có cấu trúc verification được hỗ trợ; bổ sung MathVerificationSpec."
            for i in range(1, 7)
        ],
        "MATH_VERIFICATION_FAILED: Đỉnh của y = -3x^2 + 12x - 5 là (2; 7); đáp án khai báo (2; -1). Cập nhật đáp án và verification theo kết quả tính chính xác: {'x': '2', 'y': '7'}.",
        "WORKFLOW_PATCH: Không hoàn tất được bước PATCH.",
    ]
    plan = base.model_copy(
        update={
            "source": "T2_B16",
            "title": "Hàm số\u0301 bậc hai",
            "review_status": "NEEDS_REVIEW",
            "warnings": noisy_warnings,
            "answer": "Các đáp án chi tiết được ghi trong trường answer của từng tier trong các activity.",
        }
    )

    docx_bytes = exporter.export_plan(plan, fmt="docx", include_answers=True)
    _, docx_text, _ = _extract_docx_all_text(docx_bytes)
    pdf_bytes = exporter.export_plan(plan, fmt="pdf", include_answers=True)
    pdf_doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        pdf_text = " ".join("\n".join(page.get_text() for page in pdf_doc).split())
    finally:
        pdf_doc.close()

    for txt in (docx_text, pdf_text):
        assert "I. MỤC TIÊU" in txt
        assert "II. THIẾT BỊ DẠY HỌC" in txt
        assert "III. TIẾN TRÌNH DẠY HỌC" in txt
        assert "Kết nối tri thức" in txt
        assert "Có 6 nhiệm vụ mở/thực tế chưa thuộc dạng kiểm chứng tự động SymPy" in txt
        assert shown("Phát hiện phép tính sai lệch so với SymPy: Đỉnh của y = -3x^2 + 12x - 5 là (2; 7); đáp án khai báo (2; -1).") in txt
        assert "MathVerificationSpec" not in txt
        assert "WORKFLOW_PATCH" not in txt
        assert "trường answer" not in txt
        assert "T2_B16_THM01" in txt

    student_docx = exporter.export_plan(plan, fmt="docx", include_answers=False)
    _, s_docx_text, _ = _extract_docx_all_text(student_docx)
    student_pdf = exporter.export_plan(plan, fmt="pdf", include_answers=False)
    s_pdf_doc = pymupdf.open(stream=student_pdf, filetype="pdf")
    try:
        s_pdf_text = " ".join("\n".join(page.get_text() for page in s_pdf_doc).split())
    finally:
        s_pdf_doc.close()
    for stxt in (s_docx_text, s_pdf_text):
        assert "I. MỤC TIÊU" not in stxt
        assert "TIẾN TRÌNH DẠY HỌC" not in stxt
        assert "đáp án" not in stxt.lower()


def test_unwrapped_math_is_typeset_instead_of_showing_latex_code():
    segments = exporter._tokenize_rich_math(r"Phủ định: \exists x \in \mathbb{Z}, \neg(x^2 > 0), (x-2)^{10}, 2^n")
    text = "".join(content for _, content in segments)
    assert "∃ x ∈ ℤ, ¬(x" in text and "\\" not in text and "^" not in text
    assert [content for kind, content in segments if kind == "sup"] == ["2", "10", "n"]


def test_dropped_backslash_latex_commands_render_cleanly_in_exports():
    raw = r"Giải $sqrt{2x^2-5x-9}=x-1$ và $sqrt[3]{8}=2$, $frac{1}{2}$."
    segments = exporter._tokenize_rich_math(raw)
    text = "".join(content for _, content in segments)
    assert "√(2x" in text
    assert "∛8=2" in text
    assert "1/2" in text
    assert "sqrt" not in text
    assert "frac" not in text
    assert "$" not in text


def test_docx_omml_renders_fractions_radicals_display_math_and_falls_back_safely():
    base = _load_v4_plan()
    practice = next(act for act in base.activities if act.id == "practice")
    secret_latex_ans = "SECRETOMML42"
    math_plan = base.model_copy(
        update={
            "shared_core_task": (
                r"Tính $\frac{1}{2} + \dfrac{3}{4}$, $C_5^3$, "
                r"$\sqrt{2x^2-5x-9} = x-1$, $\sqrt[3]{8}=2$, "
                r"$\begin{cases} x+y \le 4 \\ x \ge 0 \end{cases}$, "
                r"$sqrt{x+1}$ và $frac{1}{2}$."
                "\n"
                r"$$\Delta = b^2 - 4ac$$"
                "\n"
                r"Biểu thức lỗi: $\frac{1$."
            ),
            "answer": f"Kết quả: ${secret_latex_ans}$ và $\\frac{{1}}{{2}}$.",
            "activities": [
                act.model_copy(
                    update={
                        "tiers": [
                            t.model_copy(update={"answer": f"${secret_latex_ans}T{idx}$"})
                            for idx, t in enumerate(act.tiers)
                        ]
                    }
                )
                if act.id == "practice"
                else act
                for act in base.activities
            ],
        }
    )

    teacher_docx = exporter.export_plan(math_plan, fmt="docx", include_answers=True)
    assert isinstance(teacher_docx, bytes)
    _, t_text, t_xml = _extract_docx_all_text(teacher_docx)
    assert "<m:oMath" in t_xml
    assert "<m:oMathPara" in t_xml
    assert "<m:f>" in t_xml
    assert "<m:rad>" in t_xml
    assert "Δ" in t_text
    assert secret_latex_ans in t_text

    # Student DOCX MUST NOT leak answers inside <w:t> OR <m:t> OMML nodes
    student_docx = exporter.export_plan(math_plan, fmt="docx", include_answers=False)
    assert isinstance(student_docx, bytes)
    _, s_text, s_xml = _extract_docx_all_text(student_docx)
    assert "<m:oMath" in s_xml
    assert secret_latex_ans not in s_text
    assert secret_latex_ans not in s_xml
    assert is_hidden(f"${secret_latex_ans}$", s_text, s_xml)


def test_pdf_katex_rendering_and_pymupdf_fallback(monkeypatch):
    from backend import pdf_renderer

    base = _load_v4_plan()
    math_plan = base.model_copy(
        update={
            "shared_core_task": (
                r"Tính $C_5^3 = \frac{5!}{3!2!} = 10$, "
                r"$\sqrt{2x^2 - 5x - 9} = x - 1$, "
                r"$\Delta = b^2 - 4ac \ge 0$, $\forall x \in \mathbb{R}$."
            ),
            "answer": r"SECRET_KATEX_ANS: $\frac{5!}{3!2!} = 10$, $\Delta \ge 0$.",
        }
    )

    # 1. Offline KaTeX via headless Chromium (when available on this machine)
    if pdf_renderer.is_chromium_katex_available():
        teacher_pdf = exporter.export_pdf(math_plan, include_answers=True)
        assert teacher_pdf.startswith(b"%PDF-")
        t_doc = pymupdf.open(stream=teacher_pdf, filetype="pdf")
        try:
            assert sum(len(page.get_images()) for page in t_doc) == 2
            t_fonts = [f[3] for page in t_doc for f in page.get_fonts()]
            assert any("KaTeX" in name for name in t_fonts), f"Expected KaTeX font, got {t_fonts}"
            t_text = "\n".join(page.get_text() for page in t_doc)
        finally:
            t_doc.close()
        for bad in (r"\frac", r"\sqrt", r"\ge", r"\forall", r"\mathbb", "$"):
            assert bad not in t_text
        assert "SECRET_KATEX_ANS" in t_text

        student_pdf = exporter.export_pdf(math_plan, include_answers=False)
        assert student_pdf.startswith(b"%PDF-")
        s_doc = pymupdf.open(stream=student_pdf, filetype="pdf")
        try:
            assert sum(len(page.get_images()) for page in s_doc) == 0
            s_text = "\n".join(page.get_text() for page in s_doc)
        finally:
            s_doc.close()
        assert "SECRET_KATEX_ANS" not in s_text

    # 2. Automatic fallback to PyMuPDF Story when no Chromium binary is available
    monkeypatch.setattr(pdf_renderer, "find_chromium_executable", lambda: None)
    fb_teacher = exporter.export_pdf(math_plan, include_answers=True)
    assert fb_teacher.startswith(b"%PDF-")
    fb_t_doc = pymupdf.open(stream=fb_teacher, filetype="pdf")
    try:
        assert sum(len(page.get_images()) for page in fb_t_doc) == 2
        fb_t_text = "\n".join(page.get_text() for page in fb_t_doc)
    finally:
        fb_t_doc.close()
    for sym in ("≥", "Δ", "∀", "∈", "ℝ"):
        assert sym in fb_t_text
    assert "SECRET_KATEX_ANS" in fb_t_text

    fb_student = exporter.export_pdf(math_plan, include_answers=False)
    assert fb_student.startswith(b"%PDF-")
    fb_s_doc = pymupdf.open(stream=fb_student, filetype="pdf")
    try:
        assert sum(len(page.get_images()) for page in fb_s_doc) == 0
        fb_s_text = "\n".join(page.get_text() for page in fb_s_doc)
    finally:
        fb_s_doc.close()
    assert "SECRET_KATEX_ANS" not in fb_s_text


def test_bare_paren_sqrt_compiles_to_omml_and_katex_without_raw_sqrt(monkeypatch):
    from backend import pdf_renderer

    base = _load_v4_plan()
    b18_plan = base.model_copy(
        update={
            "lesson_id": "B18",
            "version": 3,
            "title": "Phương trình quy về phương trình bậc hai",
            "objectives": [
                "Giải được phương trình chứa căn thức dạng sqrt(ax^2 + bx + c) = sqrt(dx^2 + ex + f) và sqrt(ax^2 + bx + c) = dx + e.",
                "Kiểm tra điều kiện với dạng sqrt(f(x)) = g(x).",
            ],
        }
    )

    # 1. DOCX compiles bare sqrt(...) into native Word OMML <m:rad>
    docx_bytes = exporter.export_docx(b18_plan, include_answers=True)
    _, docx_text, docx_xml = _extract_docx_all_text(docx_bytes)
    assert "<m:rad>" in docx_xml
    assert "sqrt" not in docx_text.lower()

    # 2. KaTeX PDF HTML contains proper filename <title> and compiled PDF has 0 literal "sqrt"
    if pdf_renderer.is_chromium_katex_available():
        katex_dir = pdf_renderer.find_katex_dist_dir()
        katex_html = exporter._build_pdf_html(
            b18_plan,
            include_answers=True,
            lookup=exporter.load_chunk_lookup(),
            plot_entries=[],
            use_katex=True,
            katex_dist_dir=katex_dir,
        )
        assert "<title>Toan10_T2_B18_Giao_an_v3.pdf</title>" in katex_html

        pdf_bytes = exporter.export_pdf(b18_plan, include_answers=True)
        with pymupdf.open(stream=pdf_bytes, filetype="pdf") as pdf_doc:
            pdf_fonts = [f[3] for page in pdf_doc for f in page.get_fonts()]
            pdf_text = "\n".join(page.get_text() for page in pdf_doc)
        assert any("KaTeX" in name for name in pdf_fonts)
        assert "sqrt" not in pdf_text.lower()

    # 3. PyMuPDF fallback converts bare sqrt(...) to √(...) with 0 literal "sqrt"
    monkeypatch.setattr(pdf_renderer, "find_chromium_executable", lambda: None)
    fb_pdf = exporter.export_pdf(b18_plan, include_answers=True)
    with pymupdf.open(stream=fb_pdf, filetype="pdf") as fb_doc:
        fb_text = "\n".join(page.get_text() for page in fb_doc)
    assert "sqrt" not in fb_text.lower()
    assert "√(" in fb_text
