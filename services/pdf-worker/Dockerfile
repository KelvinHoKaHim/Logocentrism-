# Audiobook Studio — Runpod Serverless CPU PDF Parser Worker
# Build from repository root: docker build -f services/pdf-worker/Dockerfile .

FROM python:3.12-slim-bookworm

LABEL org.opencontainers.image.source="https://github.com/KelvinHoKaHim/Logocentrism-" \
      org.opencontainers.image.description="Audiobook Studio PyMuPDF4LLM + Layout Runpod CPU Worker"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY services/pdf-worker/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

RUN mkdir -p /app/app/services && \
    touch /app/app/__init__.py /app/app/services/__init__.py
COPY services/api/app/services/parsers /app/app/services/parsers
COPY services/pdf-worker/handler.py /app/handler.py

RUN python3 -c "import pymupdf.layout, handler; print('warmup_s=', handler.warmup_layout_models())" \
    && useradd --create-home --shell /bin/bash appuser \
    && chown -R appuser:appuser /app

USER appuser

CMD ["python3", "-u", "/app/handler.py"]
