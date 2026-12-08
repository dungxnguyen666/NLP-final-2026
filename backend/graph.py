"""Workflow orchestration, reviewed version selection (TV2 interface), and B16 demo."""

from __future__ import annotations

from collections.abc import Sequence
from uuid import uuid4

from .schemas import Activity, ClassroomProfile, GraphState, LessonPlan, VersionSnapshot

LESSON_TITLE = "Hàm số bậc hai"
LESSON_SOURCE = "Toán 10 · Kết nối tri thức · Tập 2 · Chương VI · Bài 16"


def run_graph(state: GraphState) -> GraphState:
    """Execute the end-to-end Multi-Agent + Validator + Surgical Patch state machine."""
    raise NotImplementedError("TV2 (feat/agents-graph) implements run_graph.")


def choose_reviewed_version(versions: Sequence[VersionSnapshot]) -> VersionSnapshot:
    """Select the best reviewed snapshot (no hard/critical -> fewest major -> higher quality)."""
    raise NotImplementedError("TV2 (feat/agents-graph) implements choose_reviewed_version.")


def build_demo_plan(profile: ClassroomProfile, *, sample: bool = False) -> LessonPlan:
    """Build the curated B16 demo using the classroom settings."""
    warmup = profile.duration_min // 9
    theory = profile.duration_min * 4 // 15
    practice = profile.duration_min * 4 // 9
    review = profile.duration_min - warmup - theory - practice
    equipment = profile.equipment.strip() or "bảng lớp"
    warmup_notes = f"Dùng {equipment.lower()} để minh họa dạng parabol. Học sinh dự đoán đỉnh và chiều mở."
    if profile.learning_gap.strip():
        warmup_notes += f" Ôn nhanh nội dung lớp còn vướng: {profile.learning_gap.strip()}."

    return LessonPlan(
        id="sample" if sample else uuid4().hex,
        lesson_id="B16",
        title=LESSON_TITLE,
        source=LESSON_SOURCE,
        profile=profile,
        objectives=[
            "Xác định tọa độ đỉnh và trục đối xứng của một parabol.",
            "Nhận biết chiều mở từ dấu của hệ số a và phác họa đồ thị.",
        ],
        activities=[
            Activity(
                id="warmup",
                phase="Khởi động",
                title="Nhận diện parabol",
                minutes=warmup,
                description=warmup_notes,
            ),
            Activity(
                id="theory",
                phase="Hình thành kiến thức",
                title="Khám phá đỉnh và trục đối xứng",
                minutes=theory,
                description=(
                    "So sánh bảng giá trị ở hai phía của đỉnh. Từ dạng y = a(x − h)² + k, "
                    "xác định đỉnh (h, k) và trục x = h."
                ),
            ),
            Activity(
                id="practice",
                phase="Luyện tập phân hóa",
                title="Một đồ thị, ba mức thực hành",
                minutes=practice,
                description=(
                    "Cả lớp làm việc với y = x² − 4x + 3. Phân phối phiếu theo hồ sơ lớp: "
                    f"hỗ trợ {profile.support_pct}%, tiêu chuẩn {profile.standard_pct}%, "
                    f"mở rộng {profile.extension_pct}%."
                ),
            ),
            Activity(
                id="review",
                phase="Vận dụng & củng cố",
                title="Giải thích chiều mở của đồ thị",
                minutes=review,
                description=(
                    f"Mỗi học sinh trong lớp {profile.class_size} em viết một câu giải thích chiều mở dựa vào dấu của a. "
                    "Giáo viên chọn một số câu trả lời để chữa chung."
                ),
            ),
        ],
        worksheet=[
            "Hỗ trợ — Điền bảng giá trị tại x = 0, 1, 2, 3, 4. Dùng giá trị nhỏ nhất để tìm đỉnh.",
            "Tiêu chuẩn — Viết y = x² − 4x + 3 dưới dạng bình phương, tìm đỉnh và trục đối xứng.",
            "Mở rộng — So sánh đỉnh và chiều mở của đồ thị đã cho với đồ thị y = −(x − 2)² − 1.",
        ],
        answer=(
            "Vì y = (x − 2)² − 1 nên đỉnh là (2, −1), trục đối xứng là x = 2 và parabol mở lên. "
            "Đồ thị mở rộng có cùng đỉnh, cùng trục và mở xuống."
        ),
    )
