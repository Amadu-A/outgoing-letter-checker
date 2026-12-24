# Dockerfile
# Единый непривилегированный образ. Исходные материалы подключаются только во время работы.
FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends libreoffice-writer fonts-liberation2 fonts-dejavu-core fontconfig tesseract-ocr-rus tesseract-ocr-eng tesseract-ocr libseccomp2 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
RUN pip install --no-cache-dir uv==0.12.23
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-cache
ENV PATH="/app/.venv/bin:$PATH" HOME=/app/.tmp/temp TMPDIR=/app/.tmp/temp PYTHONDONTWRITEBYTECODE=1 RUFF_CACHE_DIR=/app/.tmp/ruff_cache OMP_THREAD_LIMIT=1
COPY .env.example ./
COPY docs/1C_API.md docs/openapi-1c.yaml ./docs/
COPY app ./app/
# Права закрытого каталога хоста не должны блокировать веб-шрифты внутри образа.
RUN chmod 755 app/static/fonts app/static/fonts/web && chmod 644 app/static/fonts/web/*.woff2 app/static/fonts/web/*.txt
COPY tests ./tests/
USER 1000:1000
CMD ["uvicorn","app.main:api","--host","0.0.0.0","--port","8000","--no-proxy-headers","--no-access-log"]
