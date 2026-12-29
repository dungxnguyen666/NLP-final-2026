# Soạn Toán

Hệ thống đa tác tử hỗ trợ giáo viên soạn giáo án phân hóa môn Toán 10 (bộ *Kết nối tri thức với cuộc sống*) và hỏi đáp theo SGK.

## Cấu trúc thư mục

```text
NLP-final-2026/
|-- backend/                  Máy chủ và toàn bộ quy trình soạn bài
|   |-- agents/               Các tác tử dùng mô hình ngôn ngữ
|   |   |-- curriculum.py     Phân tích chương trình
|   |   |-- designer.py       Soạn bài và sửa phần bị lỗi
|   |   |-- coach.py          Tổ trưởng chuyên môn
|   |   |-- critic.py         Giải lại, đối chiếu và phản biện
|   |   `-- _shared.py        Phần dùng chung khi gọi mô hình
|   |-- graph.py              Quy trình LangGraph nối các bước
|   |-- schemas.py            Khuôn dữ liệu dùng chung
|   |-- ingest.py             Đọc SGK, chia đoạn, tạo chỉ mục
|   |-- retrieval.py          Tìm đoạn SGK theo phạm vi bài (FAISS, BM25)
|   |-- validators.py         Bộ luật kiểm tra giáo án
|   |-- math_verifier.py      Kiểm chứng phép toán bằng SymPy
|   |-- answer_check.py       Theo dõi đáp án nào đã được kiểm tra
|   |-- arithmetic_check.py   Tính lại các đẳng thức số trong đáp án
|   |-- quality_gate.py       Quy tắc gắn nhãn kiểm định
|   |-- patching.py           Ghép phần sửa vào giáo án
|   |-- student_safety.py     Ẩn đáp án trên phiếu học sinh
|   |-- qa.py                 Hỏi đáp SGK
|   |-- router.py             Phân loại yêu cầu của người dùng
|   |-- bloom.py              Thang đo Bloom
|   |-- diagnostic.py         Khảo sát đầu giờ
|   |-- privacy.py            Chặn thông tin cá nhân
|   |-- review_notes.py       Ghi chú kiểm tra cho giáo viên
|   |-- plotter.py            Vẽ đồ thị
|   |-- exporter.py           Xuất Markdown và DOCX
|   |-- pdf_renderer.py       Xuất PDF
|   |-- omml.py               Chuyển công thức sang Word
|   |-- storage.py            Lưu giáo án và các phiên bản
|   |-- llm_client.py         Kết nối dịch vụ mô hình ngôn ngữ
|   `-- api.py                API FastAPI
|-- frontend/                 Giao diện React (Vite)
|   |-- app.py                Lệnh khởi động ứng dụng
|   `-- src/                  Mã nguồn giao diện
|-- data/
|   |-- cleaned_markdown/     Nội dung SGK đã biên tập (T1, T2)
|   |-- assets/               Hình minh họa
|   |-- raw_pdfs/             Nơi đặt PDF SGK trên máy, không đưa lên Git
|   |-- chunks.jsonl          Các đoạn SGK dùng để tìm kiếm
|   |-- syllabus_index.json   Mục tiêu và bài tiên quyết của từng bài
|   `-- test_cases.jsonl      Bộ câu hỏi và ca thử
|-- indexes/                  Chỉ mục tìm kiếm
|-- evaluation/               So sánh các phương pháp B1–B5
|   |-- baselines.py          Cài đặt năm phương pháp
|   |-- run_benchmark.py      Chạy thực nghiệm
|   |-- judge.py              Giám khảo AI
|   |-- judge_rubric.md       15 tiêu chí chấm
|   `-- analyze_results.py    Tổng hợp kết quả
|-- tests/                    Kiểm thử tự động
|-- docs/                     Tài liệu của nhóm
|-- .github/workflows/ci.yml  Kiểm thử tự động trên GitHub
|-- .env.example              Mẫu cấu hình
|-- Dockerfile
`-- requirements.txt
```

## Hướng dẫn chạy

Cần có Python 3.11 trở lên, Node.js 22 trở lên, và Chrome hoặc Edge để xuất PDF. Các lệnh dưới đây dùng PowerShell và chạy từ thư mục gốc của dự án.

### 1. Cài đặt

```powershell
git clone https://github.com/dungxnguyen666/NLP-final-2026.git
cd NLP-final-2026
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
```

### 2. Cấu hình

```powershell
if (-not (Test-Path -LiteralPath .env)) { Copy-Item -LiteralPath .env.example -Destination .env }
```

Mở `.env` và điền khóa:

| Biến | Dùng cho |
|---|---|
| `LLM_API_KEY`, `LLM_MODEL`, `LLM_BASE_URL` | Soạn giáo án và hỏi đáp. Mẫu dùng `gpt-oss-120b` trên Groq |
| `EMBEDDING_API_KEY` | Tìm kiếm SGK bằng vectơ. Để trống thì dùng bộ nhúng ngoại tuyến |
| `BENCHMARK_LLM_*`, `JUDGE_LLM_*` | Chỉ cần khi chạy thực nghiệm |

Chưa điền `LLM_API_KEY` thì ứng dụng vẫn mở được nhưng chỉ trả về giáo án khung dựng sẵn. Không đưa file `.env` lên Git.

### 3. Chạy ứng dụng

```powershell
.\.venv\Scripts\python.exe -m frontend.app
```

- Giao diện: `http://127.0.0.1:8000`
- Tài liệu API: `http://127.0.0.1:8000/docs`

Khi sửa giao diện, giữ lệnh trên và mở thêm một cửa sổ khác để trang tự tải lại:

```powershell
npm.cmd --prefix frontend run dev
```

### 4. Chạy bằng Docker

```powershell
docker build -t soan-toan .
docker run --rm -p 8000:8000 --env-file .env soan-toan
```

### 5. Chạy kiểm thử

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Kiểm thử không gọi AI thật và không cần khóa API. GitHub tự chạy lại bộ này ở mỗi lần đẩy mã, theo [`.github/workflows/ci.yml`](.github/workflows/ci.yml).

### 6. Chạy thực nghiệm

Chạy thử không tốn lượt gọi AI:

```powershell
.\.venv\Scripts\python.exe -m evaluation.run_benchmark --mode heldout --profiles A --mock --with-judge --auto-analyze --output-dir outputs/thu_nghiem
```

Muốn chạy thật thì điền `BENCHMARK_LLM_*` và `JUDGE_LLM_*` trong `.env` rồi bỏ `--mock`. Nếu dừng giữa chừng, chạy lại đúng lệnh cũ và thêm `--resume`.

Cách đo, kết quả và hạn chế của thực nghiệm: [docs/cap-nhat-he-thong-va-ke-hoach-tiep-theo.md](docs/cap-nhat-he-thong-va-ke-hoach-tiep-theo.md).
