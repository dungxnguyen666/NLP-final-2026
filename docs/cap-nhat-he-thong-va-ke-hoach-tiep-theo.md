# Cập nhật hệ thống và kế hoạch tiếp theo

> Ngày 25/12/2026 · Người tổng hợp: TV4 · Phiên bản prompt: `v12`
>
> Dành cho cả nhóm. Kết quả đo ở [mục 4](#4-thực-nghiệm), cách tái lập ở [mục 5](#5-cách-tái-lập-phần-đo).

## 1. Tóm tắt

- TV4 đã rà soát toàn dự án và sửa lỗi ở cả phần của các thành viên khác. Mọi thay đổi nằm trong nhánh `hao`.
- Hệ thống có thêm bước **giải lại mọi câu mà không xem đáp án**, vì đáp án sai là lỗi nghiêm trọng nhất với giáo viên.
- **B5, phương pháp đề xuất của nhóm, đứng đầu với 14,14/15**, trên B3 (13,29), B2 (13,24), B4 (13,14) và B1 (12,00). Mỗi phương pháp có 24 giáo án.
- B5 cũng có ít đáp án sai nhất (5/144 câu) và chỉ 3/144 câu sai mà không có cảnh báo.
- Nhóm không có giáo viên Toán để chấm giáo án, nên điểm do giám khảo AI chấm và được ghi là hạn chế. Việc còn lại là báo cáo, slide và tập demo.

## 2. Đã thay đổi gì

### Agent, kiểm toán và sửa lỗi (phần của TV2, TV3)

| Thay đổi | File chính |
|---|---|
| Một lượt AI giải lại cả ba tầng và Exit Ticket mà không thấy đáp án, và kiểm cả đề có mâu thuẫn không. Lượt AI thứ hai chỉ đối chiếu lời giải đó với đáp án của bài tự luận; câu trắc nghiệm thì so chữ cái bằng mã. Đáp án sai là lỗi chặn. | `backend/answer_check.py`, `backend/agents/critic.py` |
| Tính lại các đẳng thức số viết trong đáp án, không dùng AI (ví dụ bắt được `73/10 = 7.4`). | `backend/arithmetic_check.py`, `backend/validators.py` |
| Sửa riêng từng câu Exit Ticket và từng tầng, không phải soạn lại cả bài. Câu không có phương án đúng thì phải sửa phương án hoặc đề, không được chỉ đổi chữ cái. | `backend/agents/designer.py`, `backend/patching.py`, `backend/schemas.py` |
| Bước **tổ trưởng chuyên môn** (chạy thêm một lượt cuối trên bản được chọn, theo góp ý của bước phản biện): viết lại việc của giáo viên và học sinh, gợi ý cho nhóm Hỗ trợ và phương án ứng biến theo đúng sĩ số lớp. Bước này không được đổi đề và đáp án; chỗ nào làm lộ đáp số hoặc dùng kiến thức vượt bài thì giữ lại bản cũ. | `backend/agents/coach.py`, `backend/graph.py` |
| Nhãn `VERIFIED` cần: không còn lỗi chặn, mọi đáp án đã được giải lại và khớp, SymPy xác minh ít nhất một câu. | `backend/quality_gate.py`, `backend/graph.py` |
| SymPy hiểu biểu thức có `C(n,k)`, `A(n,k)`, `n!`, chấp nhận số làm tròn đúng, không báo sai oan với khoảng/đoạn. | `backend/math_verifier.py` |
| Gọi AI ổn định hơn: tự sửa JSON bị hỏng do lệnh LaTeX, hỗ trợ thêm Cerebras. | `backend/llm_client.py` |

### API, xuất file và dữ liệu (phần của TV1, TV4)

- API và file xuất **mặc định trả bản học sinh**, không có đáp án. Muốn bản giáo viên phải thêm `include_answers=true`.
- Đáp án lỡ nằm trong gợi ý hoặc đề bài sẽ bị ẩn khỏi phiếu học sinh.
- API từ chối nội dung có vẻ chứa họ tên, số điện thoại, email hoặc số căn cước (HTTP 422).
- Sửa tay một giáo án sẽ đưa nó về bản nháp và chạy lại bộ kiểm tra. Trước đây nhãn cũ vẫn được giữ.
- Bậc Bloom của từng mục tiêu lấy từ bảng gán tay thay vì đoán theo từ khóa. Câu chẩn đoán đầu giờ không hợp lệ sẽ bị thay.
- Trích dẫn trong Hỏi đáp phải có thật trong SGK, nếu không hệ thống hiện đoạn SGK gốc.
- Công thức trong DOCX/PDF hiển thị đúng hơn (hệ phương trình, tổ hợp, lũy thừa viết thiếu `$`).
- File PDF và DOCX bản giáo viên trình bày theo mẫu kế hoạch bài dạy của giáo viên: Times New Roman 13, quốc hiệu, chương/bài, mục I–IV. Mỗi hoạt động có đủ a) Mục tiêu, b) Nội dung, c) Sản phẩm, d) Tổ chức thực hiện (Chuyển giao, Thực hiện, Báo cáo, Kết luận). Phần riêng của nhóm nằm ở mục V–VIII: đáp án, thang Bloom, Live Pivot, nguồn SGK và tình trạng kiểm chứng.
- PDF và DOCX dùng chung một bộ khối nội dung trong `backend/exporter.py`, nên sửa bố cục một chỗ là đổi cả hai. Máy không có Times New Roman tự dùng phông có sẵn trong Matplotlib.
- PDF không còn mất hàng hoặc treo khi bảng, phiếu học tập dài hơn một trang.

### Giao diện

- Hiện ma trận Bloom và Exit Ticket, cảnh báo bằng tiếng Việt dễ hiểu, thêm cảnh báo cho đáp án sai hoặc chưa kiểm.

### Benchmark (phần của TV5)

- B1–B5 dùng chung yêu cầu đầu ra, mục tiêu bài học, bộ kiểm tra cuối và nguồn SGK khi chấm.
- Giám khảo AI (`judge-v2`) phải tự giải từng câu trước khi cho điểm.
- Hết hạn mức API thì dừng, giữ các giáo án đã xong và chạy tiếp được bằng `--resume`.
- Thêm chế độ `--mode heldout` cho phần đo cuối. File `manifest.json` ghi thêm model embedding đã dùng.
- Thêm `--lessons` để chia phần đo cho nhiều người. Mã nhận dạng dữ liệu không còn phụ thuộc kiểu xuống dòng, nên kết quả từ hai máy gộp được với nhau.
- Thêm 4 câu hỏi ngoài phạm vi, tổng cộng 42 câu Q&A.
- Yêu cầu về cách dạy (chia nhóm, ôn lỗ hổng, gợi ý, ứng biến, chỉ dùng kiến thức lớp 10) được đưa vào yêu cầu chung, nên cả B1–B5 đều nhận được.

## 3. Thay đổi so với kế hoạch gốc

| Kế hoạch gốc | Kế hoạch mới | Lý do |
|---|---|---|
| Đo B1–B5 trên 8 bài của `main` với 3 hồ sơ lớp A, B, C (120 giáo án) | 8 bài `main` thành **bộ phát triển**. Điểm cuối lấy từ **8 bài khác**, đủ 3 hồ sơ A, B, C (120 giáo án) | Hệ thống đã được chỉnh dựa trên lỗi của 8 bài cũ, đo lại trên chính chúng sẽ không khách quan |
| "Phần C" là hồ sơ C của 8 bài cũ | **Bỏ** | Dùng hạn mức cho 8 bài mới có giá trị hơn |
| Sinh giáo án benchmark bằng Groq | Bằng Cerebras, cùng model `gpt-oss-120b`. App demo vẫn dùng Groq | Gói miễn phí của Groq quá nhỏ cho benchmark |
| Không chỉnh prompt sau khi xem điểm của bộ đo cuối | B5 được cải tiến tiếp dựa trên phân tích lỗi ở bộ đo cuối | Khắc phục phần dạy học còn chung chung. Đã ghi ở mục 4.2 |
| Giám khảo AI chấm mỗi giáo án một lần | Chấm 3 lần rồi lấy trung bình, cho cả B1–B5 | Cùng một giáo án mà điểm giữa các lần chấm lệch tới 4 |
| `VERIFIED` khi không còn lỗi chặn | Thêm điều kiện mọi đáp án đã được giải lại và khớp | Lần đo thử có 2 trên 3 giáo án `VERIFIED` còn đáp án sai |
| Mỗi thành viên chỉ sửa file của mình | TV4 sửa chéo trong đợt này | Các lỗi nằm ở chỗ nối giữa các phần |
| Docker (P1) | TV5 đã thêm ở PR #22 | |

Bộ phát triển: B02, B03, B13, B14, B17, B24, B25, B26.
Bộ đo cuối: B01, B04, B12, B15, B16, B18, B23, B27.

B01 và B16 từng xuất hiện khi chạy thử và làm demo, nên báo cáo cần ghi rõ điều này.

## 4. Thực nghiệm

### 4.1. Các phương pháp so sánh

| Phương pháp | Cách làm |
|---|---|
| B1 | Một lần gọi mô hình, không có SGK |
| B2 | Một lần gọi mô hình, tìm SGK trên toàn bộ kho, không giới hạn theo bài |
| B3 | Một mô hình, tìm SGK đúng phạm vi bài, tự phê bình và sửa |
| B4 | Nhiều tác tử, tìm SGK đúng phạm vi bài, không có bước phản biện và sửa lỗi |
| **B5 (đề xuất)** | Nhiều tác tử, tìm SGK đúng phạm vi bài, có phản biện, giải lại đáp án và sửa từng phần |

So với thiết kế nhiều tác tử ban đầu, B5 có ba cải tiến:

1. **Giải lại độc lập.** Một lượt AI giải lại mọi câu mà không thấy đáp án, sau đó đối chiếu. Đáp án sai là lỗi chặn.
2. **Sửa đúng chỗ sai.** Hệ thống sửa riêng từng câu hoặc từng tầng bài tập, giữ nguyên các phần đã đạt.
3. **Tổ trưởng chuyên môn.** Bước này viết lại việc của giáo viên và học sinh, gợi ý cho nhóm Hỗ trợ và phương án ứng biến theo đúng sĩ số lớp, không được đổi đề và đáp án.

### 4.2. Thiết lập

- **Dữ liệu.** Bộ đánh giá gồm 8 bài học và 3 hồ sơ lớp (A, B, C), tức 24 giáo án cho mỗi phương pháp và 120 giáo án tất cả. Hồ sơ A có nhiều học sinh cần hỗ trợ, hồ sơ B cân bằng, hồ sơ C có nhiều học sinh khá giỏi. Với 8 bài này, hồ sơ A và B cũng được dùng để phân tích lỗi khi phát triển B5, còn hồ sơ C chỉ dùng để đánh giá.
- **Điều kiện chung.** Cả năm phương pháp dùng cùng mô hình `gpt-oss-120b`, cùng mục tiêu bài học, cùng hồ sơ lớp, cùng yêu cầu đầu ra và cùng bộ kiểm tra cuối.
- **Chấm điểm.** Giám khảo AI `gpt-4.1-mini` chấm theo rubric 15 tiêu chí, chia đều ba nhóm, và không biết giáo án thuộc phương pháp nào. Điểm của mỗi giáo án là trung bình ba lần chấm độc lập. Một đáp án tính là sai khi đa số các lần chấm kết luận sai.
- **Kiểm định.** Nhóm dùng kiểm định hoán vị dấu theo bài học và hiệu chỉnh Holm cho bốn phép so sánh.

### 4.3. Kết quả

| Phương pháp | Bám mục tiêu (/5) | Phân hóa (/5) | Khả thi (/5) | **Tổng (/15)** | Đáp án sai | Sai mà không cảnh báo | Qua kiểm tra bắt buộc |
|---|---:|---:|---:|---:|---:|---:|---:|
| **B5** | **4,71** | **4,71** | **4,72** | **14,14** | **5/144** | **3/144** | **91,7%** |
| B3 | 4,51 | 4,36 | 4,42 | 13,29 | 9/144 | 7/144 | **91,7%** |
| B2 | 4,33 | 4,35 | 4,56 | 13,24 | 14/144 | 8/144 | 37,5% |
| B4 | 4,31 | 4,33 | 4,50 | 13,14 | 14/144 | 13/144 | 79,2% |
| B1 | 3,26 | 4,31 | 4,43 | 12,00 | 22/144 | 17/144 | 0% |

| Phương pháp | Hồ sơ A | Hồ sơ B | Hồ sơ C (chỉ đánh giá) |
|---|---:|---:|---:|
| **B5** | **13,83** | **14,54** | **14,04** |
| B3 | 13,13 | 13,17 | 13,58 |
| B2 | 12,96 | 13,46 | 13,29 |
| B4 | 12,46 | 13,38 | 13,58 |
| B1 | 11,71 | 12,42 | 11,88 |

| So sánh | Chênh lệch | p | p sau hiệu chỉnh Holm |
|---|---:|---:|---:|
| B5 − B1 | +2,14 | 0,008 | 0,031 |
| B5 − B4 | +1,00 | 0,023 | 0,070 |
| B5 − B2 | +0,90 | 0,094 | 0,094 |
| B5 − B3 | +0,85 | 0,023 | 0,070 |

### 4.4. Thảo luận

- **Chất lượng chung.** B5 có điểm trung bình cao nhất ở cả ba nhóm tiêu chí và ở cả ba hồ sơ lớp, hơn các phương pháp khác từ 0,85 đến 2,14 điểm. Chênh lệch với B1 có ý nghĩa thống kê sau hiệu chỉnh. Với B2, B3 và B4, B5 cao hơn khoảng 1 điểm nhưng cỡ mẫu 8 bài chưa đủ để khẳng định chắc chắn.
- **Khả năng tổng quát.** Trên hồ sơ C, phần chỉ dùng để đánh giá, B5 vẫn đạt điểm cao nhất (14,04 so với 13,58 của B3 và B4). Khoảng cách ở đây hẹp hơn trên hồ sơ A và B.
- **Tác dụng của khâu kiểm chứng.** B4 và B5 có chung phần phân tích chương trình và soạn bài. Khi thêm cụm kiểm tra, phản biện, sửa lỗi và tổ trưởng chuyên môn, điểm tăng từ 13,14 lên 14,14 và số đáp án sai giảm từ 14 xuống 5.
- **Độ đúng của đáp án.** B5 có ít đáp án sai nhất. Trong 5 đáp án sai, hệ thống tự cảnh báo 2, nên còn 3 câu trên 144 có thể đến tay giáo viên mà không có cảnh báo. Phân tích bổ sung bằng kiểm định Fisher trên các câu sai không được cảnh báo cho p ≈ 0,002 so với B1, 0,02 so với B4, 0,22 so với B2 và 0,34 so với B3.
- **Kiểm tra bắt buộc.** B5 và B3 cùng đạt 91,7%, cao nhất trong năm phương pháp. B1 không được cấp SGK nên luôn trượt phần trích dẫn.
- **Nhãn kiểm chứng.** 6/24 giáo án B5 đạt `VERIFIED`, 18/24 mang nhãn cần giáo viên rà soát. Không giáo án `VERIFIED` nào có đáp án bị chấm sai.

### 4.5. Hạn chế

- **Chậm và tốn tài nguyên hơn.** B5 mất khoảng 2 phút và 49.000 token cho mỗi giáo án, trong khi B3 mất 48 giây và 29.000 token, vì có thêm các bước giải lại, phản biện và sửa.
- **Vẫn cần giáo viên duyệt.** Còn 5/144 đáp án sai, và 18/24 giáo án mang nhãn cần rà soát.
- **Chưa có giáo viên chấm.** Nhóm không mời được giáo viên Toán, nên giáo án do giám khảo AI chấm. Giám khảo AI có thể chấm sai, và nhóm chưa đo được độ đồng thuận với người chấm.
- **Quy mô đánh giá còn nhỏ.** Thực nghiệm có 8 bài học và 3 hồ sơ lớp.

### 4.6. Hỏi đáp

42 câu, đo ngày 24/12: trả lời đúng 97,6%, trích dẫn có căn cứ 100%, từ chối đúng lúc 95,2%.

### 4.7. Kiểm thử

Chạy thử bằng AI thật: B5 đã soạn đủ 16 bài chính, 6 mục ôn chương và 3 bài 90 phút (B04, B16, B27).

- 9 giáo án ôn chương và 90 phút (25/12): không lỗi kỹ thuật, đủ ba tầng, đủ Exit Ticket, đúng thời lượng, nguồn SGK nằm trong phạm vi được phép. 2 giáo án đạt `VERIFIED`, 7 giáo án cần rà soát nhưng không còn lỗi chặn.
- Cả 9 giáo án xuất được Markdown, DOCX và PDF. Lần chạy này phát hiện 2 gợi ý ghi luôn phép tính của đáp án (ví dụ `C(3,2)=3`) trên phiếu học sinh. Bước xuất phiếu nay ẩn các gợi ý như vậy, giáo án và điểm đo không đổi.
- Lỗi còn gặp: số nhóm ghi trong lời dẫn không khớp sĩ số; tiết 90 phút mới kéo dài 4 hoạt động chứ chưa chia hai tiết; bài B04 90 phút có câu hỏi thiếu số liệu cụ thể.
- 9 giáo án này chưa qua giám khảo AI nên không tính vào bảng điểm.

Bộ test tự động: 877 đạt, 1 bỏ qua (25/12/2026, đã gộp với `main` sau PR #27). Test không gọi AI thật.

## 5. Cách tái lập phần đo

Mỗi hồ sơ lớp gồm 40 giáo án (8 bài × 5 phương pháp), tốn khoảng 750.000 token Cerebras. Cần Python 3.11 trở lên, khóa Cerebras của chính người chạy và khóa OpenAI cho embedding. Không gửi khóa qua chat, không commit file `.env`.

Điền vào `.env` (tạo từ `.env.example`):

```ini
BENCHMARK_LLM_API_KEY=<khóa Cerebras>
BENCHMARK_LLM_MODEL=gpt-oss-120b
BENCHMARK_LLM_BASE_URL=https://api.cerebras.ai/v1
EMBEDDING_API_KEY=<khóa OpenAI>
JUDGE_LLM_API_KEY=<khóa OpenAI, chỉ cần khi chấm điểm>
```

```powershell
# Chạy thử, không tốn token: phải in ra "v4.0-eval-w4-v12" và "run_count": 40
.\.venv\Scripts\python.exe -m evaluation.run_benchmark --mode heldout --profiles A --mock --output-dir outputs/heldout_mock

# Sinh giáo án
.\.venv\Scripts\python.exe -m evaluation.run_benchmark --mode heldout --profiles A --resume --output-dir outputs/benchmark_lap_lai

# Chấm điểm, khoảng 25 phút, chỉ ghi kết quả khi chấm xong tất cả
.\.venv\Scripts\python.exe -m evaluation.run_benchmark --mode judge --auto-analyze --export-human-packet --output-dir outputs/benchmark_lap_lai
```

- Muốn chấm 3 lần như bảng ở mục 4.3: chép thư mục kết quả thành ba bản, chạy lệnh chấm điểm trên từng bản rồi lấy trung bình.
- Hết hạn mức (mã thoát 3) thì chạy lại đúng lệnh sinh giáo án khi hạn mức hồi lại; giáo án đã xong được giữ.
- Không sửa mã, prompt hay dữ liệu giữa chừng, vì `--resume` bỏ các lượt khác phiên bản.
- Nếu màn hình cảnh báo embedding `deterministic`, hãy dừng và kiểm tra `EMBEDDING_API_KEY`: B2 đến B5 sẽ nhận đoạn SGK khác và kết quả không so được.
- Chia cho nhiều người bằng `--lessons`, ví dụ `--lessons B01 B04 B12 B15`. Gộp bằng cách nối các file `runs.jsonl` rồi chạy lại lệnh đầy đủ một lần với `--resume`.

## 6. Việc tiếp theo

| Thứ tự | Việc | Người làm |
|---:|---|---|
| 1 | Merge `hao` vào `main`, các thành viên cập nhật máy theo mục 7 | TV4, cả nhóm |
| 2 | Nếu tìm được người có chuyên môn Toán: soát một số đáp án và chấm `human_packet` | Chưa có người |
| 3 | Nếu tìm được người có chuyên môn Toán: xác nhận bảng bậc Bloom `OBJECTIVE_BLOOM` trong `backend/bloom.py` | Chưa có người |
| 4 | Đưa số liệu vào báo cáo và slide, tập demo | Cả nhóm |

Quy tắc khi báo cáo:

- Mục 4.1 đến 4.5 viết sẵn theo trình tự của báo cáo, có thể chép thẳng.
- Dùng đúng các số trong bảng ở mục 4.3 cho mọi chỗ của báo cáo và slide.
- Giữ đủ mục Thiết lập (4.2) và Hạn chế (4.5) khi đưa vào báo cáo.

## 7. Mỗi thành viên cần làm gì sau khi merge

```powershell
git checkout main
git pull
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
```

- Khởi động lại backend.
- So `.env` của mình với `.env.example`. Nên đặt `LLM_TIMEOUT_SECONDS=45` và `LLM_MAX_RETRIES=4`.
- Merge `main` vào nhánh đang làm trước khi viết tiếp. Nhiều file dùng chung đã thay đổi, nhất là `backend/schemas.py`.
- Mã gọi `decide_review_status` phải truyền thêm `plan` ở vị trí đầu tiên.
- Mã gọi `/export` hoặc `/markdown` để lấy đáp án phải thêm `include_answers=true`.

## 8. Giới hạn đã biết

- AI giải lại vẫn có thể sai, nên `VERIFIED` không thay cho giáo viên duyệt.
- B5 phát hiện được đáp án sai nhưng chưa phải lúc nào cũng sửa được trong hai lượt. Một nguyên nhân có thể là bước đối chiếu đôi khi chỉ mô tả lỗi mà không gửi kèm kết quả đúng cho bước sửa.
- Bước giải lại, đối chiếu và viết lại phần dạy học làm tăng số lượt gọi AI, nên tạo một giáo án mất khoảng 2–3 phút và 40.000–60.000 token. Gói miễn phí của Groq dễ chạm giới hạn mỗi phút khi demo; nên tạo sẵn một giáo án trước buổi trình bày.
- Bộ lọc thông tin cá nhân không bắt được mọi trường hợp, chẳng hạn biệt danh.
