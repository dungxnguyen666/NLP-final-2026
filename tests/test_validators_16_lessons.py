"""16-lesson KNTT Toan 10 math verification, consistency, plotter, and validator benchmark (TV3 Week 3)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from backend.exporter import render_plan_plot_images
from backend.math_verifier import check_tier_spec_consistency, verify_math, verify_plan_math
from backend.plotter import render_plot
from backend.schemas import (
    Activity,
    BinomialTermSpec,
    ClassicalProbabilitySpec,
    ClassroomProfile,
    CombinatoricsSpec,
    CurriculumSpec,
    FiniteSetSpec,
    LessonPlan,
    LinearInequalityPointSpec,
    MathVerificationSpec,
    NumericExpressionSpec,
    QuadraticRootsSpec,
    QuadraticVertexSpec,
    RetrievedContext,
    SampleStatsSpec,
    SyllabusObjective,
    TextbookChunk,
    TierName,
    TierTask,
)
from backend.validators import map_citation_pages, run_validators_with_math

REPO_ROOT = Path(__file__).resolve().parents[1]
CHUNKS_PATH = REPO_ROOT / "data" / "chunks.jsonl"
SYLLABUS_PATH = REPO_ROOT / "data" / "syllabus_index.json"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"

CORE_16_LESSONS: tuple[str, ...] = (
    "B01",
    "B02",
    "B03",
    "B04",
    "B12",
    "B13",
    "B14",
    "B15",
    "B16",
    "B17",
    "B18",
    "B23",
    "B24",
    "B25",
    "B26",
    "B27",
)

ALL_9_PROBLEM_TYPES: frozenset[str] = frozenset(
    {
        "quadratic_vertex",
        "quadratic_roots",
        "combinatorics",
        "numeric_expression",
        "finite_set",
        "binomial_term",
        "sample_stats",
        "classical_probability",
        "linear_inequality_point",
    }
)


@dataclass(frozen=True)
class LessonMathCase:
    case_id: str
    lesson_id: str
    source_chunk_id: str
    tier: TierName
    task_text: str
    answer_text: str
    verification: MathVerificationSpec | None
    expected_status: str  # "PASS" | "FAIL" | "UNSUPPORTED"
    expect_plot: bool


BENCHMARK_CASES: tuple[LessonMathCase, ...] = (
    # =========================================================================
    # B01 — Mệnh đề (4 tasks: 0 supported, 4 UNSUPPORTED)
    # =========================================================================
    LessonMathCase(
        case_id="B01-01",
        lesson_id="B01",
        source_chunk_id="T1_B01_ACT01",
        tier="support",
        task_text=(
            "Phân loại 4 câu sau thành mệnh đề đúng, mệnh đề sai, mệnh đề chứa biến "
            "và câu không phải mệnh đề: (1) 5 là số nguyên tố; (2) n chia hết cho 2; "
            "(3) Hôm nay trời có mưa không?; (4) 2 + 3 = 6."
        ),
        answer_text="(1) Mệnh đề đúng; (2) Mệnh đề chứa biến; (3) Không phải mệnh đề; (4) Mệnh đề sai.",
        verification=None,
        expected_status="UNSUPPORTED",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B01-02",
        lesson_id="B01",
        source_chunk_id="T1_B01_EX01",
        tier="standard",
        task_text=(
            "Cho P: 'Tứ giác ABCD là hình thoi' và Q: 'Tứ giác ABCD có hai đường chéo vuông góc'. "
            "Phát biểu mệnh đề đảo Q => P và xét xem P, Q có tương đương hay không."
        ),
        answer_text=(
            "Mệnh đề đảo Q => P: 'Nếu tứ giác ABCD có hai đường chéo vuông góc thì ABCD là hình thoi' (sai), "
            "nên P và Q không tương đương."
        ),
        verification=None,
        expected_status="UNSUPPORTED",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B01-03",
        lesson_id="B01",
        source_chunk_id="T1_B01_EX02",
        tier="standard",
        task_text=r"Xét tính đúng sai và lập mệnh đề phủ định của $M$: '$\forall x \in \mathbb{R}, x^2 + 1 > 0$'.",
        answer_text=r"Mệnh đề $M$ đúng; phủ định $\overline{M}$: '$\exists x \in \mathbb{R}, x^2 + 1 \le 0$' (sai).",
        verification=None,
        expected_status="UNSUPPORTED",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B01-04",
        lesson_id="B01",
        source_chunk_id="T1_B01_EXR01",
        tier="extension",
        task_text=(
            r"Dùng kí hiệu $\forall$ hoặc $\exists$ để viết mệnh đề 'Có một số tự nhiên $n$ sao cho $n^2 = 5$', "
            "lập mệnh đề phủ định và xét tính đúng sai."
        ),
        answer_text=r"$\exists n \in \mathbb{N}, n^2 = 5$ (sai); phủ định: $\forall n \in \mathbb{N}, n^2 \ne 5$ (đúng).",
        verification=None,
        expected_status="UNSUPPORTED",
        expect_plot=False,
    ),
    # =========================================================================
    # B02 — Tập hợp và các phép toán trên tập hợp (5 tasks: 3 PASS, 1 FAIL, 1 UNSUPPORTED)
    # =========================================================================
    LessonMathCase(
        case_id="B02-01",
        lesson_id="B02",
        source_chunk_id="T1_B02_EX01",
        tier="support",
        task_text=r"Cho hai tập hợp hữu hạn $A = \{1; 2; 3; 5\}$ và $B = \{2; 4; 5; 7\}$. Tìm tập giao $A \cap B$.",
        answer_text=r"$A \cap B = \{2; 5\}$.",
        verification=FiniteSetSpec(
            set_a=[1, 2, 3, 5],
            set_b=[2, 4, 5, 7],
            operation="intersection",
            expected_set=[2, 5],
        ),
        expected_status="PASS",
        expect_plot=True,
    ),
    LessonMathCase(
        case_id="B02-02",
        lesson_id="B02",
        source_chunk_id="T1_B02_EX01",
        tier="standard",
        task_text=r"Cho $A = \{1; 2; 3; 5\}$ và $B = \{2; 4; 5; 7\}$. Tìm tập hợp $A \cup B$.",
        answer_text=r"$A \cup B = \{1; 2; 3; 4; 5; 7\}$.",
        verification=FiniteSetSpec(
            set_a=[1, 2, 3, 5],
            set_b=[2, 4, 5, 7],
            operation="union",
            expected_set=[1, 2, 3, 4, 5, 7],
        ),
        expected_status="PASS",
        expect_plot=True,
    ),
    LessonMathCase(
        case_id="B02-03",
        lesson_id="B02",
        source_chunk_id="T1_B02_EX02",
        tier="standard",
        task_text=(
            "Lớp 10A có 25 học sinh tham gia CLB Toán, 18 học sinh tham gia CLB Tin học và 8 em tham gia cả hai. "
            "Áp dụng công thức $n(A \\cup B) = 25 + 18 - 8$ tính số học sinh tham gia ít nhất một CLB."
        ),
        answer_text="Số học sinh tham gia ít nhất một CLB là $25 + 18 - 8 = 35$ học sinh.",
        verification=NumericExpressionSpec(expression="25 + 18 - 8", expected_value=35),
        expected_status="PASS",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B02-04",
        lesson_id="B02",
        source_chunk_id="T1_B02_EX01",
        tier="extension",
        task_text=r"Cho $A = \{1; 2; 3; 5\}$ và $B = \{2; 4; 5; 7\}$. Tìm tập hiệu $A \setminus B$.",
        answer_text=r"Đáp án bẫy sai: $A \setminus B = \{1; 2; 3\}$.",
        verification=FiniteSetSpec(
            set_a=[1, 2, 3, 5],
            set_b=[2, 4, 5, 7],
            operation="difference",
            expected_set=[1, 2, 3],
        ),
        expected_status="FAIL",
        expect_plot=True,
    ),
    LessonMathCase(
        case_id="B02-05",
        lesson_id="B02",
        source_chunk_id="T1_B02_EXR01",
        tier="extension",
        task_text=(
            r"Cho hai tập con liên tục của $\mathbb{R}$: $A = (-2; 3]$ và $B = [1; 5)$. "
            r"Tìm $A \cap B$, $A \cup B$, $A \setminus B$ và phần bù $C_{\mathbb{R}}(A \cup B)$ trên trục số."
        ),
        answer_text=r"$A \cap B = [1; 3]$, $A \cup B = (-2; 5)$, $A \setminus B = (-2; 1)$, $C_{\mathbb{R}}(A \cup B) = (-\infty; -2] \cup [5; +\infty)$.",
        verification=None,
        expected_status="UNSUPPORTED",
        expect_plot=False,
    ),
    # =========================================================================
    # B03 — Bất phương trình bậc nhất hai ẩn (4 tasks: 2 PASS, 1 FAIL, 1 UNSUPPORTED)
    # =========================================================================
    LessonMathCase(
        case_id="B03-01",
        lesson_id="B03",
        source_chunk_id="T1_B03_EX01",
        tier="support",
        task_text="Kiểm tra điểm $M(3; 4)$ có thuộc miền nghiệm của bất phương trình $x + 2y > 5$ hay không.",
        answer_text="Vì $3 + 2 \\cdot 4 = 11 > 5$ nên điểm $M(3; 4)$ thuộc miền nghiệm của bất phương trình.",
        verification=LinearInequalityPointSpec(
            a=1,
            b=2,
            c=5,
            relation=">",
            x=3,
            y=4,
            expected_in_region=True,
        ),
        expected_status="PASS",
        expect_plot=True,
    ),
    LessonMathCase(
        case_id="B03-02",
        lesson_id="B03",
        source_chunk_id="T1_B03_EX02",
        tier="standard",
        task_text="Kiểm tra điểm $M(0; 1)$ có thuộc miền nghiệm của bất phương trình $5x - 7y \\le 0$ hay không.",
        answer_text="Thay $M(0; 1)$ được $5 \\cdot 0 - 7 \\cdot 1 = -7 \\le 0$, nên điểm thuộc miền nghiệm.",
        verification=LinearInequalityPointSpec(
            a=5,
            b=-7,
            c=0,
            relation="<=",
            x=0,
            y=1,
            expected_in_region=True,
        ),
        expected_status="PASS",
        expect_plot=True,
    ),
    LessonMathCase(
        case_id="B03-03",
        lesson_id="B03",
        source_chunk_id="T1_B03_EX01",
        tier="standard",
        task_text="Kiểm tra điểm $M(0; -1)$ có thuộc miền nghiệm của bất phương trình $x + 2y > 5$ hay không.",
        answer_text="Đáp án bẫy sai: Điểm $M(0; -1)$ thuộc miền nghiệm.",
        verification=LinearInequalityPointSpec(
            a=1,
            b=2,
            c=5,
            relation=">",
            x=0,
            y=-1,
            expected_in_region=True,
        ),
        expected_status="FAIL",
        expect_plot=True,
    ),
    LessonMathCase(
        case_id="B03-04",
        lesson_id="B03",
        source_chunk_id="T1_B03_EXR01",
        tier="extension",
        task_text=(
            "Ông An thuê ô tô 1 tuần: ngày thường phí cố định 900 nghìn/ngày và 8 nghìn/km; cuối tuần "
            "1500 nghìn/ngày và 10 nghìn/km. Lập bất phương trình tổng chi phí không quá 14 triệu đồng theo x, y."
        ),
        answer_text="Tổng phí cố định là $5\\cdot 900 + 2\\cdot 1500 = 7500$ nghìn; bất phương trình $8x + 10y \\le 6500$ với $x, y \\ge 0$.",
        verification=None,
        expected_status="UNSUPPORTED",
        expect_plot=False,
    ),
    # =========================================================================
    # B04 — Hệ bất phương trình bậc nhất hai ẩn (5 tasks: 2 PASS, 1 FAIL, 2 UNSUPPORTED)
    # =========================================================================
    LessonMathCase(
        case_id="B04-01",
        lesson_id="B04",
        source_chunk_id="T1_B04_EX01",
        tier="support",
        task_text="Trong bài toán cửa hàng điện lạnh, kiểm tra điểm $B(20; 80)$ có thỏa mãn ràng buộc vốn $2x + y \\le 120$ hay không.",
        answer_text="Vì $2 \\cdot 20 + 80 = 120 \\le 120$ nên điểm $B(20; 80)$ thuộc miền nghiệm (nằm trên đường bờ).",
        verification=LinearInequalityPointSpec(
            a=2,
            b=1,
            c=120,
            relation="<=",
            x=20,
            y=80,
            expected_in_region=True,
        ),
        expected_status="PASS",
        expect_plot=True,
    ),
    LessonMathCase(
        case_id="B04-02",
        lesson_id="B04",
        source_chunk_id="T1_B04_EX01",
        tier="standard",
        task_text="Tính giá trị hàm lợi nhuận $F(x; y) = 3,5x + 2y$ tại đỉnh $B(20; 80)$: $3,5 \\cdot 20 + 2 \\cdot 80$.",
        answer_text="Tại đỉnh $B(20; 80)$, $F(20; 80) = 3,5 \\cdot 20 + 2 \\cdot 80 = 230$ triệu đồng.",
        verification=NumericExpressionSpec(expression="3.5 * 20 + 2 * 80", expected_value=230),
        expected_status="PASS",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B04-03",
        lesson_id="B04",
        source_chunk_id="T1_B04_EX01",
        tier="standard",
        task_text="Kiểm tra phương án nhập $M(60; 10)$ có thỏa mãn ràng buộc vốn $2x + y \\le 120$ hay không.",
        answer_text="Đáp án bẫy sai: Điểm $M(60; 10)$ thỏa mãn miền nghiệm.",
        verification=LinearInequalityPointSpec(
            a=2,
            b=1,
            c=120,
            relation="<=",
            x=60,
            y=10,
            expected_in_region=True,
        ),
        expected_status="FAIL",
        expect_plot=True,
    ),
    LessonMathCase(
        case_id="B04-04",
        lesson_id="B04",
        source_chunk_id="T1_B04_EX01",
        tier="extension",
        task_text=(
            "Biểu diễn miền nghiệm đa giác $OABC$ của hệ $x \\ge 0, y \\ge 0, x + y \\le 100, 2x + y \\le 120$ "
            "và tìm giá trị lớn nhất của $F(x; y) = 3,5x + 2y$ trên toàn miền đa giác."
        ),
        answer_text="Các đỉnh $O(0;0), A(0;100), B(20;80), C(60;0)$; giá trị lớn nhất bằng $230$ tại $B(20;80)$.",
        verification=None,
        expected_status="UNSUPPORTED",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B04-05",
        lesson_id="B04",
        source_chunk_id="T1_B04_EXR01",
        tier="extension",
        task_text=(
            "Bài tập 2.6: Lập hệ bất phương trình biểu thị điều kiện protein, lipid và giới hạn mua thịt bò, thịt lợn "
            "rồi tìm phương án chi phí ít nhất."
        ),
        answer_text="Hệ: $800x + 600y \\ge 900; 200x + 400y \\ge 400; 0 \\le x \\le 1,6; 0 \\le y \\le 1,1$; tối ưu tại đỉnh miền đa giác.",
        verification=None,
        expected_status="UNSUPPORTED",
        expect_plot=False,
    ),
    # =========================================================================
    # B12 — Số gần đúng và sai số (4 tasks: 2 PASS, 1 FAIL, 1 UNSUPPORTED)
    # =========================================================================
    LessonMathCase(
        case_id="B12-01",
        lesson_id="B12",
        source_chunk_id="T1_B12_EX01",
        tier="support",
        task_text="Cho số gần đúng $a = 2,53$ với độ chính xác $d = 0,01$. Tính cận trên $a + d = 2,53 + 0,01$ của số đúng $\\bar{a}$.",
        answer_text="Cận trên của số đúng $\\bar{a}$ là $2,53 + 0,01 = 2,54$.",
        verification=NumericExpressionSpec(expression="2.53 + 0.01", expected_value="2.54"),
        expected_status="PASS",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B12-02",
        lesson_id="B12",
        source_chunk_id="T1_B12_EXR01",
        tier="standard",
        task_text=r"Kết quả đo chiều cao ngọn núi là $1235 \pm 5\text{ m}$. Tính đánh giá sai số tương đối $\frac{5}{1235}$ dưới dạng phân số tối giản.",
        answer_text=r"Sai số tương đối không vượt quá $\frac{5}{1235} = \frac{1}{247}$.",
        verification=NumericExpressionSpec(expression="5 / 1235", expected_value="1/247"),
        expected_status="PASS",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B12-03",
        lesson_id="B12",
        source_chunk_id="T1_B12_DEF01",
        tier="standard",
        task_text="Tính sai số tuyệt đối của số gần đúng $3,14$ so với $3,1416$: $3,1416 - 3,14$.",
        answer_text="Đáp án bẫy sai: Sai số tuyệt đối là $0,016$.",
        verification=NumericExpressionSpec(expression="3.1416 - 3.14", expected_value="0.016"),
        expected_status="FAIL",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B12-04",
        lesson_id="B12",
        source_chunk_id="T1_B12_THM01",
        tier="extension",
        task_text="Quy tròn số gần đúng $a = 581268$ theo độ chính xác $d = 200$ và giải thích vì sao phải làm tròn đến hàng nghìn.",
        answer_text="Vì chữ số khác 0 đầu tiên của $d = 200$ ở hàng trăm nên quy tròn $a$ đến hàng nghìn được $581000$.",
        verification=None,
        expected_status="UNSUPPORTED",
        expect_plot=False,
    ),
    # =========================================================================
    # B13 — Các số đặc trưng đo xu thế trung tâm (5 tasks: 2 PASS, 1 FAIL, 2 UNSUPPORTED)
    # =========================================================================
    LessonMathCase(
        case_id="B13-01",
        lesson_id="B13",
        source_chunk_id="T1_B13_EXR01",
        tier="support",
        task_text="Tính số trung bình cộng $\\bar{x}$ của số điểm 5 vận động viên bóng rổ: $[9, 8, 15, 8, 20]$.",
        answer_text="Số trung bình cộng $\\bar{x} = \\frac{9 + 8 + 15 + 8 + 20}{5} = 12$.",
        verification=SampleStatsSpec(values=[9, 8, 15, 8, 20], metric="mean", expected_value=12),
        expected_status="PASS",
        expect_plot=True,
    ),
    LessonMathCase(
        case_id="B13-02",
        lesson_id="B13",
        source_chunk_id="T1_B13_EX01",
        tier="standard",
        task_text="Tính trung vị $M_e$ của mẫu lương hằng tháng (triệu đồng): $[4, 4, 4, 4, 4, 20]$.",
        answer_text="Vì $n = 6$ chẵn và hai giá trị chính giữa đều là $4$ nên trung vị $M_e = 4$.",
        verification=SampleStatsSpec(values=[4, 4, 4, 4, 4, 20], metric="median", expected_value=4),
        expected_status="PASS",
        expect_plot=True,
    ),
    LessonMathCase(
        case_id="B13-03",
        lesson_id="B13",
        source_chunk_id="T1_B13_EXR01",
        tier="standard",
        task_text="Tính trung vị $M_e$ của mẫu số điểm 5 vận động viên: $[9, 8, 15, 8, 20]$.",
        answer_text="Đáp án bẫy sai (quên sắp xếp): $M_e = 15$.",
        verification=SampleStatsSpec(values=[9, 8, 15, 8, 20], metric="median", expected_value=15),
        expected_status="FAIL",
        expect_plot=True,
    ),
    LessonMathCase(
        case_id="B13-04",
        lesson_id="B13",
        source_chunk_id="T1_B13_DEF02",
        tier="extension",
        task_text="Xác định bộ tứ phân vị $Q_1, Q_2, Q_3$ của mẫu hàm lượng Natri 20 loại ngũ cốc và giải thích ý nghĩa.",
        answer_text="$Q_2 = 180$, $Q_1 = 135$, $Q_3 = 205$; mỗi phần chứa khoảng 25% số liệu.",
        verification=None,
        expected_status="UNSUPPORTED",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B13-05",
        lesson_id="B13",
        source_chunk_id="T1_B13_EXR01",
        tier="extension",
        task_text="Tìm mốt $M_o$ của dữ liệu sức chứa 5 sân V-League và phân tích sự thay đổi khi bỏ giá trị ngoại lệ sân Mỹ Đình.",
        answer_text="Mốt $M_o = 20120$; khi bỏ sân Mỹ Đình (37546), số trung bình giảm mạnh còn trung vị và mốt ít bị ảnh hưởng.",
        verification=None,
        expected_status="UNSUPPORTED",
        expect_plot=False,
    ),
    # =========================================================================
    # B14 — Các số đặc trưng đo độ phân tán (5 tasks: 2 PASS, 1 FAIL, 2 UNSUPPORTED)
    # =========================================================================
    LessonMathCase(
        case_id="B14-01",
        lesson_id="B14",
        source_chunk_id="T1_B14_EX01",
        tier="support",
        task_text="Tính số trung bình cộng $\\bar{x}$ của mẫu sĩ số 5 lớp khối 10: $[43, 45, 46, 41, 40]$ để chuẩn bị tính phương sai.",
        answer_text="Số trung bình cộng $\\bar{x} = 43$.",
        verification=SampleStatsSpec(values=[43, 45, 46, 41, 40], metric="mean", expected_value=43),
        expected_status="PASS",
        expect_plot=True,
    ),
    LessonMathCase(
        case_id="B14-02",
        lesson_id="B14",
        source_chunk_id="T1_B14_EX01",
        tier="standard",
        task_text=(
            r"Với $\bar{x} = 43$, tính phương sai mẫu sĩ số 5 lớp theo công thức SGK KNTT: "
            r"$s^2 = \frac{0^2 + 2^2 + 3^2 + (-2)^2 + (-3)^2}{5}$."
        ),
        answer_text=r"Phương sai $s^2 = \frac{26}{5} = 5,2$.",
        verification=NumericExpressionSpec(
            expression="(0**2 + 2**2 + 3**2 + (-2)**2 + (-3)**2) / 5",
            expected_value="26/5",
        ),
        expected_status="PASS",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B14-03",
        lesson_id="B14",
        source_chunk_id="T1_B14_EX01",
        tier="standard",
        task_text="Biết $Q_1 = 9,5$ và $Q_3 = 19,5$, tính khoảng tứ phân vị $\\Delta_Q = 19,5 - 9,5$.",
        answer_text="Đáp án bẫy sai: $\\Delta_Q = 9$.",
        verification=NumericExpressionSpec(expression="19.5 - 9.5", expected_value=9),
        expected_status="FAIL",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B14-04",
        lesson_id="B14",
        source_chunk_id="T1_B14_EXR01",
        tier="extension",
        task_text="Tính khoảng biến thiên $R$, khoảng tứ phân vị $\\Delta_Q$ và độ lệch chuẩn $s = \\sqrt{s^2}$ của mẫu cân nặng 10 trẻ sơ sinh.",
        answer_text="Tính $x_{\\max}-x_{\\min}$, $Q_3-Q_1$ và lấy căn bậc hai phương sai mẫu $s \\approx 0,49\\text{ kg}$.",
        verification=None,
        expected_status="UNSUPPORTED",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B14-05",
        lesson_id="B14",
        source_chunk_id="T1_B14_THM01",
        tier="extension",
        task_text="Áp dụng quy tắc $Q_1 - 1,5\\Delta_Q$ và $Q_3 + 1,5\\Delta_Q$ để phát hiện giá trị bất thường của mẫu tỉ lệ thất nghiệp 15 quốc gia.",
        answer_text="Tính các tứ phân vị $Q_1, Q_3$, kiểm tra ngưỡng dưới và ngưỡng trên rồi kết luận các giá trị ngoại lệ.",
        verification=None,
        expected_status="UNSUPPORTED",
        expect_plot=False,
    ),
    # =========================================================================
    # B15 — Hàm số (5 tasks: 2 PASS, 1 FAIL, 2 UNSUPPORTED)
    # =========================================================================
    LessonMathCase(
        case_id="B15-01",
        lesson_id="B15",
        source_chunk_id="T2_B15_EXR01",
        tier="support",
        task_text="Cho hàm số $y = -2x + 1$. Tính giá trị hàm số tại $x = 3$: $-2 \\cdot 3 + 1$.",
        answer_text="Tại $x = 3$, giá trị hàm số là $y = -5$.",
        verification=NumericExpressionSpec(expression="-2 * 3 + 1", expected_value=-5),
        expected_status="PASS",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B15-02",
        lesson_id="B15",
        source_chunk_id="T2_B15_EXR01",
        tier="standard",
        task_text=r"Cho hàm số $y = -\tfrac12 x^2$. Tính giá trị của hàm số tại $x = 4$.",
        answer_text=r"Tại $x = 4$, $y = -\tfrac12 \cdot 4^2 = -8$.",
        verification=NumericExpressionSpec(expression="-(1/2) * (4**2)", expected_value=-8),
        expected_status="PASS",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B15-03",
        lesson_id="B15",
        source_chunk_id="T2_B15_EXR01",
        tier="standard",
        task_text="Cho hàm số $y = -2x + 1$. Tính giá trị hàm số tại $x = -3$.",
        answer_text="Đáp án bẫy sai dấu: $y = -5$.",
        verification=NumericExpressionSpec(expression="-2 * (-3) + 1", expected_value=-5),
        expected_status="FAIL",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B15-04",
        lesson_id="B15",
        source_chunk_id="T2_B15_EX01",
        tier="standard",
        task_text=r"Tìm tập xác định của hai hàm số $y = \sqrt{2x - 4}$ và $y = \frac{1}{x - 1}$.",
        answer_text=r"Với $y = \sqrt{2x - 4}$ có $D = [2; +\infty)$; với $y = \frac{1}{x - 1}$ có $D = \mathbb{R} \setminus \{1\}$.",
        verification=None,
        expected_status="UNSUPPORTED",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B15-05",
        lesson_id="B15",
        source_chunk_id="T2_B15_THM01",
        tier="extension",
        task_text=r"Vẽ đồ thị và chỉ ra các khoảng đồng biến, nghịch biến của hàm số $y = -\tfrac12 x^2$ trên $\mathbb{R}$.",
        answer_text="Hàm số đồng biến trên $(-\\infty; 0)$ và nghịch biến trên $(0; +\\infty)$.",
        verification=None,
        expected_status="UNSUPPORTED",
        expect_plot=False,
    ),
    # =========================================================================
    # B16 — Hàm số bậc hai (5 tasks: 3 PASS, 1 FAIL, 1 UNSUPPORTED)
    # =========================================================================
    LessonMathCase(
        case_id="B16-01",
        lesson_id="B16",
        source_chunk_id="T2_B16_ACT02",
        tier="support",
        task_text="Tìm tọa độ đỉnh của parabol diện tích rào vườn $y = -2x^2 + 20x$.",
        answer_text="Parabol có đỉnh $I(5; 50)$, trục đối xứng $x = 5$.",
        verification=QuadraticVertexSpec(a=-2, b=20, c=0, expected_x=5, expected_y=50),
        expected_status="PASS",
        expect_plot=True,
    ),
    LessonMathCase(
        case_id="B16-02",
        lesson_id="B16",
        source_chunk_id="T2_B16_EX02",
        tier="standard",
        task_text="Tìm tọa độ đỉnh của parabol $y = -2x^2 - 2x + 4$ (SGK Ví dụ 2).",
        answer_text=r"Parabol có đỉnh $I(-\tfrac12; \tfrac92)$ và trục đối xứng $x = -\tfrac12$.",
        verification=QuadraticVertexSpec(a=-2, b=-2, c=4, expected_x="-1/2", expected_y="9/2"),
        expected_status="PASS",
        expect_plot=True,
    ),
    LessonMathCase(
        case_id="B16-03",
        lesson_id="B16",
        source_chunk_id="T2_B16_EX02",
        tier="standard",
        task_text="Tìm hoành độ các giao điểm với trục $Ox$ của parabol $y = -2x^2 - 2x + 4$.",
        answer_text="Giải $-2x^2 - 2x + 4 = 0$ được hai nghiệm $x_1 = -2$ và $x_2 = 1$.",
        verification=QuadraticRootsSpec(a=-2, b=-2, c=4, expected_roots=[-2, 1]),
        expected_status="PASS",
        expect_plot=True,
    ),
    LessonMathCase(
        case_id="B16-04",
        lesson_id="B16",
        source_chunk_id="T2_B16_EXR01",
        tier="extension",
        task_text="Tìm tọa độ đỉnh của parabol $y = x^2 - 3x + 2$.",
        answer_text=r"Đáp án bẫy sai dấu hoành độ đỉnh: $I(-\frac{3}{2}; -\frac{1}{4})$.",
        verification=QuadraticVertexSpec(a=1, b=-3, c=2, expected_x="-3/2", expected_y="-1/4"),
        expected_status="FAIL",
        expect_plot=True,
    ),
    LessonMathCase(
        case_id="B16-05",
        lesson_id="B16",
        source_chunk_id="T2_B16_EXR01",
        tier="extension",
        task_text="Tìm các khoảng đồng biến, nghịch biến và nghiệm vô tỉ giao $Ox$ của parabol $y = -2x^2 + 2x + 3$.",
        answer_text=r"Hàm đồng biến trên $(-\infty; \frac{1}{2})$, nghịch biến trên $(\frac{1}{2}; +\infty)$; giao $Ox$ tại $x = \frac{1 \pm \sqrt{7}}{2}$.",
        verification=None,
        expected_status="UNSUPPORTED",
        expect_plot=False,
    ),
    # =========================================================================
    # B17 — Dấu của tam thức bậc hai (5 tasks: 3 PASS, 1 FAIL, 1 UNSUPPORTED)
    # =========================================================================
    LessonMathCase(
        case_id="B17-01",
        lesson_id="B17",
        source_chunk_id="T2_B17_EX01",
        tier="support",
        task_text="Tìm nghiệm của tam thức bậc hai $f(x) = 2x^2 + 6x - 8$ để lập bảng xét dấu.",
        answer_text="Tam thức có hai nghiệm phân biệt $x_1 = -4$ và $x_2 = 1$.",
        verification=QuadraticRootsSpec(a=2, b=6, c=-8, expected_roots=[-4, 1]),
        expected_status="PASS",
        expect_plot=True,
    ),
    LessonMathCase(
        case_id="B17-02",
        lesson_id="B17",
        source_chunk_id="T2_B17_EX01",
        tier="standard",
        task_text=r"Tìm nghiệm của tam thức bậc hai $f(x) = -\tfrac32 x^2 + 9x - \tfrac{27}2$.",
        answer_text="Tam thức có $\\Delta = 0$ nên có nghiệm kép duy nhất $x_0 = 3$.",
        verification=QuadraticRootsSpec(a="-3/2", b=9, c="-27/2", expected_roots=[3]),
        expected_status="PASS",
        expect_plot=True,
    ),
    LessonMathCase(
        case_id="B17-03",
        lesson_id="B17",
        source_chunk_id="T2_B17_EX01",
        tier="standard",
        task_text="Xác định tập nghiệm thực của phương trình $x^2 + x + 1 = 0$ trước khi kết luận dấu của tam thức.",
        answer_text="Vì $\\Delta = -3 < 0$ nên phương trình vô nghiệm thực; $x^2 + x + 1 > 0$ với mọi $x \\in \\mathbb{R}$.",
        verification=QuadraticRootsSpec(a=1, b=1, c=1, expected_roots=[]),
        expected_status="PASS",
        expect_plot=True,
    ),
    LessonMathCase(
        case_id="B17-04",
        lesson_id="B17",
        source_chunk_id="T2_B17_ACT01",
        tier="standard",
        task_text="Tìm nghiệm của tam thức $f(x) = x^2 - 4x + 3$.",
        answer_text="Đáp án bẫy sai dấu nghiệm: $x_1 = -1, x_2 = -3$.",
        verification=QuadraticRootsSpec(a=1, b=-4, c=3, expected_roots=[-1, -3]),
        expected_status="FAIL",
        expect_plot=True,
    ),
    LessonMathCase(
        case_id="B17-05",
        lesson_id="B17",
        source_chunk_id="T2_B17_EXR01",
        tier="extension",
        task_text="Giải bất phương trình bậc hai $x^2 - 2x - 1 < 0$ và biểu diễn tập nghiệm dưới dạng khoảng.",
        answer_text=r"Tập nghiệm là khoảng $(1 - \sqrt{2}; 1 + \sqrt{2})$.",
        verification=None,
        expected_status="UNSUPPORTED",
        expect_plot=False,
    ),
    # =========================================================================
    # B18 — Phương trình quy về phương trình bậc hai (4 tasks: 2 PASS, 1 FAIL, 1 UNSUPPORTED)
    # =========================================================================
    LessonMathCase(
        case_id="B18-01",
        lesson_id="B18",
        source_chunk_id="T2_B18_EX01",
        tier="support",
        task_text=(
            "Sau khi bình phương hai vế của $\\sqrt{2x^2 - 5x - 9} = x - 1$, tìm các nghiệm ứng viên của "
            "phương trình bậc hai hệ quả $x^2 - 3x - 10 = 0$."
        ),
        answer_text="Phương trình hệ quả có hai nghiệm ứng viên $x = -2$ và $x = 5$.",
        verification=QuadraticRootsSpec(a=1, b=-3, c=-10, expected_roots=[-2, 5]),
        expected_status="PASS",
        expect_plot=True,
    ),
    LessonMathCase(
        case_id="B18-02",
        lesson_id="B18",
        source_chunk_id="T2_B18_EXR01",
        tier="standard",
        task_text=(
            "Sau khi bình phương hai vế của $\\sqrt{3x^2 - 4x - 1} = \\sqrt{2x^2 - 4x + 3}$, "
            "giải phương trình hệ quả $x^2 - 4 = 0$ để tìm các ứng viên."
        ),
        answer_text="Phương trình hệ quả $x^2 - 4 = 0$ cho hai ứng viên $x = -2$ và $x = 2$.",
        verification=QuadraticRootsSpec(a=1, b=0, c=-4, expected_roots=[-2, 2]),
        expected_status="PASS",
        expect_plot=True,
    ),
    LessonMathCase(
        case_id="B18-03",
        lesson_id="B18",
        source_chunk_id="T2_B18_EX01",
        tier="standard",
        task_text="Tìm toàn bộ nghiệm thực của phương trình bậc hai hệ quả $x^2 - 3x - 10 = 0$.",
        answer_text="Đáp án bẫy thiếu nghiệm: chỉ ghi $x = 5$ (bỏ sót $x = -2$).",
        verification=QuadraticRootsSpec(a=1, b=-3, c=-10, expected_roots=[5]),
        expected_status="FAIL",
        expect_plot=True,
    ),
    LessonMathCase(
        case_id="B18-04",
        lesson_id="B18",
        source_chunk_id="T2_B18_EXR01",
        tier="extension",
        task_text="Giải phương trình chứa căn $\\sqrt{6x^2 + 13x + 13} = 2x + 4$, bao gồm bước thử lại và loại nghiệm ngoại lai.",
        answer_text="Bình phương được $2x^2 - 3x - 3 = 0$; thử lại với điều kiện $2x + 4 \\ge 0$ để nhận nghiệm hợp lệ.",
        verification=None,
        expected_status="UNSUPPORTED",
        expect_plot=False,
    ),
    # =========================================================================
    # B23 — Quy tắc đếm (4 tasks: 2 PASS, 1 FAIL, 1 UNSUPPORTED)
    # =========================================================================
    LessonMathCase(
        case_id="B23-01",
        lesson_id="B23",
        source_chunk_id="T2_B23_EX01",
        tier="support",
        task_text="Từ các chữ số 1, 2, 3, 4 lập được bao nhiêu số tự nhiên có 2 chữ số khác nhau? Tính $4 \\cdot 3$.",
        answer_text="Theo quy tắc nhân có $4 \\cdot 3 = 12$ số.",
        verification=NumericExpressionSpec(expression="4 * 3", expected_value=12),
        expected_status="PASS",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B23-02",
        lesson_id="B23",
        source_chunk_id="T2_B23_DEF01",
        tier="standard",
        task_text=(
            "Một học sinh có thể chọn một bộ áo-quần (3 áo, 2 quần) hoặc chọn 1 trong 4 bộ thể thao có sẵn. "
            "Tính tổng số cách chọn: $3 \\cdot 2 + 4$."
        ),
        answer_text="Theo quy tắc nhân và quy tắc cộng có $3 \\cdot 2 + 4 = 10$ cách.",
        verification=NumericExpressionSpec(expression="3 * 2 + 4", expected_value=10),
        expected_status="PASS",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B23-03",
        lesson_id="B23",
        source_chunk_id="T2_B23_EXR01",
        tier="standard",
        task_text="Đếm số cách chọn bộ trang phục gồm 1 áo (3 màu) và 1 quần (2 màu) theo quy tắc nhân $3 \\cdot 2$.",
        answer_text="Đáp án bẫy nhầm quy tắc cộng: 5 cách.",
        verification=NumericExpressionSpec(expression="3 * 2", expected_value=5),
        expected_status="FAIL",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B23-04",
        lesson_id="B23",
        source_chunk_id="T2_B23_EXR01",
        tier="extension",
        task_text="Vẽ sơ đồ hình cây liệt kê mọi bộ trang phục (3 áo, 2 quần) và giải thích vì sao dùng quy tắc nhân thay vì quy tắc cộng.",
        answer_text="Sơ đồ hình cây gồm 3 nhánh áo, mỗi nhánh tách 2 nhánh quần; hai công đoạn liên tiếp nên áp dụng quy tắc nhân.",
        verification=None,
        expected_status="UNSUPPORTED",
        expect_plot=False,
    ),
    # =========================================================================
    # B24 — Hoán vị, chỉnh hợp và tổ hợp (5 tasks: 3 PASS, 1 FAIL, 1 UNSUPPORTED)
    # =========================================================================
    LessonMathCase(
        case_id="B24-01",
        lesson_id="B24",
        source_chunk_id="T2_B24_EX01",
        tier="support",
        task_text="Từ nhóm 5 học sinh, chọn 2 em làm lớp trưởng và lớp phó (có phân biệt chức vụ). Tính $A_5^2$.",
        answer_text="Số cách chọn là chỉnh hợp $A_5^2 = 20$ cách.",
        verification=CombinatoricsSpec(operation="A", n=5, k=2, expected_value=20),
        expected_status="PASS",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B24-02",
        lesson_id="B24",
        source_chunk_id="T2_B24_EX01",
        tier="standard",
        task_text="Từ nhóm 5 học sinh, chọn 2 em đi trực nhật chung (không phân biệt vai trò). Tính $C_5^2$.",
        answer_text="Số cách chọn là tổ hợp $C_5^2 = 10$ cách.",
        verification=CombinatoricsSpec(operation="C", n=5, k=2, expected_value=10),
        expected_status="PASS",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B24-03",
        lesson_id="B24",
        source_chunk_id="T2_B24_DEF01",
        tier="standard",
        task_text="Có bao nhiêu cách xếp 5 học sinh thành một hàng dọc? Tính hoán vị $P_5$.",
        answer_text="Số cách xếp là $P_5 = 5! = 120$ cách.",
        verification=CombinatoricsSpec(operation="P", n=5, k=None, expected_value=120),
        expected_status="PASS",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B24-04",
        lesson_id="B24",
        source_chunk_id="T2_B24_EX01",
        tier="extension",
        task_text="Tính số chỉnh hợp chập 2 của 5 phần tử $A_5^2$ khi chọn lớp trưởng và lớp phó.",
        answer_text="Đáp án bẫy nhầm tổ hợp: $A_5^2 = 10$.",
        verification=CombinatoricsSpec(operation="A", n=5, k=2, expected_value=10),
        expected_status="FAIL",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B24-05",
        lesson_id="B24",
        source_chunk_id="T2_B24_EXR01",
        tier="extension",
        task_text="Một tổ có 6 học sinh nam và 4 học sinh nữ. Có bao nhiêu cách chọn nhóm 3 học sinh có cả nam và nữ?",
        answer_text="Chia 2 trường hợp (2 nam 1 nữ hoặc 1 nam 2 nữ): $C_6^2 C_4^1 + C_6^1 C_4^2 = 60 + 36 = 96$ cách.",
        verification=None,
        expected_status="UNSUPPORTED",
        expect_plot=False,
    ),
    # =========================================================================
    # B25 — Nhị thức Newton (4 tasks: 2 PASS, 1 FAIL, 1 UNSUPPORTED)
    # =========================================================================
    LessonMathCase(
        case_id="B25-01",
        lesson_id="B25",
        source_chunk_id="T2_B25_EX01",
        tier="support",
        task_text="Tìm hệ số của số hạng chứa $x^2$ (ứng với $k = 2$) trong khai triển $(x + 2)^4$.",
        answer_text="Hệ số cần tìm là $C_4^2 \\cdot 1^2 \\cdot 2^2 = 24$.",
        verification=BinomialTermSpec(n=4, k=2, coeff_a=1, coeff_b=2, expected_coeff=24),
        expected_status="PASS",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B25-02",
        lesson_id="B25",
        source_chunk_id="T2_B25_EXR01",
        tier="standard",
        task_text="Tìm hệ số của $x^3$ (ứng với $k = 1$) trong khai triển $(2x - 1)^4$.",
        answer_text="Số hạng chứa $x^3$ là $-32x^3$, nên hệ số là $-32$.",
        verification=BinomialTermSpec(n=4, k=1, coeff_a=2, coeff_b=-1, expected_coeff=-32),
        expected_status="PASS",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B25-03",
        lesson_id="B25",
        source_chunk_id="T2_B25_EXR01",
        tier="standard",
        task_text="Tìm hệ số của $x^3$ (ứng với $k = 1$) trong khai triển $(2x - 1)^4$.",
        answer_text="Đáp án bẫy quên dấu trừ: hệ số là $32$.",
        verification=BinomialTermSpec(n=4, k=1, coeff_a=2, coeff_b=-1, expected_coeff=32),
        expected_status="FAIL",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B25-04",
        lesson_id="B25",
        source_chunk_id="T2_B25_THM01",
        tier="extension",
        task_text="Khai triển đầy đủ biểu thức $(2x - 1)^4$ thành đa thức theo lũy thừa giảm dần của $x$.",
        answer_text="$(2x - 1)^4 = 16x^4 - 32x^3 + 24x^2 - 8x + 1$.",
        verification=None,
        expected_status="UNSUPPORTED",
        expect_plot=False,
    ),
    # =========================================================================
    # B26 — Biến cố và định nghĩa cổ điển của xác suất (4 tasks: 2 PASS, 1 FAIL, 1 UNSUPPORTED)
    # =========================================================================
    LessonMathCase(
        case_id="B26-01",
        lesson_id="B26",
        source_chunk_id="T2_B26_EX01",
        tier="support",
        task_text="Gieo một con xúc xắc cân đối ($n(\\Omega) = 6$). Tính xác suất biến cố $A$: số chấm chẵn (3 kết quả thuận lợi).",
        answer_text=r"Xác suất là $P(A) = \frac{3}{6} = \frac{1}{2}$.",
        verification=ClassicalProbabilitySpec(favorable=3, total=6, expected_probability="1/2"),
        expected_status="PASS",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B26-02",
        lesson_id="B26",
        source_chunk_id="T2_B26_EXR01",
        tier="standard",
        task_text="Gieo đồng thời hai đồng xu cân đối ($n(\\Omega) = 4$). Tính xác suất xuất hiện ít nhất một mặt sấp (3 kết quả thuận lợi).",
        answer_text=r"Xác suất là $P(A) = \frac{3}{4} = 75\%$.",
        verification=ClassicalProbabilitySpec(favorable=3, total=4, expected_probability="3/4"),
        expected_status="PASS",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B26-03",
        lesson_id="B26",
        source_chunk_id="T2_B26_EXR01",
        tier="standard",
        task_text="Gieo đồng thời hai đồng xu cân đối ($n(\\Omega) = 4$). Tính xác suất xuất hiện ít nhất một mặt sấp.",
        answer_text=r"Đáp án bẫy sai phân số: $P(A) = \frac{1}{2}$.",
        verification=ClassicalProbabilitySpec(favorable=3, total=4, expected_probability="1/2"),
        expected_status="FAIL",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B26-04",
        lesson_id="B26",
        source_chunk_id="T2_B26_DEF01",
        tier="extension",
        task_text="Mô tả không gian mẫu $\\Omega$, xác định biến cố đối $\\overline{A}$ khi gieo hai đồng xu và nêu ý nghĩa nguyên lí xác suất bé.",
        answer_text="$\\Omega = \\{SS, SN, NS, NN\\}$; biến cố đối $\\overline{A} = \\{NN\\}$; nguyên lí xác suất bé kết luận biến cố có xác suất rất nhỏ hầu như không xảy ra trong một phép thử.",
        verification=None,
        expected_status="UNSUPPORTED",
        expect_plot=False,
    ),
    # =========================================================================
    # B27 — Thực hành tính xác suất theo định nghĩa cổ điển (4 tasks: 2 PASS, 1 FAIL, 1 UNSUPPORTED)
    # =========================================================================
    LessonMathCase(
        case_id="B27-01",
        lesson_id="B27",
        source_chunk_id="T2_B27_EX01",
        tier="support",
        task_text=(
            "Một hộp có 4 bi đỏ và 3 bi xanh. Lấy ngẫu nhiên 2 bi ($n(\\Omega) = 21$). "
            "Tính xác suất lấy được ít nhất 1 bi đỏ (18 kết quả thuận lợi)."
        ),
        answer_text=r"Dùng biến cố đối: $P(A) = 1 - \frac{3}{21} = \frac{6}{7}$.",
        verification=ClassicalProbabilitySpec(favorable=18, total=21, expected_probability="6/7"),
        expected_status="PASS",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B27-02",
        lesson_id="B27",
        source_chunk_id="T2_B27_EXR01",
        tier="standard",
        task_text=(
            "Chọn ngẫu nhiên 3 học sinh từ 5 nam và 4 nữ ($n(\\Omega) = 84$). "
            "Tính xác suất để 3 học sinh được chọn có cả nam và nữ (70 kết quả thuận lợi)."
        ),
        answer_text=r"Xác suất cần tìm là $P(A) = \frac{70}{84} = \frac{5}{6}$.",
        verification=ClassicalProbabilitySpec(favorable=70, total=84, expected_probability="5/6"),
        expected_status="PASS",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B27-03",
        lesson_id="B27",
        source_chunk_id="T2_B27_ACT01",
        tier="standard",
        task_text=(
            "Gieo một đồng xu và một con xúc xắc cân đối ($n(\\Omega) = 12$). "
            "Tính xác suất xuất hiện mặt ngửa và số chấm chia hết cho 3 (2 kết quả thuận lợi)."
        ),
        answer_text=r"Đáp án bẫy sai: $P(A) = \frac{1}{4}$.",
        verification=ClassicalProbabilitySpec(favorable=2, total=12, expected_probability="1/4"),
        expected_status="FAIL",
        expect_plot=False,
    ),
    LessonMathCase(
        case_id="B27-04",
        lesson_id="B27",
        source_chunk_id="T2_B27_ACT01",
        tier="extension",
        task_text="Vẽ sơ đồ hình cây biểu diễn toàn bộ phép thử gieo đồng xu rồi gieo xúc xắc và giải thích tính đồng khả năng.",
        answer_text="Gồm 2 nhánh (S, N), mỗi nhánh chia 6 nhánh mặt xúc xắc (1..6), tạo 12 kết quả đồng khả năng.",
        verification=None,
        expected_status="UNSUPPORTED",
        expect_plot=False,
    ),
)


DEFAULT_PROFILE = ClassroomProfile(
    duration_min=45,
    class_size=40,
    support_pct=30,
    standard_pct=50,
    extension_pct=20,
)


def _load_real_chunks() -> dict[str, TextbookChunk]:
    chunks: dict[str, TextbookChunk] = {}
    for line in CHUNKS_PATH.read_text(encoding="utf-8").splitlines():
        if line.strip():
            chunk = TextbookChunk.model_validate(json.loads(line))
            chunks[chunk.chunk_id] = chunk
    return chunks


def _load_real_syllabus() -> dict[str, dict]:
    entries = json.loads(SYLLABUS_PATH.read_text(encoding="utf-8"))
    return {entry["lesson_id"]: entry for entry in entries}


def test_benchmark_covers_all_16_lessons_all_9_specs_and_valid_chunk_ids() -> None:
    chunks_by_id = _load_real_chunks()
    assert len(chunks_by_id) == 100

    covered_lessons = {case.lesson_id for case in BENCHMARK_CASES}
    assert covered_lessons == set(CORE_16_LESSONS)
    assert 60 <= len(BENCHMARK_CASES) <= 80

    per_lesson_counts: dict[str, int] = {}
    covered_specs: set[str] = set()
    for case in BENCHMARK_CASES:
        per_lesson_counts[case.lesson_id] = per_lesson_counts.get(case.lesson_id, 0) + 1
        assert case.source_chunk_id in chunks_by_id, f"Missing chunk {case.source_chunk_id} in data/chunks.jsonl"
        assert chunks_by_id[case.source_chunk_id].lesson_id == case.lesson_id
        if case.verification is not None:
            covered_specs.add(case.verification.problem_type)

    for lesson_id in CORE_16_LESSONS:
        assert per_lesson_counts[lesson_id] >= 3, f"Lesson {lesson_id} has < 3 benchmark tasks"

    assert covered_specs == ALL_9_PROBLEM_TYPES


@pytest.mark.parametrize("case", BENCHMARK_CASES, ids=[c.case_id for c in BENCHMARK_CASES])
def test_verify_math_and_consistency_on_16_lesson_case(case: LessonMathCase) -> None:
    tier = TierTask(
        tier=case.tier,
        task=case.task_text,
        hints=["Đọc kỹ đề bài và kiểm tra điều kiện."],
        expected_product="Bài giải đầy đủ của học sinh.",
        answer=case.answer_text,
        source_chunk_ids=[case.source_chunk_id],
        verification=case.verification,
    )

    if case.verification is None:
        plan = LessonPlan(
            id=f"plan_{case.case_id}",
            lesson_id=case.lesson_id,
            title=f"Bài {case.lesson_id}",
            source="SGK Toán 10 KNTT",
            objectives=["Mục tiêu 1"],
            profile=DEFAULT_PROFILE,
            worksheet=[case.task_text],
            answer=case.answer_text,
            activities=[
                Activity(
                    id="act_1",
                    phase="Luyện tập",
                    title="Luyện tập phân hóa",
                    minutes=15,
                    description="Hoạt động luyện tập.",
                    objective_ids=["O1"],
                    source_chunk_ids=[case.source_chunk_id],
                    tiers=[tier],
                )
            ],
            buffer_min=5,
        )
        results = verify_plan_math(plan)
        assert len(results) == 1
        assert results[0].status == "UNSUPPORTED"
        assert results[0].status != "PASS"
        assert check_tier_spec_consistency(tier) == []
        return

    res = verify_math(case.verification)
    assert res.status != "ERROR", f"{case.case_id} returned unexpected ERROR: {res.reason}"
    assert res.status == case.expected_status, f"{case.case_id} expected {case.expected_status}, got {res.status}: {res.reason}"

    if case.expected_status == "PASS":
        warnings = check_tier_spec_consistency(tier)
        assert warnings == [], f"False-positive consistency warning on {case.case_id}: {warnings}"


def test_verify_plan_math_aggregate_never_counts_unsupported_as_pass() -> None:
    activities: list[Activity] = []
    for idx, lesson_id in enumerate(CORE_16_LESSONS, start=1):
        lesson_cases = [c for c in BENCHMARK_CASES if c.lesson_id == lesson_id]
        # Attach each case in its own mini-activity so duplicate tier names in one activity never occur
        for sub_idx, case in enumerate(lesson_cases, start=1):
            activities.append(
                Activity(
                    id=f"act_{lesson_id}_{sub_idx}",
                    phase="Luyện tập",
                    title=f"Bài {lesson_id} - {case.case_id}",
                    minutes=1,
                    description=case.case_id,
                    objective_ids=[f"{lesson_id}_O1"],
                    source_chunk_ids=[case.source_chunk_id],
                    tiers=[
                        TierTask(
                            tier=case.tier,
                            task=case.task_text,
                            hints=["Gợi ý"],
                            expected_product="Sản phẩm",
                            answer=case.answer_text,
                            source_chunk_ids=[case.source_chunk_id],
                            verification=case.verification,
                        )
                    ],
                )
            )

    plan = LessonPlan(
        id="plan_all_16_lessons",
        lesson_id="B16",
        title="Tổng hợp 16 bài Toán 10 KNTT",
        source="SGK Toán 10 KNTT",
        objectives=["Tổng hợp kiểm chứng 16 bài"],
        profile=DEFAULT_PROFILE,
        worksheet=["Phiếu tổng hợp 16 bài"],
        answer="Đáp án tổng hợp 16 bài",
        activities=activities,
        buffer_min=5,
    )
    results = verify_plan_math(plan)
    assert len(results) == len(BENCHMARK_CASES)

    counts = {"PASS": 0, "FAIL": 0, "UNSUPPORTED": 0, "ERROR": 0}
    for case, res in zip(BENCHMARK_CASES, results, strict=True):
        counts[res.status] += 1
        assert res.status == case.expected_status
        if case.verification is None:
            assert res.status == "UNSUPPORTED"

    assert counts["ERROR"] == 0
    assert counts["PASS"] == sum(1 for c in BENCHMARK_CASES if c.expected_status == "PASS")
    assert counts["FAIL"] == sum(1 for c in BENCHMARK_CASES if c.expected_status == "FAIL")
    assert counts["UNSUPPORTED"] == sum(1 for c in BENCHMARK_CASES if c.expected_status == "UNSUPPORTED")
    # Explicitly ensure UNSUPPORTED is excluded from PASS
    assert counts["PASS"] + counts["FAIL"] + counts["UNSUPPORTED"] == len(BENCHMARK_CASES)


@pytest.mark.parametrize(
    "case",
    [c for c in BENCHMARK_CASES if c.verification is not None],
    ids=[c.case_id for c in BENCHMARK_CASES if c.verification is not None],
)
def test_plotter_handles_all_supported_specs_like_exporter(case: LessonMathCase) -> None:
    assert case.verification is not None
    if case.expect_plot:
        png_bytes = render_plot(case.verification)
        assert png_bytes.startswith(PNG_MAGIC)
        assert len(png_bytes) > 2000
    else:
        with pytest.raises(ValueError):
            render_plot(case.verification)


def test_exporter_render_plan_plot_images_on_multi_family_plan() -> None:
    # Build a plan containing one plottable task from each of the 4 plot families + one non-plottable + one None
    selected_ids = ("B02-01", "B03-01", "B13-01", "B16-02", "B24-01", "B01-01")
    selected = [next(c for c in BENCHMARK_CASES if c.case_id == cid) for cid in selected_ids]

    plan = LessonPlan(
        id="plan_multi_plot",
        lesson_id="B16",
        title="Kiểm thử render_plan_plot_images",
        source="SGK Toán 10 KNTT",
        objectives=["Kiểm thử đồ thị"],
        profile=DEFAULT_PROFILE,
        worksheet=["Phiếu kiểm thử đồ thị"],
        answer="Đáp án kiểm thử đồ thị",
        activities=[
            Activity(
                id=f"act_{i}",
                phase="Luyện tập",
                title=f"Nhiệm vụ {c.case_id}",
                minutes=5,
                description=c.case_id,
                objective_ids=["O1"],
                source_chunk_ids=[c.source_chunk_id],
                tiers=[
                    TierTask(
                        tier=c.tier,
                        task=c.task_text,
                        hints=["Gợi ý"],
                        expected_product="Sản phẩm",
                        answer=c.answer_text,
                        source_chunk_ids=[c.source_chunk_id],
                        verification=c.verification,
                    )
                ],
            )
            for i, c in enumerate(selected, start=1)
        ],
        buffer_min=5,
    )

    rendered = render_plan_plot_images(plan)
    assert len(rendered) == 4
    for caption, png_bytes in rendered:
        assert caption
        assert png_bytes.startswith(PNG_MAGIC)


CHAPTER_E2E_CONFIGS: tuple[tuple[str, str, str, str, str], ...] = (
    # (chapter, lesson_id, review_chunk_id, pass_case_id, forbidden_keyword)
    ("I", "B02", "T1_C01_EXR01", "B02-01", "Đạo hàm"),
    ("II", "B03", "T1_C02_EXR01", "B03-01", "Quy hoạch tuyến tính"),
    ("V", "B13", "T1_C05_EXR01", "B13-01", "Phân phối chuẩn"),
    ("VI", "B16", "T2_C06_EXR01", "B16-02", "Đạo hàm"),
    ("VIII", "B24", "T2_C08_EXR01", "B24-01", "Tổ hợp lặp đại học"),
    ("IX", "B27", "T2_C09_EXR01", "B27-01", "Phân phối Poisson"),
)


@pytest.mark.parametrize(
    ("chapter", "lesson_id", "review_chunk_id", "pass_case_id", "forbidden_keyword"),
    CHAPTER_E2E_CONFIGS,
    ids=[f"Ch{ch}-{lid}" for ch, lid, _, _, _ in CHAPTER_E2E_CONFIGS],
)
def test_end_to_end_run_validators_with_math_all_6_chapters(
    chapter: str,
    lesson_id: str,
    review_chunk_id: str,
    pass_case_id: str,
    forbidden_keyword: str,
) -> None:
    chunks_by_id = _load_real_chunks()
    syllabus = _load_real_syllabus()
    entry = syllabus[lesson_id]
    assert entry["chapter"] == chapter

    lesson_chunks = [c for c in chunks_by_id.values() if c.lesson_id == lesson_id]
    review_chunk = chunks_by_id[review_chunk_id]
    review_lesson_id = review_chunk.lesson_id

    pass_case = next(c for c in BENCHMARK_CASES if c.case_id == pass_case_id)
    primary_chunk = chunks_by_id[pass_case.source_chunk_id]

    context = RetrievedContext(
        lesson_id=lesson_id,
        allowed_lesson_ids=[lesson_id, review_lesson_id],
        current_lesson_chunks=lesson_chunks,
        background_chunks=[review_chunk],
    )

    confirmed_objectives = [SyllabusObjective.model_validate(o) for o in entry["objectives"]]
    spec = CurriculumSpec(
        lesson_id=lesson_id,
        title=entry["title"],
        duration_min=45,
        buffer_min=5,
        confirmed_objectives=confirmed_objectives,
        allowed_chunk_ids=sorted(context.all_chunk_ids()),
        forbidden_concepts=list(entry["forbidden_future_concepts"]),
    )

    # Pick a clean 3-tier practice activity using real verified task + real chunk citations
    tier_support = TierTask(
        tier="support",
        task=pass_case.task_text,
        hints=["Thực hiện từng bước theo ví dụ mẫu SGK."],
        expected_product="Lời giải chi tiết mức A.",
        answer=pass_case.answer_text,
        source_chunk_ids=[pass_case.source_chunk_id],
        verification=pass_case.verification,
    )
    tier_standard = TierTask(
        tier="standard",
        task=pass_case.task_text,
        hints=["Tự lập luận và kiểm tra lại kết quả."],
        expected_product="Lời giải chuẩn mực mức B.",
        answer=pass_case.answer_text,
        source_chunk_ids=[pass_case.source_chunk_id],
        verification=pass_case.verification,
    )
    tier_extension = TierTask(
        tier="extension",
        task=f"Mở rộng: giải thích bản chất và liên hệ bài tập ôn tập chương {chapter} ({review_chunk_id}).",
        hints=["Đối chiếu nhận xét trong bài tập cuối chương."],
        expected_product="Phân tích mở rộng mức C.",
        answer="Học sinh trình bày lập luận chặt chẽ đúng phạm vi Toán 10 KNTT.",
        source_chunk_ids=[review_chunk_id],
        verification=None,
    )

    clean_pages = sorted({primary_chunk.printed_page, review_chunk.printed_page})
    pages_str = ", ".join(str(p) for p in clean_pages)

    plan = LessonPlan(
        id=f"plan_ch{chapter}_{lesson_id}",
        lesson_id=lesson_id,
        title=entry["title"],
        source=f"SGK Toán 10 KNTT, tr. {pages_str}",
        objectives=[o.text for o in confirmed_objectives],
        profile=DEFAULT_PROFILE,
        source_chunk_ids=[primary_chunk.chunk_id],
        shared_core_task=pass_case.task_text,
        worksheet=[pass_case.task_text],
        answer=pass_case.answer_text,
        activities=[
            Activity(
                id="act_1",
                phase="Khởi động & Hình thành kiến thức",
                title=f"Kiến thức trọng tâm {lesson_id}",
                minutes=15,
                description="Hình thành khái niệm và quy tắc từ SGK.",
                objective_ids=[o.id for o in confirmed_objectives],
                source_chunk_ids=[primary_chunk.chunk_id],
            ),
            Activity(
                id="act_2",
                phase="Luyện tập phân hóa",
                title=f"Luyện tập phân hóa {lesson_id}",
                minutes=25,
                description="Học sinh làm bài tập song song theo 3 mức A/B/C.",
                objective_ids=[o.id for o in confirmed_objectives],
                shared_core=pass_case.task_text,
                source_chunk_ids=[primary_chunk.chunk_id, review_chunk_id],
                tiers=[tier_support, tier_standard, tier_extension],
            ),
        ],
        buffer_min=5,
        pivot_rules=[
            "Nếu lớp chậm: dùng 5 phút dự phòng củng cố mức A.",
            "Nếu lớp nhanh: cho nhóm C trình bày liên hệ ôn tập chương.",
        ],
    )

    issues, math_results = run_validators_with_math(plan, spec, context)

    # Zero critical or major issues on clean chapter plan (only minor UNSUPPORTED on conceptual tier_extension)
    blocking_or_major = [iss for iss in issues if iss.severity in ("critical", "major")]
    assert blocking_or_major == [], f"Unexpected critical/major issues for Ch{chapter} {lesson_id}: {blocking_or_major}"

    # Math results: 2 PASS (support & standard) + 1 UNSUPPORTED (extension), 0 FAIL, 0 ERROR
    assert [r.status for r in math_results] == ["PASS", "PASS", "UNSUPPORTED"]

    # map_citation_pages verifies printed_page for both primary and review chunk
    page_map = map_citation_pages(plan, context)
    assert page_map[primary_chunk.chunk_id] == primary_chunk.printed_page
    assert page_map[review_chunk_id] == review_chunk.printed_page

    # Scope keyword check: injecting a forbidden concept MUST emit SCOPE_KEYWORD_WARNING with severity='major' (never critical)
    plan_with_forbidden = plan.model_copy(
        update={
            "shared_core_task": f"{plan.shared_core_task} Thử áp dụng {forbidden_keyword} để giải nhanh."
        }
    )
    # Match against a spec that contains the exact forbidden concept token (needed for Ch IX where syllabus says "Phân phối Poisson / Chuẩn")
    scope_spec = spec.model_copy(
        update={"forbidden_concepts": list({*spec.forbidden_concepts, forbidden_keyword})}
    )
    scope_issues, _ = run_validators_with_math(plan_with_forbidden, scope_spec, context)
    scope_warnings = [iss for iss in scope_issues if iss.code == "SCOPE_KEYWORD_WARNING"]
    assert scope_warnings, f"Expected SCOPE_KEYWORD_WARNING for '{forbidden_keyword}' in {lesson_id}"
    assert all(iss.severity == "major" for iss in scope_warnings)
