FROM node:22-slim AS web
WORKDIR /web
COPY apps/mobile/package.json ./
RUN npm install --no-audit --no-fund
COPY apps/mobile/ ./
RUN npx expo export --platform web

FROM python:3.12-slim-bookworm

LABEL org.opencontainers.image.source="https://github.com/KelvinHoKaHim/Logocentrism-" \
      org.opencontainers.image.description="Audiobook Studio FastAPI + Web SPA"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libsndfile1 \
    curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY services/api/pyproject.toml /app/pyproject.toml
COPY services/api/app /app/app
COPY services/api/migrations /app/migrations
COPY services/api/scripts /app/scripts
COPY --from=web /web/dist /app/web_dist

RUN pip install --no-cache-dir . \
    && useradd --create-home --shell /bin/bash appuser \
    && chown -R appuser:appuser /app

USER appuser

ENV WEB_DIST_PATH=/app/web_dist
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/health || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
