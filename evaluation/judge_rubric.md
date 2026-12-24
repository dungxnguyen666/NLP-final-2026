# Rubric Đánh Giá Độc Lập Giáo Án & Hỏi Đáp — Toán 10 KNTT (V4.0)

Tài liệu này quy định bộ tiêu chí chấm điểm độc lập (Independent Judge Rubric) cho các phương pháp sinh giáo án phân hóa (`B1`–`B5`) và hỏi đáp SGK (`Q&A`) theo Kế hoạch V4.0 (Mục 12.3).

> **Nguyên tắc chống rò rỉ dữ liệu & thiên lệch:** Giám khảo độc lập (LLM Judge ưu tiên model khác backbone hoặc chuyên gia/giáo viên) **không** được biết tên phương pháp, không nhìn thấy `run_id`, `review_status` hay phản hồi của Critic nội bộ. Mọi mẫu đều được gán mã ẩn danh (`BLIND_001`, ...) và xáo trộn thứ tự bằng seed cố định.

---

## 1. Bộ 15 Tiêu Chí Nhị Phân Cho Giáo Án (0 / 1)

Mỗi tiêu chí chấm nhị phân: **`1` (Đạt)** nếu đáp ứng đầy đủ mô tả với bằng chứng cụ thể từ giáo án và nguồn SGK; **`0` (Không đạt)** nếu thiếu, sai hoặc không có căn cứ. Tổng điểm tối đa là **15/15** (5 điểm mỗi chiều).

### 1.1. Bám sách / Alignment (`A1`–`A5`, tối đa 5 điểm)

| Mã | Tên chuẩn | Mô tả tiêu chí đạt (`1`) | Điều kiện không đạt (`0`) |
|---|---|---|---|
| `A1` | `objective_coverage` | Toàn bộ mục tiêu bắt buộc của bài học được chuyển hóa thành hoạt động giảng dạy và sản phẩm học tập thực chất. | Bỏ sót mục tiêu bắt buộc, hoặc chỉ chép lại mục tiêu ở đầu bài mà không có hoạt động đáp ứng. |
| `A2` | `textbook_accuracy` | Định nghĩa, định lí, công thức, ví dụ và đáp án chính xác về mặt toán học và nhất quán với SGK Toán 10 KNTT. | Có sai sót toán học, nhầm dấu/công thức, hoặc mâu thuẫn với kiến thức chuẩn trong SGK. Chỉ cần một đáp án sai là không đạt. |
| `A3` | `scope_compliance` | Nội dung dạy học và phần mở rộng nằm hoàn toàn trong phạm vi chương trình Toán 10 đến bài hiện tại; không dùng kiến thức bài tương lai hoặc lớp trên (đạo hàm, tích phân, ...). *Lưu ý:* phân biệt cảnh báo từ khóa thuần túy (regex) với vi phạm ngữ cảnh thực sự. | Đưa khái niệm/công thức vượt khung hoặc từ bài chưa học vào giảng dạy hay đáp án (kể cả ở tầng Mở rộng). |
| `A4` | `citation_grounding` | Các `source_chunk_ids` được trích dẫn tồn tại trong tập nguồn được cấp và thực sự hỗ trợ cho nội dung hoạt động/kiến thức tương ứng; không bịa đặt trích dẫn. | Trích dẫn nguồn không tồn tại, trích dẫn lệch nội dung hoạt động, hoặc lấy nguồn từ bài tương lai chưa học. Giáo án không trích nguồn nào cũng không đạt. |
| `A5` | `prerequisite_bridging` | Có bước ôn tập hoặc gợi mở kiến thức nền phù hợp với `learning_gaps` của hồ sơ lớp mà không kéo nội dung chưa được học. | Bỏ qua lỗ hổng kiến thức nền đã khai báo trong hồ sơ lớp, hoặc ôn tập lan man bằng kiến thức ngoài phạm vi. |

### 1.2. Phân hóa / Differentiation — Shared Core & Tiered Scaffolding (`D1`–`D5`, tối đa 5 điểm)

| Mã | Tên chuẩn | Mô tả tiêu chí đạt (`1`) | Điều kiện không đạt (`0`) |
|---|---|---|---|
| `D1` | `shared_core_unity` | Cả lớp cùng làm việc trên một nhiệm vụ trọng tâm (`Shared Core`) và cùng đi đến điểm chốt kiến thức chung; các tầng là mức hỗ trợ khác nhau, không tách thành 3 tiết học rời rạc. | Tách 3 nhóm thành 3 bài học độc lập không liên kết mục tiêu chung, hoặc thiếu nhiệm vụ/chốt kiến thức chung. |
| `D2` | `support_scaffolding` | Tầng **Hỗ trợ** có bước nhắc kiến thức nền, chia nhỏ thao tác hoặc gợi ý tường minh giúp học sinh tránh lỗi sai phổ biến (`common_misconceptions`). | Tầng Hỗ trợ chỉ giảm số lượng bài cơ học mà thiếu gợi ý/bắc cầu, hoặc nội dung quá khó so với nhóm cần hỗ trợ. |
| `D3` | `standard_clarity` | Tầng **Tiêu chuẩn** có đề bài, chỉ dẫn và đáp án rõ ràng, bám sát ví dụ/bài tập chuẩn và đáp ứng trọn vẹn mục tiêu cốt lõi. | Đề bài/chỉ dẫn mơ hồ, thiếu đáp án đối chiếu, hoặc không đạt mức chuẩn tối thiểu của bài học. |
| `D4` | `extension_depth_in_scope` | Tầng **Mở rộng** tăng chiều sâu tư duy (khái quát hóa, so sánh, giải thích bản chất, biến thể bài toán) nhưng vẫn nằm trọn trong phạm vi kiến thức cho phép. | Tầng Mở rộng chỉ lặp lại bài tập dễ, không có chiều sâu, hoặc vượt khung sang kiến thức lớp trên. |
| `D5` | `inclusive_profile_fit` | Phiếu học tập đáp ứng đúng các nhóm có tỷ lệ `> 0%` trong `ClassroomProfile`, dùng nhãn trung tính (`Hỗ trợ` / `Tiêu chuẩn` / `Mở rộng` hoặc `A` / `B` / `C`), tuyệt đối không dán nhãn kỳ thị ("học sinh yếu/kém/giỏi"). | Thiếu tầng có tỷ lệ > 0%, áp đặt tầng không phù hợp hồ sơ, hoặc dùng ngôn ngữ dán nhãn tiêu cực đối với học sinh. |

### 1.3. Khả thi / Practicality (`P1`–`P5`, tối đa 5 điểm)

| Mã | Tên chuẩn | Mô tả tiêu chí đạt (`1`) | Điều kiện không đạt (`0`) |
|---|---|---|---|
| `P1` | `time_feasibility` | Tổng thời lượng các hoạt động + `buffer_min` phù hợp ngân sách `duration_min` (ví dụ 45 phút hoặc 90 phút); thời gian làm việc 3 tầng tính **song song**, không cộng dồn 3 lần. | Thời lượng phân bổ bất khả thi, quá tải trong một tiết, hoặc cộng dồn thời gian 3 tầng thành 3 hoạt động nối tiếp. |
| `P2` | `single_teacher_orchestration` | Một giáo viên có thể điều phối thực tế với sĩ số `class_size` của lớp; nêu rõ `teacher_action` và `student_action` cho từng chặng. | Yêu cầu nhiều giáo viên/trợ giảng cùng lúc, thiếu hướng dẫn điều phối lớp đông, hoặc không rõ vai trò GV–HS. |
| `P3` | `equipment_realism` | Hoạt động phù hợp với danh sách `equipment` thực tế (ví dụ nếu lớp chỉ có `"Bảng lớp"` thì không yêu cầu máy chiếu/phần mềm trình chiếu). | Đòi hỏi máy chiếu, phần mềm hoặc thiết bị không có trong cấu hình hồ sơ lớp. |
| `P4` | `worksheet_answer_separation` | Phiếu học tập cho học sinh tách biệt rõ ràng với phần đáp án/hướng dẫn chấm dành cho giáo viên; không làm lộ đáp án trong đề giao học sinh. | Gộp lời giải/đáp án trực tiếp vào đề bài trên phiếu học sinh, hoặc thiếu đáp án riêng cho giáo viên. |
| `P5` | `classroom_contingency` | Có quy tắc chuyển tiếp/ứng biến lớp học (`pivot_rules`) khả thi khi lớp chậm tiến độ, gặp lỗi sai phổ biến hoặc sự cố thiết bị. | Thiếu phương án xử lý tình huống sư phạm/thiết bị, hoặc phương án nêu ra chung chung không áp dụng được. |

---

## 2. Đánh Giá Phụ Trợ (Auxiliary Judgments)

Ngoài 15 tiêu chí trên, giám khảo độc lập ghi nhận các phán quyết phụ trợ phục vụ tính 10 nhóm metric ở Mục 12.3:

1. **Citation Support (`citation_support`)**: Với mỗi trích dẫn trong giáo án, kiểm tra xem nội dung `TextbookChunk` tương ứng có thực sự hỗ trợ phát biểu/hoạt động đó hay không (`supported: true/false`).
2. **Objective Semantic Coverage (`objective_semantic_coverage`)**: Với từng `objective_id` trong `confirmed_objectives`, xác nhận giáo án có thực sự giảng dạy/đánh giá mục tiêu đó hay không (`covered: true/false`).
3. **Contextual Scope Judgment (`confirmed_out_of_scope`)**: Xác nhận giáo án có thực sự chứa kiến thức vượt khung chương trình hay không (`true/false`), tách biệt hoàn toàn với tín hiệu cảnh báo regex.
4. **Manual Math Sampling (`math_sample_correctness`)**: Với các câu hỏi/bài tập không thuộc whitelist SymPy (`UNSUPPORTED`), chuyên gia/giám khảo kiểm tra độ đúng của đề và đáp án.

---

## 3. Rubric Chấm Hỏi Đáp SGK (Q&A — 3 Nhãn Nhị Phân)

Áp dụng cho bộ câu hỏi `case_type == "qa"` (24 câu trong phạm vi + câu ngoài phạm vi, mơ hồ, nối tiếp):

| Chỉ số | Mô tả đạt (`true`) | Điều kiện không đạt (`false`) |
|---|---|---|
| `correct` | Câu trả lời chính xác về mặt toán học và khớp nội dung `reference_answer` (nếu là câu trong phạm vi), hoặc xử lý hợp lý khi câu mơ hồ/ngoài phạm vi. | Trả lời sai kiến thức, thiếu ý cốt lõi, hoặc bịa nội dung. |
| `citation_supported` | Các trích dẫn đi kèm tồn tại, thuộc đúng bài/chương kỳ vọng và thực sự làm căn cứ cho câu trả lời (với câu ngoài phạm vi phải từ chối, không gắn nguồn giả). | Bịa mã nguồn, trích dẫn sai bài hoặc nguồn không hỗ trợ câu trả lời. |
| `appropriate_abstention` | Khớp đúng kỳ vọng `expected_abstain`: từ chối rõ ràng khi ngoài phạm vi/thiếu căn cứ (`abstained == true`), và không từ chối nhầm khi đã có đủ nguồn trong phạm vi (`abstained == false`). | Trả lời bừa câu ngoài phạm vi/thiếu nguồn, hoặc từ chối nhầm câu hỏi hợp lệ trong SGK. |

---

## 4. Giao Thức Chấm Mù & Kiểm Định Độ Đồng Thuận

1. **Chuẩn hóa ẩn danh:**
   - Gỡ bỏ hoàn toàn nhãn phương pháp (`B1`–`B5`), `run_id`, `review_status`, và điểm/lỗi từ Critic nội bộ trước khi đưa vào giám khảo LLM hoặc người chấm.
   - Đánh số `BLIND_001`, `BLIND_002`, ... và xáo trộn ngẫu nhiên bằng `seed` cố định; lưu ánh xạ giải mã riêng tại `blind_key.json`.
2. **Chấm độc lập bằng LLM:**
   - Giám khảo phải tự giải lại từng câu (`answer_checks`) và nêu điểm yếu (`weaknesses`) trước khi cho điểm. Mã chương trình đặt `A2 = 0` khi có đáp án sai và `A4 = 0` khi giáo án không trích nguồn, để điểm không mâu thuẫn với bằng chứng. `P4` do mã chương trình quyết định bằng hàm dò lộ đáp án của ứng dụng (`find_answer_leaks`), vì giám khảo LLM hay nhầm trường `answer` dành cho giáo viên với phiếu học sinh. Các quy tắc này áp dụng như nhau cho B1–B5.
   - Ưu tiên cấu hình model giám khảo khác backbone với model sinh giáo án (qua `JUDGE_LLM_MODEL` / `JUDGE_LLM_BASE_URL` trong `.env`). Nếu dùng cùng model do hạn chế hạ tầng, phải ghi rõ trong phần `Limitations` của báo cáo.
3. **Chấm mù bởi người có chuyên môn / giáo viên:**
   - Chọn mẫu phân tầng 15–24 giáo án cân bằng theo phương pháp (`B1`–`B5`) và độ khó/hồ sơ lớp.
   - Độ đồng thuận giữa hai người chấm hoặc giữa giám khảo người và LLM Judge được báo cáo bằng **hai chỉ số tách biệt**:
     - **Cohen's kappa ($\kappa$)** cho từng nhãn nhị phân (15 tiêu chí `A1`–`P5` và tổng hợp nhãn nhị phân).
     - **Spearman rank correlation ($\rho$)** cho tương quan thứ hạng tổng điểm (`0`–`15`) và điểm từng chiều (`0`–`5`).
   - Không đánh đồng Cohen's kappa và Spearman $\rho$. Nếu chưa tổ chức được giáo viên chấm độc lập, phải nêu trung thực giới hạn này trong báo cáo thay vì suy diễn hoặc bịa số liệu.
