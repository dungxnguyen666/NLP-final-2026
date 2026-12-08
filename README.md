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

Để bật phân loại bằng LLM cho yêu cầu chat tự do, điền `LLM_API_KEY` và `LLM_MODEL` trong `.env` rồi khởi động lại backend. `LLM_BASE_URL` mặc định là `https://api.openai.com/v1`; có thể dùng URL gốc của API tương thích Chat Completions có JSON mode. Tùy chọn `LLM_TIMEOUT_SECONDS` và `LLM_MAX_RETRIES` mặc định là 20 giây mỗi lần gọi và 2 lần thử lại. Backend dùng luật định tuyến khi chưa cấu hình LLM. Khi chạy qua `python -m frontend.app`, xem bản ghi `llm_call` trong terminal.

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

Lưu PDF SGK cục bộ trong `data/raw_pdfs/`. Git bỏ qua PDF trong thư mục này. Chỉ chia sẻ học liệu có quyền sử dụng và chỉ lưu hồ sơ ở cấp nhóm, tránh dữ liệu cá nhân học sinh.
