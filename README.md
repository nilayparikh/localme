# LocalmE

> [!WARNING]
> **Personal / experimental project - not production software.** No support,
> hardening, audit, or guarantees. Review the configuration yourself before use.

LocalmE is a self-hosted AI stack on an NVIDIA DGX Spark GB10. **Caddy** is the
single entry point on port `80`. **GoModel** fronts the providers; **Basalt
v0.11.0** serves **Mistral 5 Nano** locally (384K context, vision, two slots),
with llama.cpp embeddings, a Nemotron 3.5 ASR Streaming NIM, and Qwen3-TTS 0.6B
behind internal bridges. **Docling Serve** converts documents, and a shared
**PostgreSQL 17 + pgvector** server is available for future applications. An
outbound-only **Cloudflare Tunnel** connector can expose Caddy remotely.

All inference goes through GoModel keys, allowlists, and usage tracking. No
internal service publishes a host port.

## Quick start

1. Create the secret files and set keys (never commit them; keep mode `600`):

   ```bash
   cp .env.example .env
   cp .env.cloudflare.example .env.cloudflare
   cp .env.postgres.example .env.postgres
   chmod 600 .env .env.cloudflare .env.postgres
   printf 'NGC_API_KEY=%s\n' "$NGC_API_KEY" > .env.ngc
   chmod 600 .env.ngc
   ```

   Fill in `GOMODEL_MASTER_KEY` in `.env`, `POSTGRES_PASSWORD` in
   `.env.postgres`, `TUNNEL_TOKEN` in `.env.cloudflare`, `NGC_API_KEY` in
   `.env.ngc`, and the internal `BASALT_API_KEY`, `EMBED_API_KEY`,
   `ASR_BRIDGE_API_KEY`, and `TTS_BRIDGE_API_KEY` (each `openssl rand -hex 32`).
   Export `OC_API_KEY` from `~/.bashrc` for cloud failover; never put it in
   `.env`. See [`.env.example`](.env.example) for all defaults.

2. Download the models (mounted read-only from `~/models`):

   ```bash
   mkdir -p "$HOME/models/basalt" "$HOME/models/embedding" "$HOME/models/tts"
   hf download jesdga/Mistral-5-Nano-Basalt \
     Mistral-5-Nano-Preview-MXFP4.basalt --local-dir "$HOME/models/basalt"
   hf download Qwen/Qwen3-Embedding-4B-GGUF \
     Qwen3-Embedding-4B-Q5_K_M.gguf --local-dir "$HOME/models/embedding"
   hf download Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice \
     --local-dir "$HOME/models/tts/Qwen3-TTS-12Hz-0.6B-CustomVoice"
   ```

3. Build the local images and start Basalt **first** (it sizes its memory plan
   from available host memory; confirm ~85 GiB `MemAvailable` before starting):

   ```bash
   docker compose build basalt qwen-embed asr-bridge tts-bridge
   docker compose up -d basalt
   docker compose logs -f basalt   # Ctrl-C once healthy
   docker compose up -d
   ```

4. Verify:

   ```bash
   curl -fsS http://127.0.0.1/caddy/healthz
   curl -fsS http://127.0.0.1/gomodel/health
   set -a; . ./.env; set +a
   curl -fsS -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
     http://127.0.0.1/v1/models | jq -r '.data[].id'
   ```

## Endpoints

| What | URL | Model ID |
|---|---|---|
| OpenAI-compatible API | `http://<host>/v1` | see `/v1/models` |
| Anthropic-compatible API | `http://<host>/gomodel` | `local-llm` |
| Local chat | `http://<host>/v1/chat/completions` | `local-llm` |
| Local embeddings | `http://<host>/v1/embeddings` | `local-embeddings` |
| Local ASR | `http://<host>/v1/audio/transcriptions` | `local-asr` |
| Local ASR (live) | `ws://<host>/v1/realtime?intent=transcription&model=local-asr` | `local-asr` |
| Local TTS | `http://<host>/v1/audio/speech` | `local-tts` |
| Local TTS voices | `http://<host>/v1/audio/voices?model=local-tts` | `local-tts` |
| GoModel dashboard | `http://<host>/gomodel/admin/dashboard` | master key |
| Basalt dashboard | `http://<host>/basalt/` | `BASALT_API_KEY` |
| Docling | `http://<host>/docling/ui/` | - |

`local-llm` fails over to `opencode-go/hy4-flash` on a local outage or 300s
attempt timeout, so prompts may reach OpenCode Go and incur usage cost.

```bash
set -a; . ./.env; set +a
curl -fsS http://127.0.0.1/v1/chat/completions \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"local-llm","messages":[{"role":"user","content":"Reply with exactly: ok"}],"max_tokens":512}'
```

## Security essentials

- HTTP only on port `80`; port `443` stays closed. Use a trusted LAN or VPN.
- Caddy's `CADDY_ALLOWED_NETWORKS` is the LAN gate, not public authentication.
  Cloudflare Tunnel reaches only `http://caddy:80`; protect public admin and
  Docling paths with Cloudflare Access and block `/vllm/*`.
- Keep `.env`, `.env.postgres`, `.env.cloudflare`, and `.env.ngc` mode `600`,
  git-ignored, and out of documentation. Commit only the `.example` templates.
- Use managed GoModel keys for clients, not the master key.

## More detail

- [AGENTS.md](AGENTS.md) — canonical maintainer reference (invariants, full
  configuration, runbooks, troubleshooting).
- [`docs/`](docs/README.md) — operational guides:
  - [Full user guide](docs/user-guide.md) — setup, client examples (vision,
    embeddings, ASR, TTS, AnythingLLM, OpenCode, Claude Code, Docling),
    Cloudflare Tunnel, operations, backup, and troubleshooting.
  - [Windows HITL browser relay](docs/windows-browser-relay.md) — share one
    Windows `browse` browser session with Linux AI agents over SSH.
