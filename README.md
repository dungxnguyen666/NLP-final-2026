# NLP-final-2026
NLP2026@

## Cấu trúc dự án

```text
NLP-final-2026/
|-- app.py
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
|-- src/
|   |-- __init__.py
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

## Phân công theo nhánh

| Thành viên | Nhánh dự kiến | Tệp phụ trách | Rà soát SGK |
| --- | --- | --- | --- |
| TV1 | `feat/data-rag` | `data/` (trừ `test_cases.jsonl`), `indexes/`, `ingest.py`, `retrieval.py`, `qa.py`, `test_retrieval.py` | Tập 1, Chương I |
| TV2 | `feat/agents-graph` | `llm_client.py`, `router.py`, `src/agents/`, `graph.py`, `patching.py` | Tập 2, Chương VI |
| TV3 | `feat/validators-math` | `validators.py`, `math_verifier.py`, `plotter.py`, `test_validators.py` | Tập 1, Chương II và V |
| TV4 | `feat/ui-export` | `app.py`, `storage.py`, `exporter.py` | Tập 2, Chương VIII |
| TV5 | `feat/eval-ci` | `evaluation/`, `data/test_cases.jsonl`, `test_e2e.py`, `Dockerfile`, `README.md` | Tập 2, Chương IX |

`src/schemas.py` và `tests/fixtures/` dùng chung cho cả nhóm và do người làm Bước 0 chuẩn bị trước khi tách nhánh. Các tệp mới là khung để triển khai, gồm tên mô-đun, chỗ đặt dữ liệu và fixture mẫu. Docker thuộc P1.

Lưu PDF SGK cục bộ trong `data/raw_pdfs/` và khóa API trong `.env`. Git bỏ qua các tệp này. Chỉ chia sẻ học liệu có quyền sử dụng và chỉ lưu hồ sơ ở cấp nhóm, tránh dữ liệu cá nhân học sinh.
