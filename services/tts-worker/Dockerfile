# Audiobook Studio — RunPod Serverless GPT-SoVITS v2Pro Worker (T6.1)
# Stateless container: base weights are baked in for FlashBoot; custom weights &
# emotion reference WAVs are cached ephemerally from Cloudflare R2 at runtime.

FROM nvidia/cuda:12.1.1-cudnn8-runtime-ubuntu22.04

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    GPTSOVITS_BASE_DIR=/opt/gptsovits/pretrained_models \
    R2_LOCAL_CACHE_DIR=/tmp/r2_cache \
    MODEL_VERSION=gptsovits-v2pro-1.0

RUN apt-get update && apt-get install -y --no-install-recommends \
    python3.11 \
    python3-pip \
    python3-dev \
    ffmpeg \
    libsndfile1 \
    git \
    curl \
    ca-certificates \
    && ln -sf /usr/bin/python3.11 /usr/bin/python3 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install GPT-SoVITS v2Pro repository and worker dependencies
RUN git clone --depth 1 https://github.com/RVC-Boss/GPT-SoVITS.git /opt/gptsovits

COPY requirements.txt /app/requirements.txt
RUN pip3 install --upgrade pip && \
    pip3 install -r /app/requirements.txt && \
    pip3 install -r /opt/gptsovits/requirements.txt || true

# Bake base pretrained GPT-SoVITS v2Pro weights into image for fast FlashBoot cold starts.
# Override GPTSOVITS_PRETRAINED_URL at build time with your mirrored R2/HF bundle.
ARG GPTSOVITS_PRETRAINED_URL=""
RUN mkdir -p "${GPTSOVITS_BASE_DIR}" "${R2_LOCAL_CACHE_DIR}" && \
    if [ -n "${GPTSOVITS_PRETRAINED_URL}" ]; then \
        curl -fsSL "${GPTSOVITS_PRETRAINED_URL}" | tar -xz -C "${GPTSOVITS_BASE_DIR}"; \
    fi

COPY handler.py train_gptsovits.py /app/

CMD ["python3", "-u", "/app/handler.py"]
