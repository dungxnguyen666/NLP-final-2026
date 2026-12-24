# Đánh Giá Tổng Thể & Đề Xuất Cải Tiến Hệ Thống **Soạn Toán**
*(Đối chiếu bài báo khảo sát `arXiv:2503.11733v2`, khảo sát thực tế `https://hoctap.space/` và Thang đo Bloom)*

> **Ngày lập:** 21/12/2026  
> **Mục đích:** Tổng hợp nhận xét trung thực, định vị học thuật và lộ trình cải tiến cụ thể cho đồ án **Soạn Toán** (`NLP-final-2026`) sau góp ý của giảng viên hướng dẫn.

---

## 1. Bối cảnh & Nguồn đối chiếu

Báo cáo này được xây dựng từ 3 nguồn đã kiểm chứng trực tiếp:

1. **Bài báo khảo sát 29 trang:** *"LLM Agents for Education: Advances and Applications"* — Zhendong Chu và cộng sự (`arXiv:2503.11733v2`, tháng 2/2026).
2. **Khảo sát thực tế chỉ đọc (read-only) hệ thống `https://hoctap.space/`:** Nền tảng **Đào Tạo — EduFlow** (*Trường THPT Trần Phú - Hoàn Kiếm*), kiểm tra qua tài khoản vai trò **Học sinh** (`role: "student"`).
   - *Giới hạn minh bạch:* Không có quyền truy cập màn hình phía **Giáo viên / Quản trị viên**; không tự bấm đăng ký vào lớp học mẫu `Toán lớp 10` (chỉ đọc được metadata danh mục và API ở trạng thái `GET` chỉ đọc) và không gửi prompt mới hay nộp bài làm thay đổi dữ liệu.
3. **Trạng thái hiện tại của mã nguồn `Soạn Toán` (`origin/main` `2a2e799`):**
   - Toàn bộ pipeline 5 thành viên (Tuần 1–4) đã hoàn tất và merge qua PR #18.
   - `pytest -q`: **494 passed, 1 skipped** (0 lỗi).
   - Kiểm thử live bài `B16` (45 phút, `openai/gpt-oss-120b`): `201 Created`, `VERIFIED`, `70.4s`, `retries: 0`, `Critic: 95/100`, `SymPy: 3/3 PASS`, xuất PDF giáo viên (8 trang, 3 đồ thị Parabol) và PDF phiếu học sinh (3 trang, 0 đồ thị, 0% lộ đáp án).

---

## 2. Định vị học thuật của dự án theo `arXiv:2503.11733v2`

Bài báo phân loại LLM Agents trong giáo dục thành **2 nhánh chính** (Figure 1, §3–§4):

| Nhánh chính | Các tác vụ con trong bài báo | Ví dụ tiêu biểu |
|---|---|---|
| **§3 Teaching Assistance** *(Hỗ trợ giáo viên)* | §3.1 Classroom Simulation (CS) · §3.2 Feedback Comment Generation (FCG) · §3.3 Curriculum Design (CD) | *EduPlanner* (Zhang et al., 2025c), *Hu et al. (2025a)*, *EduAgent*, *TeachTune*, *MathVC* |
| **§4 Student Support** *(Hỗ trợ học sinh trực tiếp)* | §4.1 Adaptive Learning (AL) · §4.2 Knowledge Tracing (KT) · §4.3 Error Correction & Detection (ECD) | *OATutor*, *MaCKT*, *CoMTA*, *TORA*, *MathAgent*, *ErrorRadar*, *MathCCS* |

### Vị trí chính xác của **Soạn Toán**
Đồ án nằm vững chắc ở nhánh **§3.3 Curriculum & Lesson Design (CD)** kết hợp **§3.1/§3.2 Lightweight Persona Audit** (tương đồng trực tiếp với *EduPlanner* — hệ thống multi-agent thiết kế giáo án cá nhân hóa, và *Hu et al., 2025a* — tinh chỉnh giáo án bằng góc nhìn persona học sinh).

### 4 điểm mạnh đã chạm đúng chuẩn nghiên cứu của bài báo
1. **Tool Use & Anti-Hallucination (§2, §5.2):** Bài báo khuyến nghị 3 trụ cột chống ảo giác gồm *Self-correcting agents*, *Teacher-in-the-loop* và *Pedagogical-aware agents*. **Soạn Toán** đã tích hợp đủ cả 3:
   - **Scoped Hybrid RAG** khóa chặt phạm vi bài học và trích dẫn `chunk_id` + `printed_page` SGK.
   - **SymPy Verifier** kiểm chứng xác định cho 9 dạng toán (`quadratic_vertex`, `quadratic_roots`, `combinatorics`, `numeric_expression`, `finite_set`, `binomial_term`, `sample_stats`, `classical_probability`, `linear_inequality_point`).
   - **Critic 4 góc nhìn + Surgical Patch / Rollback** và cờ trạng thái `VERIFIED` / `NEEDS_REVIEW` cho giáo viên rà soát.
2. **Privacy, Bias & Fairness (§5.1):** Không lưu thông tin cá nhân học sinh (0 PII), vận hành bằng hồ sơ cấp độ lớp (`ClassroomProfile`) và cấm tuyệt đối nhãn miệt thị (*yếu/kém/dốt*).
3. **Ecosystem Fit (§5.3):** Xuất file **DOCX/PDF** theo cấu trúc **Công văn 5512/BGDĐT-GDTrH**, tách riêng bản Giáo viên và Phiếu Học sinh (0% lộ đáp án), kèm hình vẽ/đồ thị Matplotlib sắc nét.
4. **Explainability & Presentation (§2):** Trình bày lời giải từng bước kèm công thức **KaTeX** (bọc offline trong frontend) và định dạng chỉ số trên/dưới sạch trên DOCX/PDF.

---

## 3. Đối chiếu thực tế với `https://hoctap.space/` (EduFlow)

### Bảng so sánh trực diện

| Tiêu chí | `hoctap.space` (EduFlow — phía Học sinh) | **Soạn Toán** (`NLP-final-2026`) |
|---|---|---|
| **Vai trò & Định vị** | LMS đa môn cho trường học (`Học sinh / Giáo viên / Admin`), đăng nhập nội bộ, học theo chương–bài | Trợ lý AI chuyên sâu cho **Giáo viên Toán 10** (§3.3 Curriculum Design) |
| **Giao diện & UX** | Rất hiện đại (SaaS sáng gọn), sidebar rõ, **4 chip gợi ý hỏi nhanh** ngay trên `Tổng quan`, chat AI nổi góc phải, bảng lịch sử `Tác vụ AI` (`/tac-vu-ai`) | Gọn, chuẩn không gian giáo viên, render KaTeX mượt; còn ít chip gợi ý nhanh ở màn hình Hỏi đáp |
| **Độ dày nội dung & đầu ra** | Thực tế đang khá mỏng ở các mục quan sát được: các bài trong `Lớp tin 10 chuyên` báo *"chưa được gắn nội dung"* (chỉ ~1 đoạn ghi chú ngắn); `Bài tập CP` chỉ có **3 câu tự luận (4 điểm)**, **không gợi ý, không lời giải, không rubric**. Lớp `Toán lớp 10` (10 bài học · 1 bài tập) ghi là *"Lớp học mẫu ... dùng để thử nghiệm"*. | Đủ 4 hoạt động chuẩn **Công văn 5512**, lời giải từng bước, đồ thị Parabol, xuất DOCX/PDF tách bản GV & Phiếu HS (0% lộ đáp án). **Điểm mỏng:** Phiếu HS hiện mới có 1 bài luyện tập/tầng. |
| **Lõi AI & Chống ảo giác** | Đơn giản: 1 chatbot Socratic gọi `gemini-3.5-flash-lite` (có fallback khi lỗi kênh). Log hội thoại cũ (`"sách giáo khoa lớp 10"`) cho thấy AI chỉ trả lời xã giao chung chung, **không RAG vào SGK**, **không kiểm chứng toán học**. | Rất sâu: Multi-agent (`Curriculum → Designer → Critic → Surgical Patch`), **Scoped Hybrid RAG** có trích dẫn trang SGK, **SymPy verifier** 9 dạng toán, cảnh báo sư phạm rõ ràng. |
| **Thang đo Bloom & Đánh giá năng lực** | API `GET /api/ai/status` khai báo `levels: ["Nhận biết", "Thông hiểu", "Vận dụng"]` (nhiều khả năng dùng cho màn hình GV tạo câu hỏi, thiếu `Vận dụng cao`), **nhưng phía HS không hiển thị mức Bloom**. Theo dõi tiến độ chỉ dựa vào **bấm tay "Đánh dấu hoàn thành"** + điểm trung bình, **không có biểu đồ năng lực / phân tích lỗ hổng**. | Chưa gắn nhãn **Thang đo Bloom** cho 3 tầng `A/B/C`; phân bố lớp (`30% / 50% / 20%`) và `learning_gap` hiện do GV tự ước lượng nhập tay, chưa có chẩn đoán đầu vào hay Exit Ticket cuối giờ. |

### Điểm nên học hỏi từ `hoctap.space` & điểm `Soạn Toán` đang vượt trội
- **Nên học hỏi từ `hoctap.space`:**
  1. **Chip câu hỏi gợi ý nhanh** (Quick Prompt Chips) giúp người dùng tương tác AI ngay không cần nghĩ câu lệnh.
  2. **Chuẩn hóa danh sách mức độ nhận thức ngay ở tầng API/Schema** (`Nhận biết`, `Thông hiểu`, `Vận dụng`, mở rộng thêm `Vận dụng cao`).
  3. **Nhật ký tác vụ AI ngắn gọn, dễ tra cứu** cho giáo viên biết các lần sinh/chỉnh sửa gần đây thành công hay lỗi.
- **Điểm `Soạn Toán` đang vượt trội về mặt kỹ thuật:** Chiều sâu multi-agent, RAG bám sát SGK Toán 10 KNTT, kiểm chứng toán học xác định bằng SymPy và xuất tài liệu 5512 sẵn sàng in ấn.

---

## 4. Năm khuyết điểm cốt lõi của **Soạn Toán** hiện tại

Nhìn thẳng vào sản phẩm và mã nguồn, dù **kiến trúc kỹ thuật không sơ sài**, web vẫn còn **5 khuyết điểm rõ ràng** khiến giảng viên đặt câu hỏi:

1. **Khuyết điểm #1 — Chưa thực sự "đánh giá năng lực học sinh" (trúng câu hỏi của thầy):**
   - Trong `backend/schemas.py`, `ClassroomProfile` yêu cầu giáo viên **tự ước lượng và gõ tay** tỷ lệ `support_pct / standard_pct / extension_pct` cùng chuỗi `learning_gap`.
   - Hệ thống chưa có công cụ chẩn đoán đầu vào (Pre-check) lẫn kiểm tra nhanh cuối tiết (Exit Ticket) để đo lường tiến bộ sau khi học sinh làm phiếu.
2. **Khuyết điểm #2 — Ba tầng phân hóa chưa gắn Thang đo Bloom chuẩn:**
   - Trong `backend/schemas.py`, `TierTask` chưa có trường `bloom_level` hay tiêu chí rubric.
   - Do đó trong `backend/agents/designer.py`, ranh giới giữa *Hỗ trợ / Tiêu chuẩn / Mở rộng* dễ trượt về "có gợi ý / ít gợi ý / số khó hơn" thay vì khác biệt rõ về bậc tư duy nhận thức.
3. **Khuyết điểm #3 — Phiếu học tập học sinh còn hơi mỏng:**
   - Ở lần chạy live `B16` (45 phút, `Critic: 95/100`, `SymPy: 3/3 PASS`), phiếu phát cho từng nhóm học sinh mới có **1 bài tập duy nhất** cho cả hoạt động luyện tập 15 phút (vì mỗi `TierTask` chỉ gồm 1 đề). Khi in thật, mỗi tầng nên có **2–3 câu tăng dần theo bậc Bloom**.
4. **Khuyết điểm #4 — Critic 4 góc nhìn chỉ là kiểm duyệt persona tĩnh:**
   - Trong `backend/agents/critic.py`, 4 góc nhìn (`support`, `standard`, `extension`, `teacher`) hiện sinh nhận xét 1–2 câu trong 1 lượt gọi. Trong báo cáo cần gọi đúng là **Lightweight Persona Audit**, tránh nói quá thành *Classroom Simulation* đa lượt như `EduAgent`/`MathVC` (§3.1 bài báo).
5. **Khuyết điểm #5 — Khoảng trống thực nghiệm định lượng (§5.3 Evaluation Gap):**
   - Bài báo nhấn mạnh nhiều hệ thống EdTech chỉ dừng ở demo mà thiếu đánh giá định lượng. Hiện phần Benchmark (TV5) của nhóm mới chạy chế độ `--mock`, chưa có bảng số liệu thật trên LLM live + Judge độc lập.

---

## 5. Giải đáp câu hỏi của thầy: "Đánh giá năng lực học sinh" & Thang đo Bloom (2001)

### A. Đánh giá năng lực học sinh là gì?
Theo khung *Adaptive Learning* và *Knowledge Tracing* (§4.1–§4.2 của `arXiv:2503.11733v2`), đánh giá năng lực học sinh là **thu thập bằng chứng từ bài làm thực tế** để trả lời 3 câu hỏi:
1. Học sinh đang ở **mức độ nhận thức nào** trên một thang chuẩn (ví dụ: Thang đo Bloom)?
2. Học sinh đang vướng **lỗ hổng kiến thức hoặc sai lầm phổ biến (misconceptions)** nào?
3. **Mức độ tiến bộ trước và sau giờ học** có tăng lên không?

### B. Ánh xạ Thang đo Bloom sửa đổi (2001) ↔ 4 mức Bộ GD&ĐT ↔ 3 tầng **Soạn Toán**

Chương trình GDPT 2018 chuẩn hóa 6 bậc của **Thang đo Bloom sửa đổi (Anderson & Krathwohl, 2001)** thành **4 mức độ đánh giá** cho Toán 10:

| Bậc Bloom (2001) | Mức chuẩn Bộ GD&ĐT | Động từ / Kỹ năng Toán 10 | Ví dụ minh họa (Bài 16: Hàm số bậc hai) | Ánh xạ vào 3 tầng **Soạn Toán** |
|---|---|---|---|---|
| **1. Nhớ** (*Remember*) | **Nhận biết** | Nhận diện, nêu công thức, đọc tọa độ | Xác định hệ số $a, b, c$; nêu công thức đỉnh $x_I = -\frac{b}{2a}$ | **Mức A — Hỗ trợ** *(Nhận biết → Thông hiểu cơ bản, có gợi ý từng bước)* |
| **2. Hiểu** (*Understand*) | **Thông hiểu** | Giải thích, áp dụng trực tiếp dạng quen thuộc | Tìm đỉnh, trục đối xứng, chiều bề lõm của $y = x^2 - 4x + 3$ | **Mức A (mục tiêu đạt) & Mức B — Tiêu chuẩn** |
| **3. Vận dụng** (*Apply*) | **Vận dụng** | Giải bài nhiều bước, lập mô hình quen thuộc | Lập hàm diện tích $S(x) = -2x^2 + 20x$, tìm GTLN và phác họa parabol | **Mức B — Tiêu chuẩn** *(Thông hiểu → Vận dụng chuẩn SGK)* |
| **4. Phân tích** (*Analyze*) | **Vận dụng → Vận dụng cao** | Tìm mối liên hệ, biện luận điều kiện, phát hiện lỗi | Tìm $a, b, c$ khi biết đỉnh và điểm đi qua; so sánh 2 mô hình | **Mức C — Mở rộng** |
| **5. Đánh giá** (*Evaluate*) | **Vận dụng cao** | Kiểm chứng tính hợp lý thực tế, phản biện | Biện luận miền xác định thực tế $0 < x < 10$ ảnh hưởng đến nghiệm tối ưu | **Mức C — Mở rộng** |
| **6. Sáng tạo** (*Create*) | **Vận dụng cao** | Thiết kế bài toán mới, mở rộng mô hình | Tự xây dựng 1 bài toán tối ưu doanh thu/quỹ đạo đưa về hàm bậc hai | **Mức C — Mở rộng** *(câu mở rộng / giao về nhà)* |

### C. Vòng đánh giá năng lực cấp lớp đề xuất (**Formative Bloom Loop — giữ nguyên tắc 0 PII**)

Không cần biến đồ án thành LMS đăng nhập học sinh như `hoctap.space`, hệ thống vẫn trả lời trọn vẹn câu hỏi *"làm sao để đánh giá năng lực"* bằng **4 bước khép kín cấp lớp**:

1. **Đầu giờ — Diagnostic Pre-check (3–5 phút):** Tự sinh **4–6 câu trắc nghiệm chẩn đoán đầu vào** gắn nhãn Bloom (*Nhận biết / Thông hiểu / Vận dụng*) dựa trực tiếp trên `prerequisite_concepts` và `common_misconceptions` của bài học.
2. **Tự động tính hồ sơ lớp (Auto-Profile, không lưu PII):** Giáo viên khảo sát nhanh đầu giờ và chỉ nhập **số lượng học sinh** theo nhóm điểm hoặc số em sai từng câu (tuyệt đối không lưu tên/mã HS). Hệ thống **tự tính `% Hỗ trợ / Tiêu chuẩn / Mở rộng`** và **tự điền `learning_gaps`** cụ thể (ví dụ: *"55% lớp sai câu tìm trục đối xứng → ưu tiên ôn công thức $x_I = -\frac{b}{2a}$ ở Khởi động"*).
3. **Trong tiết — Phiếu 3 tầng gắn nhãn Bloom + Ma trận mục tiêu:** Mỗi tầng có **2–3 câu tăng dần theo bậc Bloom**, kèm **Bảng Ma trận Mục tiêu × Thang đo Bloom** và **Rubric đánh giá** xuất trên giao diện và file DOCX/PDF giáo viên.
4. **Cuối giờ — Exit Ticket (3–5 phút):** Gắn sẵn **3–4 câu kiểm tra nhanh cuối tiết** theo bậc Bloom (kèm đáp án) trong Hoạt động 4 để giáo viên đối chiếu mức đạt chuẩn sau giờ dạy.

---

## 6. Lộ trình cải tiến đề xuất (3 mức ưu tiên)

### Mức 1 — Ưu tiên làm ngay trước khi nộp & bảo vệ *(tác động cao nhất)*

| Hạng mục | Nội dung triển khai cụ thể | Các file chính liên quan |
|---|---|---|
| **1. Tích hợp Thang đo Bloom vào toàn bộ pipeline** | Thêm `bloom_level` (`remember`/`understand`/`apply`/`analyze`/`evaluate`/`create` hoặc 4 mức Bộ GD&ĐT) vào `TierTask`; cập nhật prompt cho Designer phân bậc rõ và Critic kiểm tra độ khớp bậc Bloom; xuất **Bảng Ma trận Mục tiêu × Thang đo Bloom + Rubric** ra UI & DOCX/PDF. | `backend/schemas.py`, `backend/agents/curriculum.py`, `backend/agents/designer.py`, `backend/agents/critic.py`, `backend/exporter.py`, `frontend/` |
| **2. Vòng đánh giá năng lực cấp lớp (Pre-check + Auto-Profile + Exit Ticket)** | Bổ sung endpoint sinh nhanh 4–6 câu Diagnostic Pre-check từ `prerequisite_concepts`/`common_misconceptions`; thêm widget nhập thống kê lớp (0 PII) tự tính `% A/B/C` & `learning_gaps`; gắn Exit Ticket 3–4 câu có đáp án vào Hoạt động 4. | `backend/schemas.py`, `backend/api.py`, `backend/agents/designer.py`, `backend/exporter.py`, `frontend/` |
| **3. Làm dày Phiếu học tập + Quick Prompt Chips** | Nâng mỗi tầng phiếu HS từ 1 bài lẻ lên **2–3 câu tăng dần theo bậc Bloom** (giữ kiểm chứng SymPy cho mọi câu định lượng); học từ `hoctap.space` để thêm các **chip câu hỏi gợi ý nhanh** ở tab `Hỏi đáp theo bài`. | `backend/agents/designer.py`, `backend/exporter.py`, `frontend/` |
| **4. Hoàn tất Benchmark thực nghiệm thật (TV5)** | Chạy thực nghiệm thật với LLM live + Judge độc lập (thay vì `--mock`) để có bảng số liệu định lượng hoàn chỉnh đưa vào báo cáo (lấp khoảng trống *Evaluation* §5.3). | `evaluation/` |

> **Cập nhật 24/12/2026:** kế hoạch benchmark ở hạng mục 4 đã thay đổi (điểm cuối lấy từ 8 bài chưa dùng để chỉnh hệ thống). Xem [cap-nhat-he-thong-va-ke-hoach-tiep-theo.md](cap-nhat-he-thong-va-ke-hoach-tiep-theo.md).

### Mức 2 — Làm thêm nếu dư thời gian
- **Rubric chấm nhanh 3 mức** (Đạt tốt / Đạt / Cần hỗ trợ) trình bày thành bảng gọn ở trang cuối bản Giáo viên DOCX/PDF.
- **Chế độ sinh Ma trận đề kiểm tra 15 phút / 45 phút** theo đúng 4 mức độ nhận thức Bộ GD&ĐT từ cùng nguồn Scoped Hybrid RAG + SymPy.

### Mức 3 — Đưa vào *Limitations & Future Work* trong báo cáo *(không ôm đồm)*
Trích dẫn trực tiếp `arXiv:2503.11733v2` để chứng minh nhóm hiểu rõ bức tranh nghiên cứu và chủ động giới hạn phạm vi:
- **Hệ thống LMS đa vai trò (Học sinh / Phụ huynh đăng nhập làm bài trực tuyến)** như `hoctap.space`.
- **Knowledge Tracing dài hạn cho từng cá nhân học sinh** (*MaCKT*, *CoMTA* — §4.2 của bài báo).
- **Chấm bài viết tay đa phương thức & chẩn đoán lỗi từng bước giải của học sinh** (*ErrorRadar*, *MathCCS* — §4.3 & §5.4 của bài báo).
- **Classroom Simulation đa lượt với nhiều agent học sinh ảo tương tác động** (*EduAgent*, *MathVC* — §3.1 của bài báo).

---

## 7. Gợi ý 3 ý chính khi báo cáo lại với giảng viên hướng dẫn

1. **Định vị rõ ràng:** *"Nhóm định vị **Soạn Toán** ở nhánh §3.3 Curriculum Design (Teaching Assistance) của bài báo `arXiv:2503.11733v2` — giải quyết sâu bài toán chống ảo giác toán học bằng Scoped RAG + SymPy + Critic, khác với hướng LMS đa vai trò như `hoctap.space` (chủ yếu quản lý học tập & chatbot chung, chưa có RAG SGK hay kiểm toán)."*
2. **Thừa nhận thẳng & giải pháp trúng đích:** *"Sau góp ý của thầy, nhóm nhận thấy hai thiếu sót sư phạm lớn nhất là chưa gắn Thang đo Bloom và chưa có khâu đo năng lực đầu vào/cuối giờ. Nhóm sẽ bổ sung **Formative Bloom Loop (0 PII)**: Diagnostic Pre-check → Tự tính `% A/B/C` & lỗ hổng → Phiếu 3 tầng 2–3 câu gắn nhãn Bloom + Ma trận mục tiêu → Exit Ticket."*
3. **Phạm vi nghiên cứu kỷ luật:** *"Các bài toán LMS cá nhân hóa, Knowledge Tracing dài hạn và chấm bài đa phương thức được nhóm xác định rõ trong phần Limitations & Future Work theo §4.2, §4.3 và §5.4 của bài báo, đảm bảo đồ án tập trung sâu và hoàn tất kiểm chứng thực nghiệm định lượng (TV5)."*
