# LocalmE

> [!WARNING]
> **Personal / experimental project - not production software.**
>
> This is a personal playground for local agentic development and air-gapped,
> self-hosted AI setups. It is experimental, under active and arbitrary change,
> and comes with **no support, hardening, audit, or guarantees**. Do not use it
> for production, multi-user deployments, or anything that matters without
> reviewing the code and configuration yourself.

LocalmE is a Docker Compose stack for a self-hosted AI gateway on an NVIDIA DGX
Spark GB10. **Caddy** is the single entry point on port `80`. **GoModel** fronts
the providers, **Basalt v0.11.0** serves **Mistral 5 Nano** as the local
generation engine, **Qwen3-Embedding-4B** provides local embeddings through
llama.cpp, the **NVIDIA Nemotron 3.5 ASR Streaming NIM** provides local batch
and live speech-to-text, and **Docling Serve** converts documents. A shared
**PostgreSQL 17 + pgvector** server backs the **Cognee** research/agent-memory
backend; the Cognee `cognee-memory` MCP runs locally on the developer machine.
An outbound-only **Cloudflare Tunnel** connector can expose Caddy securely to the
internet.

## What you get

- One LAN URL for OpenAI-compatible and Anthropic-compatible inference.
- One client-facing local chat model name, `local-llm`, served by Basalt and
  redirected by GoModel's virtual model.
- One client-facing local embedding model name, `local-embeddings`, redirected
  by GoModel to the llama.cpp-hosted embedding provider.
- One client-facing local ASR model name, `local-asr`, served by the NVIDIA
  Nemotron 3.5 ASR Streaming 0.6B NIM through an internal OpenAI-compatible
  bridge, with auto language detection, batch and live streaming, and GoModel
  keys/allowlists/usage tracking.
- Mistral 5 Nano on Basalt v0.11.0 with 384K context, two concurrent request
  slots, image input (vision), and prefix/checkpoint caching.
- Always-on local embeddings with no host port and no Caddy route.
- Cloud models through OpenCode Go, managed alongside the local models.
- Document conversion at `/docling`, including a browser playground.
- Shared research memory: Cognee backend (`cognee/cognee:1.6.21`) on PostgreSQL +
  pgvector, exposed at `http://<host>/cognee`; OpenCode launches the
  `cognee-memory` MCP locally via `uvx` stdio. The UI is served same-origin at
  `/cognee/ui`; no SSH tunnel or extra host port is used.
- A generic shared PostgreSQL server for future applications, with per-app
  database, role, schema, and optional pgvector installed in the app's schema.
- Dashboard keys, usage tracking, and model allowlists in GoModel.
- Optional permanent remote access through Cloudflare Tunnel: outbound-only, no
  router port forwarding, and only Caddy on port `80` is reachable by the
  connector.

## At a glance

| What | URL | Model ID |
|---|---|---|
| OpenAI-compatible API | `http://<host>/v1` | see `/v1/models` |
| GoModel-prefixed API | `http://<host>/gomodel/v1` | same catalog |
| Anthropic-compatible API | `http://<host>/gomodel` | `local-llm` or cloud ID |
| Local chat | `http://<host>/v1` | `local-llm` |
| Local embeddings | `http://<host>/v1/embeddings` | `local-embeddings` |
| Local ASR (batch / SSE) | `http://<host>/v1/audio/transcriptions` | `local-asr` |
| Local ASR (live WebSocket) | `ws://<host>/v1/realtime?intent=transcription&model=local-asr` | `local-asr` |
| Local TTS | `http://<host>/v1/audio/speech` | `local-tts` (9 preset voices) |
| Local TTS voices | `http://<host>/v1/audio/voices?model=local-tts` | `local-tts` |
| Cloud embeddings | `http://<host>/v1/embeddings` | `opencode-embed/qwen3-embedding-8b` |
| GoModel dashboard | `http://<host>/gomodel/admin/dashboard` | - |
| Basalt dashboard | `http://<host>/basalt/` | - |
| Docling API | `http://<host>/docling` | - |
| Docling UI | `http://<host>/docling/ui/` | - |
| Cognee backend API | `http://<host>/cognee` | REST under `/cognee/api/v1/*`; health at `/cognee/health` |
| Cognee UI | `http://<host>/cognee/ui` | Same-origin UI built with `basePath=/cognee/ui`; sign in with `DEFAULT_USER_EMAIL` / `DEFAULT_USER_PASSWORD`; no host port |
| Cognee MCP (local) | OpenCode MCP server `cognee-memory` | `uvx --from cognee-mcp==1.0.1 cognee-mcp` over stdio (`protocol: "2026-07-28"`), pointed at `http://<host>/cognee` |

The local alias is `local-llm`. GoModel declares it as a failover virtual
model: `basalt/local-llm` first, then `opencode-go/hy4-flash` on a retryable
failure or a 300-second per-attempt timeout, returning to Basalt as soon as it
recovers (`session_affinity: false`). Prompts — including Cognee memory
extraction — may therefore reach OpenCode Go and incur usage cost during a
local outage. Cognee uses the same `local-llm` alias through a restricted
managed key; see [Cognee shared research memory](#cognee-shared-research-memory).

## Architecture

```text
Internet ──HTTPS──► Cloudflare edge ──tunnel──► cloudflared ──┐
                                                              ▼
OpenAI SDK / curl ──────► Caddy :80 ──► /v1/*    ─┐ (rewritten to /gomodel/*)
OpenCode / Claude Code ─► Caddy :80 ──► /gomodel ─┴► GoModel ─┬─► OpenCode Go
                                                              ├─► Basalt :8080 (Mistral 5 Nano)
                                                              ├─► qwen-embed :8080 (internal)
                                                               ├─► tts-bridge :8000 (internal)
                                                              └─► asr-bridge :8000 ─► nemotron-nim :50051 (gRPC, internal)
curl / API client ──────► Caddy :80 ──► /vllm/* (ops only)     └─► external ops server (port 8000)
curl / Browser ─────────► Caddy :80 ──► /docling  Docling Serve
OpenCode/uvx MCP ───────► Caddy :80 ──► /cognee/api/v1/* ─► cognee:8000 ─┬─► PostgreSQL (cognee_db/cognee + ds_*)
ingest helper ──────────► Caddy :80 ──► /cognee/api/v1/*                 └─► GoModel (local-llm, local embeddings)
Browser ───────────────► Caddy :80 ──► /cognee/ui ──────► cognee-ui:3000
```

Basalt, `qwen-embed`, `tts-bridge`, `asr-bridge`, and `nemotron-nim` publish no host ports. GoModel is loopback-only on
`8080`; PostgreSQL is loopback-only on `5432`; the Cognee backend and UI publish no
host port. LAN clients use Caddy. Cognee's server-side containers are PostgreSQL,
the backend API, and the same-origin UI; MCP runs on the developer machine. `/vllm/*` is
an operations-only escape hatch to
whatever listens on the host at `CADDY_VLLM_UPSTREAM` (default
`host.docker.internal:8000`). There is no bundled vLLM service and no `vllm/...`
model in the GoModel catalog. The `cloudflared` connector joins a private
`tunnel` network shared only with Caddy and publishes no host port, so it cannot
reach the internal services directly. Remote clients use the same Caddy paths
over HTTPS through the Cloudflare hostname.

## How it works and memory lifecycle

LocalmE runs as always-on Docker services. Model files live on disk; a model
consumes host or GPU memory only when its process loads it.

### Request paths

- **Chat and translation** — Caddy `/v1/*` rewrites to GoModel `/gomodel/v1/*`.
  `local-llm` maps to `basalt`, which keeps Mistral 5 Nano loaded.
- **Embeddings** — GoModel `/v1/embeddings` proxies to `qwen-embed`;
  `local-embeddings` maps to `llama-cpp/qwen3-embedding-4b`.
- **Speech-to-text** — GoModel `/v1/audio/transcriptions` (batch/SSE) and
  `/v1/realtime?intent=transcription` (live WebSocket) proxy to `asr-bridge`;
  `local-asr` maps to `nemotron-nim/nemotron-3.5-asr-streaming-0.6b`. The bridge
  normalizes audio to 16 kHz mono PCM16 and streams to the NIM over Riva gRPC.
- **Text-to-speech** — GoModel `/v1/audio/speech` proxies to `tts-bridge`;
  `local-tts` maps to `qwen3-tts/qwen3-tts-0.6b-customvoice`. The official
  `qwen-tts` package runs Qwen3-TTS 12Hz 0.6B CustomVoice in bfloat16 on CUDA
  with 9 preset speakers, returning WAV/MP3/FLAC/PCM/AAC/Opus audio.
- **Documents** — Caddy `/docling/*` proxies to Docling Serve. Its models load
  on the first conversion, not at boot by default.
- **Shared memory** — Caddy `/cognee/api/v1/*` proxies to the Cognee backend,
  which uses PostgreSQL for relational metadata, pgvector, graph, and session
  cache. Its LLM calls use GoModel's `local-llm` (Basalt); embeddings use local
  `llama-cpp/qwen3-embedding-4b`. Docling-parsed documents are stored directly
  in Cognee with no Markdown archive. The UI is served same-origin at
  `/cognee/ui`; MCP is launched
  locally by OpenCode via `uvx`.

### Always resident vs on demand

| Component | Lifetime | Memory when active | Release behavior |
|---|---|---|---|
| Caddy | Always running (`restart: unless-stopped`) | Tiny HTTP proxy, no model | Stays resident |
| GoModel | Always running | Tiny proxy/SQLite, no model | Stays resident |
| PostgreSQL 17 + pgvector | Always running | Shared cluster, 1 GiB cap; holds Cognee's relational data, vectors, graph, and cache | Stays resident; `postgres_data` volume |
| Cognee backend | Always running | 4 GiB cap, no GPU; UI and MCP are not containers on the server | Stays resident; `cognee_data` holds raw uploaded text |
| `cloudflared` | Always running when configured | Tiny outbound connector, no model | Stays resident |
| Basalt / Mistral 5 Nano | Always running | Loads the ~55 GiB `.basalt` pack at boot; measured ~52.7 GiB GPU on the GB10, planning budget ~79-80 GiB | Stays resident until the container is stopped or recreated |
| `qwen-embed` / Qwen3-Embedding-4B | Always running | Loads the ~2.7 GiB GGUF at boot; measured ~8 GiB GPU | Stays resident until the container is stopped or recreated |
| `nemotron-nim` / Nemotron 3.5 ASR Streaming | Always running | Loads the cached `type=multi,batch_size=32` INT8 TensorRT profile; measured ~9 GiB total (~5.9 GiB RSS + ~4 GiB GPU) | Stays resident until the container is stopped or recreated |
| `asr-bridge` | Always running | Lightweight Python/FastAPI + ffmpeg, ~43 MiB RSS, no model | Stays resident |
| `tts-bridge` / Qwen3-TTS 0.6B | Always running | Loads the ~2.4 GiB checkpoint in bfloat16 CUDA at boot; estimated ~4-6 GiB VRAM | Stays resident until the container is stopped or recreated |
| Docling Serve | Container always running | Models are **not** loaded at boot (`DOCLING_LOAD_MODELS_AT_BOOT=false`); first conversion loads them into shared worker-process memory and caches them | Stays cached until the container restarts; `true` preloads at boot |
| Cloud models | Only when a client requests one through GoModel | Remote provider memory; nothing local | No local model residency |

**At idle**, the GPU/unified-memory baseline is dominated by the always-on local
models: Basalt (~52.7 GiB measured), `qwen-embed` (~8 GiB measured), the ASR
NIM (~9 GiB measured), and Qwen3-TTS 0.6B (~4-6 GiB estimated), plus
lightweight GoModel/Caddy/cloudflared/bridges, PostgreSQL/Cognee, and Docling.
PostgreSQL (1 GiB cap) and the Cognee backend (4 GiB cap) add no GPU workload;
in the validated snapshot `MemAvailable` was about 34 GiB with them running.
The TTS bridge consumes additional unified memory; confirm ~85 GiB
`MemAvailable` before a cold Basalt start and start Basalt before the other
services.

**During a job**, Docling loads its models on first conversion and keeps them
cached until it is recreated. Cognee extraction with the local LLM uses
Basalt's two slots; the 4 GiB container cap bounds backend memory. The
conservative planning budget remains ~92-94 GiB for the core stack plus the TTS
bridge, leaving roughly 25-30 GiB on the 121 GiB GB10 for the OS and Docling
under load. Lower `DOCLING_NUM_WORKERS` or set `EMBED_GPU_LAYERS=0` if needed.

LocalmE model packs remain in `~/models/basalt`, `~/models/embedding`, and
`~/models/tts` and are mounted read-only; they are never copied into images.

## Requirements

- Linux host, such as a DGX Spark GB10 (Arm64, compute capability 12.1), with a
  working NVIDIA GPU and driver (`>= 580.95.05`; the current stack targets CUDA
  13.0).
- Docker Engine 20.10+ with Compose v2 and GPU support.
- Port `80` free. Port `443` is intentionally unpublished and must stay closed.
  Loopback `5432` (PostgreSQL) and `8080` (GoModel) stay local; the Cognee
  backend publishes no host port. Caddy is the only server entry point.
- `.env.postgres` and `.env.cognee` secret files (mode `600`), created from
  their templates, in addition to `.env`. One-shot provisioning and local
  MCP setup are described under
  [Cognee shared research memory](#cognee-shared-research-memory).
- About 55.15 GiB for the Mistral 5 Nano `.basalt` pack, 2.7 GiB for the
  embedding GGUF, ~3 GiB for the NIM's cached ASR model profile, 2.4 GiB for
  the Qwen3-TTS 0.6B checkpoint, and space for images, Python dependencies, and
  build caches.
- Roughly 85 GiB `MemAvailable` before a cold Basalt start at 384K context
  (`free -h`). After Basalt is up, the embedding server adds about 8 GiB, the
  ASR NIM about 9 GiB, and Qwen3-TTS 0.6B an estimated 4-6 GiB; before TTS was
  added, about 41 GiB `MemAvailable` remained with all services up and Docling
  idle.
- `curl`, `jq` (optional but used below), and the Hugging Face CLI `hf`.
- An NVIDIA AI Enterprise (NVAIE) license and `NGC_API_KEY` for the Speech NIM.
  The key lives in `.env.ngc`, never in `.env`.
- An OpenCode Go key (`OC_API_KEY`) exported in your interactive shell
  (`~/.bashrc`) for the `local-llm` cloud failover leg; without it the failover
  target returns `403 Workspace access denied`. Never put it in `.env`.
- For remote access: a domain/zone on Cloudflare and a remotely-managed
  Cloudflare Tunnel token. The stack starts `cloudflared` as a permanent
  service; a blank or invalid token makes that container restart until fixed.

## Quick start

### 1. Configure `.env`

```bash
cp .env.example .env
chmod 600 .env
cp .env.cloudflare.example .env.cloudflare
chmod 600 .env.cloudflare
printf 'NGC_API_KEY=%s\n' "$NGC_API_KEY" > .env.ngc
chmod 600 .env.ngc
cp .env.postgres.example .env.postgres
cp .env.cognee.example .env.cognee
chmod 600 .env.postgres .env.cognee
openssl rand -hex 32
```

Paste the generated value into `GOMODEL_MASTER_KEY` in `.env`, and another
`openssl rand -hex 32` value into `POSTGRES_PASSWORD` in `.env.postgres`.
Generate the blank Cognee secrets in `.env.cognee` and fill the GoModel managed
key after GoModel starts; the exact commands are in
[Cognee shared research memory](#cognee-shared-research-memory). Compose fails
early if `.env.postgres` or `.env.cognee` is missing. Put the current
Cloudflare Tunnel token in `.env.cloudflare` as `TUNNEL_TOKEN=...` and your
NVIDIA NGC key in `.env.ngc` as `NGC_API_KEY=...` (neither in the main `.env`,
which GoModel receives through `env_file`). If a tunnel or NGC token was ever
shared in chat, logs, or a commit, rotate it with the provider first. Then set:

```dotenv
# Cloud key is NOT in .env: export OC_API_KEY from ~/.bashrc in your shell,
# then `source ~/.bashrc` before running `docker compose up -d gomodel`.
# OPENCODE_API_KEY / OPENCODE_GO_API_KEY here are optional legacy fallbacks.

# Required: internal credentials shared with GoModel
BASALT_API_KEY=<another random value>
EMBED_API_KEY=<another random value>
ASR_BRIDGE_API_KEY=<another random value>

# The local model names clients use
LOCAL_MODEL_ALIAS=local-llm
LOCAL_EMBEDDINGS_ALIAS=local-embeddings
LOCAL_ASR_ALIAS=local-asr
```

`BASALT_API_KEY`, `EMBED_API_KEY`, and `ASR_BRIDGE_API_KEY` can each be generated
with `openssl rand -hex 32`. A blank `BASALT_API_KEY` makes GoModel skip the
Basalt provider; a blank `EMBED_API_KEY` prevents `qwen-embed` from starting;
a blank `ASR_BRIDGE_API_KEY` prevents Compose from starting.

The Basalt defaults are already set in `.env.example`: 384K context, two
running slots, `fp8` KV with `--kv-pool on`, image-only dynamic vision, 6
prompt checkpoints with a 4096 MiB checkpoint pool, no conversation cache in RAM
or on disk, and reserves of 12 GiB VRAM and 4 GiB RAM. For the complete variable
list, see [`.env.example`](.env.example). For design notes and the full
reference, see [AGENTS.md](AGENTS.md).

### 2. Download the models

```bash
mkdir -p "$HOME/models/basalt" "$HOME/models/embedding" "$HOME/models/tts"

hf download jesdga/Mistral-5-Nano-Basalt \
  Mistral-5-Nano-Preview-MXFP4.basalt --local-dir "$HOME/models/basalt"

hf download Qwen/Qwen3-Embedding-4B-GGUF \
  Qwen3-Embedding-4B-Q5_K_M.gguf --local-dir "$HOME/models/embedding"

hf download Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice \
  --local-dir "$HOME/models/tts/Qwen3-TTS-12Hz-0.6B-CustomVoice"
```

The Mistral 5 Nano pack is `Mistral-5-Nano-Preview-MXFP4.basalt`
(`59,214,119,810` bytes, SHA-256
`a4112e8130f4ac34979a4e3b41ef93327786e5cb85a8ccc64d8a25a653fcc200`). Download
only that one file. If the files live elsewhere, set `BASALT_MODEL_HOST_DIR`,
`EMBED_MODEL_HOST_DIR`, and `TTS_MODEL_HOST_DIR` to their absolute paths. The
model directories are mounted read-only into the containers.

### 3. Build the local images

```bash
docker compose build basalt qwen-embed asr-bridge tts-bridge
```

The ASR NIM image (`nvcr.io/nim/nvidia/nemotron-asr-streaming:1.5`) is pulled
automatically on first start from NGC using `.env.ngc`, and its model profile is
cached in the `nim_cache` volume.

`basalt` wraps the official prebuilt `basalt-v0.11.0-linux-arm64.tar.gz`
release archive for `sm_121`; it does not compile Basalt or CUDA. The wrapper
installs the pinned server Python environment with `uv 0.12.19` from the
archive's `uv.lock`. The builds need no GPU and no model file; the first build
downloads the archive and Python wheels.

### 4. Start Basalt first

```bash
docker compose up -d basalt
docker compose logs -f basalt
```

Wait for Basalt to report loaded and `docker compose ps` to show `localme-basalt`
as `healthy`, then press `Ctrl-C`. With `--health-loading 503`, `/health`
answers `503` while the model loads and `200` with `loaded: true` once ready. A
cold load can take minutes.

Basalt sizes its expert cache and unified-memory plan from available host
memory, so it gets first claim on memory before `qwen-embed` and `nemotron-nim`
start. Confirm
`free -h` shows enough `MemAvailable` before starting it, see
[Requirements](#requirements).

If Basalt exits with a permission error on `/data` (for example, after
replacing an older image with a different UID), fix the volume ownership and
start it again:

```bash
docker run --rm -v localme_basalt_data:/data alpine chown -R 1000:1000 /data
docker compose up -d basalt
```

### 5. Start the rest

```bash
docker compose up -d
docker compose ps
```

Expected services: `basalt`, `qwen-embed`, `nim-cache-init` (Exited 0),
`nemotron-nim`, `asr-bridge`, `tts-bridge`, `gomodel`, `postgres`,
`cognee-db-init` (Exited 0), `cognee`, `docling-serve`, `caddy`, and
`cloudflared` are up. PostgreSQL starts with no application schema;
`cognee-db-init` provisions `cognee_db`/`cognee_user`/`cognee` before `cognee`
starts. The NIM downloads its INT8 TensorRT profile on first boot
into `nim_cache`, so it can take a few minutes to become healthy. `cloudflared`
only becomes connected after
`.env.cloudflare` has a valid tunnel token and a public or private-hostname
route exists in Cloudflare.

### 6. Verify

```bash
curl -fsS http://127.0.0.1/caddy/healthz
curl -fsS http://127.0.0.1/gomodel/health
curl -fsS http://127.0.0.1/docling/ready
curl -fsS http://127.0.0.1/cognee/health

set -a; . ./.env; set +a
curl -fsS -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  http://127.0.0.1/v1/models | jq -r '.data[].id'
```

The model list should contain the cloud models, both embedding models,
`basalt/local-llm`, the exact `local-llm` alias,
`nemotron-nim/nemotron-3.5-asr-streaming-0.6b`, `local-asr`,
`qwen3-tts/qwen3-tts-0.6b-customvoice`, and `local-tts`. There is no
`vllm/...` or `audiocpp/...` model. Basalt's own health is available at `http://127.0.0.1/basalt/health`
(with the Basalt API key for protected detail where required) and through
`docker compose ps`.

### 7. Send a chat request

```bash
set -a; . ./.env; set +a
curl -fsS http://127.0.0.1/v1/chat/completions \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "local-llm",
    "messages": [{"role": "user", "content": "Reply with exactly: ok"}],
    "max_tokens": 512
  }' | jq
```

Mistral 5 Nano can emit reasoning content before its answer; give it enough
output budget for thinking.

### 8. Open the dashboards

```text
http://<host>/gomodel/admin/dashboard   # GoModel; log in with GOMODEL_MASTER_KEY
http://<host>/basalt/                   # Basalt console; enter BASALT_API_KEY
```

Create managed keys for clients in the GoModel dashboard.

### 9. Remote access with Cloudflare Tunnel

`cloudflared` runs as a permanent Compose service with `restart:
unless-stopped`, `--no-autoupdate`, and no host ports. It joins only the private
`tunnel` network shared with Caddy, so the only origin it can reach is
`http://caddy:80`.

Caddy is also reachable inside the tunnel network as
`openai.barsana.internal:80`, a Docker DNS alias defined on Caddy in
`docker-compose.yml`. This gives a Cloudflare private-hostname route a stable
origin name. The alias exists only on the private `tunnel` network; it is not
published to the host or the LAN.

One-time Cloudflare dashboard setup:

1. Confirm the domain/zone is active on Cloudflare. Permanent named tunnels
   require a Cloudflare-managed domain; quick `trycloudflare.com` tunnels are
   temporary.
2. Go to **Networking → Tunnels**, select your tunnel, then **Routes → Add
   route**. Choose **Published application** for public HTTPS access, or
   **Private hostname** for Cloudflare One Client access.
3. Set the hostname (for example `localme.example.com` for public, or
   `openai.barsana.internal` for private), leave the path blank for the full
   Caddy surface (or restrict paths), choose **HTTP**, and set the Service URL
   to:

   ```text
   http://caddy:80
   ```

   Use `caddy:80`, not `localhost:80` (that is inside the connector container).
   The equivalent private-network origin is `http://openai.barsana.internal:80`.
   For a private hostname, the client device resolves the name through
   Cloudflare One Client; the connector only needs the origin.
4. Save. Cloudflare creates the proxied DNS record or private route.
5. Start or recreate the tunnel connector and Caddy:

   ```bash
   docker compose up -d --force-recreate caddy
   docker compose up -d cloudflared
   docker compose ps caddy cloudflared
   docker compose logs --tail=100 cloudflared
   ```

   Expect `Registered tunnel connection` log lines and a **Healthy** tunnel in
   the Cloudflare dashboard. Allow outbound TCP **and** UDP `7844` to Cloudflare;
   cloudflared 2026.12.2's precheck reports both TCP (HTTP/2) and UDP (QUIC)
   7844 passing on this host. No router port forwarding is needed.

Remote clients use the same paths with HTTPS:

```text
OpenAI-compatible base URL:  https://localme.example.com/v1
Anthropic-compatible base:   https://localme.example.com/gomodel
GoModel dashboard:           https://localme.example.com/gomodel/admin/dashboard
```

With Cloudflare One Client, the same paths work under the private hostname, for
example `https://openai.barsana.internal/v1`.

Before exposing the hostname publicly:

- A single hostname routed to `caddy:80` exposes every Caddy path, including
  `/gomodel/*`, `/basalt/*`, `/docling/*`, `/cognee/*`, and `/vllm/*`. Protect
  admin and document paths with **Cloudflare Access** (or path-specific
  routes/WAF rules), and block `/cognee/*` at Cloudflare edge so the shared
  memory stays LAN-only.
- Set `DOCLING_API_KEY` in `.env` if Docling is reachable; it has no built-in
  auth otherwise.
- Do not expose `/vllm/*` publicly; it bypasses GoModel. Block it at Cloudflare.
- Caddy's LAN guard sees `cloudflared`'s Docker IP, not the visitor's public IP,
  so `CADDY_ALLOWED_NETWORKS` does not authenticate remote users. Public auth is
  GoModel keys plus Cloudflare Access/edge rules.
- Keep `.env.cloudflare` mode `600` and ignored by git. Treat its token as a
  password: anyone with it can run a connector for the tunnel.

Verify from outside the LAN (for example, a phone on cellular):

```bash
curl -fsS https://localme.example.com/caddy/healthz
set -a; . ./.env; set +a
curl -fsS https://localme.example.com/v1/models \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" | jq -r '.data[].id'
docker port localme-cloudflared   # must print nothing
docker port localme-caddy         # 80/tcp only
ss -ltn | grep -E ':443\b' || echo 443_closed   # no listener
docker run --rm --network localme_tunnel busybox:1.37 \
  wget -qO- -T 3 http://openai.barsana.internal/caddy/healthz   # returns ok
```

## Cognee shared research memory

Cognee is the shared research and agent-memory store. **PostgreSQL, the Cognee
backend API, and its same-origin UI run on the server.** The `cognee-memory`
MCP server runs on the developer machine. No new hostname or DNS record is
needed: everything is exposed only on the existing Caddy host under `/cognee`:

```text
API base:  http://barsana/cognee        (or http://<host>/cognee)
REST:      http://barsana/cognee/api/v1/...
Health:    http://barsana/cognee/health
```

Caddy strips `/cognee` before the backend and keeps FastAPI's `/api/...` slash
redirects under `/cognee`. Swagger/UI are intentionally not proxied. Because
this path shares the catch-all Caddy site, **block `/cognee/*` at Cloudflare
edge** on any public tunnel hostname.

### 1. Secrets and PostgreSQL

Create `.env.postgres` and `.env.cognee` from their templates (both mode `600`).
They are never read by GoModel and must not be copied into `.env`. Fill every
blank secret; generate values with `openssl rand -hex 32` (or `openssl rand
-base64`-style URL-safe values for passwords). Set `DEFAULT_USER_PASSWORD` and
the JWT/token secrets, and use the same value for `DB_PASSWORD`,
`VECTOR_DB_PASSWORD`, and `GRAPH_DATABASE_PASSWORD`.

PostgreSQL uses `pgvector/pgvector:1.0.0-pg17` on `127.0.0.1:5432` with one
admin role and no application objects. The one-shot job provisions Cognee's
isolated database objects:

```bash
docker compose up -d postgres
docker compose run --rm cognee-db-init
```

Cognee gets database `cognee_db`, role `cognee_user` (not a superuser or
createdb, connection limit 24), relational schema `cognee` (owned by that
role), `vector` in `public` with `USAGE` (never `CREATE`) for the shared
per-dataset handlers, and `search_path=cognee, public`. The role has `CREATE`
on `cognee_db` **only** so `pgvector_shared` and `postgres_graph_shared` can
create `ds_<dataset_id>` schemas; it cannot write to `public`, create
databases, or create roles. `scripts/postgres/provision-app.sh` is generic; future applications pass their own `APP_NAME`, `APP_DB`, `APP_ROLE`,
`APP_SCHEMA`, `APP_PASSWORD`, and optional `APP_VECTOR=1` instead of sharing
Cognee's database/role/schema.

### 2. GoModel models and managed key for Cognee

Cognee uses the same `local-llm` virtual alias as every other client: Basalt
first, then `opencode-go/hy4-flash` on failure or a 300-second attempt timeout.
During a local outage, Cognee extraction and completion searches may send
stored memory content to OpenCode Go and incur usage cost.

Cognee's embeddings use the local model `llama-cpp/qwen3-embedding-4b` through
GoModel's OpenAI-compatible `/embeddings` API at 2560 dimensions — no cloud
embedding and no per-token embedding cost.

Create a dedicated GoModel managed key (not the master key) allowlisted only
for `local-llm` and the local embedding model, and put the returned `value` in
both `LLM_API_KEY` and `EMBEDDING_API_KEY` in `.env.cognee` (with
`LLM_MODEL=openai/local-llm`):

```bash
set -a; . ./.env; set +a
curl -fsS -X POST http://127.0.0.1:8080/gomodel/admin/auth-keys \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"name":"cognee-backend","description":"Cognee backend","allowed_models":["local-llm","llama-cpp/qwen3-embedding-4b"]}'
```

Then start the backend and reload Caddy:

```bash
docker compose up -d cognee
docker compose up -d --force-recreate caddy
curl -fsS http://127.0.0.1/cognee/health
```

Cognee uses PostgreSQL for everything: relational/auth metadata in schema
`cognee`, per-dataset vector and graph schemas (`ds_<dataset_id>`) in
`cognee_db`, and the session cache. `ENABLE_BACKEND_ACCESS_CONTROL=true`
(with `pgvector_shared` + `postgres_graph_shared`, one default user owning all
datasets) is required in Cognee 1.6.x (validated on 1.6.19) for real dataset-scoped search: with it
off, Cognee skips dataset context and one dataset's `recall` can return another
dataset's chunks. API calls still need a login or Cognee API key. The Postgres
graph adapter serializes writes and does not support Cypher/`NATURAL_LANGUAGE`
searches; use graph/hybrid/chunks search types. Source bytes are stored in the
`cognee_data` volume, not as Markdown files in the workspace.

### 3. Browser UI

Open `http://<host>/cognee/ui` and sign in with `DEFAULT_USER_EMAIL` and
`DEFAULT_USER_PASSWORD` from `.env.cognee`. The `cognee-ui` container has no
published host port or DB credentials; it is built from the official 1.6.21
frontend with `basePath=/cognee/ui` so its assets, links, and login redirects
stay under `/cognee/ui`, and Caddy rewrites the backend's refresh-cookie path
under `/cognee`. Open the UI via the same hostname configured in
`COGNEE_UI_BACKEND_URL` (default `http://barsana`): opening it via `127.0.0.1`
or another LAN IP makes the backend call cross-origin and breaks cookie auth.
Do not run a separate local `uvx` UI against `/cognee`: its hardcoded root
paths cause `Session expired`.

### 4. Configure OpenCode MCP locally

Create a Cognee API key once by logging in with `DEFAULT_USER_EMAIL` /
`DEFAULT_USER_PASSWORD` via `POST /api/v1/auth/login` and calling
`POST /api/v1/auth/api-keys`, save it to
`~/.config/opencode/secrets/cognee-memory-api-key` (mode `600`), and install the
global MCP config from `config/opencode/opencode.jsonc.example`. It registers a
local stdio server named `cognee-memory`:

```jsonc
"cognee-memory": {
  "type": "local",
  "protocol": "2026-07-28",
  "cwd": "/home/nilayparikh/.config/opencode",
  "command": ["/home/nilayparikh/.local/bin/uvx", "--from", "cognee-mcp==1.0.1", "cognee-mcp"],
  "environment": {
    "COGNEE_BASE_URL": "http://barsana/cognee",
    "COGNEE_API_KEY": "{file:~/.config/opencode/secrets/cognee-memory-api-key}",
    "COGNEE_API_AUTH_SCHEME": "x-api-key"
  }
}
```

No server MCP container or port exists. Set `"protocol": "2026-07-28"` for
OpenCode V2's stdio transport to FastMCP; `auto`/`legacy` can fail with an
initialize-handshake error. `cognee-mcp==1.0.1` installs into the
`uvx` cache on first launch; pre-warm with
`uvx --from cognee-mcp==1.0.1 cognee-mcp --help`. The fixed `cwd` keeps Cognee
from loading a project `.env` and overriding the MCP environment. Install the
global memory rules by symlinking `config/opencode/AGENTS.md` to
`~/.config/opencode/AGENTS.md`; they instruct agents to recall across datasets
first, use datasets `project-<repo-slug>` / `general`, store attribution
(`Agent:`, `Source:`, `Source-SHA256:`), and never save research Markdown files
in the workspace. Current MCP `recall` scopes by dataset UUID, not NodeSets;
NodeSets are retained as tags (`project-<slug>`, `kind-decision`, etc.). For
longer MCP `remember` calls that may outlast an interactive tool window, pass
`background: true` and poll `cognify_status`; the backend continues ingestion
even if the MCP tool call is interrupted.

For documents or large extracts, use the dependency-free local helper instead
of MCP's 10 MB upload limit:

```bash
scripts/cognee/ingest.py <file-or-url> --project <repo-slug> --agent <agent-role>
# optional: --dataset NAME, --dry-run; env: COGNEE_URL, DOCLING_URL, COGNEE_API_KEY
# default URLs: http://barsana/cognee and http://barsana/docling
```

It reads/fetches the original once, hashes it, converts through Docling in
memory, prefixes `Agent:`/`Source:`/`Source-SHA256:`, calls Cognee `add` +
synchronous `cognify`, and writes no workspace Markdown file.

### 5. Backup

Cognee's persistent state is the `cognee_db` dump plus the `cognee_data` volume
(raw stored text); there is no Markdown archive. Use the scripts from the repo
root:

```bash
scripts/cognee/backup.sh                                # backups/cognee-<UTC>/
scripts/cognee/restore.sh backups/cognee-<UTC> --yes    # destructive; stop UI/MCP writes first
```

`restore.sh` verifies `SHA256SUMS`, drops/recreates `cognee_db`, restores the
dump, reprovisions grants/search_path/limits, replaces `cognee_data`, and waits
for backend health. `docker compose down -v` deletes this data; back up first.

## Configuration essentials

| Variable | Required | Purpose |
|---|---|---|
| `GOMODEL_MASTER_KEY` | Yes | Dashboard and client master key. |
| `OC_API_KEY` (shell / `~/.bashrc`) | For cloud failover | OpenCode Go key mapped by Compose to `OPENCODE_GO_API_KEY`. Run `source ~/.bashrc` before recreating GoModel. Optional `OPENCODE_API_KEY` in `.env` is a legacy fallback. |
| `LOCAL_MODEL_ALIAS` | No | Client-facing local chat model name. Default `local-llm`. |
| `LOCAL_EMBEDDINGS_ALIAS` | No | Client-facing local embedding model name. Default `local-embeddings`. |
| `LOCAL_ASR_ALIAS` | No | Client-facing local ASR model name. Default `local-asr`. |
| `ASR_BRIDGE_API_KEY` | Yes | Internal credential shared by GoModel and `asr-bridge`. |
| `NGC_API_KEY` (in `.env.ngc`) | Yes | NVIDIA NGC key for the Speech NIM. Requires NVAIE; never put it in `.env`. |
| `NIM_TAGS_SELECTOR` | No | NIM profile; default `name=nemotron-asr-streaming,type=multi,batch_size=32` (~9 GiB total on GB10). |
| `ASR_MODEL_ALIAS` | No | Provider-qualified model ID suffix; default `nemotron-3.5-asr-streaming-0.6b`. |
| `BASALT_API_KEY` | Yes | Internal credential shared by GoModel and Basalt. |
| `EMBED_API_KEY` | Yes | Internal credential shared by GoModel and `qwen-embed`. |
| `BASALT_MODEL_HOST_DIR` | No | Host directory containing the `.basalt` pack. |
| `BASALT_MODEL_FILE` | No | Pack file name; default `Mistral-5-Nano-Preview-MXFP4.basalt`. |
| `BASALT_MAX_CONTEXT` | No | Context per slot; default `393216` (384K). |
| `BASALT_MAX_RUNNING` | No | Concurrent running requests; default `2`. |
| `BASALT_KV` | No | KV storage: `fp8` (default) or `int8`. |
| `BASALT_KV_POOL` | No | Must stay `on`; Basalt v0.11.0 refuses `N`/`full` for Mistral 5. |
| `BASALT_VISION` | No | Must stay `dynamic`; image-only input. |
| `BASALT_PROMPT_CACHE` | No | Prompt checkpoint count per conversation; default `6`. |
| `BASALT_CHECKPOINT_POOL_MIB` | No | Shared checkpoint pool; default `4096` MiB. |
| `BASALT_CONVERSATION_CACHE_MIB` | No | RAM conversation cache; default `0` (off). |
| `BASALT_CONVERSATION_CACHE_DISK_MIB` | No | Disk conversation cache; default `0` (off). |
| `BASALT_VRAM_RESERVE_MIB` | No | VRAM reserve left outside the engine; default `12288`. |
| `BASALT_RAM_RESERVE_MIB` | No | RAM reserve left outside the engine; default `4096`. |
| `EMBED_MODEL_HOST_DIR` | No | Host directory containing the GGUF. |
| `EMBED_CONTEXT` | No | Server context, default `32768` (the model's 32K maximum). |
| `EMBED_UBATCH` | No | Physical batch, default `8192`; lower it only if compute memory is tight. |
| `CADDY_ALLOWED_NETWORKS` | No | Source CIDRs Caddy accepts. Add `100.64.0.0/10` for CGNAT tunnels. |
| `POSTGRES_PORT` | No | Shared Postgres loopback port. Default `5432`. |
| `DOCLING_API_KEY` | No | Optional shared key for Docling. |
| `TUNNEL_TOKEN` (in `.env.cloudflare`) | For remote access | Remotely-managed Cloudflare Tunnel token. Never put it in `.env` or commit it. |

`EMBED_CONTEXT` must match the `llama-cpp` provider's `context_window` in
`config/gomodel/config.yaml`. Secrets for PostgreSQL and Cognee live in
`.env.postgres` and `.env.cognee` (mode `600`, templates committed), not in
`.env`, because GoModel reads every variable from `.env`. See
[AGENTS.md](AGENTS.md#31-environment-reference) for the full Basalt, embedding,
ASR, Caddy, Docling, Postgres/Cognee, and Cloudflare reference.

## Use it

### OpenAI-compatible chat

Use `http://<host>/v1` as the base URL and a GoModel master or managed key.

```bash
set -a; . ./.env; set +a
curl -fsS http://127.0.0.1/v1/chat/completions \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "local-llm",
    "messages": [{"role": "user", "content": "Say hi"}],
    "max_tokens": 512
  }' | jq
```

Cloud models use their provider-qualified IDs from `/v1/models`, for example
`opencode-go/deepseek-v4.1-flash` or `opencode-go/hy4-flash` (displayed as
Hy4.1 flash).

### Vision (image input)

Mistral 5 Nano accepts images through OpenAI-compatible message parts. Send
the image as a `data:image/...;base64,...` URL; that works through GoModel to
Basalt without any extra server flags:

```bash
set -a; . ./.env; set +a
IMG_B64=$(base64 -w0 ./sample.png)
curl -fsS http://127.0.0.1/v1/chat/completions \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  -H "Content-Type: application/json" \
  --data "$(jq -n --arg img "data:image/png;base64,$IMG_B64" '{
    model: "local-llm",
    max_tokens: 512,
    messages: [{
      role: "user",
      content: [
        {type: "text", text: "Describe this image in one sentence."},
        {type: "image_url", image_url: {url: $img}}
      ]
    }]
  }')" | jq
```

Mistral 5 Nano supports images only, not video. Remote `http(s)://` image URLs
are not enabled in this stack (requests reach Basalt through GoModel); use data
URLs. The in-memory media cache is enabled by default.

### Context, concurrency, and prompt caching

The default serving shape is `--max-context 393216` (384K), `--max-running 2`,
`--kv fp8`, `--kv-pool on`, and `--prompt-cache 6` with
`--checkpoint-pool-mib 4096`. The KV pool holds one full-context conversation
plus both slots' state; the two running slots share that pool rather than each
holding a separate full 384K context.

Prompt/prefix checkpoints are stored in the shared checkpoint pool and reused
for repeated conversation prefixes. On the validated GB10 stack, two
concurrent 700-token requests ran together, and repeating an 8,302-token prompt
reused 8,301 cached prompt tokens. Conversation parking in RAM and on disk is
off by default (`0` MiB each). If 384K does not leave enough headroom on the
host, lower `BASALT_MAX_CONTEXT=262144` (256K) and recreate Basalt; do not try
to force `BASALT_KV_POOL=N|full`, which Basalt v0.11.0 refuses for Mistral 5.

### Anthropic-compatible requests

Use `http://<host>/gomodel` without `/v1`; clients append `/v1/messages`.

```bash
set -a; . ./.env; set +a
curl -fsS http://127.0.0.1/gomodel/v1/messages \
  -H "x-api-key: $GOMODEL_MASTER_KEY" \
  -H "anthropic-version: 2023-06-01" \
  -H "content-type: application/json" \
  -d '{
    "model": "local-llm",
    "max_tokens": 64,
    "messages": [{"role": "user", "content": "Say hi"}]
  }' | jq
```

### Embeddings

The local embedding model is independent of the active generation engine and
returns 2560 dimensions. Use the client-facing alias `local-embeddings`; the
provider-qualified ID `llama-cpp/qwen3-embedding-4b` is also listed in
`/v1/models`.

```bash
set -a; . ./.env; set +a
curl -fsS http://127.0.0.1/v1/embeddings \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "local-embeddings",
    "input": ["hello", "world"]
  }' | jq '.data | {count: length, dimensions: (.[0].embedding | length)}'
```

The route is plural: `/v1/embeddings`. The server context is 32K tokens,
matching the model's published maximum. Output is full-dimensional; clients
that need a smaller Matryoshka dimension must truncate and renormalize the
vector themselves.

### Speech-to-text (local ASR)

`local-asr` serves NVIDIA's Nemotron 3.5 ASR Streaming 0.6B through the Speech
NIM and an internal bridge. Language is auto-detected by default; pass
`language=en-US`, `hi-IN`, etc. to force a locale. Uploads in WAV, MP3, M4A,
FLAC, OGG, or WebM are decoded to 16 kHz mono PCM16 before streaming to the NIM.
Audio bytes are not persisted in GoModel's request log (`log_audio_bodies:
false`).

Batch transcription (OpenAI-compatible `json`, `text`, or `verbose_json` with
word timestamps):

```bash
set -a; . ./.env; set +a
curl -fsS http://127.0.0.1/v1/audio/transcriptions \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  -F model=local-asr \
  -F file=@speech.wav
```

Add `-F 'timestamp_granularities[]=word' -F response_format=verbose_json` for
word timestamps, or `-F stream=true` for OpenAI-shaped SSE transcript events
(`transcript.text.delta` → `transcript.text.done` → `[DONE]`).

Live streaming uses GoModel's `/v1/realtime` WebSocket with the same GoModel key
(16 kHz mono PCM16 `s16le`; a native WebSocket client is required because
browser `fetch()` cannot stream request bodies):

```bash
ffmpeg -i speech.wav -ar 16000 -ac 1 -f s16le - | python3 -c '
import sys, base64, json, os, websockets
key = os.environ["GOMODEL_MASTER_KEY"]
url = "ws://127.0.0.1/v1/realtime?intent=transcription&model=local-asr"
data = sys.stdin.buffer.read()
with websockets.connect(url, additional_headers={"Authorization": "Bearer " + key}) as ws:
    ws.send(json.dumps({"type": "session.update", "session": {"type": "transcription"}}))
    for i in range(0, len(data), 3200):
        ws.send(json.dumps({"type": "input_audio_buffer.append",
                            "audio": base64.b64encode(data[i:i+3200]).decode()}))
    ws.send(json.dumps({"type": "input_audio_buffer.commit"}))
    ws.send(json.dumps({"type": "input_audio_buffer.done"}))
    while True:
        ev = json.loads(ws.recv())
        if ev["type"].startswith("conversation.item.input_audio_transcription"):
            print(ev["type"], ev.get("delta") or ev.get("transcript"))
        if ev["type"] == "conversation.item.input_audio_transcription.completed":
            break
'
```

There is no direct port or bypass route to `nemotron-nim` or `asr-bridge`; both
batch and live audio go through GoModel keys, model allowlists, and usage
tracking. Managed keys need `nemotron-nim/nemotron-3.5-asr-streaming-0.6b` in
their `allowed_models` (virtual aliases resolve to their target first).

### Text-to-speech (local TTS)

`local-tts` serves Qwen3-TTS 12Hz 0.6B CustomVoice through GoModel's standard
`/v1/audio/speech` endpoint. The official `qwen-tts` model runs in bfloat16 on
CUDA inside `tts-bridge`; it has 9 preset voices and returns 24 kHz mono audio.
`vivian` is the default female voice (bright, slightly edgy young female);
`ryan` and `aiden` are the English-native male voices. The 0.6B CustomVoice
checkpoint does not advertise instruction-based style control, so the optional
`instructions` field is forwarded best-effort. GoModel injects `voice: "alloy"`
when a client omits `voice`; the bridge maps that to `TTS_DEFAULT_VOICE`
(`vivian` by default).

```bash
set -a; . ./.env; set +a

# List the 9 built-in voice IDs
curl -fsS "http://127.0.0.1/v1/audio/voices?model=local-tts" \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY"

# Synthesize a WAV file (default; response_format also supports
# mp3, flac, pcm, aac, opus, and speed 0.25-4.0)
curl -fsS http://127.0.0.1/v1/audio/speech \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"local-tts","input":"Hello from LocalmE.","voice":"vivian","response_format":"wav"}' \
  --output speech.wav
```

Managed keys need `qwen3-tts/qwen3-tts-0.6b-customvoice` in their
`allowed_models` (virtual aliases resolve to their target first). There is no
direct port or bypass route to `tts-bridge`, and `log_audio_bodies: false` keeps
generated audio out of the GoModel request log.

#### Query and passage formatting

Qwen3-Embedding is instruction-aware, but the prefix is client-side. Neither
llama.cpp nor GoModel adds one.

- **Queries:** prepend `Instruct: <task>` and a newline, then `Query: <text>`:

  ```text
  Instruct: Given a web search query, retrieve relevant passages that answer the query
  Query: What is the capital of China?
  ```

- **Passages/documents:** send them as-is. Do not add `Instruct:` or `Query:`.
- **Symmetric tasks** such as clustering: use no instruction, or a
  task-specific one. Do not use the retrieval query prefix.

### AnythingLLM

In AnythingLLM's **Generic OpenAI** embedding provider, leave both prefix
fields **blank**. Qwen's query instruction needs a newline before `Query:`, and
AnythingLLM's field is single-line. Do not use the `passage: ` or `query: `
examples from the tooltips; those are for other model families. If documents
were already embedded with different prefixes, re-embed them.

For **Voice & Speech → Text-to-speech Preference → OpenAI Compatible**, set:

| Field | Value |
|---|---|
| Base URL | `http://<host>/v1` or `http://<host>/gomodel/v1` (must include `/v1`) |
| API Key | `GOMODEL_MASTER_KEY` or a managed key allowing `qwen3-tts/qwen3-tts-0.6b-customvoice` |
| TTS Model | `local-tts` |
| Voice Model | `vivian` (female), `ryan`/`aiden` (male); OpenAI's `alloy` is mapped to `vivian` |

Set **Voice Model** to `vivian` (or another preset): AnythingLLM itself
defaults to `alloy` when left blank, which our bridge maps to `vivian`. AnythingLLM swallows upstream TTS errors and
reports only "failed to play", so check GoModel's logs (`docker compose logs
gomodel`) if playback fails. AnythingLLM 1.21.0 detects WAV magic bytes and
plays the `audio/wav` response correctly.

### OpenCode

Use a custom OpenAI-compatible provider:

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "providers": {
    "gomodel": {
      "name": "LocalmE GoModel",
      "env": ["GOMODEL_API_KEY"],
      "package": "@opencode/ai/providers/openai-compatible",
      "settings": {
        "baseURL": "http://spark.local/gomodel/v1"
      },
      "models": {
        "local-llm": {
          "modelID": "local-llm",
          "name": "Mistral 5 Nano (local)",
          "limit": { "context": 393216, "output": 32768 }
        }
      }
    }
  },
  "model": "gomodel/local-llm"
}
```

Replace `spark.local` with the Spark's hostname or IP. Export
`GOMODEL_API_KEY` with a master or managed key. Adjust `output` to the client
budget you want.

### Claude Code

```bash
export ANTHROPIC_BASE_URL=http://spark.local/gomodel
export ANTHROPIC_AUTH_TOKEN='<master-or-managed-key>'
export ANTHROPIC_MODEL=local-llm
claude
```

`ANTHROPIC_BASE_URL` must not include `/v1`; Claude Code appends
`/v1/messages`.

### Docling

Synchronous, single file, Markdown response:

```bash
curl -s -X POST http://127.0.0.1/docling/v1/convert/file \
  -F 'files=@./sample.pdf' \
  -F 'to_formats=md' | jq -r '.document.md_content' | head -40
```

Use `http://<host>/docling/ui/` for the playground and
`http://<host>/docling/docs` for the API reference. When `DOCLING_API_KEY` is
set, send `X-Api-Key` on every request.

## Operations

### Logs

```bash
docker compose logs -f basalt
docker compose logs -f qwen-embed
docker compose logs -f nemotron-nim asr-bridge
docker compose logs -f tts-bridge
docker compose logs -f gomodel caddy
docker compose logs -f postgres cognee
docker compose logs -f docling-serve
docker compose logs -f cloudflared
```

### Restart and recreate

`restart` does not reload `.env`, `.env.postgres`, `.env.cognee`, `.env.ngc`,
`.env.cloudflare`, or `config/gomodel/config.yaml`:

```bash
docker compose restart gomodel caddy postgres cognee
docker compose up -d --force-recreate gomodel caddy
```

Recreate `basalt` after changing `BASALT_*` serving settings or the model file;
recreate `qwen-embed` after changing `EMBED_*`; recreate `nemotron-nim` after
changing `NIM_*` or `.env.ngc`; rebuild/recreate `asr-bridge` after changing its
code or `ASR_BRIDGE_API_KEY`, and `tts-bridge` after changing its code or
`TTS_BRIDGE_API_KEY` (recreate `gomodel` if either key changes);
recreate `gomodel` after changing model aliases, provider endpoints, or
credentials. After changing the
token in `.env.cloudflare`, recreate `cloudflared` with
`docker compose up -d --force-recreate cloudflared`. Recreate `caddy` after
changing its networks or `config/caddy/Caddyfile` (mount a config change with a
restart/recreate of Caddy as needed). Recreate `cognee` after changing
`.env.cognee`, and run `docker compose run --rm cognee-db-init` first if
`DB_PASSWORD` changed; recreate `postgres` after changing `.env.postgres`.
Rotating the Cognee GoModel key requires updating both `LLM_API_KEY` and
`EMBEDDING_API_KEY` in `.env.cognee` and recreating `cognee`.

After editing the Cloudflare dashboard route or rotating the token, check
`docker compose logs --tail=100 cloudflared` and the tunnel status in
Cloudflare.

### Cold boot after a host restart

Start Basalt first, wait for health, then start the rest:

```bash
docker compose up -d basalt
docker compose ps basalt
# once healthy:
docker compose up -d
```

### Update images

```bash
docker compose pull
docker compose up -d --wait --wait-timeout 1800
```

Basalt, `qwen-embed`, `asr-bridge`, `tts-bridge`, and `cognee-ui` are built
locally; rebuild them when their pins or code change. GoModel, the Nemotron ASR
NIM, Docling Serve, Caddy, `cloudflared`, `postgres`, `cognee`, and
`nim-cache-init` all default to image digests in Compose (`GOMODEL_IMAGE` /
`NIM_IMAGE` / `DOCLING_IMAGE` overrides available), so `docker compose pull`
does not move them underneath you; change versions deliberately. The local MCP
is pinned separately to `cognee-mcp==1.0.1`. `--no-autoupdate` disables
in-container self-updates. Back up Cognee and run a
restore drill before upgrading its image; after the upgrade verify migrations
and that no tables appeared in `public`.

### Backup GoModel data

```bash
docker compose stop gomodel
mkdir -p backups
docker run --rm \
  -v localme_gomodel_data:/data:ro \
  -v "$PWD/backups":/backup \
  alpine tar czf /backup/gomodel-$(date +%Y%m%d-%H%M).tgz -C /data .
docker compose start gomodel
```

The `gomodel_data` volume holds dashboard keys, usage, and SQLite. Back it up
regularly. The model packs are read-only host mounts and are not in the volume.
The `basalt_data` volume holds the engine log and runtime state; it is safe to
recreate if needed.

### Backup Cognee data

Cognee has no Markdown archive; its state is `cognee_db` plus the `cognee_data`
volume. Use the scripts (they run `pg_dump` and archive the volume; see
[Cognee backup](#5-backup)):

```bash
scripts/cognee/backup.sh
scripts/cognee/restore.sh backups/cognee-<UTC> --yes   # destructive; stop MCP/helper writes first
```

### Stop

```bash
docker compose down --remove-orphans
```

Add `-v` only when you also want to delete the named data volumes, including
`postgres_data` and `cognee_data` (the shared memory store). Take a Cognee
backup first if you may need it.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `401 Unauthorized` | Use `Authorization: Bearer <key>` or `x-api-key: <key>`. Confirm the key in `.env` or the dashboard. |
| `503 model registry not ready` | Wait for GoModel to start; check `docker compose logs gomodel` for provider errors. |
| No `opencode-go/...` models, or failover returns `403 Workspace access denied` | `OC_API_KEY` was not exported in the shell when GoModel was created, or lacks Go access | Run `source ~/.bashrc`, then `docker compose up -d --force-recreate gomodel`. |
| `local-llm` answers from `opencode-go` unexpectedly | Basalt is stopped/loading, or a local attempt exceeded 300s | Check `localme-basalt` health and GoModel logs; `session_affinity: false` returns traffic to Basalt once healthy. |
| Basalt stays `starting` / `/health` returns `503` | The model is still loading (or the container is restarting). Follow `docker compose logs -f basalt`; a cold load can take minutes. |
| `basalt-entrypoint: ... belongs to the legacy Basalt fork` | Remove the listed legacy variables (`BASALT_PARALLEL`, `BASALT_UMA_CF`, `BASALT_UMA_CAP_GIB`, etc.) from `.env` or overrides and recreate Basalt. |
| `basalt-entrypoint: model is not readable` | Check `BASALT_MODEL_HOST_DIR` and `BASALT_MODEL_FILE`; the pack must be at the mounted `/models` path and readable. |
| Basalt fails to start or runs out of memory | Confirm `free -h` shows enough `MemAvailable` (~85 GiB for 384K), stop other GPU workloads, and check `docker stats`/`nvidia-smi`. If 384K cannot fit, set `BASALT_MAX_CONTEXT=262144` and recreate Basalt. |
| Experts or KV spill / host memory too tight | Not enough free unified memory or reserves are too low. Stop vLLM/other GPU work, verify `BASALT_VRAM_RESERVE_MIB=12288` and `BASALT_RAM_RESERVE_MIB=4096`, then restart Basalt. Do not lower `BASALT_MAX_RUNNING` below 2 or change `BASALT_KV_POOL` away from `on`. |
| Permission error on `/data` | Fix `basalt_data` ownership: `docker run --rm -v localme_basalt_data:/data alpine chown -R 1000:1000 /data`, then `docker compose up -d basalt`. |
| Basalt image build fails on checksum or download | Confirm the GitHub release archive and `uv` download match the pins in `docker/basalt/Dockerfile`; re-run `docker compose build basalt` with network access. |
| `qwen-embed` unhealthy | Check `docker compose logs qwen-embed`; verify the GGUF path, `EMBED_MODEL_FILE`, and a non-empty `EMBED_API_KEY`. |
| Embeddings return `401` | GoModel and `qwen-embed` must share the same `EMBED_API_KEY`. Recreate both. |
| Embedding dimensions are not 2560 | Check `EMBED_MODEL_FILE` and `EMBED_MODEL_ALIAS`; another GGUF or alias is being served. |
| `nemotron-nim` fails to start or download its model | Check `.env.ngc` (`NGC_API_KEY`), NVAIE license, `NIM_TAGS_SELECTOR`, and `docker compose logs nemotron-nim`; recreate `nim-cache-init` then `nemotron-nim` if `nim_cache` ownership is wrong. |
| `/v1/audio/transcriptions` returns `502` or `400` | Check `docker compose logs asr-bridge`; confirm `ASR_BRIDGE_API_KEY` matches GoModel, NIM is healthy, and the upload is a valid WAV/MP3/M4A/FLAC/OGG/WebM file. |
| `local-asr` returns `404 model_not_found` | Managed keys must allow `nemotron-nim/nemotron-3.5-asr-streaming-0.6b` (virtual aliases resolve to targets first); recreate GoModel after config changes. |
| Live `/v1/realtime?intent=transcription` fails | Send a GoModel key and `intent=transcription`; stream 16 kHz mono PCM16 `s16le` from a native WebSocket client (browsers cannot stream request bodies). |
| `/v1/audio/speech` returns `503` or `502` | `tts-bridge` is loading (~2.4 GiB checkpoint) or unhealthy. Check `docker compose logs tts-bridge` and `docker compose ps tts-bridge`. |
| `/v1/audio/speech` returns `400 unknown voice` | Use a voice ID from `GET /v1/audio/voices?model=local-tts` (for example `vivian`, `ryan`, or `aiden`). |
| `local-tts` returns `404 model_not_found` | Managed keys must allow `qwen3-tts/qwen3-tts-0.6b-customvoice` (virtual aliases resolve to targets first); recreate GoModel after config changes. |
| Vision request fails for an `http(s)` image URL | Use a `data:` URL instead; remote URL fetching is not enabled through GoModel/Basalt in this stack. |
| Connection closed with no response | The client source is outside `CADDY_ALLOWED_NETWORKS`. Add its CIDR and recreate Caddy. |
| Docling reports `no kernel image` | Use the CPU image and `DOCLING_DEVICE=cpu`, or update the NVIDIA driver. |
| Port `80` already in use | Change `CADDY_HTTP_PORT` in `.env`, then recreate Caddy. |
| `/vllm/*` returns `502` | No external ops server is listening on `CADDY_VLLM_UPSTREAM` (default host port 8000). `/vllm/*` is not the client path and has no bundled service. |
| `cloudflared` restarts or tunnel is Inactive | `.env.cloudflare` is missing/blank or the token was rotated. Put the current token in `.env.cloudflare`, then `docker compose up -d --force-recreate cloudflared`. |
| Cloudflare hostname returns `404` or tunnel has no route | Add a Published application route in Cloudflare with Service URL `http://caddy:80`; the token alone does not define ingress. |
| Cloudflare hostname returns `502`/bad gateway | `caddy` is unhealthy, not on the `tunnel` network, or the route uses `localhost:80`. Use `http://caddy:80` and recreate Caddy. |
| Tunnel appears as the client in Caddy or LAN guard blocks it | Docker network is outside `CADDY_ALLOWED_NETWORKS`. Keep the default `172.16.0.0/12` or add the Compose tunnel subnet, then recreate Caddy. |
| Public request redirects to Cloudflare Access login | An Access app protects that path. Use Access credentials/service token or allow the API path per your policy. |
| Compose complains `.env.postgres` or `.env.cognee` is missing | New secret files not created | Copy `.env.postgres.example` and `.env.cognee.example`, fill secrets, `chmod 600`; never put them in `.env`. |
| `/cognee` returns `401` or MCP fails auth | Missing/wrong Cognee API key (scripts/MCP) or no login (UI) | Use `X-Api-Key` for API/MCP; sign in with `DEFAULT_USER_EMAIL`/`DEFAULT_USER_PASSWORD` for UI. API keys are created in the UI or `POST /api/v1/auth/api-keys`. |
| `/cognee` redirect loses prefix, or `/cognee` is reachable publicly | Caddy Location rewrite missing, or Cloudflare public hostname not blocking the path | Keep `header_down Location /api/ /cognee/api/` in Caddy; add a Cloudflare edge rule blocking `/cognee/*`. |
| MCP auth/DB settings are wrong or it reads project `.env` | Local MCP launched without fixed `cwd` | Keep `cwd` at `/home/nilayparikh/.config/opencode`, pass `COGNEE_BASE_URL`/`COGNEE_API_KEY`/`COGNEE_API_AUTH_SCHEME=x-api-key`, and pre-warm `uvx --from cognee-mcp==1.0.1 cognee-mcp --help`. |
| Cognee UI shows `Session expired` | A separate local `uvx` UI was used, or Caddy's `Set-Cookie` path rewrite / `AUTH_TOKEN_COOKIE_SECURE=false` is missing | Use `http://<host>/cognee/ui`; rebuild `cognee-ui` and recreate `cognee` + `caddy` if the cookie path or basePath patches changed. |
| Cognee extraction is slow or fails | Basalt's two slots are busy, or Basalt is stopped/loading; `local-llm` has no cloud fallback | Wait for `localme-basalt` health and reduce concurrent agent load; embeddings remain available independently. |

The full troubleshooting table, including Basalt flags, memory, and legacy
migration failures, is in [AGENTS.md](AGENTS.md#13-troubleshooting).

## Security essentials

- **No LAN TLS yet.** LAN keys, prompts, and responses travel over plain HTTP on
  port `80`; use a trusted LAN or VPN there. With Cloudflare Tunnel, public
  clients use HTTPS terminated at Cloudflare, while the connector-to-Caddy hop
  is plain HTTP inside the Docker network.
- **The master key is powerful.** It can access the admin API and every model.
  Use managed keys for clients and rotate the master key if exposed.
- **Caddy is the LAN gate, not the public auth gate.** It accepts loopback,
  Docker bridge, RFC1918, and IPv6 private/link-local sources by default.
  Tunnel traffic appears as the `cloudflared` container's Docker IP, so add
  Cloudflare Access/edge rules to authenticate public users and protect admin
  and Docling paths. Do not remove `CADDY_ALLOWED_NETWORKS` and expect the port
  mapping to filter clients.
- **Cloudflare Tunnel only reaches Caddy.** `cloudflared` joins only the private
  `tunnel` network, publishes no host port, and should route only to
  `http://caddy:80`. Keep its token in `.env.cloudflare` (mode `600`, ignored by
  git), never in `.env` or documentation; rotate any token that was exposed.
  One hostname routed to Caddy exposes all Caddy paths unless you restrict them
  with Cloudflare Access/rules; block `/vllm/*` and `/cognee/*` publicly and set
  `DOCLING_API_KEY`. `/cognee/*` is shared memory behind Cognee's own
  authentication; keep it LAN-only at the edge.
- **Cognee backend and UI are on the server; MCP is local.** PostgreSQL binds
  `127.0.0.1:5432`, and neither `cognee` nor `cognee-ui` publishes a host port.
  There is no Cognee MCP container and no SSH tunnel. The UI has no DB
  credentials, the local MCP uses a Cognee API key (not the DB password), and
  the backend uses a restricted GoModel managed key, not the master key. Block
  `/cognee/*` at Cloudflare edge.
- **`local-llm` can fail over to Hy4.1 flash.** Basalt is tried first; on a
  local outage or a 300-second timeout, prompts and Cognee memory extraction can
  reach OpenCode Go and incur usage cost. Keep `OC_API_KEY` in `~/.bashrc`, not
  `.env`, and avoid storing secrets in memory. Never put database or Cognee JWT
  secrets in
  `.env`, because GoModel reads all of `.env`; use `.env.postgres` and
  `.env.cognee` instead.
- **`/vllm/*` is an operations escape hatch.** It bypasses GoModel and points
  at `CADDY_VLLM_UPSTREAM` on the host network. Do not expose it publicly; keep
  host port `8000` firewalled or on a trusted network. There is no bundled vLLM
  container in this stack.
- **Basalt, `qwen-embed`, `tts-bridge`, `asr-bridge`, and `nemotron-nim` are internal-only.**
  They have no host ports and no Caddy routes. `EMBED_API_KEY`,
  `BASALT_API_KEY`, `TTS_BRIDGE_API_KEY`, and `ASR_BRIDGE_API_KEY` are internal
  credentials, not client keys. `BASALT_API_KEY` also gates the Basalt
  dashboard's protected data endpoints. Live ASR goes through GoModel's
  `/v1/realtime` WebSocket and TTS through `/v1/audio/speech`, never a
  passthrough or direct port.
- **The NGC key is a credential.** Keep `NGC_API_KEY` in `.env.ngc` (mode `600`,
  ignored by git), never in `.env`, documentation, or chat; GoModel receives
  every variable from `.env` through `env_file`. Rotate it in NGC if exposed.
- **Basalt is a wrapper around the official release archive.** The Dockerfile
  pins the archive URL and SHA-256, installs no FFmpeg (Mistral 5 Nano is
  image-only), and runs as uid 1000 with `/models` read-only and only `/data`
  writable. The pack is mounted read-only from the host.
- **Docling fetches URLs you give it.** Callbacks are disabled, but the `http`
  source kind still makes the container request caller-chosen addresses. On the
  LAN the Caddy allowlist is the gate; for public access set `DOCLING_API_KEY`
  and/or require Cloudflare Access.
- **Do not commit `.env`, `.env.postgres`, `.env.cognee`, `.env.cloudflare`, or
  `.env.ngc`.** Keep all five mode `600`, ignored by git, and never print their
  contents. Commit only the matching `.example` templates.

## Files

| File | Purpose |
|---|---|
| `docker-compose.yml` | Services, ports, volumes (including `postgres_data`/`cognee_data`), Basalt/embedding/ASR/TTS wiring, shared PostgreSQL, Cognee backend, and the private Cloudflare `tunnel` network |
| `config/caddy/Caddyfile` | Port-80 edge, LAN allowlist, path routing, and `/cognee` API route |
| `config/gomodel/config.yaml` | Model allowlists, metadata, pricing, redirects, logging policies |
| `scripts/postgres/provision-app.sh` | Reusable per-application Postgres database/role/schema/pgvector provisioner |
| `scripts/cognee/` | Local Docling-to-Cognee ingestion helper and Cognee backup/restore scripts |
| `config/opencode/` | Global memory instructions (`AGENTS.md`) and local MCP client config template |
| `docker/basalt/` | Basalt v0.11.0 release-archive wrapper and entrypoint |
| `docker/embed/` | Pinned llama.cpp image and entrypoint |
| `docker/asr-bridge/` | OpenAI-to-NIM gRPC bridge Dockerfile, pinned requirements, and app |
| `docker/tts-bridge/` | Qwen3-TTS 0.6B CustomVoice OpenAI-compatible bridge Dockerfile, pinned requirements, and app |
| `.env.example` | Environment template |
| `.env.postgres.example` | PostgreSQL admin secret template (copy to `.env.postgres`) |
| `.env.cognee.example` | Cognee backend config/secrets template (copy to `.env.cognee`) |
| `.env.cloudflare.example` | Cloudflare Tunnel token template (copy to `.env.cloudflare`) |
| `README.md` | This user guide |
| `AGENTS.md` | Maintainer and agent reference |

## Maintaining this stack

`README.md` is the user-facing guide. `AGENTS.md` is the canonical maintainer
reference: invariants, engine pins, full configuration tables, runbooks, and
troubleshooting. Keep the two in sync when behavior changes.

## Credits

- [GoModel](https://github.com/enterpilot/gomodel) - AI gateway and reverse proxy
- [Caddy](https://github.com/caddyserver/caddy) - port-80 edge and path routing
- [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/) - outbound-only remote access to Caddy
- [Basalt](https://github.com/jesdga95/basalt) - local inference engine, official v0.11.0 release archive
- [uv](https://github.com/astral-sh/uv) - pinned Python environment builder used in the Basalt image
- [Mistral 5 Nano Basalt pack](https://huggingface.co/jesdga/Mistral-5-Nano-Basalt) - `.basalt` model file
- [llama.cpp](https://github.com/ggml-org/llama.cpp) - local embedding server
- [Qwen3-Embedding-4B-GGUF](https://huggingface.co/Qwen/Qwen3-Embedding-4B-GGUF) - local embedding weights
- [NVIDIA Speech NIM](https://docs.nvidia.com/nim/speech/latest/) and [Nemotron 3.5 ASR Streaming](https://huggingface.co/nvidia/nemotron-3.5-asr-streaming-0.6b) - local streaming ASR
- [NVIDIA Riva Python Client](https://pypi.org/project/nvidia-riva-client/) - gRPC client used by `asr-bridge`
- [Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS) and [Qwen3-TTS-12Hz-0.6B-CustomVoice](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice) - local text-to-speech via `tts-bridge`
- [Cognee](https://github.com/topoteretes/cognee) - shared research and agent-memory backend (PostgreSQL/pgvector stores; local MCP)
- [PostgreSQL](https://www.postgresql.org/) and [pgvector](https://github.com/pgvector/pgvector) - shared database server and vector extension
- [Docling](https://github.com/docling-project/docling) and [Docling Serve](https://github.com/docling-project/docling-serve) - document conversion pipeline, models, and API server
