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
|       |-- DocxEditorView.jsx
|       |-- MathText.jsx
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
|   |-- answer_check.py
|   |-- arithmetic_check.py
|   |-- bloom.py
|   |-- diagnostic.py
|   |-- privacy.py
|   |-- quality_gate.py
|   |-- student_safety.py
|   |-- agents/
|   |   |-- __init__.py
|   |   |-- _shared.py
|   |   |-- curriculum.py
|   |   |-- designer.py
|   |   |-- critic.py
|   |   `-- coach.py
|   |-- graph.py
|   |-- patching.py
|   |-- omml.py
|   |-- pdf_renderer.py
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
|   |-- judge.py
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

`frontend/` chứa giao diện React và CSS, được build bằng Vite. FastAPI phục vụ bản build và API trên cùng địa chỉ. Ứng dụng soạn giáo án cho 16 bài trong phạm vi theo hồ sơ lớp, sửa từng hoạt động, xem và khôi phục phiên bản, hỏi đáp SGK, khảo sát đầu giờ và tải Markdown, DOCX hoặc PDF.

## Môi trường phát triển

Chạy từ thư mục gốc của repo. Dùng Python 3.11 hoặc 3.12 và Node.js 22 trở lên.

```powershell
python -m venv .venv
if (-not (Test-Path -LiteralPath .env)) {
    Copy-Item -LiteralPath .env.example -Destination .env
}
```

Git chỉ theo dõi mẫu `.env.example`. Chạy ứng dụng từ thư mục gốc bằng các lệnh sau.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
.\.venv\Scripts\python.exe -m frontend.app
```

Mở `http://127.0.0.1:8000` để dùng giao diện hoặc `http://127.0.0.1:8000/docs` để xem API. Giáo án và phiên bản lưu trong SQLite tại `outputs/storage.sqlite3` (đổi bằng biến `STORAGE_DB_PATH`), nên vẫn còn sau khi khởi động lại.

Khi đã cấu hình LLM, giáo án đi qua 3 agent, bộ kiểm tra tất định và SymPy. Khi chưa cấu hình LLM, ứng dụng trả bản khung dựng sẵn kèm cảnh báo và để trạng thái chờ giáo viên rà soát.

- Trước khi phản biện, một lượt AI giải lại mọi câu có đáp án (ba tầng và Exit Ticket) mà không được xem đáp án của giáo án. Đáp án khác nhau là lỗi chặn và được sửa đúng câu đó, không soạn lại cả bài. Một bộ kiểm tra không dùng AI tính lại các đẳng thức số viết trong đáp án.
- Nhãn "Qua kiểm định tự động" chỉ gắn khi không còn lỗi chặn, mọi đáp án đều khớp với lượt giải lại và SymPy xác minh được ít nhất một nhiệm vụ. AI giải lại vẫn có thể sai, nên nhãn này không thay cho giáo viên duyệt. Bài không có dạng toán SymPy hỗ trợ luôn ở trạng thái cần rà soát.
- Sửa tay một giáo án sẽ đưa nó về bản nháp và chạy lại bộ kiểm tra.
- `GET /api/plans/{id}/markdown` và `/export` mặc định trả **bản học sinh** (không có đáp án). Thêm `include_answers=true` để lấy bản giáo viên.
- API từ chối (HTTP 422) nội dung có vẻ chứa họ tên, số điện thoại, email hoặc số căn cước. Bộ lọc này không bắt được mọi trường hợp, chẳng hạn biệt danh.

Khi sửa giao diện, giữ FastAPI ở cổng 8000 và chạy Vite trong terminal thứ hai.

```powershell
npm.cmd --prefix frontend run dev
```

Mở địa chỉ Vite in trong terminal (thường là `http://127.0.0.1:5173`). Vite chuyển tiếp các yêu cầu `/api` sang FastAPI để giao diện tự tải lại khi sửa mã React.

### LLM client và phân luồng

Để bật LLM, điền khóa Groq vào `LLM_API_KEY` trong `.env` rồi khởi động lại backend. `.env.example` dùng model `openai/gpt-oss-120b` và endpoint `https://api.groq.com/openai/v1`. [Groq API Keys](https://console.groq.com/keys) · [Groq Chat Completions](https://console.groq.com/docs/openai)

Mẫu `.env.example` đặt timeout 45 giây mỗi lần gọi, tối đa 4 lần thử lại và chờ tối đa 65 giây mỗi lần thử lại theo `Retry-After`. Ba biến tương ứng là `LLM_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES` và `LLM_MAX_RETRY_WAIT_SECONDS`. Khi dùng OpenAI (trả phí), đặt `LLM_BASE_URL=https://api.openai.com/v1`, `LLM_MODEL=gpt-6-luna` và `LLM_TIMEOUT_SECONDS=120` vì model trả lời lâu hơn; kết quả benchmark trong báo cáo dùng `gpt-oss-120b`. Backend dùng luật định tuyến khi chưa cấu hình LLM. Bản ghi `llm_call` có trường `rate_limit_retry_after_seconds` để kiểm tra thời gian Groq yêu cầu chờ.

Thử `POST /api/route` tại `/docs` với một trong các chế độ `qa`, `create`, `edit`, `free`. Ví dụ `{"mode":"edit","plan_id":"sample","text":"Thêm gợi ý ở phần luyện tập phân hóa"}` trả về `edit_activity` với `activity_id` là `practice`. Thay đổi thiết lập cả tiết trả về `replan`. Endpoint phân luồng chỉ trả quyết định. Việc tạo và sửa giáo án nằm ở các endpoint `/api/plans`.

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

> Các thay đổi mới nhất, kế hoạch tiếp theo và hướng dẫn từng bước để chạy phần đo cuối trên máy khác: [docs/cap-nhat-he-thong-va-ke-hoach-tiep-theo.md](docs/cap-nhat-he-thong-va-ke-hoach-tiep-theo.md).

Chạy benchmark Pilot ngoại tuyến (không tốn API) với `--mock`, chấm mù độc lập (`--with-judge`), xuất gói chấm mù chuyên gia và tự động tổng hợp 10 nhóm metric + chẩn đoán khóa prompt Tuần 3 (`--auto-analyze`):

```powershell
.\.venv\Scripts\python.exe -m evaluation.run_benchmark --mode pilot --mock --with-judge --export-human-packet --auto-analyze --output-dir outputs/pilot_mock
.\.venv\Scripts\python.exe -m evaluation.run_benchmark --mode qa --mock --with-judge --output-dir outputs/pilot_mock
.\.venv\Scripts\python.exe -m evaluation.analyze_results --runs outputs/pilot_mock/runs.jsonl --judgments outputs/pilot_mock/judgments.jsonl --qa-runs outputs/pilot_mock/qa_runs.jsonl --qa-judgments outputs/pilot_mock/qa_judgments.jsonl --manifest outputs/pilot_mock/manifest.json --output-json outputs/pilot_mock/summary.json --output-md outputs/pilot_mock/summary.md
```

Các chế độ `--mode` hỗ trợ: `smoke` (16 bài + 6 ôn chương `C01_REV..C09_REV` + 3 bài 90 phút), `pilot` (30 giáo án), `main` (120 giáo án), `heldout` (120 giáo án, 8 bài không nằm trong `main`), `fallback` (75 giáo án), `full` (240 giáo án), `qa` (42 câu Q&A), `judge`. Khi chạy **Pilot / Benchmark thật bằng LLM API**, bỏ cờ `--mock` và cấu hình `LLM_*` (Groq/OpenAI/Gemini) cùng `JUDGE_LLM_*` (model giám khảo độc lập khác backbone) trong `.env`.

Khi đọc kết quả:

- 8 bài của `main` (B02, B03, B13, B14, B17, B24, B25, B26) đã được dùng để tìm lỗi và cải tiến hệ thống, nên chỉ là bộ phát triển. Điểm so sánh cuối cùng lấy từ `--mode heldout` (B01, B04, B12, B15, B16, B18, B23, B27). Bộ này cũng được dùng để phân tích lỗi khi phát triển B5. B01 và B16 từng xuất hiện khi chạy thử và làm demo; hãy ghi rõ điều đó trong báo cáo.
- B1–B5 dùng cùng yêu cầu đầu ra, cùng mục tiêu bài học, cùng bộ kiểm tra cuối và cùng nguồn SGK khi giám khảo chấm. B1 không được cấp SGK nên luôn trượt phần trích dẫn; hãy so B1 bằng cột "Hard Pass (không tính trích dẫn)".
- Cột "Rubric (lỗi = 0)" tính cả lượt chạy lỗi. Báo cáo cột này cùng điểm trung bình thường.
- Giám khảo (`judge-v2`) phải tự giải lại từng câu ở ba tầng và Exit Ticket trước khi cho điểm. `A2`, `A4`, `P4` được mã chương trình đối chiếu theo cùng một quy tắc cho B1–B5 (xem `evaluation/judge_rubric.md`).
- Chấm lại cùng một giáo án có thể lệch 1–2 điểm. Không kết luận từ một bài; so trung bình trên nhiều bài và đối chiếu với điểm của giáo viên.
- `seed` chỉ là nhãn để ghép cặp lượt chạy; LLM client không gửi seed cho nhà cung cấp.
- Chi phí hiện `N/A` khi model chưa có trong bảng giá `DEFAULT_PRICING_SNAPSHOT` của `evaluation/run_benchmark.py`. Kiểm tra lại giá trước khi đưa vào báo cáo.
- Trước khi chạy thật, kiểm tra hạn mức của tài khoản. Chạy thử một bài (12/2026) tốn khoảng 105.000 token cho đủ 5 phương pháp (B1 5.000, B2 7.000, B3 38.000, B4 11.000, B5 45.000), nên `pilot` cần khoảng 0,6 triệu và `main` khoảng 2–2,5 triệu token. [Gói miễn phí của Groq](https://console.groq.com/docs/rate-limits) cho `openai/gpt-oss-120b` 200.000 token mỗi ngày và 8.000 token mỗi phút: `main` sẽ mất ít nhất 10 ngày, và bước viết lại toàn bài của B3 vượt giới hạn mỗi phút nên B3 phải giữ bản chưa sửa. Nếu không trả phí: chạy `--mode pilot --profiles A` trước (3 bài × 5 phương pháp, khoảng 0,3 triệu token), rồi `--mode qa`. Còn hạn mức thì chạy `--mode pilot --profiles A B --resume` để thêm hồ sơ lớp thứ hai. Ghi cỡ mẫu và giới hạn của B3 vào báo cáo.
- Để chạy nhiều giáo án mà không trả phí: [Cerebras](https://inference-docs.cerebras.ai/support/rate-limits) phục vụ cùng `gpt-oss-120b`, bản dùng thử cho 1 triệu token mỗi ngày và 5 yêu cầu mỗi phút, chạy `main` mất khoảng 2 ngày và đủ chỗ cho bước viết lại của B3. Phần đo cuối dùng `--mode heldout --profiles A --resume`; chỉ thêm hồ sơ `B`, `C` khi còn hạn mức để dừng lúc nào kết quả cũng cân đối. LLM client không bật chế độ JSON ép buộc của Cerebras vì chế độ đó làm hỏng lệnh LaTeX như `\Delta`. Điền `BENCHMARK_LLM_*` trong `.env`; app vẫn dùng `LLM_*`. Không trộn lượt chạy của hai nhà cung cấp trong một báo cáo; `--resume` tự loại lượt có tên model khác. Không ghép nhiều tài khoản Groq để vượt hạn mức vì [chính sách sử dụng](https://console.groq.com/docs/legal/ai-policy) cấm. Nếu trả phí được thì nâng lên gói Developer: giữ nguyên model và cấu hình, [250.000 token mỗi phút](https://console.groq.com/docs/models), và đặt trần chi tiêu ở mục Spend Limits. Theo giá 12/2026, `main` tốn khoảng 1,2 USD tiền sinh giáo án và 1,1 USD tiền giám khảo `gpt-4.1-mini`.
- Khi nhà cung cấp báo hết hạn mức, benchmark dừng với mã thoát 3 và không lưu lượt dở dang. Chạy lại đúng lệnh cũ và thêm `--resume`.
- `--resume` chỉ dùng lại lượt chạy cùng model, cùng phiên bản prompt và cùng dữ liệu. Kết quả cũ không dùng lại được sao lưu thành `runs.<thời gian>.jsonl` hoặc `qa_runs.<thời gian>.jsonl`.

## Giới hạn

- **Chưa có giáo viên chấm.** Nhóm không mời được giáo viên Toán, nên điểm giáo án do giám khảo AI (`gpt-4.1-mini`) chấm mù theo rubric 15 tiêu chí. Giám khảo AI có thể chấm sai, và nhóm chưa tính được độ đồng thuận với người chấm (Cohen's kappa, Spearman).
- **Quy mô đo nhỏ.** So sánh B1–B5 dùng 8 bài học và 3 hồ sơ lớp (A, B, C), tổng cộng 120 giáo án. Hồ sơ A và B của các bài này cũng được dùng để phân tích lỗi khi phát triển B5, hồ sơ C chỉ dùng để đánh giá.
- **B5 chậm và tốn hơn.** Mỗi giáo án mất khoảng 2 phút và 49.000 token, so với 48 giây và 29.000 token của B3.
- **SymPy chỉ kiểm được một phần.** Bài chứng minh, bài toán lời văn và lời giải mở nằm ngoài các dạng được hỗ trợ. Các câu đó do AI giải lại, nên giáo viên vẫn cần duyệt trước khi dùng.
- **Tiết 90 phút còn đơn giản.** Hệ thống kéo dài 4 hoạt động cho đủ thời gian, chưa chia thành hai tiết, và có thể đặt câu hỏi thiếu số liệu cụ thể.
- **Dữ liệu SGK là bản biên tập rút gọn.** Kho có 100 đoạn cho 16 bài và 6 mục ôn chương, không phải nguyên văn sách, và không có các chương Hình học.
- **Chưa thử trên lớp thật.** Hệ thống chưa được đánh giá bằng kết quả học tập của học sinh.

## Đóng gói Docker & CI tự động (P1 — TV5)

Build và chạy toàn bộ ứng dụng (React + KaTeX SPA + FastAPI) trong một container 2 tầng (`node:22-alpine` → `python:3.12-slim`, chạy dưới quyền non-root `appuser`, tự kiểm tra sức khỏe qua `/api/syllabus`, loại trừ `.env`, `data/raw_pdfs/`, `outputs/` qua `.dockerignore`):

```powershell
docker build -t toan10-multi-agent:v4 .
docker run --rm -p 8000:8000 --env-file .env toan10-multi-agent:v4
```

Pipeline GitHub Actions tại [`.github/workflows/ci.yml`](.github/workflows/ci.yml) tự chạy trên mỗi push/PR:
- Toàn bộ bộ kiểm thử ngoại tuyến `pytest -q` (không cần API key).
- Chuỗi CLI kiểm chứng ngoại tuyến `v10` (`--mode smoke --mock`, `--mode heldout --profiles A --mock --with-judge --export-human-packet --auto-analyze`, `--mode qa --mock --with-judge --auto-analyze`).
- Kiểm tra build giao diện React + KaTeX (`npm --prefix frontend ci && npm --prefix frontend run build`).

Báo cáo kiểm định TV5 & tổng hợp số liệu thực nghiệm xem tại [`docs/tv5-week4-eval-ci-report.md`](docs/tv5-week4-eval-ci-report.md).

