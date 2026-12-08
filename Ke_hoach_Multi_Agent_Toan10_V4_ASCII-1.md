# KẾ HOẠCH TRIỂN KHAI V4.0 — MULTI-AGENT HỖ TRỢ GIÁO VIÊN THIẾT KẾ HOẠT ĐỘNG GIẢNG DẠY PHÂN HÓA

**Phạm vi:** SGK Toán 10, bộ Kết nối tri thức với cuộc sống, tập 1 và tập 2 — Đại số và mở rộng Thống kê–Xác suất; không triển khai các chương Hình học riêng biệt.

**Mục tiêu:** Xây dựng hệ thống chạy end-to-end, giáo viên hỏi đáp theo SGK, yêu cầu tạo/chỉnh sửa giáo án phân hóa, xem trước và tải bộ học liệu. Đánh giá định lượng chất lượng, chi phí và hiệu quả kiểm chứng/sửa lỗi của Multi-agent.

**Thời gian:** 4 tuần dự kiến, nhóm 3–4 thành viên. Không cần huấn luyện LLM, Knowledge Graph, Neo4j hoặc mô hình học sinh ảo độc lập. Kế hoạch này thay thế V3.0; các mốc và chỉ tiêu dưới đây là mục tiêu thiết kế, chưa phải kết quả thực nghiệm.

## 1. Bài toán và đóng góp

- LLM thông thường có thể sinh nội dung vượt phạm vi bài học, bỏ sót mục tiêu, bịa trích dẫn hoặc giải sai toán.
- Ba nhóm học sinh cần mức hỗ trợ khác nhau nhưng chỉ có một giáo viên điều phối.
- Giáo viên cần hỏi đáp, chỉnh giáo án và xuất tài liệu sử dụng được, thay vì chỉ nhận một đoạn văn bản.

Ba điểm nhấn kỹ thuật: **Structured Scoped RAG**, **Multi-agent + Shared Core/Tiered Scaffolding**, **Validated Local Repair**. Giao diện chat và xuất học liệu là phần ứng dụng. Không tuyên bố tính mới khoa học hoặc hiệu quả học tập thực tế khi chưa có bằng chứng.

## 2. Phạm vi dữ liệu cả hai tập

Sử dụng đúng một bộ sách và một phiên bản ấn hành do nhóm xác nhận. Không giới hạn 10 bài như V3. Danh mục dưới đây gồm 16 bài chính thuộc 6 chương; bổ sung các mục luyện tập chung, bài tập cuối chương và hoạt động thực hành liên quan trong các chương đó. Đại số cốt lõi gồm 11 bài; Thống kê–Xác suất gồm 5 bài bổ sung, được gắn nhãn riêng. Không coi đây là toàn bộ môn Toán 10 vì đã loại các chương Hình học.

| Tập | Chương | Bài chính | Mạch |
|---|---|---|---|
| 1 | I — Mệnh đề và tập hợp | 1. Mệnh đề; 2. Tập hợp và các phép toán trên tập hợp | Đại số |
| 1 | II — Bất phương trình và hệ bất phương trình bậc nhất hai ẩn | 3. Bất phương trình bậc nhất hai ẩn; 4. Hệ bất phương trình bậc nhất hai ẩn | Đại số |
| 1 | V — Các số đặc trưng của mẫu số liệu không ghép nhóm | 12. Số gần đúng và sai số; 13. Các số đặc trưng đo xu thế trung tâm; 14. Các số đặc trưng đo độ phân tán | Thống kê |
| 2 | VI — Hàm số, đồ thị và ứng dụng | 15. Hàm số; 16. Hàm số bậc hai; 17. Dấu của tam thức bậc hai; 18. Phương trình quy về phương trình bậc hai | Đại số |
| 2 | VIII — Đại số tổ hợp | 23. Quy tắc đếm; 24. Hoán vị, chỉnh hợp và tổ hợp; 25. Nhị thức Newton | Đại số |
| 2 | IX — Tính xác suất theo định nghĩa cổ điển | 26. Biến cố và định nghĩa cổ điển của xác suất; 27. Thực hành tính xác suất theo định nghĩa cổ điển | Xác suất |

Ngoài phạm vi: chương III (hệ thức lượng trong tam giác), IV (vectơ), VII (tọa độ trong mặt phẳng). Tuy vậy, đồ thị hàm số, trục số, biểu đồ thống kê và miền nghiệm của bất phương trình vẫn thuộc phạm vi, cần giữ khi xử lý học liệu. Các hoạt động liên môn ngoài sáu chương chỉ thêm nếu nhóm có học liệu và thời gian. Mục lục tham chiếu: [Tập 1](https://sgkai.app/sach/sgk-toan-10-tap-mot-4714886467), [Tập 2](https://sgkai.app/sach/sgk-toan-10-tap-hai-4714894857), [đối chiếu mục lục hai tập](https://tailieumoi.vn/bai-viet/13544/giai-sgk-toan-10-ket-noi-tri-thuc-giai-toan-10-giai-toan-lop-10-giai-bai-tap-toan-10-hay-nhat-giai-toan-10-tap-1-tap-2-ket-noi-tri-thuc). Nhóm cần đối chiếu số trang, tên bài và yêu cầu cần đạt với bản sách thực tế trước khi khóa dữ liệu. Chỉ dùng tài liệu có quyền sử dụng; không đưa nguyên văn toàn bộ SGK lên repo công khai.

## 3. Kiến trúc hệ thống end-to-end

Sơ đồ văn bản thuần túy dưới đây có thể đọc trực tiếp trong mọi trình xem Markdown, không cần Mermaid hoặc ảnh đính kèm.

```text
              [Streamlit UI: Chat / Tạo / Chỉnh sửa giáo án]
                                  |
                                  v
                 [Request Router + Classroom Profile]
                                  |
                                  v
[SGK 2 tập + Syllabus JSON] --> [Structured Scoped RAG]
[FAISS + Metadata] -----------> (Full Lesson + Dense Retrieval)
                                  |
                    +-------------+-------------+
                    |                           |
                 (Hỏi đáp)             (Tạo / Chỉnh sửa)
                    v                           v
          [Q&A: Trả lời có nguồn]     [1. Curriculum Agent]
                    |                 (CLO + Kiến thức + Thời lượng)
                    v                           |
              [Chat UI]                         v
[Hồ sơ lớp học] -------------> [2. Lesson Designer] <--------+
                               (Giáo án + 3 tầng phân hóa)    |
                                          |                  |
                                          v                  | Patch cục bộ
                               [Python Validators]           | theo activity_id
                               (Schema + Time + Citation     | tối đa 2 lần
                                + SymPy)                     |
                                          |                  |
                                          v                  |
                               [3. Critic Agent]             |
                               (Đánh giá theo 4 góc nhìn)     |
                                          |                  |
                                          v                  |
                                  [Đạt yêu cầu?] -- Không ---+
                                          |          (còn lượt sửa)
                               Đạt / Hết lượt sửa
                                          |
                                          v
                         [Best Valid Version / Cảnh báo]
                                          |
                                          v
                               [Streamlit Preview]
                         (Giáo án + Phiếu học tập + Đáp án)
                                          |
                                          v
                            [Export DOCX / PDF / Markdown]
```

Q&A là một chế độ của Curriculum/LLM client, không phải tác tử chính thứ tư. Router ưu tiên nút chế độ người dùng chọn; phân loại ý định bằng luật/LLM structured output chỉ khi ở chế độ chat tự do. LangGraph là đồ thị điều phối, không phải Knowledge Graph. Có thể dùng Python thuần làm bản thử trước khi ghép LangGraph.

## 4. Luồng sử dụng và UI

### 4.1. Bố cục Streamlit

| Khu vực | Chức năng |
|---|---|
| Sidebar | Chọn tập/chương/bài, mục tiêu, thời lượng, sĩ số, tỷ lệ ba nhóm, lỗ hổng kiến thức, thiết bị |
| Tab Chat | Hỏi nội dung SGK, đề xuất hoạt động, giải thích bài tập; trả lời có nguồn |
| Tab Tạo giáo án | Form hoặc yêu cầu tự nhiên; xác nhận cấu hình, chạy 3 agent, hiện trạng thái |
| Tab Giáo án | Xem mục tiêu, bảng tiến trình, phiếu ba tầng, đáp án, nguồn, cảnh báo; chỉnh sửa qua chat hoặc form |
| Tab Lịch sử | Phiên bản giáo án, lỗi và phần đã sửa, tải lại kết quả |

```text
┌──────────────────────────────────────────────────────────────────┐
│ AI Lesson Planner — Toán 10 KNTT                                │
├──────────────────────┬───────────────────────────────────────────┤
│ Tập 2 / Chương VI    │ Chat | Tạo giáo án | Xem trước | Lịch sử  │
│ Bài 16               │ GV: Soạn tiết 45 phút, lớp yếu về hàm số. │
│ 45 phút / 40 HS      │ AI: Đã xác định bài và cấu hình lớp.      │
│ 30% / 50% / 20%      │ [Tạo giáo án]                             │
│ Lỗ hổng kiến thức    │ RAG ✓  Curriculum ✓  Designer ✓  Critic…   │
│ Thiết bị / mục tiêu  │ ───────────────────────────────────────── │
│                      │ Mục tiêu | Tiến trình | Phiếu | Đáp án     │
│                      │ [Nguồn SGK] [Chỉnh sửa] [DOCX] [PDF] [MD]  │
└──────────────────────┴───────────────────────────────────────────┘
```

### 4.2. Ba luồng chức năng

1. **Hỏi đáp:** câu hỏi → xác định bài/chương hoặc tìm toàn bộ phần được hỗ trợ → retrieval → trả lời + nguồn. Nếu chọn bài cụ thể, áp dụng giới hạn bài đang học; hỏi toàn bộ sách là chế độ tra cứu, không tự áp dụng ràng buộc tiết học. Thiếu nguồn thì nói chưa đủ căn cứ; không tạo giáo án khi chỉ hỏi đáp.
2. **Tạo giáo án:** yêu cầu tự nhiên hoặc form → chuẩn hóa cấu hình → giáo viên xác nhận trường còn thiếu → RAG → ba agent → xem trước → tải file. Không cần người dùng nhập lại mọi thông tin đã có trong session.
3. **Chỉnh sửa:** ví dụ “thêm ví dụ trực quan cho nhóm cơ bản” → tìm `activity_id` → Designer sửa đúng hoạt động → chạy lại validator và Critic toàn giáo án → lưu version mới. Nếu đổi bài, mục tiêu, thời lượng hoặc cấu hình toàn lớp, chạy lại Curriculum và Designer, không ép sửa cục bộ. Giáo viên có thể quay về version cũ.

Lưu session theo `session_id` và `plan_id`; không ghi dữ liệu cá nhân học sinh, chỉ dùng hồ sơ nhóm. Không cho phép văn bản trong SGK tự điều khiển agent hoặc thực thi code.

## 5. Pipeline dữ liệu offline và Structured Scoped RAG

### 5.1. Chuẩn hóa dữ liệu

1. Nhập PDF hai tập, lưu metadata phiên bản và trang in/trang PDF.
2. Tách theo chương/bài bằng mục lục và kiểm tra thủ công. Ưu tiên PyMuPDF với trang text sạch; dùng MinerU/Marker hoặc Vision LLM khi công thức/bảng/biểu đồ bị lỗi. Giữ ảnh/crop cần thiết và mô tả thay thế được rà soát.
3. Lưu Markdown + LaTeX cho từng bài và mục ôn tập. Rà soát công thức, bảng, dấu bất đẳng thức, chỉ số và số trang; chia công việc theo chương.
4. Chunk theo định nghĩa, ví dụ, hoạt động, bài tập, bảng và hình. Không cắt ngang một ví dụ; đoạn quá dài chia có metadata liên kết. Gắn ID ổn định theo số bài thực tế (không đánh lại L01–L16).
5. Xây `syllabus_index.json` từ yêu cầu cần đạt, đề cương/phân phối chương trình thực tế và SGK. LLM có thể đề xuất nháp; nhóm/giáo viên rà soát. Không tự nhận mục tiêu AI sinh là chuẩn chính thức. Không cần đồ thị hoặc suy luận bắc cầu tiên quyết.
6. Embedding các chunk và build FAISS; lưu mapping ID, phiên bản, hash dữ liệu để tái lập.

Ví dụ metadata (minh họa, trang thực tế sẽ lấy từ tài liệu):

```json
{
  "chunk_id": "T2_B16_EX02",
  "volume": 2,
  "chapter": "VI",
  "lesson_id": "B16",
  "lesson_order": 16,
  "block_type": "worked_example",
  "printed_page": null,
  "pdf_page_index": null,
  "content_md": "Ví dụ minh họa được trích và rà soát từ nguồn",
  "asset_ids": []
}
```

Ví dụ syllabus (mục tiêu minh họa, không phải trích nguyên văn chuẩn đầu ra):

```json
{
  "lesson_id": "B16",
  "volume": 2,
  "chapter": "VI",
  "title": "Hàm số bậc hai",
  "objectives": [{"id": "B16_O1", "text": "Xác định đỉnh và trục đối xứng của parabol", "status": "draft"}],
  "prerequisite_lessons": ["B15"],
  "prerequisite_concepts": ["Hệ tọa độ Oxy", "Khái niệm hàm số"],
  "common_misconceptions": ["Nhầm dấu trong công thức hoành độ đỉnh"],
  "forbidden_future_concepts": ["Đạo hàm", "Tích phân"]
}
```

### 5.2. Retrieval hai tầng

- **Tầng 1:** nạp nội dung bài được chọn theo metadata, ưu tiên mọi định nghĩa/ví dụ chính. Nếu vượt context budget, chia theo tiết hoặc chọn đoạn theo mục tiêu; báo rõ phạm vi đã nạp. Không hứa bỏ sót 0% chỉ vì nạp đủ văn bản.
- **Tầng 2:** dùng Dense Retrieval (FAISS + embedding đa ngôn ngữ, ví dụ BGE-M3) cho kiến thức nền. Xác định tập bài được phép từ thứ tự giảng dạy đã cấu hình, danh sách tiên quyết và kiến thức nền giáo viên khai báo. Lọc ứng viên trước xếp hạng (hoặc lọc rồi truy xuất bù), lấy top-k khoảng 3–5, loại trùng. Mục ôn chương cho phép các bài trong chương đã học. Kiến thức nền ngoài sáu chương dùng ghi chú đã xác nhận, không tự tạo nguồn SGK.
- **Q&A:** có thể tra toàn bộ kho nếu giáo viên không giới hạn bài; trích dẫn đúng nguồn. Khi sinh giáo án, mặc định không truy xuất bài tương lai. Lọc metadata không ngăn tuyệt đối LLM tự sinh kiến thức ngoài khung; cần Critic.
- **Nâng cấp tùy kết quả:** BM25 + RRF hoặc reranker chỉ nếu pilot cho thấy Dense Retrieval bỏ sót thuật ngữ/công thức. Không đưa vào critical path.

Pseudocode:

```python
current = store.get_lesson_blocks(lesson_id)
allowed = resolve_allowed_lessons(syllabus, lesson_id, teaching_order)
background = dense_search(query=learning_gaps, allowed_ids=allowed, k=5)
context = pack_context(current, background, token_budget)
```

## 6. Thiết kế 3 agent chính

| Agent | Đầu vào | Nhiệm vụ | Đầu ra |
|---|---|---|---|
| Curriculum Architect | Context RAG, mục tiêu đã xác nhận, hồ sơ lớp | Khóa mục tiêu, phạm vi, kiến thức nền, nguồn và thời lượng; chia bài nhiều tiết khi cần | `CurriculumSpec` |
| Lesson & Scaffolding Designer | CurriculumSpec, hồ sơ lớp, context, lỗi cần sửa | Tạo hoạt động, nhiệm vụ chung, 3 mức hỗ trợ, đáp án và phương án điều phối | `LessonPlan` hoặc `ActivityPatch` |
| Critic & Persona Auditor | Giáo án, nguồn, CurriculumSpec, lỗi validator | Đánh giá tính đúng, bám sát, phân hóa và khả thi; định vị lỗi, hướng sửa | `ReviewResult` |

Dùng cùng một LLM backbone cho ba agent; khác system prompt, schema và trách nhiệm. Curriculum không tự ý thay chuẩn đầu ra đã được giáo viên xác nhận. Designer không bịa source ID; Critic chỉ nêu lỗi, không tự ghi đè giáo án. Q&A dùng cùng client và prompt hỏi đáp riêng.

Critic kiểm tra bốn góc nhìn: nhóm cần hỗ trợ (có bước nhắc nền, gợi ý), nhóm tiêu chuẩn (chỉ dẫn rõ), nhóm mở rộng (tăng chiều sâu trong phạm vi), giáo viên (điều phối một lớp, thiết bị và thời lượng). Đây là phản hồi giả định, không phải mô phỏng chính xác hành vi học sinh hay thời gian làm bài.

## 7. Shared Core – Tiered Scaffolding

Tất cả học sinh làm một nhiệm vụ trọng tâm, cùng điểm chốt kiến thức. Ba phiếu khác nhau ở mức gợi ý và độ sâu, không tạo ba tiết học độc lập. Giáo viên có thể đổi nhóm theo bài học; dùng nhãn A/B/C hoặc Hỗ trợ/Tiêu chuẩn/Mở rộng thay vì dán nhãn học sinh yếu/giỏi.

Ví dụ tự tạo: Bài 16, hàm số $y=x^2-4x+3$. Nhiệm vụ chung: xác định đỉnh và phác đồ thị.

| Tầng | Thiết kế |
|---|---|
| A — Hỗ trợ | Cho công thức, bảng giá trị khuyết, từng bước tính đỉnh |
| B — Tiêu chuẩn | Tự tính đỉnh, trục đối xứng, giao trục và phác đồ thị |
| C — Mở rộng | Giải thích giá trị nhỏ nhất bằng dạng bình phương hoàn chỉnh; so sánh khi dịch đồ thị |

Đáp án chung: đỉnh (2; -1), trục x=2. Mở rộng chỉ dùng kiến thức đã xác nhận trong phạm vi. Tiết 45 phút: khởi động 5, hình thành 12, luyện tập 15, vận dụng/chốt 8, đệm 5 phút. Không cộng thời lượng từng nhóm chạy song song thành ba hoạt động nối tiếp. Có thể sinh 2–3 phương án Live Pivot (ví dụ thêm gợi ý hoặc bỏ bài mở rộng nếu lớp chậm); không làm điều khiển lớp học thời gian thực.

## 8. Kiểm chứng bằng Python và SymPy

| Validator | Kiểm tra |
|---|---|
| Schema | JSON hợp lệ, ID duy nhất, trường bắt buộc và enum đúng |
| Time | Tổng phút hoạt động + buffer không vượt ngân sách; `buffer = ceil(0.1 * duration)` mặc định |
| Profile | Tỷ lệ ba nhóm = 100%, sĩ số/thời lượng hợp lệ, đủ các tầng được yêu cầu |
| Objective | ID mục tiêu tồn tại và có hoạt động liên kết; Critic xác nhận nội dung thực sự bao phủ |
| Citation | ID tồn tại, thuộc tập nguồn được phép; số trang lấy từ metadata, không lấy từ LLM |
| Scope | Danh sách từ khóa/khái niệm cấm là tín hiệu; Critic kiểm tra ngữ cảnh (không kết luận chỉ bằng regex) |
| Math | Hàm kiểm chứng theo dạng bài được hỗ trợ; kiểm tra đầu vào, đáp án, timeout |

Không thực thi `eval`, code hay biểu thức SymPy tùy ý do LLM sinh. Dùng whitelist `problem_type` và tham số có kiểu rõ ràng; kiểm tra tính khớp giữa đề bài hiển thị và tham số, ưu tiên render đề từ tham số với các dạng hỗ trợ.

| Giai đoạn | Dạng bài kiểm chứng |
|---|---|
| P0 | Tọa độ đỉnh parabol; nghiệm phương trình bậc hai (tập nghiệm thực); tổ hợp/chỉnh hợp; tính giá trị biểu thức số đơn giản |
| P1 | Tập hợp hữu hạn, nhị thức Newton, số trung bình/trung vị, xác suất hữu hạn có dữ kiện rõ ràng, kiểm tra điểm thuộc miền nghiệm |
| Ngoài verifier tự động ban đầu | Chứng minh, bài toán lời văn phức tạp, biểu diễn miền nghiệm/đồ thị tùy ý, lời giải mở |

Ví dụ hợp đồng kiểm chứng:

```json
{"problem_type":"quadratic_vertex","params":{"a":1,"b":-4,"c":3},"expected_answer":{"x":2,"y":-1}}
```

Python tính độc lập từ `params`, so sánh chính xác bằng số hữu tỉ khi khả thi. Mọi câu có trạng thái `PASS`, `FAIL`, `UNSUPPORTED` hoặc `ERROR`; unsupported không được tính là pass, chuyển kiểm tra ngữ nghĩa và rà soát người dùng. Tách rõ tỷ lệ kiểm chứng được và tỷ lệ đáp án đúng trong báo cáo.

## 9. Surgical Patch, Rollback và state machine

```text
                    [Draft v0]
                         |
                         v
           +--> [Schema + Luật cứng]
           |             |
           |             v
           |    [Critic đánh giá toàn giáo án]
           |             |
           |             v
           |       [Có lỗi chặn?] -- Không --> [Lưu bản đạt]
           |             |                           |
           |            Có                           |
           |             v                           |
           |       [Còn lượt sửa?] -- Không --> [Chọn bản tốt nhất
           |             |                       + Cảnh báo]
           |            Có                           |
           |             v                           |
           |    [Patch theo activity_id]             |
           |             |                           |
           |             v                           |
           +----[Merge + Kiểm tra diff]              |
                                                     v
                                           [Xem trước / Xuất file]
```

- Lưu v0, v1, v2 với lỗi, điểm và diff. Patch chỉ cập nhật ID/trường được chỉ định; từ chối ID lạ, thiếu hoặc xóa dữ liệu ngoài phạm vi. Nếu lỗi mang tính toàn cục, cho phép patch nhiều hoạt động liên quan hoặc tái lập kế hoạch trong giới hạn lượt.
- Mỗi phiên bản mới **đều phải** chạy validator và Critic, kể cả lần sửa cuối. Dừng sớm khi hết lỗi chặn. Ưu tiên phiên bản không có lỗi hard/critical, sau đó ít lỗi major, điểm chất lượng cao hơn; không chọn chỉ theo số lỗi thô.
- Nếu hết lượt mà mọi phiên bản đều lỗi chặn, trả `NEEDS_REVIEW`, hiển thị lỗi và cho tải bản nháp có cảnh báo; không gọi là đã kiểm chứng đầy đủ. Không tự sửa bản đã được giáo viên xác nhận mà không tạo phiên bản mới.

```python
plan = designer.draft(spec, context, profile)
versions = []
for attempt in range(3):  # v0 + tối đa hai lần sửa
    hard = validate(plan, spec, context)
    review = critic.review(plan, spec, context, hard)
    versions.append(snapshot(plan, hard, review))
    if passes(hard, review) or attempt == 2:
        break
    patch = designer.patch(plan, review, hard)
    plan = merge_allowed_fields(plan, patch)
return choose_reviewed_version(versions)
```

Trong code thực tế, thêm retry có giới hạn cho lỗi schema/API, timeout, fallback phiên bản đã đánh giá nếu patch không hợp lệ, thống kê riêng lỗi kỹ thuật. Không lặp vô hạn.

## 10. Hợp đồng dữ liệu

Pydantic v2, typed structured output. Ví dụ khung rút gọn; bổ sung validator nghiệp vụ riêng.

```python
from typing import Literal
from pydantic import BaseModel, Field

class ClassroomProfile(BaseModel):
    class_size: int = Field(gt=0)
    duration_min: int = Field(gt=0)
    basic_pct: int = Field(ge=0, le=100)
    standard_pct: int = Field(ge=0, le=100)
    advanced_pct: int = Field(ge=0, le=100)
    learning_gaps: list[str] = Field(default_factory=list)
    equipment: list[str] = Field(default_factory=list)

class TierTask(BaseModel):
    tier: Literal['support', 'standard', 'extension']
    task: str
    hints: list[str] = Field(default_factory=list)
    answer: str
    verification: dict | None = None  # thay bằng discriminated union cho mỗi dạng toán

class Activity(BaseModel):
    activity_id: str
    phase: str
    title: str
    duration_min: int = Field(gt=0)
    objective_ids: list[str]
    source_chunk_ids: list[str]
    teacher_action: str
    student_action: str
    shared_core: str | None = None
    tiers: list[TierTask] = Field(default_factory=list)

class LessonPlan(BaseModel):
    lesson_id: str
    title: str
    duration_min: int = Field(gt=0)
    buffer_min: int = Field(ge=0)
    activities: list[Activity]
    pivot_rules: list[str] = Field(default_factory=list)

class Issue(BaseModel):
    severity: Literal['critical', 'major', 'minor']
    code: str
    activity_id: str | None = None
    field_path: str | None = None
    evidence: str
    suggestion: str
```

Các schema khác: `CurriculumSpec`, `ReviewResult`, `ActivityPatch`, `ChatAnswer`, `RunMetadata`. State LangGraph chứa request, profile, retrieved context IDs, spec, plan, review, history, attempt, status, token usage. Lưu schema version; cấu hình model, prompt version và dataset hash trong log.

## 11. Xuất giáo án trực quan

Dùng một JSON giáo án chuẩn làm nguồn duy nhất cho preview và exporter. Không gọi LLM lần nữa chỉ để đổi định dạng vì có thể thay đổi nội dung đã kiểm chứng.

- **DOCX (P0):** trang đầu có tên bài, thông tin lớp, mục tiêu, chuẩn bị; bảng tiến trình gồm thời gian, giáo viên làm gì, học sinh làm gì, sản phẩm dự kiến; phiếu học tập ba tầng có ngắt trang; đáp án riêng; danh mục nguồn theo tập/bài/trang; trạng thái kiểm tra và cảnh báo. Có thể bổ sung mẫu theo yêu cầu của giáo viên.
- **Markdown (P0):** giữ công thức LaTeX, dễ chỉnh sửa và quản lý phiên bản.
- **PDF (P1):** ưu tiên chuyển từ DOCX qua LibreOffice headless hoặc dùng HTML → PDF, kiểm tra font tiếng Việt, công thức và ngắt trang. Không tuyên bố DOCX/PDF hỗ trợ mọi công thức ngay: MVP có thể render công thức phức tạp thành ảnh rõ hoặc dùng OMML sau khi kiểm thử; giữ LaTeX trong Markdown. Nếu PDF chưa ổn định, DOCX + MD vẫn là đầu ra bàn giao bắt buộc.
- **Biểu đồ/đồ thị:** render bằng hàm matplotlib từ tham số đã xác thực ở các dạng hỗ trợ; không chạy mã vẽ tùy ý của LLM. Đồ thị tự do và hình học ngoài phạm vi.

File ví dụ: `Toan10_T2_B16_Giao_an_v2.docx`, `Toan10_T2_B16_Phieu_hoc_tap.pdf`. Giáo viên có thể tải giáo án kèm đáp án hoặc phiếu không kèm đáp án để phát cho học sinh. Kiểm tra file mở được, không lộ đáp án trong phiếu học sinh, nguồn trang và nội dung nhất quán với preview.

## 12. Thực nghiệm và đánh giá

### 12.1. Dataset

Hỗ trợ toàn bộ 16 bài ở sản phẩm không đồng nghĩa phải benchmark mọi tổ hợp. Pilot dùng 3 bài × 2 hồ sơ × 4 cấu hình = 24 giáo án để debug. Tập đánh giá cuối dùng 8 bài khác pilot nếu khả thi, phủ đủ hai tập và các mạch × 3 hồ sơ × 5 cấu hình = 120 giáo án. Mở rộng toàn bộ 16 bài × 3 hồ sơ × 5 cấu hình = 240 nếu ngân sách cho phép; tránh dùng dữ liệu chỉnh prompt làm bằng chứng chính. Kiểm thử smoke end-to-end tối thiểu một lần cho từng bài chính và từng mục ôn tập hỗ trợ.

| Profile | Phân bố cơ bản / chuẩn / nâng cao | Ràng buộc |
|---|---|---|
| A | 60 / 30 / 10 | 42 HS, hổng một kiến thức nền, bảng phấn |
| B | 30 / 50 / 20 | 40 HS, có máy chiếu |
| C | 10 / 30 / 60 | 35 HS, có máy chiếu, cần mở rộng |

Mặc định 45 phút; bổ sung các case 90 phút hoặc bài chia nhiều tiết vào smoke test. Q&A: tối thiểu 24 câu có đáp án/nguồn chuẩn (mỗi chương 4 câu), thêm câu ngoài phạm vi, câu mơ hồ và câu hỏi nối tiếp. UI: tạo, sửa, tải file, lỗi API, thiếu nguồn, rollback.

### 12.2. Baseline

| ID | Cấu hình |
|---|---|
| B1 | Single LLM, không RAG |
| B2 | Single LLM + Flat RAG |
| B3 | Single LLM + Structured Scoped RAG + Self-Refine |
| B4 | Curriculum + Designer + Structured Scoped RAG, không Critic/repair |
| B5 | Full V4: 3 agent + validators + surgical patch/rollback |

Tất cả dùng cùng model/version, mục tiêu, hồ sơ lớp, output schema và cấu hình sinh tương đương. B3 dùng cùng nguồn với B5; điều chỉnh ngân sách token/lượt gọi nếu muốn so sánh compute-matched, báo cáo mức chênh nếu không cân bằng được. B4 vs B5 đo hiệu quả cả cụm kiểm chứng–sửa lỗi, không tách riêng tác động mỗi thành phần. Khi đủ thời gian, đối chứng full rewrite vs local patch trên cùng draft và lỗi; giữ cùng số lần sửa và ngân sách. Tập pilot 4 cấu hình ưu tiên B1/B2/B4/B5; B3 bổ sung ở benchmark cuối.

### 12.3. Metrics và đánh giá độc lập

| Nhóm | Chỉ số | Cách đo |
|---|---|---|
| RAG | Recall@k / Scope leakage | Tập câu truy xuất có ID nguồn chuẩn; tỷ lệ chunk ngoài tập được phép |
| Hard | Constraint pass rate | Tỷ lệ giáo án qua schema, thời lượng, tầng, ID hợp lệ |
| Nguồn | Citation existence / support | Tồn tại ID (code); nguồn thực sự hỗ trợ nội dung (judge/người) |
| Mục tiêu | Objective coverage | Số mục tiêu thực sự đáp ứng / số mục tiêu bắt buộc |
| Phạm vi | Out-of-scope rate | Tỷ lệ giáo án có kiến thức vượt khung được xác nhận; tách lỗi regex |
| Toán | Verifier coverage / Answer correctness | Tỷ lệ câu được kiểm chứng; tỷ lệ đúng trên câu được kiểm chứng; chấm mẫu phần còn lại |
| Sư phạm | Alignment / Differentiation / Practicality | Rubric 15 tiêu chí nhị phân: 5 bám sách, 5 phân hóa, 5 khả thi |
| Repair | Repair success, regression, change rate | Giảm lỗi, lỗi mới, tỷ lệ nội dung ngoài vùng patch bị đổi |
| Chi phí | Latency p50/p95, tokens, API cost | Đo end-to-end và từng agent; tách retry; lưu giá API tại thời điểm chạy |
| Q&A | Correctness, citation support, abstention | Đối chiếu đáp án và nguồn chuẩn, kiểm tra từ chối khi thiếu nguồn |

Judge độc lập (ưu tiên model khác backbone), chấm mù tên phương pháp, xáo trộn thứ tự, cung cấp cùng nguồn và rubric. Không dùng Critic nội bộ làm giám khảo duy nhất. Mời giáo viên/người có chuyên môn chấm mù 15–24 mẫu phân tầng theo phương pháp; nếu không có giáo viên thì báo cáo đúng giới hạn. Cohen's kappa cho nhãn nhị phân của hai người/bộ chấm, Spearman cho tương quan thứ hạng điểm; không đánh đồng hai chỉ số. Báo cáo trung bình, độ phân tán và số mẫu; không bịa điểm mục tiêu hoặc kết quả. Nếu có điều kiện lặp một tập con với seed/lượt sinh khác để kiểm tra ổn định.

## 13. Tech stack và cấu trúc source

| Thành phần | Công nghệ |
|---|---|
| Core | Python 3.11/3.12, Pydantic v2, LangGraph |
| LLM | Một API có structured output; chọn model sau pilot, cấu hình qua `.env` |
| Data | PyMuPDF + parser/Vision tùy trang, Markdown/LaTeX, JSON/JSONL |
| RAG | FAISS + embedding đa ngôn ngữ (BGE-M3 hoặc embedding nhẹ/API) |
| Validation | Python, SymPy, pytest, matplotlib cho dạng đồ thị cố định |
| UI | Streamlit chat, tabs, session state, progress/trace |
| Export | python-docx, Markdown; PDF converter tùy môi trường |
| Storage | SQLite cho session/version/log hoặc JSON ở bản CLI |
| Deployment | requirements khóa version; Docker đơn container nếu ổn định |

Không bắt buộc GPU nếu gọi API; embedding có thể chạy CPU hoặc API. Khóa API trong biến môi trường, tránh log bí mật. Cache chỉ dữ liệu retrieval/embedding theo phiên bản, không trộn hồ sơ lớp giữa session. Retry exponential backoff có giới hạn, rate limit và timeout.

```text
math10-multi-agent/
├── app.py
├── README.md
├── requirements.txt
├── .env.example
├── data/
│   ├── raw_pdfs/              # không commit sách nếu chưa được phép
│   ├── cleaned_markdown/T1/
│   ├── cleaned_markdown/T2/
│   ├── assets/
│   ├── syllabus_index.json
│   ├── chunks.jsonl
│   └── test_cases.jsonl
├── indexes/
├── src/
│   ├── schemas.py
│   ├── ingest.py
│   ├── retrieval.py
│   ├── router.py
│   ├── qa.py
│   ├── llm_client.py
│   ├── agents/{curriculum,designer,critic}.py
│   ├── validators.py
│   ├── math_verifier.py
│   ├── graph.py
│   ├── patching.py
│   ├── storage.py
│   └── exporter.py
├── evaluation/{baselines,run_benchmark,analyze_results}.py
├── evaluation/judge_rubric.md
├── tests/
└── Dockerfile                 # tùy chọn
```

## 14. Tiến độ 4 tuần và phân công

| Tuần | Công việc | Definition of Done |
|---|---|---|
| 1 | Khóa schema và phạm vi; xử lý song song hai tập; prototype RAG, chat và 3 agent bằng 2–3 bài | Có một luồng CLI sinh giáo án; metadata và mẫu syllabus thống nhất; phần đầu SGK đã kiểm tra |
| 2 | Hoàn thành kho 16 bài + mục luyện tập/ôn chương; scoped retrieval; LangGraph, validator và patch | Chạy end-to-end ít nhất 3 bài thuộc hai tập; smoke retrieval tất cả bài; kiểm tra phiên bản cuối |
| 3 | Streamlit chat/tạo/chỉnh; export DOCX/MD; thêm verifier, pilot 24 giáo án; kiểm tra toàn bộ bài | App chạy ổn định, mở file đúng; lỗi/cảnh báo hiển thị; khóa prompt và tập đánh giá |
| 4 | Benchmark 120 giáo án (hoặc mức tối thiểu), chấm độc lập, sửa bug, PDF nếu ổn định, báo cáo/đóng gói | Demo tái lập được, kết quả có log và limitations, repo có hướng dẫn chạy |

| Vai trò | Trách nhiệm |
|---|---|
| Data & RAG | Chia hai tập theo chương cho cả nhóm hỗ trợ rà soát; chunk, syllabus, index, unit tests retrieval |
| Agent & Verification | Prompt, schema, LangGraph, patch/rollback, math verifier |
| App & Export | Chat, form, preview, phiên bản, DOCX/MD/PDF, tích hợp |
| Evaluation & Integration | Baselines, rubric, test cases, chi phí, QA, CI và báo cáo |

Nhóm 3 người có thể gộp Evaluation với Data/App nhưng chia công việc rà soát sách cho mọi người. Mỗi thành viên có trách nhiệm unit test module mình. Tích hợp sớm, không đợi toàn bộ sách được làm sạch mới code agent; dùng fixture và mock LLM trong test.

## 15. Phạm vi ưu tiên và rủi ro

| Mức | Hạng mục |
|---|---|
| P0 — Bắt buộc | Hai tập, 16 bài chính + luyện tập/ôn chương thuộc phạm vi; syllabus JSON; scoped dense RAG; 3 agent; Python validators; local repair có rollback; chat + tạo/chỉnh + preview; DOCX/MD; benchmark tối thiểu |
| P1 — Sau khi P0 ổn | PDF, mở rộng dạng toán kiểm chứng, nguồn xem trực tiếp, Live Pivot, trace chi tiết, SQLite/Docker nếu chưa triển khai, benchmark 120+ |
| P2 — Chỉ khi có nhu cầu | BM25/RRF/reranker, upload PDF ngoài thư viện có bước duyệt, benchmark 240, xuất đồ thị nâng cao |
| Không triển khai | Neo4j/KG, prerequisite DAG, student swarm, fine-tuning, quản lý học sinh cá nhân, Exit Ticket/Mastery State dài hạn, React riêng |

Rủi ro chính: lỗi công thức/ảnh khi parse → rà soát offline; sai mục tiêu → xác nhận bằng nguồn; prompt injection từ tài liệu → coi tài liệu là dữ liệu; hallucination → nguồn + critic + cảnh báo; API lỗi/quota → retry/caching/pilot; verifier sai dạng → whitelist và trạng thái unsupported; lỗi hồi quy → patch giới hạn, đánh giá lại, rollback; UI quá tải → Streamlit đơn giản trước; thiếu thời gian chấm → benchmark tối thiểu 5 bài × 3 profile × 4 cấu hình = 60 giáo án, nêu rõ phương pháp bị lược bỏ và không tuyên bố kết quả trên toàn chương trình.

## 16. Checklist bàn giao và tiêu chí nghiệm thu

- [ ] Tập 1 và tập 2 được rà soát, đủ 16 bài chính trong phạm vi và các mục luyện tập/ôn chương liên quan; danh mục nguồn, phiên bản, trang đúng.
- [ ] Metadata filter không đưa bài ngoài tập được phép vào giáo án trong unit tests; Q&A xử lý câu không có nguồn.
- [ ] 3 agent chạy end-to-end; có trạng thái lỗi API/schema; patch tối đa 2 lần và không bỏ kiểm định phiên bản cuối.
- [ ] Có giáo án và phiếu ba tầng cùng mục tiêu, đáp án riêng, thời lượng hợp lệ hoặc cảnh báo.
- [ ] UI hỗ trợ hỏi đáp, tạo giáo án, xem trước, chỉnh sửa, xem nguồn, tải DOCX/MD; PDF là mục tiêu P1.
- [ ] Smoke test tất cả bài chính; test mỗi chương và các mục ôn tập; kiểm tra file xuất với tiếng Việt và công thức.
- [ ] Benchmark có baseline, judge độc lập, kết quả định lượng/chi phí, giới hạn và log tái lập.
- [ ] Repo có README, `.env.example`, hướng dẫn dựng index và chạy app/test/benchmark; không chứa khóa API hoặc SGK không được phép phân phối.

**Kết luận:** V4 mở rộng học liệu thay vì mở rộng số agent hay độ phức tạp cơ sở dữ liệu. Hai tập được chuẩn hóa offline một lần; khi giáo viên hỏi hoặc soạn giáo án chỉ truy xuất nội dung cần thiết. Ưu tiên hệ thống chạy ổn định, kiểm chứng được những ràng buộc rõ ràng và xuất tài liệu hữu ích. Chỉ triển khai các nâng cấp sau khi luồng chính hoạt động.
