# Internal OpenAI-compatible bridge for local Qwen3-TTS 0.6B CustomVoice.
#
# Runs the official qwen-tts PyTorch model in bfloat16 on CUDA 13 (GB10 sm_121)
# and exposes /v1/audio/speech, /v1/audio/voices, /v1/models, and /health to
# GoModel. No host port and no Caddy route: GoModel is the only client path.
# The model checkpoint is mounted read-only from the host; it is never copied
# into the image.
FROM nvidia/cuda:13.0.3-runtime-ubuntu24.04

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    VIRTUAL_ENV=/opt/tts/.venv \
    PATH=/opt/tts/.venv/bin:$PATH

RUN apt-get update && apt-get install -y --no-install-recommends \
      python3 python3-venv python3-pip \
      ffmpeg ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN python3 -m venv /opt/tts/.venv

WORKDIR /app
COPY docker/tts-bridge/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir \
      --extra-index-url https://download.pytorch.org/whl/cu130 \
      -r /app/requirements.txt

# Run as an unprivileged user. Only /tmp needs to be writable; /models is
# mounted read-only and no model weights or volumes are written at runtime.
RUN mkdir -p /data && chown -R 1000:1000 /data
ENV HOME=/data
USER 1000:1000

COPY docker/tts-bridge/app.py /app/app.py

EXPOSE 8000
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000", "--log-level", "info"]
