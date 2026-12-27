"""OpenAI-compatible /v1/audio/speech bridge for local Qwen3-TTS 0.6B CustomVoice.

GoModel routes /v1/audio/speech to this internal service with its normal keys,
model allowlist, usage tracking, and log_audio_bodies: false policy. This bridge
holds no client credentials: TTS_BRIDGE_API_KEY is shared only by GoModel and
this container. The model checkpoint is mounted read-only at /models.
"""

from __future__ import annotations

import asyncio
import hmac
import io
import logging
import os
import subprocess
import time
from contextlib import asynccontextmanager
from typing import Any

import soundfile as sf
import torch
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from qwen_tts import Qwen3TTSModel

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
log = logging.getLogger("tts-bridge")

MODEL_DIR = os.path.join("/models", os.environ.get("TTS_MODEL_DIR", "Qwen3-TTS-12Hz-0.6B-CustomVoice"))
MODEL_ALIAS = os.environ.get("TTS_MODEL_ALIAS", "qwen3-tts-0.6b-customvoice")
DEVICE = os.environ.get("TTS_DEVICE", "cuda:0")
ATTN_IMPL = os.environ.get("TTS_ATTN_IMPLEMENTATION", "sdpa")
DEFAULT_VOICE = os.environ.get("TTS_DEFAULT_VOICE", "vivian").lower()
DEFAULT_LANGUAGE = os.environ.get("TTS_DEFAULT_LANGUAGE", "Auto")
API_KEY = os.environ.get("TTS_BRIDGE_API_KEY", "")
MAX_INPUT_CHARS = int(os.environ.get("TTS_MAX_INPUT_CHARS", "4000"))
MAX_NEW_TOKENS = int(os.environ.get("TTS_MAX_NEW_TOKENS", "2048"))

FORMATS = {
    "wav": ("audio/wav", "wav"),
    "mp3": ("audio/mpeg", "mp3"),
    "flac": ("audio/flac", "flac"),
    "pcm": ("audio/pcm", None),
    "aac": ("audio/aac", "adts"),
    "opus": ("audio/ogg", "opus"),
}

_state: dict[str, Any] = {"model": None, "voices": [], "languages": [], "ready": False}
# One resident GPU model: serialize inference so concurrent requests cannot
# contend for the same CUDA context or allocate duplicate KV/workspace memory.
_infer_lock = asyncio.Lock()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if not API_KEY:
        raise RuntimeError("TTS_BRIDGE_API_KEY must be non-empty")
    if not os.path.isfile(os.path.join(MODEL_DIR, "config.json")):
        raise RuntimeError(f"model config not found at {MODEL_DIR}")
    if DEVICE.startswith("cuda") and not torch.cuda.is_available():
        raise RuntimeError("CUDA is not available to the TTS bridge")

    log.info("loading %s on %s (bfloat16, attn=%s)", MODEL_DIR, DEVICE, ATTN_IMPL)
    started = time.monotonic()
    model = Qwen3TTSModel.from_pretrained(
        MODEL_DIR,
        device_map=DEVICE,
        dtype=torch.bfloat16,
        attn_implementation=ATTN_IMPL,
    )
    voices = sorted(v.lower() for v in (model.get_supported_speakers() or []))
    languages = sorted(v.lower() for v in (model.get_supported_languages() or []))
    if DEFAULT_VOICE not in voices:
        raise RuntimeError(f"TTS_DEFAULT_VOICE={DEFAULT_VOICE} is not in {voices}")
    _state.update(model=model, voices=voices, languages=languages, ready=True)
    log.info(
        "model ready in %.1fs; %d voices, %d languages",
        time.monotonic() - started,
        len(voices),
        len(languages),
    )
    try:
        yield
    finally:
        _state["ready"] = False
        _state["model"] = None


app = FastAPI(title="Local Qwen3-TTS bridge", lifespan=lifespan)


def _authorize(authorization: str | None, x_api_key: str | None) -> None:
    supplied = ""
    if authorization and authorization.lower().startswith("bearer "):
        supplied = authorization[7:].strip()
    elif x_api_key:
        supplied = x_api_key.strip()
    if not supplied or not hmac.compare_digest(supplied, API_KEY):
        raise HTTPException(status_code=401, detail="invalid internal TTS key")


@app.get("/health")
async def health():
    if not _state["ready"]:
        return JSONResponse(status_code=503, content={"status": "loading"})
    return {
        "status": "ok",
        "loaded": True,
        "service": "qwen3-tts-bridge",
        "model": MODEL_ALIAS,
        "device": DEVICE,
        "voices": len(_state["voices"]),
    }


@app.get("/v1/models")
async def models(authorization: str | None = Header(default=None), x_api_key: str | None = Header(default=None)):
    _authorize(authorization, x_api_key)
    return {
        "object": "list",
        "data": [{"id": MODEL_ALIAS, "object": "model", "owned_by": "qwen3-tts"}],
    }


@app.get("/v1/audio/voices")
async def voices(
    model: str | None = None,
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
):
    _authorize(authorization, x_api_key)
    if model and model.split("/", 1)[-1] != MODEL_ALIAS:
        raise HTTPException(status_code=404, detail=f"unknown model: {model}")
    return {"voices": [{"id": v, "name": v} for v in _state["voices"]]}


def _atempo_filters(speed: float) -> str:
    """Build chained ffmpeg atempo filters for OpenAI's 0.25-4.0 speed range."""
    filters = []
    remaining = speed
    while remaining > 2.0:
        filters.append("atempo=2.0")
        remaining /= 2.0
    while remaining < 0.5:
        filters.append("atempo=0.5")
        remaining /= 0.5
    filters.append(f"atempo={remaining:.6f}")
    return ",".join(filters)


def _encode_audio(wav_bytes: bytes, sr: int, response_format: str, speed: float) -> tuple[bytes, str]:
    content_type, ffmpeg_fmt = FORMATS[response_format]
    if speed == 1.0 and response_format == "wav":
        return wav_bytes, content_type
    if speed == 1.0 and response_format == "pcm":
        data, _ = sf.read(io.BytesIO(wav_bytes), dtype="int16")
        return data.astype("<i2").tobytes(), content_type

    cmd = ["ffmpeg", "-v", "error", "-f", "wav", "-i", "pipe:0"]
    if speed != 1.0:
        cmd += ["-af", _atempo_filters(speed)]
    if response_format == "pcm":
        cmd += ["-f", "s16le", "-ac", "1", "-ar", str(sr), "pipe:1"]
    else:
        cmd += ["-f", ffmpeg_fmt, "pipe:1"]
    proc = subprocess.run(cmd, input=wav_bytes, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg encode failed: {proc.stderr.decode(errors='replace')[-500:]}")
    return proc.stdout, content_type


def _generate(text: str, voice: str, language: str, instructions: str | None, max_new_tokens: int) -> tuple[bytes, int]:
    model = _state["model"]
    kwargs: dict[str, Any] = {"max_new_tokens": max_new_tokens}
    if instructions:
        kwargs["instruct"] = instructions
    wavs, sr = model.generate_custom_voice(
        text=text,
        speaker=voice,
        language=language,
        **kwargs,
    )
    if not wavs:
        raise RuntimeError("model returned no audio")
    buf = io.BytesIO()
    sf.write(buf, wavs[0], sr, format="WAV", subtype="PCM_16")
    return buf.getvalue(), sr


@app.post("/v1/audio/speech")
async def speech(
    request: Request,
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
):
    _authorize(authorization, x_api_key)
    if not _state["ready"]:
        raise HTTPException(status_code=503, detail="TTS model is still loading")

    try:
        body: dict[str, Any] = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="expected a JSON body")

    text = body.get("input")
    if not isinstance(text, str) or not text.strip():
        raise HTTPException(status_code=400, detail="input is required")
    text = text.strip()
    if len(text) > MAX_INPUT_CHARS:
        raise HTTPException(status_code=400, detail=f"input exceeds {MAX_INPUT_CHARS} characters")

    # GoModel's native `openai` provider injects voice="alloy" when a client
    # omits it. Qwen3-TTS has no "alloy" speaker, so treat that sentinel as
    # "no voice requested" and apply TTS_DEFAULT_VOICE instead.
    voice = str(body.get("voice") or "").strip().lower()
    if voice in ("", "alloy"):
        voice = DEFAULT_VOICE
    if voice not in _state["voices"]:
        raise HTTPException(status_code=400, detail=f"unknown voice {voice!r}; supported: {', '.join(_state['voices'])}")

    language = str(body.get("language") or DEFAULT_LANGUAGE).strip().lower()
    if language != "auto" and language not in _state["languages"]:
        raise HTTPException(
            status_code=400,
            detail=f"unsupported language {language!r}; supported: auto, {', '.join(_state['languages'])}",
        )
    if language == "auto":
        language = "Auto"

    response_format = str(body.get("response_format") or "wav").strip().lower()
    if response_format not in FORMATS:
        raise HTTPException(status_code=400, detail=f"unsupported response_format: {response_format}")

    try:
        speed = float(body.get("speed", 1.0))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="speed must be a number")
    if not 0.25 <= speed <= 4.0:
        raise HTTPException(status_code=400, detail="speed must be between 0.25 and 4.0")

    max_new_tokens = body.get("max_new_tokens", MAX_NEW_TOKENS)
    try:
        max_new_tokens = int(max_new_tokens)
        if not 1 <= max_new_tokens <= 8192:
            raise ValueError
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="max_new_tokens must be between 1 and 8192")

    instructions = body.get("instructions")
    if instructions is not None and not isinstance(instructions, str):
        raise HTTPException(status_code=400, detail="instructions must be a string")

    started = time.monotonic()
    try:
        async with _infer_lock:
            wav_bytes, sr = await asyncio.to_thread(
                _generate, text, voice, language, instructions, max_new_tokens
            )
        audio, content_type = await asyncio.to_thread(_encode_audio, wav_bytes, sr, response_format, speed)
    except HTTPException:
        raise
    except Exception as exc:
        log.exception("speech generation failed (voice=%s, chars=%d)", voice, len(text))
        raise HTTPException(status_code=500, detail=f"speech generation failed: {exc}") from exc

    log.info(
        "speech ok voice=%s language=%s format=%s speed=%.2f chars=%d bytes=%d elapsed=%.1fs",
        voice,
        language,
        response_format,
        speed,
        len(text),
        len(audio),
        time.monotonic() - started,
    )
    return Response(content=audio, media_type=content_type, headers={"X-Audio-Sample-Rate": str(sr)})
