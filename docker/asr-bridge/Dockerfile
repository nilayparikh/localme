# OpenAI-compatible bridge for the local Nemotron ASR Streaming NIM.
#
# Nemotron ASR Streaming NIM serves Riva gRPC StreamingRecognize (plus an
# incomplete Realtime WebSocket surface in 1.5.x), but no OpenAI
# /v1/audio/transcriptions endpoint. This bridge translates OpenAI file
# transcription and OpenAI Realtime transcription events into NIM's gRPC
# StreamingRecognize, so GoModel can expose it through its native `openai`
# provider with keys, allowlists, usage tracking, and no bypass routes.
# It holds no model weights and needs no GPU.
FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
      ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY docker/asr-bridge/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY docker/asr-bridge/app.py /app/app.py

ENV PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000", "--log-level", "info"]
