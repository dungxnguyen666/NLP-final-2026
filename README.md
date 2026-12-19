# NLP-final-2026
NLP2026@

## Cấu trúc dự án

```text
NLP-final-2026/
|-- frontend/
|   |-- app.py
|   |-- index.html
|   |-- package.json
|   |-- package-lock.json
|   |-- vite.config.js
|   `-- src/
|       |-- main.jsx
|       |-- Workspace.jsx
|       |-- SupportingViews.jsx
|       |-- Parabola.jsx
|       |-- api.js
|       `-- styles.css
|-- backend/
|   |-- __init__.py
|   |-- api.py
|   |-- schemas.py
|   |-- ingest.py
|   |-- retrieval.py
|   |-- qa.py
|   |-- llm_client.py
|   |-- router.py
|   |-- agents/
|   |   |-- __init__.py
|   |   |-- curriculum.py
|   |   |-- designer.py
|   |   `-- critic.py
|   |-- graph.py
|   |-- patching.py
|   |-- validators.py
|   |-- math_verifier.py
|   |-- plotter.py
|   |-- storage.py
|   `-- exporter.py
|-- requirements.txt
|-- .env.example
|-- .gitignore
|-- Dockerfile
|-- data/
|   |-- raw_pdfs/
|   |-- cleaned_markdown/
|   |   |-- T1/
|   |   `-- T2/
|   |-- assets/
|   |-- syllabus_index.json
|   |-- chunks.jsonl
|   `-- test_cases.jsonl
|-- indexes/
|-- evaluation/
|   |-- baselines.py
|   |-- run_benchmark.py
|   |-- analyze_results.py
|   `-- judge_rubric.md
`-- tests/
    |-- test_retrieval.py
    |-- test_validators.py
    |-- test_e2e.py
    `-- fixtures/
        |-- mock_chunks.jsonl
        |-- mock_syllabus_index.json
        |-- mock_lesson_plan.json
        |-- mock_review_result.json
        |-- mock_hard_errors.json
        `-- mock_llm_client.py
```

`frontend/` chứa giao diện React và CSS, được build bằng Vite. FastAPI phục vụ bản build và API trên cùng địa chỉ. Luồng demo hỗ trợ soạn Bài 16 theo hồ sơ lớp, sửa từng hoạt động, xem phiên bản, hỏi đáp theo chủ đề và tải Markdown.

## Môi trường phát triển

Chạy từ thư mục gốc của repo. Dùng Python 3.11 hoặc 3.12 và Node.js 22 trở lên.

```powershell
python -m venv .venv
if (-not (Test-Path -LiteralPath .env)) {
    Copy-Item -LiteralPath .env.example -Destination .env
}
```

Git chỉ theo dõi mẫu `.env.example`. Demo dùng nội dung mẫu của Bài 16, chạy từ thư mục gốc bằng các lệnh sau.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
.\.venv\Scripts\python.exe -m frontend.app
```

Mở `http://127.0.0.1:8000` để dùng giao diện hoặc `http://127.0.0.1:8000/docs` để xem API. Lịch sử demo lưu theo trình duyệt trong bộ nhớ máy chủ và sẽ mất khi khởi động lại. RAG, 3 agent, kiểm chứng SymPy và xuất DOCX/PDF thuộc phần tích hợp tiếp theo.

Khi sửa giao diện, giữ FastAPI ở cổng 8000 và chạy Vite trong terminal thứ hai.

```powershell
npm.cmd --prefix frontend run dev
```

Mở địa chỉ Vite in trong terminal (thường là `http://127.0.0.1:5173`). Vite chuyển tiếp các yêu cầu `/api` sang FastAPI để giao diện tự tải lại khi sửa mã React.

### LLM client và phân luồng

Để bật LLM, điền khóa Groq vào `LLM_API_KEY` trong `.env` rồi khởi động lại backend. `.env.example` dùng model `openai/gpt-oss-120b` và endpoint `https://api.groq.com/openai/v1`. [Groq API Keys](https://console.groq.com/keys) · [Groq Chat Completions](https://console.groq.com/docs/openai)

Mẫu `.env.example` đặt timeout 20 giây mỗi lần gọi, tối đa 2 lần thử lại và chờ tối đa 65 giây mỗi lần thử lại theo `Retry-After`. Ba biến tương ứng là `LLM_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES` và `LLM_MAX_RETRY_WAIT_SECONDS`. Backend dùng luật định tuyến khi chưa cấu hình LLM. Bản ghi `llm_call` có trường `rate_limit_retry_after_seconds` để kiểm tra thời gian Groq yêu cầu chờ.

Thử `POST /api/route` tại `/docs` với một trong các chế độ `qa`, `create`, `edit`, `free`. Ví dụ `{"mode":"edit","plan_id":"sample","text":"Thêm gợi ý ở phần luyện tập phân hóa"}` trả về `edit_activity` với `activity_id` là `practice`. Thay đổi thiết lập cả tiết trả về `replan`. Endpoint phân luồng chỉ trả quyết định, còn các endpoint giáo án hiện vẫn chạy nội dung demo trong lúc nhóm hoàn thiện ba agent.

## Phân công theo nhánh

| Thành viên | Nhánh dự kiến | Tệp phụ trách | Rà soát SGK |
| --- | --- | --- | --- |
| TV1 | `feat/data-rag` | `data/` (trừ `test_cases.jsonl`), `indexes/`, `backend/ingest.py`, `backend/retrieval.py`, `backend/qa.py`, `tests/test_retrieval.py` | Tập 1, Chương I |
| TV2 | `feat/agents-graph` | `backend/llm_client.py`, `backend/router.py`, `backend/agents/`, `backend/graph.py`, `backend/patching.py` | Tập 2, Chương VI |
| TV3 | `feat/validators-math` | `backend/validators.py`, `backend/math_verifier.py`, `backend/plotter.py`, `tests/test_validators.py` | Tập 1, Chương II và V |
| TV4 | `feat/ui-export` | `frontend/`, `backend/api.py`, `backend/storage.py`, `backend/exporter.py` | Tập 2, Chương VIII |
| TV5 | `feat/eval-ci` | `evaluation/`, `data/test_cases.jsonl`, `test_e2e.py`, `Dockerfile`, `README.md` | Tập 2, Chương IX |

`backend/schemas.py` và `tests/fixtures/` dùng chung cho cả nhóm. Docker thuộc P1.

## Quy ước dữ liệu, bản quyền & bảo mật (Khóa ở Bước 0)

1. **Phiên bản & phạm vi SGK:** Cả nhóm khóa đúng **một bản ấn hành** của bộ *Toán 10 — Kết nối tri thức với cuộc sống (Tập 1 & Tập 2)*, phạm vi đúng **16 bài chính thuộc 6 chương** (I, II, V, VI, VIII, IX) cùng các mục luyện tập/ôn chương liên quan; loại trừ các chương Hình học riêng biệt (III, IV, VII). Mọi chunk phải lưu đồng thời `printed_page` (số trang in) và `pdf_page_index` (chỉ mục trang PDF).
2. **Định danh ổn định:** Giữ nguyên số bài thực tế (`B01`..`B27`, không đánh lại `L01–L16`). Chuẩn ID chunk có dạng `T{1|2}_B{số_bài}_{LOẠI}{STT}` (ví dụ `T2_B16_DEF01`, `T2_B16_EX02`).
3. **Bản quyền học liệu & bí mật API:** Lưu PDF SGK cục bộ trong `data/raw_pdfs/`; Git bỏ qua toàn bộ PDF trong thư mục này và mọi tệp `.env*` (ngoại trừ `.env.example`). Không commit API key, token hoặc nguyên văn toàn bộ SGK lên repository công khai.
4. **Bảo vệ dữ liệu cá nhân:** Hệ thống chỉ sử dụng hồ sơ cấp nhóm (`ClassroomProfile`: sĩ số, tỷ lệ 3 nhóm, thiết bị, lỗ hổng kiến thức chung), **tuyệt đối không thu thập hoặc lưu trữ dữ liệu cá nhân học sinh**.
5. **Chống Prompt Injection & thực thi mã tùy ý:** Mọi văn bản trích từ SGK và nội dung nhập từ người dùng phải được đóng khung và xử lý hoàn toàn như **dữ liệu thuần (untrusted data)** — cấm tài liệu điều khiển luồng agent. Tuyệt đối không dùng `eval()`, `exec()`, hay thực thi biểu thức SymPy / mã Matplotlib tự sinh từ LLM; mọi phép kiểm chứng toán và vẽ đồ thị chỉ chạy qua whitelist `problem_type` đã khóa trong `backend/schemas.py`.
6. **Quy tắc sở hữu nhánh (chống conflict khi merge):** Chỉ TV1 được sửa `data/` (trừ `test_cases.jsonl`) và `indexes/`; chỉ TV2 được sửa `backend/agents/`; chỉ TV3 được sửa `backend/validators.py`, `backend/math_verifier.py`, `backend/plotter.py`. Nếu phát hiện lỗi ở module nhánh khác, mở issue hoặc trao đổi trực tiếp với chủ nhánh đó thay vì tự sửa chéo.

## Kiểm thử hợp đồng Bước 0

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

## Đánh giá & Benchmark (TV5 — `feat/eval-ci`)

Chạy benchmark Pilot ngoại tuyến (không tốn API) với `--mock`, chấm mù độc lập (`--with-judge`), xuất gói chấm mù chuyên gia và tự động tổng hợp 10 nhóm metric + chẩn đoán khóa prompt Tuần 3 (`--auto-analyze`):

```powershell
.\.venv\Scripts\python.exe -m evaluation.run_benchmark --mode pilot --mock --with-judge --export-human-packet --auto-analyze --output-dir outputs/pilot_mock
.\.venv\Scripts\python.exe -m evaluation.run_benchmark --mode qa --mock --with-judge --output-dir outputs/pilot_mock
.\.venv\Scripts\python.exe -m evaluation.analyze_results --runs outputs/pilot_mock/runs.jsonl --judgments outputs/pilot_mock/judgments.jsonl --qa-runs outputs/pilot_mock/qa_runs.jsonl --qa-judgments outputs/pilot_mock/qa_judgments.jsonl --manifest outputs/pilot_mock/manifest.json --output-json outputs/pilot_mock/summary.json --output-md outputs/pilot_mock/summary.md
```

Các chế độ `--mode` hỗ trợ: `smoke` (16 bài + 6 ôn chương `C01_REV..C09_REV` + 3 bài 90 phút), `pilot` (24 giáo án), `main` (120 giáo án), `fallback` (60 giáo án), `full` (240 giáo án), `qa` (38 câu Q&A), `judge`. Khi chạy **Pilot / Benchmark thật bằng LLM API**, bỏ cờ `--mock` và cấu hình `LLM_*` (Groq/OpenAI/Gemini) cùng `JUDGE_LLM_*` (model giám khảo độc lập khác backbone) trong `.env`.
