# Audiobook Studio — RunPod Serverless GPT-SoVITS v2Pro Worker (T6.1 / T6.3)
# Stateless container: lean v2Pro base weights + CUDA FP16 config are baked in
# for FlashBoot; custom weights & emotion WAVs are cached ephemerally from R2.

FROM pytorch/pytorch:2.5.1-cuda12.4-cudnn9-runtime

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    GPTSOVITS_REPO_DIR=/opt/gptsovits \
    GPTSOVITS_BASE_DIR=/opt/gptsovits/GPT_SoVITS/pretrained_models \
    GPTSOVITS_INFER_CONFIG=/opt/gptsovits/GPT_SoVITS/configs/tts_infer_v2pro_cuda.yaml \
    R2_LOCAL_CACHE_DIR=/tmp/r2_cache \
    MODEL_VERSION=gptsovits-v2pro-1.0

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    cmake \
    ffmpeg \
    libsndfile1 \
    git \
    curl \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Clone upstream GPT-SoVITS v2Pro repository
RUN git clone --depth 1 https://github.com/RVC-Boss/GPT-SoVITS.git /opt/gptsovits

# Install upstream + worker dependencies strictly (no suppressed errors)
COPY requirements.txt /app/requirements.txt
RUN pip install --upgrade pip && \
    pip install --no-deps -r /opt/gptsovits/extra-req.txt && \
    pip install -r /opt/gptsovits/requirements.txt && \
    pip install -r /app/requirements.txt

COPY download_weights.py entrypoint.sh handler.py train_gptsovits.py train_voxcpm_lora.py /app/
RUN chmod +x /app/entrypoint.sh && mkdir -p "${GPTSOVITS_BASE_DIR}/fast_langdetect" "${R2_LOCAL_CACHE_DIR}"

# Bake lean GPT-SoVITS v2Pro base weights (~1.9 GB) into image for fast FlashBoot cold starts.
# Override GPTSOVITS_PRETRAINED_URL with a mirrored .tar.gz bundle, or set
# DOWNLOAD_PRETRAINED_WEIGHTS=false for lightweight CI syntax checks.
ARG DOWNLOAD_PRETRAINED_WEIGHTS="true"
ARG GPTSOVITS_PRETRAINED_URL=""
RUN if [ "${DOWNLOAD_PRETRAINED_WEIGHTS}" = "true" ]; then \
        python3 /app/download_weights.py \
            --repo-dir /opt/gptsovits \
            --pretrained-archive-url "${GPTSOVITS_PRETRAINED_URL}" && \
        python3 /app/download_weights.py \
            --repo-dir /opt/gptsovits \
            --verify; \
    fi

ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["python3", "-u", "/app/handler.py"]
