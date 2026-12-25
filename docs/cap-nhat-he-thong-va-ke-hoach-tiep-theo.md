# Cập nhật hệ thống và kế hoạch tiếp theo

> Ngày 24/12/2026 · Người tổng hợp: TV4 · Phiên bản prompt: `v10`
>
> Dành cho cả nhóm và người chạy hộ phần đo cuối. Người chạy hộ chỉ cần đọc [mục 5](#5-hướng-dẫn-chạy-phần-đo-cuối).

## 1. Tóm tắt

- TV4 đã rà soát toàn dự án và sửa lỗi ở cả phần của các thành viên khác. Mọi thay đổi nằm trong nhánh `hao`.
- Hệ thống có thêm bước **giải lại mọi câu mà không xem đáp án**, vì lần đo thử cho thấy giáo án của B5 vẫn còn đáp án sai.
- **Kế hoạch benchmark thay đổi:** điểm so sánh B1–B5 cuối cùng lấy từ 8 bài chưa dùng để chỉnh hệ thống, không lấy từ 8 bài của `main` nữa.
- Việc còn lại quan trọng nhất là chạy phần đo cuối và nhờ người có chuyên môn Toán soát một số đáp án.

## 2. Đã thay đổi gì

### Agent, kiểm toán và sửa lỗi (phần của TV2, TV3)

| Thay đổi | File chính |
|---|---|
| Một lượt AI giải lại cả ba tầng và Exit Ticket mà không thấy đáp án, và kiểm cả đề có mâu thuẫn không. Lượt AI thứ hai chỉ đối chiếu lời giải đó với đáp án của bài tự luận; câu trắc nghiệm thì so chữ cái bằng mã. Đáp án sai là lỗi chặn. | `backend/answer_check.py`, `backend/agents/critic.py` |
| Tính lại các đẳng thức số viết trong đáp án, không dùng AI (ví dụ bắt được `73/10 = 7.4`). | `backend/arithmetic_check.py`, `backend/validators.py` |
| Sửa riêng từng câu Exit Ticket và từng tầng, không phải soạn lại cả bài. Câu không có phương án đúng thì phải sửa phương án hoặc đề, không được chỉ đổi chữ cái. | `backend/agents/designer.py`, `backend/patching.py`, `backend/schemas.py` |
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

## 3. Thay đổi so với kế hoạch gốc

| Kế hoạch gốc | Kế hoạch mới | Lý do |
|---|---|---|
| Đo B1–B5 trên 8 bài của `main` với 3 hồ sơ lớp A, B, C (120 giáo án) | 8 bài `main` thành **bộ phát triển**. Điểm cuối lấy từ **8 bài khác**, hồ sơ A (40 giáo án) | Hệ thống đã được chỉnh dựa trên lỗi của 8 bài cũ, đo lại trên chính chúng sẽ không khách quan |
| "Phần C" là hồ sơ C của 8 bài cũ | **Bỏ.** Người chạy hộ chạy phần đo cuối ở mục 5 | Dùng hạn mức cho 8 bài mới có giá trị hơn |
| Sinh giáo án benchmark bằng Groq | Bằng Cerebras, cùng model `gpt-oss-120b`. App demo vẫn dùng Groq | Gói miễn phí của Groq quá nhỏ cho benchmark |
| `VERIFIED` khi không còn lỗi chặn | Thêm điều kiện mọi đáp án đã được giải lại và khớp | Lần đo thử có 2 trên 3 giáo án `VERIFIED` còn đáp án sai |
| Mỗi thành viên chỉ sửa file của mình | TV4 sửa chéo trong đợt này | Các lỗi nằm ở chỗ nối giữa các phần |
| Docker (P1) | Hoãn | Ưu tiên benchmark và báo cáo |

Bộ phát triển: B02, B03, B13, B14, B17, B24, B25, B26.
Bộ đo cuối: B01, B04, B12, B15, B16, B18, B23, B27.

B01 và B16 từng xuất hiện khi chạy thử và làm demo, nên báo cáo cần ghi rõ điều này.

## 4. Kết quả hiện có

### Lần đo trên bộ phát triển (prompt `v8`, trước khi cải tiến)

Hồ sơ A, 8 bài, mỗi phương pháp 8 giáo án, giám khảo `gpt-4.1-mini`:

| Phương pháp | Điểm rubric trung bình (/15) | Đáp án bị chấm sai (trên 48 câu) |
|---|---:|---:|
| B4 | 13,75 | 5 |
| B2 | 13,00 | 5 |
| B1 | 12,62 | 5 |
| B3 | 12,50 | 1 |
| B5 | 12,12 | 8 |

B5 đứng cuối trong lần đo này. Với 8 bài mỗi phương pháp, chênh lệch giữa B5 và B4 chưa có ý nghĩa thống kê (p ≈ 0,09). **Không dùng bảng này làm kết quả cuối**; nó là lý do của các cải tiến ở mục 2.

### Kiểm tra bản `v10`

`v9` là bản đã merge ở PR #20. `v10` sửa các lỗi tìm được khi chạy thử `v9` với AI thật, nên **không dùng `v9` để đo**.

- Bộ test tự động: 752 đạt, 1 bỏ qua (24/12/2026). Test không gọi AI thật.
- Bước soát đáp án, thử hai lượt trên 24 câu tự luận của 8 giáo án cũ: 48/48 lần kết luận đúng, bắt đủ 6 đáp án sai và không báo oan câu nào. Mốc đúng/sai do TV4 và công cụ AI tự soát, chưa có giáo viên Toán xác nhận.
- Soạn mới B17: phát hiện tọa độ đỉnh sai, sửa đúng trong một lần, kết quả `VERIFIED`.
- Soạn mới B25: phát hiện 2 câu Exit Ticket sai (một câu không có phương án đúng), sửa đúng cả hai, kết quả `VERIFIED`. Còn một chỗ mô tả sản phẩm dự kiến không khớp đáp án, được hiện thành cảnh báo cho giáo viên.
- Các bài trên thuộc bộ phát triển nên không dùng làm điểm cuối.
- Chưa có điểm giám khảo cho `v10`. Phải chờ phần đo cuối mới biết B5 có tốt hơn các phương pháp khác hay không.

## 5. Hướng dẫn chạy phần đo cuối

Phần này sinh 40 giáo án (8 bài × 5 phương pháp, hồ sơ A). Cần khoảng 700.000–900.000 token, và khoảng 1–2 giờ nếu hạn mức còn đủ.

### Cần có

- Python 3.11 trở lên và Git.
- Khóa Cerebras **của chính người chạy**, còn ít nhất khoảng 900.000 token trong ngày (nếu chia đôi thì khoảng 450.000). Gói dùng thử có 1 triệu token mỗi ngày.
- Khóa OpenAI cho embedding. Chi phí rất nhỏ nhưng bắt buộc: thiếu khóa này, B2 đến B5 nhận đoạn SGK khác và kết quả không so được.

Mỗi người dùng khóa của mình. Không gửi khóa qua chat, không ghi khóa vào `.env.example` và không commit file `.env`.

### Bước 1 — Tải mã và cài đặt

Lấy mã **sau khi nhánh `hao` đã được merge vào `main`**:

```powershell
git clone https://github.com/dungxnguyen666/NLP-final-2026.git
cd NLP-final-2026
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

### Bước 2 — Điền khóa vào `.env`

Mở file `.env`, điền các dòng sau rồi lưu. Địa chỉ phải kết thúc bằng `/v1`:

```ini
BENCHMARK_LLM_API_KEY=<khóa Cerebras>
BENCHMARK_LLM_MODEL=gpt-oss-120b
BENCHMARK_LLM_BASE_URL=https://api.cerebras.ai/v1
EMBEDDING_API_KEY=<khóa OpenAI>
```

Các dòng khác giữ nguyên. Không cần khóa Groq.

### Bước 3 — Chạy thử không tốn token

```powershell
.\.venv\Scripts\python.exe -m evaluation.run_benchmark --mode heldout --profiles A --mock --output-dir outputs/heldout_mock
```

Màn hình phải in ra `"prompt_version": "v4.0-eval-w4-v10"` và `"run_count": 40`.

### Bước 4 — Chạy thật

```powershell
.\.venv\Scripts\python.exe -m evaluation.run_benchmark --mode heldout --profiles A --resume --output-dir outputs/benchmark_v10_heldout
```

- Giữ máy bật và không để máy ngủ. Mỗi giáo án xong được lưu ngay.
- Nếu bị ngắt hoặc báo hết hạn mức (mã thoát 3), **chạy lại đúng lệnh trên** khi hạn mức hồi lại. Các giáo án đã xong không phải chạy lại.
- Không sửa mã, prompt hay dữ liệu giữa chừng, vì `--resume` sẽ bỏ các lượt khác phiên bản.
- Nếu màn hình cảnh báo đang dùng embedding `deterministic`, hãy dừng lại và kiểm tra `EMBEDDING_API_KEY`.

### Bước 5 — Gửi kết quả cho TV4

Nén thư mục `outputs/benchmark_v10_heldout` và gửi riêng. Thư mục này không chứa khóa API. Git bỏ qua `outputs/`, nên không cần commit.

Hỏi TV4 trước khi chạy để hai người không chạy trùng một phần.

### Chia đôi cho hai người chạy (tùy chọn)

Mỗi người làm bước 1–3 trên máy của mình, với khóa của mình và **cùng một phiên bản mã**. Ở bước 4, thay lệnh bằng nửa được giao:

```powershell
# Nửa 1
.\.venv\Scripts\python.exe -m evaluation.run_benchmark --mode heldout --profiles A --lessons B01 B04 B12 B15 --resume --output-dir outputs/benchmark_v10_nua1

# Nửa 2
.\.venv\Scripts\python.exe -m evaluation.run_benchmark --mode heldout --profiles A --lessons B16 B18 B23 B27 --resume --output-dir outputs/benchmark_v10_nua2
```

Mỗi bài luôn được chạy đủ cả 5 phương pháp trên cùng một máy, nên việc chia không làm lệch so sánh. Gửi cả thư mục kết quả cho TV4.

TV4 gộp bằng cách nối hai file `runs.jsonl` thành một file trong `outputs/benchmark_v10_heldout`, rồi chạy lại lệnh ở bước 4 một lần. Lệnh này dùng lại 40 giáo án đã có và không gọi AI. Nếu màn hình báo có lượt không dùng lại được, hai máy đã chạy khác phiên bản mã hoặc dữ liệu; hãy dừng lại và kiểm tra.

### Bước 6 — Chấm điểm (TV4 hoặc TV5)

Cần `JUDGE_LLM_API_KEY` trong `.env`. Lệnh mất khoảng 25 phút và chỉ ghi kết quả khi chấm xong tất cả, nên không tắt máy giữa chừng:

```powershell
.\.venv\Scripts\python.exe -m evaluation.run_benchmark --mode judge --auto-analyze --export-human-packet --output-dir outputs/benchmark_v10_heldout
```

Kết quả nằm trong `summary.md`. Gói `human_packet` dành cho giáo viên chấm mù.

## 6. Việc tiếp theo

| Thứ tự | Việc | Người làm |
|---:|---|---|
| 1 | Merge `hao` vào `main`, các thành viên cập nhật máy theo mục 7 | TV4, cả nhóm |
| 2 | Chạy phần đo cuối (mục 5, bước 1–5) | TV4 hoặc người chạy hộ |
| 3 | Chấm 40 giáo án bằng giám khảo AI | TV4 / TV5 |
| 4 | Chạy 42 câu Q&A có chấm điểm (`--mode qa --with-judge --auto-analyze`) | TV5 |
| 5 | Soát tay một số đáp án và chấm `human_packet` | Người có chuyên môn Toán |
| 6 | Xác nhận bảng bậc Bloom `OBJECTIVE_BLOOM` trong `backend/bloom.py` | Người có chuyên môn Toán |
| 7 | Đưa số liệu vào báo cáo và slide, tập demo | Cả nhóm |
| 8 | Docker | Làm nếu còn thời gian |

Quy tắc khi báo cáo:

- Báo đúng kết quả của bộ đo cuối, kể cả khi B5 không đứng đầu.
- Không chỉnh prompt sau khi đã xem điểm của bộ đo cuối.
- Ghi rõ điểm do giám khảo AI chấm nếu chưa có người chấm lại, và ghi cỡ mẫu 8 bài mỗi phương pháp.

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
- Bước giải lại và đối chiếu thêm hai lượt gọi AI mỗi lần phản biện, nên tạo giáo án chậm hơn và tốn thêm khoảng 4.000–4.500 token mỗi lần. Gói miễn phí của Groq dễ chạm giới hạn mỗi phút khi demo; nên tạo sẵn một giáo án trước buổi trình bày.
- Bộ lọc thông tin cá nhân không bắt được mọi trường hợp, chẳng hạn biệt danh.
