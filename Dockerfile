# Stage 1: Build React + offline KaTeX workspace
FROM node:22-alpine AS frontend-builder

WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# Stage 2: Python 3.12 runtime serving FastAPI + built SPA + evaluation CLI
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MPLBACKEND=Agg \
    PORT=8000

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/ ./backend/
COPY data/cleaned_markdown/ ./data/cleaned_markdown/
COPY data/assets/ ./data/assets/
COPY data/chunks.jsonl data/syllabus_index.json data/test_cases.jsonl ./data/
COPY indexes/.gitkeep indexes/index_manifest.json ./indexes/
COPY evaluation/ ./evaluation/
COPY tests/fixtures/ ./tests/fixtures/
COPY frontend/app.py ./frontend/app.py
COPY --from=frontend-builder /app/frontend/dist ./frontend/dist

RUN useradd --create-home --shell /bin/sh appuser \
    && mkdir -p /app/outputs /app/indexes \
    && chown -R appuser:appuser /app/outputs /app/indexes

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/syllabus', timeout=4)" || exit 1

CMD ["uvicorn", "backend.api:app", "--host", "0.0.0.0", "--port", "8000"]
