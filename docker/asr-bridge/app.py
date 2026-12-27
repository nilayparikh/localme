"""OpenAI-compatible HTTP + Realtime transcription bridge for NVIDIA Nemotron ASR NIM.

NIM's Nemotron ASR Streaming serves Riva gRPC `StreamingRecognize` and no OpenAI
file-upload endpoint. GoModel already speaks OpenAI `/v1/audio/transcriptions`
and `/v1/realtime?intent=transcription`, so this bridge translates both to NIM's
gRPC streaming API and lets GoModel remain the only client-facing gateway.

All audio is normalized to 16 kHz mono PCM16 s16le, which is what the NIM's
INT8 TensorRT GB10 profile expects. Requests are authenticated with the internal
ASR_BRIDGE_API_KEY; the container publishes no host port and has no Caddy route.
"""

import asyncio
import base64
import json
import os
import queue
import subprocess
import threading
import uuid

import riva.client
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from starlette.datastructures import UploadFile

RIVA_URI = os.environ.get("RIVA_URI", "nemotron-nim:50051")
API_KEY = os.environ["ASR_BRIDGE_API_KEY"]
MODEL_ID = os.environ.get("ASR_MODEL_ALIAS", "nemotron-3.5-asr-streaming-0.6b")
MAX_UPLOAD_BYTES = int(os.environ.get("ASR_MAX_UPLOAD_BYTES", str(100 * 1024 * 1024)))
CHUNK_BYTES = 3200  # 100 ms of 16 kHz mono s16le

app = FastAPI(title="Nemotron ASR NIM OpenAI bridge", docs_url=None, redoc_url=None)


def authorize(presented: str | None) -> bool:
    return bool(API_KEY) and presented == f"Bearer {API_KEY}"


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    if request.url.path != "/health" and not authorize(request.headers.get("authorization")):
        return JSONResponse({"error": {"message": "unauthorized", "type": "authentication_error"}}, status_code=401)
    return await call_next(request)


@app.get("/health")
def health():
    return {"status": "ok", "riva": RIVA_URI, "model": MODEL_ID}


@app.get("/v1/models")
def models():
    return {
        "object": "list",
        "data": [{"id": MODEL_ID, "object": "model", "created": 0, "owned_by": "nvidia"}],
    }


def decode_pcm16(data: bytes) -> bytes:
    """Decode any ffmpeg-supported audio container to 16 kHz mono PCM16 s16le."""
    if not data:
        raise ValueError("empty audio upload")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("audio upload too large")
    try:
        result = subprocess.run(
            [
                "ffmpeg", "-v", "error", "-nostdin",
                "-i", "pipe:0",
                "-f", "s16le", "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1",
                "pipe:1",
            ],
            input=data,
            capture_output=True,
            check=True,
            timeout=120,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise ValueError("could not decode audio") from exc
    if not result.stdout:
        raise ValueError("decoded audio is empty")
    return result.stdout


def make_config(language: str | None, word_times: bool = False) -> riva.client.RecognitionConfig:
    lang = (language or "auto").strip() or "auto"
    return riva.client.RecognitionConfig(
        encoding=riva.client.AudioEncoding.LINEAR_PCM,
        sample_rate_hertz=16000,
        audio_channel_count=1,
        language_code=lang,
        max_alternatives=1,
        enable_automatic_punctuation=True,
        enable_word_time_offsets=word_times,
    )


def riva_results(pcm: bytes, language: str | None, interim: bool, word_times: bool = False):
    """Yield (is_final, text, words) tuples from NIM's gRPC StreamingRecognize."""
    auth = riva.client.Auth(uri=RIVA_URI, use_ssl=False)
    asr = riva.client.ASRService(auth)
    streaming_config = riva.client.StreamingRecognitionConfig(
        config=make_config(language, word_times=word_times),
        interim_results=interim,
    )

    def audio_chunks():
        for i in range(0, len(pcm), CHUNK_BYTES):
            yield pcm[i : i + CHUNK_BYTES]

    for response in asr.streaming_response_generator(
        audio_chunks=audio_chunks(), streaming_config=streaming_config
    ):
        for result in response.results:
            if not result.alternatives:
                continue
            alt = result.alternatives[0]
            words = []
            if word_times and getattr(alt, "words", None):
                for w in alt.words:
                    words.append({
                        "word": w.word,
                        "start": w.start_time / 1000.0,
                        "end": w.end_time / 1000.0,
                    })
            yield result.is_final, alt.transcript, words


def sse(event: dict | str) -> str:
    payload = "[DONE]" if event == "[DONE]" else json.dumps(event, ensure_ascii=False)
    return f"data: {payload}\n\n"


@app.post("/v1/audio/transcriptions")
async def transcriptions(request: Request):
    form = await request.form()
    file = form.get("file")
    if not isinstance(file, UploadFile):
        raise HTTPException(400, "file is required")
    model = str(form.get("model") or MODEL_ID)
    language = form.get("language")
    response_format = str(form.get("response_format") or "json")
    stream = str(form.get("stream") or "false")
    # GoModel sends the canonical bracketed key; also accept the unbracketed
    # alias for direct callers.
    granularities = form.getlist("timestamp_granularities[]") + form.getlist("timestamp_granularities")

    fmt = response_format.lower()
    if fmt not in ("json", "text", "verbose_json"):
        raise HTTPException(400, "response_format must be json, text, or verbose_json")
    if model not in (MODEL_ID, "local-asr"):
        raise HTTPException(404, f"model_not_found: {model}")

    raw = await file.read(MAX_UPLOAD_BYTES + 1)
    try:
        pcm = await asyncio.to_thread(decode_pcm16, raw)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    duration = len(pcm) / 2 / 16000.0
    want_words = fmt == "verbose_json" and "word" in granularities
    streaming = stream.lower() in ("true", "1")

    if streaming:
        def events():
            emitted = ""
            finals: list[str] = []
            try:
                for is_final, text, words in riva_results(pcm, language, interim=True, word_times=want_words):
                    if text.startswith(emitted):
                        delta = text[len(emitted):]
                    else:
                        delta = text
                    emitted = text
                    if delta:
                        yield sse({"type": "transcript.text.delta", "delta": delta})
                    if is_final:
                        finals.append(text)
                        emitted = ""
                transcript = " ".join(t for t in finals if t).strip()
                yield sse({"type": "transcript.text.done", "text": transcript})
                yield sse("[DONE]")
            except Exception as exc:
                yield sse({"type": "error", "error": str(exc)})

        return StreamingResponse(events(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})

    def collect():
        finals: list[str] = []
        words: list[dict] = []
        for is_final, text, w in riva_results(pcm, language, interim=False, word_times=want_words):
            if is_final:
                if text.strip():
                    finals.append(text.strip())
                words.extend(w)
        return " ".join(finals).strip(), words

    try:
        transcript, words = await asyncio.to_thread(collect)
    except Exception as exc:
        raise HTTPException(502, f"NIM transcription failed: {exc}") from exc

    if fmt == "text":
        return PlainTextResponse(transcript)
    if fmt == "verbose_json":
        body = {
            "task": "transcribe",
            "duration": duration,
            "text": transcript,
            "usage": {"type": "duration", "seconds": duration},
        }
        if want_words:
            body["words"] = words
        return JSONResponse(body)
    return JSONResponse({"text": transcript, "usage": {"type": "duration", "seconds": duration}})


class LiveSession:
    """One OpenAI Realtime transcription session over one NIM gRPC stream."""

    def __init__(self, language: str | None):
        self.language = language
        self.audio_q: queue.Queue[bytes | None] = queue.Queue()
        self.events: asyncio.Queue[dict] = asyncio.Queue()
        self.loop = asyncio.get_running_loop()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _emit(self, event: dict):
        self.loop.call_soon_threadsafe(self.events.put_nowait, event)

    def _run(self):
        auth = riva.client.Auth(uri=RIVA_URI, use_ssl=False)
        asr = riva.client.ASRService(auth)
        streaming_config = riva.client.StreamingRecognitionConfig(
            config=make_config(self.language, word_times=True),
            interim_results=True,
        )

        def audio_chunks():
            while True:
                chunk = self.audio_q.get()
                if chunk is None:
                    return
                yield chunk

        try:
            for response in asr.streaming_response_generator(
                audio_chunks=audio_chunks(), streaming_config=streaming_config
            ):
                for result in response.results:
                    if not result.alternatives:
                        continue
                    alt = result.alternatives[0]
                    words = []
                    if getattr(alt, "words", None):
                        for w in alt.words:
                            words.append({
                                "word": w.word,
                                "start": w.start_time / 1000.0,
                                "end": w.end_time / 1000.0,
                            })
                    self._emit({
                        "type": "conversation.item.input_audio_transcription.delta",
                        "is_final": result.is_final,
                        "text": alt.transcript,
                        "words": words,
                    })
        except Exception as exc:
            self._emit({"type": "error", "error": {"type": "transcription_error", "message": str(exc)}})
        finally:
            self._emit({"type": "end"})

    def close(self):
        self.audio_q.put(None)


@app.websocket("/v1/realtime")
async def realtime(websocket: WebSocket, intent: str = "transcription", model: str = MODEL_ID):
    if intent != "transcription" or not authorize(websocket.headers.get("authorization")):
        await websocket.close(code=1008)
        return
    await websocket.accept()
    session: LiveSession | None = None
    emitted = ""
    seconds = 0.0
    full_words: list[dict] = []

    async def send(event: dict):
        event.setdefault("event_id", f"event_{uuid.uuid4().hex[:12]}")
        await websocket.send_json(event)

    await send({"type": "conversation.created", "conversation": {"id": f"conv_{uuid.uuid4().hex[:12]}", "object": "realtime.conversation"}})
    await send({
        "type": "session.created",
        "session": {
            "id": f"sess_{uuid.uuid4().hex[:12]}",
            "object": "realtime.transcription_session",
            "modalities": ["text"],
            "input_audio_format": "pcm16",
            "input_audio_params": {"sample_rate_hz": 16000, "num_channels": 1},
        },
    })

    try:
        while True:
            frame = await websocket.receive_json()
            ftype = frame.get("type")

            if ftype == "session.update":
                # GoModel pins session.audio.input.transcription.model to the
                # authorized model; NIM selects its deployed model itself, so
                # only the optional language hint is honored here.
                sess = frame.get("session", {})
                lang = None
                tr = sess.get("input_audio_transcription") or {}
                if isinstance(tr, dict):
                    lang = tr.get("language")
                if isinstance(sess.get("audio"), dict):
                    audio_input = sess["audio"].get("input") or {}
                    if isinstance(audio_input, dict):
                        tr = audio_input.get("transcription") or {}
                        if isinstance(tr, dict) and tr.get("language"):
                            lang = tr["language"]
                session = LiveSession(lang)
                await send({"type": "session.updated", "session": {"input_audio_transcription": {"language": lang or "auto", "model": MODEL_ID}}})

            elif ftype == "input_audio_buffer.append":
                if session is None:
                    session = LiveSession(None)
                pcm = base64.b64decode(frame["audio"])
                seconds += len(pcm) / 2 / 16000.0
                for i in range(0, len(pcm), CHUNK_BYTES):
                    session.audio_q.put(pcm[i : i + CHUNK_BYTES])

            elif ftype in ("input_audio_buffer.commit", "input_audio_buffer.done"):
                if session is None:
                    await send({"type": "input_audio_buffer.committed"})
                    await send({
                        "type": "conversation.item.input_audio_transcription.completed",
                        "transcript": "",
                        "usage": {"type": "duration", "seconds": round(seconds, 3)},
                    })
                    if ftype == "input_audio_buffer.done":
                        break
                    continue

                session.audio_q.put(None)  # terminate this gRPC stream
                await send({"type": "input_audio_buffer.committed"})
                finals: list[str] = []
                while True:
                    ev = await session.events.get()
                    if ev["type"] == "end":
                        break
                    if ev["type"] == "error":
                        await send(ev)
                        break
                    text = ev["text"]
                    delta = text[len(emitted):] if text.startswith(emitted) else text
                    emitted = text
                    if delta and not ev["is_final"]:
                        await send({
                            "type": "conversation.item.input_audio_transcription.delta",
                            "item_id": "item_0000",
                            "content_index": 0,
                            "delta": delta,
                        })
                    if ev["is_final"]:
                        finals.append(text.strip())
                        emitted = ""
                        full_words.extend(ev["words"])
                transcript = " ".join(t for t in finals if t).strip()
                await send({
                    "type": "conversation.item.input_audio_transcription.completed",
                    "item_id": "msg_0000",
                    "content_index": 0,
                    "transcript": transcript,
                    "words": full_words,
                    "usage": {"type": "duration", "seconds": round(seconds, 3)},
                })
                if ftype == "input_audio_buffer.done":
                    break
                session = None
                emitted = ""
                seconds = 0.0
                full_words = []

            elif ftype == "input_audio_buffer.clear":
                if session is not None:
                    session.close()
                    session = None
                emitted = ""
                seconds = 0.0
                full_words = []

    except WebSocketDisconnect:
        pass
    except Exception as exc:
        try:
            await send({"type": "error", "error": {"type": "transcription_error", "message": str(exc)}})
        except Exception:
            pass
    finally:
        if session is not None:
            session.close()
