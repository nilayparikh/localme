# LocalmE

> [!WARNING]
> **Personal / experimental project — not production software.**
>
> This is my personal playground for local agentic development and air-gapped,
> self-hosted AI setups where I want to avoid public and frontier-lab services.
> It is experimental, under active and arbitrary change, and comes with **no
> support, hardening, audit, or guarantees** of any kind. It is **not suitable
> for production**, multi-user deployments, or any use beyond experimental
> purposes. Deploy and use it entirely at your own risk, and review the code and
> configuration before running it anywhere that matters.

Docker Compose stack with a single LAN entry point on **port `80`**. Caddy fronts **GoModel**, **Open WebUI**, **vLLM**, **Docling Serve**, and both browser MCP sidecars:

- **OpenCode Go** (cloud)
- **vLLM** (local, bundled in this Compose project) using the [`eugr/spark-vllm-docker`](https://github.com/eugr/spark-vllm-docker) Single Spark Qwen3.8 Flash Next FP4 Local recipe

GoModel is the reverse proxy / AI gateway for exactly two upstream providers. Open WebUI is hard-locked to GoModel: every chat goes through the gateway, and the UI cannot add or reach another model provider. vLLM runs as part of the stack on the host network and is managed by Compose. Docling Serve converts PDFs, Office documents, HTML, and images into Markdown, JSON, or `DoclingDocument`; it backs Open WebUI's document ingestion and is also usable directly at `/docling`.

Two optional browser MCP sidecars are vendored in this repository:
**`web-fetch`** (`web_fetch`) and **`chrome-devtools`** (Chrome DevTools MCP).
Caddy exposes them under `/web-fetch` and `/chrome-devtools` and keeps them off
the LAN directly.

## Scope

| In scope | Out of scope |
|---|---|
| Caddy edge on port `80` for UI, inference, document conversion, and MCP | Public internet ingress |
| GoModel container behind Caddy | Building a custom vLLM image |
| OpenCode Go provider | Multi-node vLLM or multiple local models |
| Bundled vLLM serving Qwen3.8-Flash-Next-FP4-Local | Additional upstream providers (OpenAI, Gemini, Ollama, OpenRouter, etc.) |
| Open WebUI behind Caddy | TLS on port `443` (reserved for a later phase) |
| Docling Serve container behind Caddy, and as Open WebUI's extraction engine | Docling API authentication beyond an optional shared API key |
| LAN source allowlist and Tether/machine path blocks | Redis or PostgreSQL |
| Optional `web-fetch` fetch-only MCP sidecar | Web search (`web_search`, search engines, parsers) |
| Optional `chrome-devtools` Chrome DevTools MCP sidecar | Authentication on the MCP endpoints |
| Standard OpenAI surface at `/v1/*` (Caddy rewrite into GoModel) | `config.yaml` beyond the local model list and the audio-logging policy |
| Local vLLM model categorized for the dashboard (`chat`) | Speech-to-text, speech-to-speech, and other audio models |
| `.env` plus per-service runtime config under `config/` | |
| Dashboard keys and usage persistence | Chrome CDP path proxying |
| Open WebUI data persistence | |
| Vendored MCP container source built locally | |

Caddy is the only LAN-facing HTTP entry point. GoModel, Open WebUI, and both MCP servers are reached through it. Chrome CDP remains loopback-only because its WebSocket URLs cannot be safely path-proxied.

The Anthropic-compatible `/gomodel/v1/messages` endpoint is a client-facing protocol, not a third upstream provider: requests still route to `opencode_go` or `vllm`.

## Architecture

```text
Browser ───────────────► Caddy :80 ──► /            Open WebUI
OpenAI SDK / curl ──────► Caddy :80 ──► /v1/*    ─┐ (rewritten to /gomodel/*)
OpenCode / Claude Code ─► Caddy :80 ──► /gomodel ─┴► GoModel ─┬─► OpenCode Go
curl / API client ──────► Caddy :80 ──► /vllm                 ├─► vLLM :8000
curl / Browser ─────────► Caddy :80 ──► /docling  Docling Serve ──► GPU models
Open WebUI ────────────────────────────► gomodel:8080/gomodel/v1
Open WebUI ────────────────────────────► docling-serve:5001  (RAG ingestion)
MCP client ─────────────► Caddy :80 ──► /mcp ──► GoModel ─┬─► web-fetch
                                                            └─► chrome-devtools
MCP client ─────────────► Caddy :80 ──► /web-fetch, /chrome-devtools (direct)
```

Caddy routes by path on port `80`:

| Path | Upstream |
|---|---|
| `/` and all UI paths | Open WebUI |
| `/v1` and `/v1/*` | GoModel (rewritten to `/gomodel/*`; standard OpenAI client surface) |
| `/mcp` and `/mcp/*` | GoModel MCP gateway (rewritten to `/gomodel/mcp/*`) |
| `/gomodel` and `/gomodel/*` | GoModel API, health, dashboard, and assets |
| `/vllm` and `/vllm/*` | vLLM (prefix stripped) |
| `/docling/*` | Docling Serve API, docs, and UI (prefix stripped) |
| `/web-fetch/*` | web-fetch MCP (prefix stripped) |
| `/chrome-devtools/*` | chrome-devtools MCP (prefix stripped) |
| `/caddy/healthz` | Caddy |

GoModel runs with `BASE_PATH=/gomodel`, so its API, health, assets, and
dashboard live under `/gomodel/*`. Caddy additionally rewrites the standard
OpenAI surface: requests to `/v1/*` land on `/gomodel/v1/*`, so stock
OpenAI-compatible clients can use `http://<host>/v1` as their base URL while
the gateway keeps its keys, allowlists, logging, and usage tracking. Open
WebUI is served at the root because the upstream image does not support
subpath hosting; its `/api`, `/admin`, `/static`, `/_app`, and app routes work
unmodified. Docling Serve runs with `UVICORN_ROOT_PATH=/docling` and Caddy
strips the prefix before forwarding, so both its generated documentation
links and its UI keep working under the prefix.

GoModel selects the upstream from the model ID prefix:

- `opencode_go/<model-id>` → OpenCode Go chat
- `opencode_embed/<model-id>` → OpenCode Go embeddings
- `vllm/nvidia/Qwen3.8-Flash-Next-FP4-Local` → local vLLM

GoModel also accepts the unqualified upstream ID, but the qualified form is what `/gomodel/v1/models` returns and is what this README uses.

Open WebUI is a client, not a provider. It has one OpenAI-compatible connection,
`http://gomodel:8080/gomodel/v1`, and lives only on the `gomodel_internal` network with
GoModel. That network is `internal: true`, so the UI has no route to the
internet, the host, or vLLM. Its only other peer there is Docling Serve, which
it uses for document ingestion. Caddy joins the internal and default networks,
publishes port `80`, accepts only loopback/private source addresses, and blocks
Open WebUI's Tether/machine endpoints.

The bundled vLLM uses host networking and listens on port `8000`. GoModel
reaches it at `http://host.docker.internal:8000/v1`; Caddy reaches it at
`host.docker.internal:8000` for `/vllm/*`. Open WebUI, which is only on the
internal network, cannot reach it. Direct vLLM on `8000` is still exposed on the
LAN until the optional isolation phase; use `/vllm/*` for proxied access.

Docling Serve is a Compose service attached to both networks: the default one,
so `http` and `https` document sources and model downloads work, and
`gomodel_internal`, so Open WebUI can reach it for ingestion. It publishes no
host port; Caddy at `/docling/*` is its only LAN entry point. It uses the same
GPU as vLLM, so conversions and inference contend for memory and compute.

The optional MCP sidecars are attached to the Compose default network. They
have no host ports; Caddy exposes them by path:

```text
MCP client ──► http://<host>/web-fetch/mcp       ──► web-fetch (Camoufox)
MCP client ──► http://<host>/chrome-devtools/mcp ──► chrome-devtools (Chrome DevTools MCP)
MCP client ──► 127.0.0.1:9222                   ──► Chrome CDP (loopback only)
```

Their build source lives under `docker/browser/`; per-service runtime config
lives under `config/`.

Compose cannot filter a published port by source CIDR. It can only bind the port
to a host interface (`127.0.0.1`, a LAN IP, or `0.0.0.0`). The private-source
allowlist is therefore enforced by Caddy, not by the Compose port mapping.

## URL paths to configure

Use these exact URLs in clients. Replace `<host>` with the Spark's hostname or
LAN IP.

| What you are configuring | URL to enter | Path notes |
|---|---|---|
| Open WebUI | `http://<host>/` | UI entry and all nested UI routes. No prefix. |
| GoModel — standard OpenAI client | `http://<host>/v1` | Caddy rewrites `/v1/*` to `/gomodel/v1/*`. Clients append `/models`, `/chat/completions`, `/responses`, `/audio/transcriptions`, etc. Recommended for OpenAI SDKs. |
| GoModel — OpenAI-compatible client | `http://<host>/gomodel/v1` | Base URL includes `/gomodel/v1`; clients append `/models`, `/chat/completions`, `/responses`, etc. Same routes as above. |
| GoModel — Anthropic-compatible client | `http://<host>/gomodel` | Base URL has no `/v1`; Claude Code appends `/v1/messages`. |
| GoModel — dashboard | `http://<host>/gomodel/admin/dashboard` | Nested under the GoModel prefix. |
| vLLM — via Caddy | `http://<host>/vllm/v1` | `/vllm` is stripped before forwarding to vLLM. |
| Docling — API base | `http://<host>/docling` | Clients append `/v1/convert/source`, `/v1/convert/file`, `/v1/status/poll/{id}`, `/v1/result/{id}`, etc. |
| Docling — playground UI | `http://<host>/docling/ui/` | Browser UI for trying conversions. `/docling` redirects here. |
| Docling — API docs | `http://<host>/docling/docs` | Interactive reference. `/docling/openapi.json` serves the schema. |
| Web fetch MCP | `http://<host>/web-fetch/mcp` | Exact `/mcp` path under `/web-fetch`. |
| Chrome DevTools MCP | `http://<host>/chrome-devtools/mcp` | Exact `/mcp` path under `/chrome-devtools`. |
| Web UI health | `http://<host>/health` | Proxied to Open WebUI `/health`. |
| GoModel health | `http://<host>/gomodel/health` | Native GoModel health. `/gomodel/healthz` is an alias. |
| vLLM health | `http://<host>/vllm/health` | Native vLLM health. `/vllm/healthz` is an alias. |
| Docling health | `http://<host>/docling/health` | Liveness. `/docling/healthz` is an alias; `/docling/ready` also waits for the models to load. |
| Web fetch health | `http://<host>/web-fetch/healthz` | Edge liveness. MCP itself answers `406` at `/web-fetch/mcp`. |
| Chrome MCP health | `http://<host>/chrome-devtools/healthz` | Edge liveness. MCP answers `400` at `/chrome-devtools/mcp`. |
| Caddy health | `http://<host>/caddy/healthz` | Edge liveness, returns `ok`. |
| Chrome CDP | `http://127.0.0.1:9222` | Loopback only. Not proxied through Caddy. |

Path rules:

- Open WebUI is at the root because it does not support subpath hosting.
- GoModel runs with `BASE_PATH=/gomodel`; its API, dashboard, assets, and health
  are all under `/gomodel/*`. Caddy additionally rewrites the standard surface
  `/v1/*` onto `/gomodel/v1/*`; the admin dashboard and health stay exclusive
  to `/gomodel/*`, and Open WebUI keeps its own `/api/v1/*` API.
- MCP clients must use the full `/mcp` URL. A plain browser `GET` returns `406`
  on `/web-fetch/mcp` and `400` on `/chrome-devtools/mcp`; both are expected
  without an MCP session.
- `/vllm/*` bypasses GoModel's keys and model allowlists. Set
  `VLLM_API_KEY` if the vLLM endpoint must be authenticated.
- Docling is reachable only under `/docling/*`. The bare `/docling` redirects to
  `/docling/ui/`; a trailing slash matters there because the UI resolves its
  assets and API base relative to its own path.
- If Nvidia Sync or another tunnel presents a CGNAT source, add
  `100.64.0.0/10` to `CADDY_ALLOWED_NETWORKS`; otherwise Caddy aborts it.

## Requirements

- Linux host, such as a DGX Spark GB10
- NVIDIA GPU and driver with a working `nvidia-smi`, plus Docker GPU support (`--gpus all`)
- Docker Engine 20.10+ with Compose v2 (the Compose file uses `host-gateway` and GPU device reservations)
- Port `80` free on the host; port `443` is reserved for a later TLS phase
- Loopback ports `8080` (GoModel fallback) and `9222` (Chrome CDP)
- vLLM port `8000` (currently on all host interfaces until the isolation phase)
- About 18 GB for the vLLM image, 100 GB for the model cache, a few GB for compile caches, 2 GB for Open WebUI, and about 9 GB for the Docling Serve CUDA image
- Docling GPU conversions need an NVIDIA driver `>= 580` (the CUDA 13 image requirement)
- Sidecar resources: about 2 GB RAM for `web-fetch` and 512 MB shared memory for `chrome-devtools`
- An OpenCode Go API key (optional if you only use local vLLM)
- `curl`; `jq` is optional but used in the examples
- A modern browser for the Open WebUI interface

The GPU and local model are required only for the bundled vLLM. GoModel and
Open WebUI can run cloud-only on a host without a GPU.

## Configuration: what you need and where it goes

All values go in **`.env`** at the repository root. Never commit `.env`.

### OpenCode Go

| Variable | Required | What to put there |
|---|---|---|
| `OPENCODE_API_KEY` | Yes, for cloud | Your OpenCode key. Compose maps it to the `OPENCODE_GO_API_KEY` name that GoModel's native provider expects. Leave blank to disable the cloud provider and its embedding model. |
| `OPENCODE_GO_MESSAGES_MODELS` | No | Comma-separated IDs that OpenCode serves only on its Anthropic-native `/messages` route. Compose defaults to `qwen3.7-max,qwen3.8-flash,qwen4-max,qwen3.8-max`. |
| `OPENCODE_GO_BASE_URL` | No | Defaults to `https://opencode.ai/zen/go/v1`. Only change it if you need a different endpoint. |

The cloud allowlist, model names, context limits, and prices live in
`config/gomodel/config.yaml` (`opencode_go`), not in `.env`. An
`OPENCODE_GO_MODELS` environment list would replace that YAML list and drop
its metadata, so Compose no longer passes one.

Existing `.env` files that still use `OPENCODE_GO_API_KEY` keep working: Compose falls back to that name when `OPENCODE_API_KEY` is unset. Rename it when convenient.

### vLLM (local)

| Variable | Required | What to put there |
|---|---|---|
| `VLLM_BASE_URL` | Yes, for local | The vLLM OpenAI-compatible endpoint, including `/v1`. The bundled vLLM uses host networking, so use `http://host.docker.internal:8000/v1` on this Spark. For an external vLLM, use `http://<vllm-host-or-ip>:8000/v1`. |
| `VLLM_MODEL` | Yes, for local | The exact `id` returned by the vLLM `/v1/models` endpoint. This is also the model served by the bundled service, currently `nvidia/Qwen3.8-Flash-Next-FP4-Local`. |
| `VLLM_MODEL` | Yes, for local | The exact `id` returned by the vLLM `/v1/models` endpoint. This is also the model served by the bundled service, currently `nvidia/Qwen3.8-Flash-Next-FP4-Local`. GoModel's local model list wraps this value (`config/gomodel/config.yaml`), so it stays the single source of truth. |
| `VLLM_MODELS_MODE` | No | No longer read. The local list and its `chat` mode live in `config/gomodel/config.yaml`; an env `VLLM_MODELS` would shadow them and drop the metadata. |
| `VLLM_IMAGE` | No | Image for the bundled vLLM service and the one-shot downloader. Defaults to `eugr/spark-vllm-b12x:latest`; pin the digest for reproducibility. |
| `VLLM_HF_CACHE` | No | Host path for the shared Hugging Face cache. Defaults to `$HOME/.cache/huggingface`. If set, use an absolute path. |
| `VLLM_UID` / `VLLM_GID` | No | Host UID/GID used by the one-shot downloader to repair cache ownership. Defaults to `1000:1000`; find yours with `id -u` and `id -g`. |
| `VLLM_API_KEY` | No | Set the same value for GoModel and vLLM. The bundled image then requires the key on every route except `/health`, `/ping`, `/load`, and `/version`; stock vLLM protects only the OpenAI `/v1` routes. |
| `HF_TOKEN` | No | Do not store it in `.env`: `gomodel` receives every variable from that file. Export it in the shell for the downloader only. |

Discover the real model ID through Caddy:

```bash
curl -s http://127.0.0.1/vllm/v1/models | jq -r '.data[].id'
```

### GoModel gateway

| Variable | Required | What to put there |
|---|---|---|
| `GOMODEL_MASTER_KEY` | Yes | A long random string, for example the output of `openssl rand -hex 32`. Used by clients and the dashboard admin API. |
| `GOMODEL_PORT` | No | Loopback-only fallback port. Defaults to `8080`; LAN clients use Caddy on port `80`. |
| `LOG_FORMAT` | No | `text` (default) or `json`. |
| `TZ` | No | Container timezone. Defaults to `UTC`. |

### Caddy edge proxy

| Variable | Required | What to put there |
|---|---|---|
| `CADDY_BIND_ADDR` | No | Host interface for port `80`. Defaults to `0.0.0.0`; set a LAN IP for defense in depth. |
| `CADDY_HTTP_PORT` | No | Host port for the edge. Defaults to `80`. |
| `CADDY_ALLOWED_NETWORKS` | No | Space-separated CIDRs Caddy accepts. Defaults to loopback, Docker bridge, RFC1918, and IPv6 private/link-local ranges. Other sources get an aborted connection. |
| `CADDY_VLLM_UPSTREAM` | No | vLLM upstream for `/vllm/*`. Defaults to `host.docker.internal:8000`. |

### Open WebUI

| Variable | Required | What to put there |
|---|---|---|
| `OPENWEBUI_GOMODEL_API_KEY` | Yes | A GoModel **managed key** restricted to `opencode_go/*` and `vllm/*` (chat models only). Do not add `opencode_embed/*`: Open WebUI lists every model the key can see, so the embedding model would appear in the chat picker. Create it after GoModel starts (see [Quick start](#quick-start)). Do not use the master key. |
| `OPENWEBUI_SECRET_KEY` | Yes | Random secret for Open WebUI sessions. Generate with `openssl rand -hex 32`. |
| `OPENWEBUI_ADMIN_EMAIL` | No | Email for the single admin account created on first start. Defaults to `admin@example.com`; set your own. |
| `OPENWEBUI_ADMIN_PASSWORD` | Yes | Strong password for that admin. Quote it in `.env` if it contains `#`, `$`, or spaces. |
| `OPENWEBUI_ADMIN_NAME` | No | Display name for the admin. Defaults to `Admin`. |

Open WebUI does **not** receive `GOMODEL_MASTER_KEY`, `OPENCODE_API_KEY`, or
`VLLM_API_KEY`. It gets only the restricted managed key.

The UI key intentionally excludes `opencode_embed/*`. The embedding model stays
available through GoModel for embedding clients and RAG jobs, but it is not
visible to the chat UI.

### Docling Serve

| Variable | Required | What to put there |
|---|---|---|
| `DOCLING_IMAGE` | No | Container image. Defaults to `ghcr.io/docling-project/docling-serve-cu13:main`. CUDA builds have no release tags upstream, so `:main` floats; pin a digest for reproducibility. Use `ghcr.io/docling-project/docling-serve-cpu:v1.41.0` to run without a GPU. |
| `DOCLING_DEVICE` | No | `cuda`, `cpu`, or `cuda:<n>`. Defaults to `cuda`; set `cpu` when using the CPU image. |
| `DOCLING_API_KEY` | No | Optional shared secret. When set, every request must send `X-Api-Key`, and Open WebUI receives the same value automatically. Blank means no auth. |
| `DOCLING_NUM_WORKERS` | No | Local-engine worker threads. Defaults to `2`; lower to `1` if conversions contend with vLLM or hit out-of-memory errors. |
| `DOCLING_LOAD_MODELS_AT_BOOT` | No | `true` warms the models at start instead of on the first conversion. Defaults to `false` so restarts stay fast. |
| `DOCLING_MAX_SYNC_WAIT` | No | Seconds a synchronous endpoint waits before returning `504`. Defaults to `300`. |
| `DOCLING_MAX_DOCUMENT_TIMEOUT` | No | Hard per-document cap in seconds; a conversion past it fails rather than pinning a worker. Defaults to `600`. |
| `CONTENT_EXTRACTION_ENGINE` | No | Open WebUI ingestion engine. Defaults to `docling`. Set it empty (`CONTENT_EXTRACTION_ENGINE=`) to use Open WebUI's default loader instead. |
| `DOCLING_SERVER_URL` | No | How Open WebUI reaches the container. Defaults to `docling-serve:5001`, no scheme; Open WebUI adds `http://`. |
| `DOCLING_API_TIMEOUT` | No | Seconds Open WebUI waits for one extraction. Defaults to `300`; raise it for large scanned PDFs. |

Docling Serve needs no model download: the layout, table, and OCR weights are
baked into the image at `/opt/app-root/src/.cache/docling/models`. Optional
extra presets (for example the VLM pipeline) download on first use, which is why
the service joins the default network.

### Browser MCP sidecars (optional)

| Variable | Required | What to put there |
|---|---|---|
| `WEB_IMAGE` | No | Image for the fetch sidecar. Defaults to `web-fetch:local` (built from `docker/browser/web/`). |
| `CHROME_IMAGE` | No | Image for the Chrome sidecar. Defaults to `chrome-devtools:local` (built from `docker/browser/chrome/`). |
| `CHROME_CDP_PORT` | No | Loopback CDP port. Defaults to `9222`; maps to container socat port `9220`. |
| `CHROME_PROFILE` | No | Host directory for Chrome's persistent profile. Defaults to `$HOME/.local/share/localme-chrome`; must be writable by UID 1000. |

The MCP endpoints themselves have no host ports. Use:
`http://<host>/web-fetch/mcp` and `http://<host>/chrome-devtools/mcp`.

Runtime config files that are bind-mounted into containers live under
`config/<compose-service>/`: `config/caddy/Caddyfile` and
`config/gomodel/config.yaml` (the local vLLM model list and the audio
request-logging policy; environment variables still win). The MCP sidecars
are configured entirely through the variables above.

### Where to put the values

- **Upstream, gateway, and UI settings:** `.env` in this repository.
- **After editing `.env`:** recreate the affected container so it receives the new environment:

  ```bash
  docker compose up -d --force-recreate gomodel open-webui caddy
  ```

- **vLLM service settings:** changes to `VLLM_IMAGE`, `VLLM_MODEL`, `VLLM_HF_CACHE`, or `VLLM_API_KEY` require `docker compose up -d --force-recreate vllm gomodel`. This reloads the model.
- **Managed client keys and usage:** the GoModel dashboard at
  `/gomodel/admin/dashboard`. These are stored in the `gomodel_data` volume,
  not in `.env`.
- **Open WebUI chats and settings:** the `open_webui_data` volume, not in `.env`.
- **HF token:** keep `HF_TOKEN` out of `.env`, because `gomodel` receives every variable from that file. Export it only for the downloader command.
- **`config.yaml`, the one exception:** `config/gomodel/config.yaml` declares the local vLLM model with its `chat` mode and pins the audio request-logging policy. Everything else stays env-first; environment variables win over that file, except that the file's `models` metadata is what gives the local model a dashboard category.

Quote `.env` values that contain spaces, `#`, or `$`. For example:

```dotenv
OPENCODE_API_KEY='sk-example#value'
```

## Quick start

1. Copy the template and generate a master key:

   ```bash
   cp .env.example .env
   openssl rand -hex 32
   ```

   Paste the generated value into `GOMODEL_MASTER_KEY` in `.env`.

2. Set your OpenCode key in `.env`:

   ```dotenv
   OPENCODE_API_KEY=sk-...
   ```

3. Confirm the local vLLM values in `.env`:

   ```dotenv
   VLLM_BASE_URL=http://host.docker.internal:8000/v1
   VLLM_MODEL=nvidia/Qwen3.8-Flash-Next-FP4-Local
   VLLM_IMAGE=eugr/spark-vllm-b12x:latest
   ```

   The bundled vLLM uses host networking, so GoModel reaches it through
   `host.docker.internal`. For an external vLLM, replace that host with the
   external machine's hostname or IP.

4. Pre-create the host cache directories:

   ```bash
   mkdir -p ~/.cache/{vllm,flashinfer,b12x} ~/.triton ~/.tilelang
   mkdir -p ~/.cache/nim && chmod 777 ~/.cache/nim
   ```

5. Download the model into the shared Hugging Face cache:

   ```bash
   docker compose --profile setup run --rm vllm-download
   ```

   For a gated model, export a token for that command only:

   ```bash
   HF_TOKEN=hf_... docker compose --profile setup run --rm vllm-download
   ```

   The first download is about 96 GB; if the model is already cached, this is a
   quick verification and ownership repair. Run this before `vllm` on a fresh
   host: the image expects the model to be present, and downloading as root
   without this step leaves root-owned files in the cache.

6. Start vLLM and wait for health:

   ```bash
   docker compose up -d vllm
   docker compose logs -f vllm
   curl -fsS http://127.0.0.1:8000/health
   curl -fsS http://127.0.0.1:8000/v1/models | jq -r '.data[].id'
   ```

   Expected model ID: `nvidia/Qwen3.8-Flash-Next-FP4-Local`. A warm start takes
   about 4 minutes; a cold AOT compile can take much longer. Wait for the log
   line that says the application startup is complete, or for `/health` to
   return `200`.

7. Start GoModel and create the Open WebUI managed key:

   ```bash
   docker compose up -d gomodel
   docker compose ps
   curl -fsS http://127.0.0.1:8080/gomodel/health
   ```

   ```bash
   set -a; . ./.env; set +a
   curl -fsS -X POST http://127.0.0.1:8080/gomodel/admin/auth-keys \
     -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
     -H "Content-Type: application/json" \
     -d '{
       "name": "open-webui",
       "description": "Open WebUI (GoModel-only UI)",
       "allowed_models": ["opencode_go/*", "vllm/*"],
       "api_access": ["standard"]
     }' | jq -r '.value'
   ```

   Paste the value into `OPENWEBUI_GOMODEL_API_KEY` in `.env`. The value is
   shown only once. Do not use the master key for the UI.

   The key excludes `opencode_embed/*` on purpose: Open WebUI lists every model
   its key can see, so including the embedding provider would put the embedding
   model in the chat picker. Use the master key or a separate embedding key for
   `/v1/embeddings` requests.

8. Set the Open WebUI secret and admin password in `.env`:

   ```bash
   openssl rand -hex 32
   ```

   Paste the value into `OPENWEBUI_SECRET_KEY`. Choose a strong
   `OPENWEBUI_ADMIN_PASSWORD`; quote it in `.env` if it contains `#`, `$`, or
   spaces.

9. Start the full stack. On a fresh host, create the external Open WebUI
   volume once first (`docker compose down -v` can then never delete it):

   ```bash
   docker volume create localme_open_webui_data
   docker compose up -d
   docker compose ps
   ```

   Expected: `vllm`, `gomodel`, `open-webui`, `docling-serve`, and `caddy` are
   `Up`. `vllm` can take several minutes to become healthy; the UI, cloud
   models, and document conversion are available before the local model
   finishes loading.

10. Verify the gateway and UI through Caddy:

    ```bash
    curl -fsS http://127.0.0.1/caddy/healthz
    curl -fsS http://127.0.0.1/health
    curl -fsS http://127.0.0.1/docling/ready
    ```

    ```bash
    set -a; . ./.env; set +a
    curl -fsS -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
      http://127.0.0.1/gomodel/v1/models | jq -r '.data[].id'
    curl -fsS -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
      http://127.0.0.1/v1/models | jq -r '.data[].id'   # same list via the standard alias
    ```

    Expected: one `opencode_go/*` ID per model in the `opencode_go` block,
    `opencode_embed/qwen3-embedding-8b`, plus
    `vllm/nvidia/Qwen3.8-Flash-Next-FP4-Local`. See
    [Model selection](#model-selection-and-allowlists) to change the list.
    This master-key view includes the embedding model; the UI key is narrower
    (see [Open WebUI](#openwebui-gomodel-only-ui)).

11. Open the UI and dashboard:

    ```text
    http://<spark-host>/
    http://<spark-host>/gomodel/admin/dashboard
    ```

    Sign in to the UI with `OPENWEBUI_ADMIN_EMAIL` /
    `OPENWEBUI_ADMIN_PASSWORD`. Sign in to the dashboard with
    `GOMODEL_MASTER_KEY`. Create managed keys for other clients there.

12. Optional: start the browser MCP sidecars:

    ```bash
    mkdir -p "$HOME/.local/share/localme-chrome"

    docker compose --profile browser build web-fetch chrome-devtools
    docker compose --profile browser up -d web-fetch chrome-devtools
    docker compose ps web-fetch chrome-devtools
    ```

    `docker compose up -d` does not start them because they are gated behind
    the `browser` profile. MCP clients then use:
    `http://<host>/web-fetch/mcp` and `http://<host>/chrome-devtools/mcp`.
    See [Browser MCP sidecars](#browser-mcp-sidecars-optional).

## Bundled vLLM service

The `vllm` service is part of this Compose project and runs the same stack as
[`eugr/spark-vllm-docker`](https://github.com/eugr/spark-vllm-docker) in solo mode:

- Image: `eugr/spark-vllm-b12x:latest` (pin a digest for reproducibility)
- Recipe: `recipes/qwen3.8-flash-next-nvfp4-solo.yaml`
- Model: `nvidia/Qwen3.8-Flash-Next-FP4-Local`
- Host port: `8000` (host networking)
- Runtime: `privileged`, `ipc: host`, all GPUs, 1048576 nofile, unlimited memlock

It runs `vllm serve` as the container's foreground process, so Compose owns
restart, logs, health, and graceful shutdown. The cache mounts reuse the existing
host caches:

- `~/.cache/huggingface` → `/root/.cache/huggingface`
- `~/.cache/vllm`, `~/.cache/flashinfer`, `~/.cache/b12x`
- `~/.triton`, `~/.tilelang`

Verify it directly on the host, or through Caddy:

```bash
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/v1/models | jq -r '.data[].id'

curl -fsS http://127.0.0.1/vllm/health
curl -fsS http://127.0.0.1/vllm/v1/models | jq -r '.data[].id'
```

Expected:

```text
nvidia/Qwen3.8-Flash-Next-FP4-Local
```

The model is loaded once; GoModel reaches it at
`http://host.docker.internal:8000/v1`. Open WebUI remains isolated and cannot
reach it.

GoModel discovers the vLLM catalog when it starts. If GoModel was already running
before vLLM became healthy, restart it once so the local model appears:

```bash
docker compose restart gomodel
```

### Using an external vLLM instead

The bundled service is the default. To use a vLLM running elsewhere:

1. Do not start the bundled service. Start only the gateway, UI, and edge:
   `docker compose up -d gomodel open-webui caddy`.
2. Set `VLLM_BASE_URL` to the external endpoint, for example
   `http://<vllm-host-or-ip>:8000/v1`, and `CADDY_VLLM_UPSTREAM` to
   `<vllm-host-or-ip>:8000`.
3. Make sure the external vLLM listens on `0.0.0.0` (not only `127.0.0.1`) and
   that its firewall allows the connection from the Spark.
4. Set `VLLM_API_KEY` to the same value as the external server if it uses
   `--api-key`.
5. Ensure only one process owns port `8000` on the Spark.

## Docling Serve

The `docling-serve` service runs [Docling Serve](https://github.com/docling-project/docling-serve)
on the GPU. It converts PDFs, Office documents, HTML, and images into Markdown,
HTML, JSON, or `DoclingDocument`, and is used in two ways:

- **Directly** through Caddy at `http://<host>/docling/*`, including a
  playground UI at `/docling/ui/`.
- **From Open WebUI** as its RAG content-extraction engine, over the internal
  network at `docling-serve:5001`.

It publishes no host port and has no authentication beyond the optional
`DOCLING_API_KEY`; Caddy's LAN allowlist is the gate.

Defaults this Compose file sets, and why:

| Setting | Value | Reason |
|---|---|---|
| `UVICORN_WORKERS` | `1` | The local engine keeps tasks per worker, so more than one makes async task lookups return `404`. |
| `UVICORN_ROOT_PATH` | `/docling` | Keeps the generated docs and OpenAPI links under the Caddy prefix. |
| `DOCLING_SERVE_ENABLE_UI` | `true` | Serves the playground at `/docling/ui/`. |
| `DOCLING_SERVE_ENG_LOC_SHARE_MODELS` | `true` | Worker threads share one set of loaded models instead of one set each. |
| `DOCLING_SERVE_ENABLE_CALLBACKS` | `false` | Callbacks make the server POST to a client-supplied URL. Unused here, so they are refused as an SSRF vector. |
| `DOCLING_SERVE_ENABLE_REMOTE_SERVICES` | `false` | No API-based model backends; inference stays on this machine. |
| `DOCLING_SERVE_LOAD_MODELS_AT_BOOT` | `false` | Keeps restarts fast; the first conversion pays the load. Set `true` if latency on the first request matters. |
| `DOCLING_SERVE_MAX_DOCUMENT_TIMEOUT` | `600` | Stops one pathological document from occupying a worker indefinitely. |
| `DOCLING_SERVE_API_KEY` | unset unless `DOCLING_API_KEY` is set | The container's start command unsets a blank value, because the app rejects an empty key but treats an absent one as "no auth". |

### Verify it

```bash
docker compose ps docling-serve
curl -fsS http://127.0.0.1/docling/healthz
curl -fsS http://127.0.0.1/docling/ready
curl -fsS http://127.0.0.1/docling/openapi.json | jq -r '.info.title'
```

Expected: the container is `Up (healthy)`, the health endpoints answer, and the
OpenAPI title is `Docling Serve`.

Confirm Open WebUI can reach it on the internal network:

```bash
docker compose exec open-webui \
  curl -s -o /dev/null -w '%{http_code}\n' http://docling-serve:5001/ready
```

Expected: `200`.

Confirm the container actually sees the GPU and that the models can run on it:

```bash
docker compose exec docling-serve python -c \
  "import torch; print(torch.__version__, torch.version.cuda, torch.cuda.is_available(), torch.cuda.get_device_name(0))"
```

Expected on the GB10: a CUDA version and `True` with the device name. If this
reports `False` or `no kernel image is available for execution on the device`,
use the CPU image described below.

### Convert a document

Synchronous, single file, Markdown in the response body:

```bash
curl -s -X POST http://127.0.0.1/docling/v1/convert/file \
  -F 'files=@./sample.pdf' \
  -F 'to_formats=md' | jq -r '.document.md_content' | head -40
```

Asynchronous, from a URL, for anything large enough to exceed the sync window:

```bash
task_id=$(curl -s -X POST http://127.0.0.1/docling/v1/convert/source/async \
  -H 'Content-Type: application/json' \
  -d '{"sources":[{"kind":"http","url":"https://arxiv.org/pdf/2501.17887"}]}' | jq -r '.task_id')

curl -s "http://127.0.0.1/docling/v1/status/poll/$task_id?wait=0" | jq '.task_status'
curl -s "http://127.0.0.1/docling/v1/result/$task_id" | jq -r '.document.md_content' | head -20
```

Both conversion endpoints answer with the same envelope: `status`, `errors`,
`processing_time`, `timings`, `confidence`, and a `document` object holding
`md_content`, `json_content`, `html_content`, `text_content`, and
`doctags_content`. The `confidence` block reports the per-stage model scores,
which is the quickest way to see whether layout and table detection actually ran.
Results are single-use and expire; re-run the conversion rather than re-fetching
an old `task_id`. When `DOCLING_API_KEY` is set, add `-H "X-Api-Key: <key>"` to
every request; `/docling/health` and `/docling/ready` stay key-free so the
Compose healthcheck keeps working.

The playground at `http://<host>/docling/ui/` does the same through a browser,
and `http://<host>/docling/docs` is the interactive API reference.

### Sharing the GPU with vLLM

Both services reserve the GPU, so a conversion competes with inference for memory
and compute. vLLM holds 80% of unified memory (`--gpu-memory-utilization 0.8`),
which leaves the rest for Docling. If you hit out-of-memory errors or both
become sluggish:

- Lower `DOCLING_NUM_WORKERS` to `1` and recreate the service.
- Set `DOCLING_LOAD_MODELS_AT_BOOT=false` (the default) and add
  `DOCLING_SERVE_IDLE_UNLOAD_SECONDS: "300"` to release Docling's models after
  five idle minutes.
- If Docling must never compete for the GPU, switch it to the CPU image.

Recreate after changing any of these:

```bash
docker compose up -d --force-recreate docling-serve
```

### Using the CPU image

The CUDA image is the default. To run Docling on the CPU instead, for example
when the GPU kernel support for a CUDA build is unavailable:

```dotenv
DOCLING_IMAGE=ghcr.io/docling-project/docling-serve-cpu:v1.41.0
DOCLING_DEVICE=cpu
```

Then recreate the service:

```bash
docker compose up -d --force-recreate docling-serve
```

Conversions are slower but correct, and Open WebUI ingestion is unaffected apart
from latency. Raise `DOCLING_MAX_SYNC_WAIT` and `DOCLING_API_TIMEOUT` if large
documents start timing out.

### Turning off Open WebUI ingestion

`CONTENT_EXTRACTION_ENGINE` defaults to `docling`, so uploaded documents are
extracted by Docling. To return to Open WebUI's built-in loader, set it empty in
`.env` (the Compose default applies only when the variable is absent):

```dotenv
CONTENT_EXTRACTION_ENGINE=
```

Then recreate the UI:

```bash
docker compose up -d --force-recreate open-webui
```

Docling stays available at `/docling` either way.

## Reverse-proxy behavior

Caddy is the LAN entry point on port `80`:

- **Open WebUI:** `/` and all UI routes, including `/api` and `/admin`.
- **Standard OpenAI surface:** `/v1/*` is rewritten to `/gomodel/v1/*` and proxied to GoModel, so stock OpenAI clients use `http://<host>/v1`. The dashboard stays exclusive to `/gomodel/*`; Open WebUI keeps its own `/api/v1/*` API.
- **GoModel:** `/gomodel/*` for the API, health, assets, and dashboard.
- **vLLM:** `/vllm/*`; Caddy strips `/vllm` before forwarding.
- **Docling Serve:** `/docling/*`; Caddy strips `/docling` before forwarding.
  The bare `/docling` redirects to `/docling/ui/`.
- **MCP:** `/web-fetch/*` and `/chrome-devtools/*`; Caddy strips the app prefix.
- **Blocked UI paths:** `/api/v1/tether*` and `/api/v1/machines*` return `404`.

GoModel remains the inference reverse proxy:

- **OpenAI-compatible routes:** `/gomodel/v1/models`,
  `/gomodel/v1/chat/completions`, `/gomodel/v1/responses`,
  `/gomodel/v1/embeddings`, `/gomodel/v1/audio/transcriptions`, and related
  `/gomodel/v1/*` routes (also reachable as `/v1/*` via the Caddy rewrite).
- **Anthropic-compatible route:** `/gomodel/v1/messages`.
- **Provider selection:** the model ID prefix selects the upstream (`opencode_go/...` or `vllm/...`).
- **Authentication:** `Authorization: Bearer <master-or-managed-key>` or `x-api-key: <master-or-managed-key>`.
- **Persistence:** SQLite at `/app/data/gomodel.db` inside the `gomodel_data` named volume.
- **Config file:** `config/gomodel/config.yaml` (mounted at `/app/config/config.yaml`) declares the local vLLM model list and pins `logging.log_audio_bodies: false`; environment variables still take precedence over it.

Caddy accepts only configured LAN, loopback, and Docker bridge sources. A
request from any other source is aborted without a response body. This is
enforced with `remote_ip` plus an `abort` handler ordered before the route
handlers.

**Chrome CDP is not proxied.** Chrome publishes only `127.0.0.1:9222`; its
WebSocket URLs cannot be safely rewritten under a path. Use
`/chrome-devtools/mcp` for remote Chrome access.

**vLLM direct access remains on `0.0.0.0:8000`** until the optional isolation
phase. GoModel and Caddy use `host.docker.internal:8000`; LAN clients should use
`/vllm/*`. If you do not need direct access, bind vLLM to the Docker bridge and
update `CADDY_VLLM_UPSTREAM` in a later maintenance window.

Port `443` is not enabled yet. A later phase will add HTTPS with Caddy's
internal CA and hostname certificates; a bare `:443` listener cannot issue a
certificate.

## Open WebUI (GoModel-only UI)

Open WebUI is a chat UI bundled with the stack. It is a client, not a provider:
every model request goes through GoModel, and the UI cannot add or reach another
model provider. Uploaded documents are extracted by Docling Serve over the
internal network; that is a data path, not a second model backend. See
[Docling Serve](#docling-serve) to change or disable it.

Open WebUI is served at the root because it does not support subpath hosting.
Keep the Open WebUI image pinned and smoke-test login, chat, and admin after
every UI upgrade.

### Hard lock

The lock has four layers:

1. **One model backend.** `OPENAI_API_BASE_URL=http://gomodel:8080/gomodel/v1` is the
   only OpenAI-compatible connection. Ollama is disabled
   (`ENABLE_OLLAMA_API=false`).
2. **Environment wins.** `ENABLE_PERSISTENT_CONFIG=false` makes the env vars
   authoritative. Admin UI changes apply only to the running session and revert
   on restart. This is intentional.
3. **No bypass paths.** `ENABLE_WEBSOCKET_SUPPORT=false` hides Tether, and the
   Caddy edge blocks `/api/v1/tether*` and
   `/api/v1/machines*` with `404`.
   Caddy also aborts source addresses outside the configured LAN ranges.
4. **No network route.** Open WebUI is attached only to `gomodel_internal`
   (`internal: true`). It cannot reach the internet, the host, or vLLM; it can
   reach only GoModel, Caddy, and Docling Serve on that network. Docling is a
   document converter, not a model provider: it has no LLM backend, and
   `DOCLING_SERVE_ENABLE_REMOTE_SERVICES=false` keeps it from calling one.

Authentication is also locked down: `ENABLE_SIGNUP=false`,
`DEFAULT_USER_ROLE=pending`, and a single admin is created from
`OPENWEBUI_ADMIN_EMAIL` / `OPENWEBUI_ADMIN_PASSWORD` on first start.

The UI's GoModel credential is a managed key limited to `opencode_go/*` and
`vllm/*` with standard API access only. It deliberately excludes
`opencode_embed/*`: Open WebUI lists every model the key can see, so including
the embedding provider would put the embedding model in the chat picker. The
key cannot use the GoModel admin API, and it does not see providers added later
unless they are explicitly allowed.

### Why the full image

The stack pins `openwebui/open-webui:0.13.5` (full, not `-slim`). The full image
bundles the embedding model needed to start on an isolated network. The slim
image tries to download the embedding model and hangs when there is no internet.
`OFFLINE_MODE=true` also disables update checks and runtime installs.

### Model selection and allowlists

You choose the catalog. The stack does not auto-populate it.

The provider allowlists live in `config/gomodel/config.yaml`:

- `opencode_go` lists the 11 cloud chat models. Each entry carries the Go
  catalog display name, context limits, and USD per-million-token prices, so
  the dashboard and usage accounting match the subscription.
- `opencode_embed` exposes `qwen3-embedding-8b` through the Go embedding
  endpoint. The native `opencode_go` provider does not implement embeddings,
  so this is a separate OpenAI-compatible provider using the same key.
- `vllm` lists the local model and its `chat` mode; it expands from
  `VLLM_MODEL`, so `.env` stays the single source of truth for the local ID.

An environment `<PROVIDER>_MODELS` list replaces the YAML list and drops its
metadata, so Compose deliberately does not pass `OPENCODE_GO_MODELS` or
`VLLM_MODELS`.

When a provider list is non-empty, allowlist mode makes it authoritative:

- Only listed models appear in `/gomodel/v1/models`.
- Requests for any other model return HTTP `404` with
  `code: model_not_found`.
- Edit the `opencode_go`, `opencode_embed`, or `vllm` block, then recreate
  GoModel:

  ```bash
  docker compose up -d --force-recreate gomodel
  ```

A managed key's `allowed_models` list intersects with the catalog. The Open
WebUI key allows only `opencode_go/*` and `vllm/*`, so the embedding model
remains available to embedding clients but does not appear in the chat UI.
The master key still sees the full catalog, including
`opencode_embed/qwen3-embedding-8b`. To apply this to an existing UI key,
update its `allowed_models` to `["opencode_go/*", "vllm/*"]` with
`PUT /gomodel/admin/auth-keys/<id>/allowed-models`. Open WebUI refreshes its
model cache automatically; reload the page if the selector still shows the old
list.

The current setup pins these cloud models:

`deepseek-v4-pro`, `deepseek-v4.1-flash`, `glm-5.3-flash`, `glm-5.4`,
`mimo-v2.6-flash`, `mimo-v2.6-pro`, `muse-ember-1.1-free`, `qwen3.8-flash`,
`subq-savant-1.4-free`, `qwen4-max`, `qwen3.8-max`, and
`qwen3-embedding-8b`.

#### Cloud pricing

Prices below are the Go subscription rates in USD per million tokens, matching
`GET https://opencode.ai/zen/go/v1/models` and the metadata in
`config/gomodel/config.yaml`. DeepSeek cells are **standard / peak**; peak is
weekdays 01:00-04:00 and 06:00-10:00 UTC.

| Model | Input | Cached input | Output |
|---|---|---|---|
| `deepseek-v4-pro` | 0.66 / 1.32 | 0.022 / 0.044 | 1.98 / 3.96 |
| `deepseek-v4.1-flash` | 0.15 / 0.30 | 0.003 / 0.006 | 0.60 / 1.20 |
| `glm-5.3-flash` | 0.15 | 0.03 | 0.50 |
| `glm-5.4` | 1.40 | 0.26 | 4.40 |
| `mimo-v2.6-flash` | 0.14 | 0.0028 | 0.28 |
| `mimo-v2.6-pro` | 0.435 | 0.003625 | 0.87 |
| `muse-ember-1.1-free` | 0 | 0 | 0 |
| `qwen3.8-flash` | 0.15 | 0.016 | 0.47 |
| `subq-savant-1.4-free` | 0 | 0 | 0 |
| `qwen4-max` | 1.50 | 0.075 | 4.50 |
| `qwen3.8-max` | 2.00 | 0.25 | 6.00 |
| `qwen3-embedding-8b` | 0.01 | - | 0 |

Cache writes: `qwen3.8-flash` 0.20; `qwen4-max` 1.875 (5m) / 3 (1h);
`qwen3.8-max` 2.50. Free models are promotional and may change or be
restricted without notice.

GoModel still calls the upstream `/models` endpoint to enrich configured
entries. That call can fail with HTTP `403 Workspace access denied` on OpenCode
Go; the YAML metadata above still applies, so the catalog stays complete. To
check which IDs the upstream currently advertises:

```bash
curl -s https://opencode.ai/zen/go/v1/models \
  -H "x-api-key: $OPENCODE_API_KEY" | jq -r '.data[].id'
```

Some upstream models may still be disabled for the workspace or hosted in a
region you have not enabled. GoModel will accept a model that is in your
allowlist and then surface the upstream error; it cannot make a disabled model
work. Keep the list to models that actually respond for your account.

### Verify the lock

```bash
# The UI is healthy through Caddy.
curl -fsS http://127.0.0.1/health

# Tether and machine endpoints are blocked.
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/api/v1/tether
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/api/v1/machines
# Expected: 404 for both.

# Non-allowed sources are rejected by Caddy with an aborted connection.
# From a host outside the configured CADDY_ALLOWED_NETWORKS:
curl -s -o /dev/null -w '%{http_code}\n' http://<spark-host>/health
# Expected: curl reports "Empty reply from server".

# Open WebUI cannot reach the internet or the vLLM service.
docker compose exec open-webui \
  curl -sS --max-time 5 https://api.openai.com/v1/models
docker compose exec open-webui \
  curl -sS --max-time 5 http://host.docker.internal:8000/v1/models
docker compose exec open-webui \
  curl -sS --max-time 5 http://vllm:8000/v1/models
# Expected: connection failure, timeout, or DNS failure.

# Open WebUI can reach GoModel.
docker compose exec open-webui \
  curl -sS -o /dev/null -w '%{http_code}\n' http://gomodel:8080/gomodel/health
# Expected: 200.

# The UI key sees chat models only, not the embedding model.
set -a; . ./.env; set +a
curl -fsS http://127.0.0.1:8080/gomodel/v1/models \
  -H "Authorization: Bearer $OPENWEBUI_GOMODEL_API_KEY" \
  | jq -r '.data[].id'
# Expected: only opencode_go/* and vllm/* IDs; no opencode_embed/ entry.
```

To test the config lock, change the OpenAI base URL in
**Admin > Settings > Connections**, then restart:

```bash
docker compose restart open-webui
```

The connection must return to `http://gomodel:8080/gomodel/v1` after the restart.

### Data and limits

- Open WebUI data is stored in the external volume
  `localme_open_webui_data` at `/app/backend/data` (SQLite database,
  chats, uploads, and embedding cache). Because it is declared
  `external: true`, `docker compose down -v` does not delete it. On a fresh
  host, create it once with
  `docker volume create localme_open_webui_data` before the first
  `docker compose up`. See [Backup and restore](#backup-and-restore).
- The admin account is created only when the database has no users. Changing
  `OPENWEBUI_ADMIN_PASSWORD` later does not update an existing admin.
- The UI has no internet access by design. Features that require external
  services (web search, update checks, community sharing) are disabled or
  unavailable.
- Port `80` is plain HTTP. Use a trusted LAN or VPN, or wait for the `443` phase
  with Caddy's internal CA.

## Browser MCP sidecars (optional)

Two standalone MCP sidecars provide browser access to MCP clients. They are
independent of the inference path, and Caddy is their only LAN entry point.

| Service | URL to configure | Purpose |
|---|---|---|
| `web-fetch` | `http://<host>/web-fetch/mcp` | Fetch page text with Camoufox |
| `chrome-devtools` | `http://<host>/chrome-devtools/mcp` | Chrome DevTools MCP (29 tools) |
| `chrome-devtools` | `http://127.0.0.1:9222` | Chrome CDP for local Playwright/Puppeteer |

These paths are also listed with the rest of the stack in
[URL paths to configure](#url-paths-to-configure). Both services are
profile-gated. The default `docker compose up -d` does not build or start them.

### Build and start

```bash
mkdir -p "$HOME/.local/share/localme-chrome"

docker compose --profile browser build web-fetch chrome-devtools
docker compose --profile browser up -d web-fetch chrome-devtools
docker compose ps web-fetch chrome-devtools
```

The images build locally from the vendored source and are never pulled from a
registry. `WEB_IMAGE` and `CHROME_IMAGE` default to the local tags
`web-fetch:local` and `chrome-devtools:local`. Both services use
`pull_policy: never`; a first `up` builds the missing image automatically.

Chrome runs as UID `1000`. The host profile directory must be writable by UID
1000, or Chrome exits with `Failed to create a ProcessSingleton`:

```bash
stat -c '%u:%g' "$HOME/.local/share/localme-chrome"
# expected: 1000:1000
```

### OpenCode V2 client config

Add both servers to `opencode.json`:

```jsonc
{
  "mcp": {
    "servers": {
      "web-fetch": {
        "type": "remote",
        "url": "http://<host>/web-fetch/mcp",
        "oauth": false,
        "protocol": "legacy"
      },
      "chrome-devtools": {
        "type": "remote",
        "url": "http://<host>/chrome-devtools/mcp",
        "oauth": false,
        "protocol": "legacy"
      }
    }
  }
}
```

`protocol: "legacy"` is recommended for these Streamable HTTP servers: it skips
the probe for the 2026-07-28 revision, which older servers do not answer. The
old top-level `mcp` server entries are the V1 format.

### Claude Code

```bash
claude mcp add --transport http web-fetch http://<host>/web-fetch/mcp
claude mcp add --transport http chrome-devtools http://<host>/chrome-devtools/mcp
```

### `web_fetch` behavior

`web-fetch` exposes exactly one tool:

```text
web_fetch(url, timeout=15.0, use_browser=True)
```

- **Browser is the default.** Camoufox loads the page, executes JavaScript, and
  handles anti-bot pages. The page is released back to `about:blank` after the
  fetch to keep memory pressure low.
- **HTTP only when requested.** Set `use_browser: false` for a fast plain-HTTP
  fetch. HTTP mode does not execute JavaScript and may be blocked.
- **Output:** `{url, method, status, title, text, text_truncated}` in HTTP mode;
  `{url, method, title, text, text_truncated, html_length}` in browser mode.
- Text is capped at 50,000 characters.

There is no `web_search` tool. Search engines, parser registries, and search
cooldowns are intentionally removed.

### Chrome DevTools MCP

The Chrome sidecar exposes the full `chrome-devtools-mcp@1.1.1` toolset:
navigation, snapshots, clicking, filling forms, screenshots, console logs,
network requests, performance traces, and more.

MCP clients can also connect directly to CDP at `http://127.0.0.1:9222` for
Playwright or Puppeteer.

### Operations

```bash
docker compose logs -f web-fetch
docker compose logs -f chrome-devtools

docker compose restart web-fetch chrome-devtools

docker compose --profile browser build --no-cache web-fetch chrome-devtools
docker compose --profile browser up -d web-fetch chrome-devtools

docker compose stop web-fetch chrome-devtools
```

Health checks:

```bash
docker compose ps web-fetch chrome-devtools
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/web-fetch/mcp  # 406 is expected
curl -fsS http://127.0.0.1:9222/json/version
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/chrome-devtools/mcp  # 400 is expected
```

### Security

- Neither MCP endpoint has authentication. Caddy exposes them only to allowed
  LAN sources; there are no direct host ports.
- Chrome DevTools MCP can inspect and modify any data in the browser. Treat it
  as full control of the browser profile.
- Chrome CDP stays loopback-only. Do not publish it to the LAN; use the Chrome
  MCP endpoint instead.
- Fetched pages are untrusted content. Prompt-injection text in a page is still
  untrusted input to the calling agent.
- The Chrome profile contains cookies and local storage. Protect
  `$HOME/.local/share/localme-chrome` like other local credentials.

## Connect OpenCode

OpenCode V2 uses a custom provider that points at GoModel's OpenAI-compatible endpoint.

1. Export the gateway key for OpenCode:

   ```bash
   export GOMODEL_API_KEY='<master-key-or-managed-key>'
   ```

   Add this to your shell profile if you want it to persist across terminals.

2. Add the provider to your `opencode.jsonc` (project or global config):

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
           "qwen3.8-flash-next": {
             "modelID": "vllm/nvidia/Qwen3.8-Flash-Next-FP4-Local",
             "name": "Qwen3.8 Flash Next (local)",
             "limit": { "context": 262144, "output": 32768 }
           },
           "glm-5.3": {
             "modelID": "opencode_go/glm-5.3",
             "name": "GLM 5.3 (OpenCode Go)"
           }
         }
       }
     },
     "model": "gomodel/qwen3.8-flash-next"
   }
   ```

3. Replace `spark.local` with the Spark's hostname or IP. If OpenCode runs on the Spark itself, use `http://127.0.0.1/gomodel/v1`.

4. The cloud model entry is an example. List the real IDs and use the ones you want:

   ```bash
   set -a; . ./.env; set +a
   curl -s -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
     http://127.0.0.1/gomodel/v1/models | jq -r '.data[].id'
   ```

   The OpenCode reference is `gomodel/<key>`; the `modelID` field is the ID sent to GoModel. For example, `gomodel/qwen3.8-flash-next` sends `vllm/nvidia/Qwen3.8-Flash-Next-FP4-Local`.

## Optional: Claude Code

Claude Code can use GoModel's Anthropic-compatible endpoint. This is a client protocol, not an additional provider: requests still route to `opencode_go` or `vllm`.

```bash
export ANTHROPIC_BASE_URL=http://spark.local/gomodel
export ANTHROPIC_AUTH_TOKEN='<master-key-or-managed-key>'
export ANTHROPIC_MODEL=vllm/nvidia/Qwen3.8-Flash-Next-FP4-Local
claude
```

- `ANTHROPIC_BASE_URL` must not include `/v1`; Claude Code appends `/v1/messages`.
- `ANTHROPIC_AUTH_TOKEN` sends `Authorization: Bearer`.
- `ANTHROPIC_API_KEY` sends `x-api-key`; GoModel accepts both.
- To persist the settings, put the same variables in the `env` block of `~/.claude/settings.json`.

## API examples

All examples use the master key. A managed key from the dashboard works the same way.

### List models

```bash
set -a; . ./.env; set +a
curl -fsS -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  http://127.0.0.1/gomodel/v1/models | jq
```

### Chat with the local vLLM

```bash
set -a; . ./.env; set +a
curl -fsS http://127.0.0.1/gomodel/v1/chat/completions \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "vllm/nvidia/Qwen3.8-Flash-Next-FP4-Local",
    "messages": [{"role": "user", "content": "Reply with exactly: ok"}],
    "max_tokens": 16
  }' | jq
```

### Chat with OpenCode Go

Replace `<cloud-model>` with an ID from `/gomodel/v1/models`:

```bash
set -a; . ./.env; set +a
curl -fsS http://127.0.0.1/gomodel/v1/chat/completions \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "opencode_go/<cloud-model>",
    "messages": [{"role": "user", "content": "Reply with exactly: ok"}],
    "max_tokens": 16
  }' | jq
```

### Embeddings

The embedding model is served by the separate `opencode_embed` provider. Use
the master key or a dedicated managed key that allows `opencode_embed/*`; the
Open WebUI chat key intentionally does not include it.

```bash
set -a; . ./.env; set +a
curl -fsS http://127.0.0.1/gomodel/v1/embeddings \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "opencode_embed/qwen3-embedding-8b",
    "input": "The quick brown fox jumps over the lazy dog."
  }' | jq
```

### Anthropic-compatible request

```bash
set -a; . ./.env; set +a
curl -fsS http://127.0.0.1/gomodel/v1/messages \
  -H "x-api-key: $GOMODEL_MASTER_KEY" \
  -H "anthropic-version: 2023-06-01" \
  -H "content-type: application/json" \
  -d '{
    "model": "vllm/nvidia/Qwen3.8-Flash-Next-FP4-Local",
    "max_tokens": 64,
    "messages": [{"role": "user", "content": "Say hi"}]
  }' | jq
```

## Dashboard

Open:

```text
http://<spark-host>/gomodel/admin/dashboard
```

The loopback fallback remains at
`http://127.0.0.1:8080/gomodel/admin/dashboard` on the host.

- Log in with `GOMODEL_MASTER_KEY`.
- Create managed keys for individual clients or tools.
- Managed keys and usage records persist in the `gomodel_data` named volume.
- Admin API calls require `Authorization: Bearer <GOMODEL_MASTER_KEY>`.

The dashboard shell is public, but admin data and API operations require a
credential: `GOMODEL_MASTER_KEY` or a managed key carrying the `admin`
API-access group.

## Operations

### Logs

```bash
docker compose logs -f vllm
docker compose logs -f gomodel
docker compose logs -f open-webui caddy
docker compose logs -f docling-serve
docker compose logs -f web-fetch chrome-devtools
```

### Restart

```bash
docker compose restart vllm
docker compose restart gomodel
docker compose restart open-webui caddy
docker compose restart docling-serve
docker compose restart web-fetch chrome-devtools
```

Restarting `vllm` reloads the model, which takes minutes. `restart` does not
reload `.env` or `config/gomodel/config.yaml`. After changing either, recreate
the affected containers:

```bash
docker compose up -d --force-recreate vllm
docker compose up -d --force-recreate gomodel open-webui caddy
docker compose up -d --force-recreate docling-serve
```

Editing `providers.vllm` in `config/gomodel/config.yaml` only needs
`docker compose restart gomodel`.

### Upgrade images

```bash
docker compose pull
docker compose up -d
```

GoModel follows `enterpilot/gomodel:latest`. vLLM follows
`eugr/spark-vllm-b12x:latest` by default; pin `VLLM_IMAGE` to a digest if you
want reproducible pulls. Docling Serve follows `DOCLING_IMAGE`, which defaults to
the floating `docling-serve-cu13:main` tag because upstream publishes no release
tags for the CUDA builds; pin a digest to stop `docker compose pull` from moving
it under you. Open WebUI and Caddy are pinned
(`openwebui/open-webui:0.13.5` and `caddy:2.11.9-alpine`); change the tags in
`docker-compose.yml` deliberately when you want a newer UI or proxy. Back up
`open_webui_data` before a major Open WebUI upgrade.

`docker compose pull` pulls every service image including the roughly 9 GB
Docling CUDA image and the roughly 8 GB NIM image. To update one service only,
name it:
`docker compose pull docling-serve && docker compose up -d docling-serve`.

### Stop

```bash
docker compose down
```

This stops vLLM and frees the GPU, and keeps the `gomodel_data`,
`open_webui_data`, `web_fetch_data`, `caddy_data`, and `caddy_config`
volumes, including dashboard keys, usage, chats, UI accounts, the Camoufox
profile, and future TLS state. The host Hugging Face and compile caches remain
on disk. The Chrome profile is a host bind mount at
`$HOME/.local/share/localme-chrome` by default.

To delete the remaining data as well:

```bash
docker compose down -v
```

`open_webui_data` is external, so `down -v` skips it (Compose prints a
warning). To delete Open WebUI chats and accounts too, remove it explicitly:

```bash
docker volume rm localme_open_webui_data
```

### Backup and restore

`open_webui_data` survives `down -v`, but not `docker volume prune`, disk
failure, or a host rebuild. Dump it regularly.

Dump (brief Open WebUI downtime keeps SQLite consistent):

```bash
docker compose stop open-webui
mkdir -p backups
docker run --rm \
  -v localme_open_webui_data:/data:ro \
  -v "$PWD/backups":/backup \
  alpine tar czf /backup/openwebui-$(date +%Y%m%d-%H%M).tgz -C /data .
docker compose start open-webui
```

The archive is the whole volume (~274 MB here, mostly regenerable embedding
and whisper caches). For only the irreplaceable data, archive
`webui.db webui.db-wal webui.db-shm uploads vector_db` instead of `.`.

Restore (replaces the current volume contents):

```bash
docker compose stop open-webui
docker run --rm \
  -v localme_open_webui_data:/data \
  -v "$PWD/backups":/backup \
  alpine sh -c 'rm -rf /data/* /data/.[!.]*; tar xzf /backup/openwebui-YYYYmmdd-HHMM.tgz -C /data'
docker compose start open-webui
```

Verify an archive without touching the live volume:

```bash
docker volume create openwebui-restore-test
docker run --rm -v openwebui-restore-test:/data -v "$PWD/backups":/backup \
  alpine tar xzf /backup/openwebui-YYYYmmdd-HHMM.tgz -C /data
docker run --rm -v openwebui-restore-test:/data alpine ls -la /data
docker volume rm openwebui-restore-test
```

Expected: `webui.db`, `uploads/`, `vector_db/`, and `cache/`.

The other data volumes (`gomodel_data`, `web_fetch_data`, `caddy_data`,
`caddy_config`) are still managed by Compose. Back up GoModel the same way if
dashboard keys and usage matter:

```bash
docker compose stop gomodel
docker run --rm \
  -v localme_gomodel_data:/data:ro \
  -v "$PWD/backups":/backup \
  alpine tar czf /backup/gomodel-$(date +%Y%m%d-%H%M).tgz -C /data .
docker compose start gomodel
```

The vLLM caches are host bind mounts, not named volumes. The Hugging Face cache
(`$HOME/.cache/huggingface` by default) contains the model weights; back it up
only if re-downloading about 96 GB is undesirable. The `~/.cache/vllm`,
`~/.cache/flashinfer`, `~/.cache/b12x`, `~/.triton`, and `~/.tilelang` caches can
be regenerated. `docker compose down -v` does not delete these host caches.

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `401 Unauthorized` | Missing or wrong key, or wrong header | Use `Authorization: Bearer <key>` or `x-api-key: <key>`. Confirm the key in `.env` or the dashboard. |
| `503 model registry not ready: no models have been loaded yet` | GoModel is still starting, or no provider is reachable | Wait a few seconds and retry. Check `docker compose logs gomodel` for provider errors. |
| `/gomodel/v1/models` has no `opencode_go/...` entries | `OPENCODE_API_KEY` is blank or invalid | Set a valid key in `.env`, then `docker compose up -d --force-recreate gomodel`. |
| Upstream returns `403 Workspace access denied` | The key's workspace has no Go access, or the model is not enabled for it | Verify the Go subscription and enabled models in the OpenCode Console, and use a key from that workspace. |
| `/gomodel/v1/models` has no `vllm/...` entries | vLLM is unreachable, or `VLLM_BASE_URL`/`VLLM_MODEL` is blank | Check `docker compose ps vllm`, test `curl http://127.0.0.1:8000/v1/models`, check `.env`, then recreate GoModel. |
| Local chat fails but the model is listed | GoModel can list the model before vLLM is ready, or the model ID does not match | Wait for vLLM to finish loading, then retry. Confirm `VLLM_MODEL` matches the vLLM `/v1/models` ID exactly. |
| `connection refused` to vLLM | vLLM is stopped, crashed, or did not bind port `8000` | Check `docker compose logs vllm` and `ss -ltnp \| grep ':8000'`. Restart with `docker compose up -d vllm`. |
| Port `8000` already in use | The old `vllm_node`/launch script or another service owns the port | Stop it (`docker stop vllm_node` or Ctrl-C the launcher), then `docker compose up -d vllm`. Do not run both. |
| `Conflict. The container name "/localme-..." is already in use` | A stale container, or a second copy of the stack, holds the pinned `container_name`. `compose down` cannot remove a container the project does not own | `docker rm -f localme-<service>`, then `docker compose up -d`. To run a second copy side by side, use a distinct project and drop or rename the `container_name` entries. |
| `vllm` container is restarting | Port conflict, GPU not visible, model download failure, or OOM | Check `docker compose logs --tail=200 vllm`; verify `nvidia-smi`, the model cache, and that port `8000` is free. |
| vLLM stays unhealthy for a long time | Cold AOT compile or model loading | Warm starts take about 4 minutes; cold starts can take much longer. Watch `docker compose logs -f vllm` for startup progress. |
| Model download fails | Missing `HF_TOKEN` for a gated model, network failure, or disk full | Export `HF_TOKEN` for the downloader, check `df -h`, then rerun `docker compose --profile setup run --rm vllm-download`. |
| GPU out of memory | Other GPU processes or too-large vLLM settings | Stop other GPU workloads; lower `--gpu-memory-utilization`, `--max-model-len`, or `--max-num-seqs` in the compose command. |
| vLLM returns `401` | `VLLM_API_KEY` is set on the server but not in GoModel, or the values differ | Set the same `VLLM_API_KEY` in `.env`, then recreate `vllm` and `gomodel`. |
| Cache permission errors | Root-owned files from a previous container | Run the downloader to repair ownership, or `sudo chown -R "$(id -u):$(id -g)" ~/.cache/huggingface`. |
| Dashboard loads but data requests fail | Not logged in, or the master key is wrong | Log in with `GOMODEL_MASTER_KEY`. Admin API calls need `Authorization: Bearer <master-key>`. |
| `.env` changes have no effect | The container was restarted instead of recreated | Run `docker compose up -d --force-recreate gomodel open-webui caddy`. |
| Port `8080` already in use | Another service owns the loopback fallback port | Change `GOMODEL_PORT` in `.env`, then recreate GoModel. |
| Open WebUI shows fewer cloud models than expected | The GoModel key's `allowed_models` list or the `opencode_go` block restricts the list, or the UI has not refreshed since GoModel restarted | Check the key and the block (see [Model selection](#model-selection-and-allowlists)). Key changes apply without a restart; block changes need `docker compose up -d --force-recreate gomodel`. |
| A model shows under Models but not under Chat/Audio | The model has no `modes` metadata: it is absent from the ai-model-list catalog and its id matches no heuristic token | Declare `metadata: modes: [chat]` or `[audio_transcription]` on its entry in `config/gomodel/config.yaml`, then `docker compose up -d --force-recreate gomodel`. Note that an env `<PROVIDER>_MODELS` list shadows the file's model list and drops its metadata. |
| A model returns `404 model_not_found` | The model is not in the provider allowlist | Add the exact ID to the `opencode_go`, `opencode_embed`, or `vllm` block in `config/gomodel/config.yaml`, then recreate GoModel. |
| Open WebUI exits at startup | `OPENWEBUI_GOMODEL_API_KEY`, `OPENWEBUI_SECRET_KEY`, or `OPENWEBUI_ADMIN_PASSWORD` is blank | Check `docker compose logs open-webui`, fill `.env`, then `docker compose up -d --force-recreate open-webui`. |
| Login fails after changing `OPENWEBUI_ADMIN_PASSWORD` | The admin is created only when the database has no users | Use the original password, or reset `open_webui_data` (destructive). |
| Admin UI changes revert after restart | Expected with `ENABLE_PERSISTENT_CONFIG=false` | This is the lock. Change the environment in `.env` and recreate the container. |
| Cannot add a provider or use Tether | Intended; Tether and machine endpoints are blocked, and the UI has no internet | Add providers in GoModel, not in Open WebUI. |
| Port `80` already in use | Another service is bound to the edge port | Change `CADDY_HTTP_PORT` in `.env`, then recreate `caddy`. |
| `502 Bad Gateway` from Caddy | The target is still starting or unhealthy | Check `docker compose ps` and the target log. MCP routes return `502` until the `browser` profile is started. |
| Connection closed with no response | The client source is not in `CADDY_ALLOWED_NETWORKS` | Connect from the LAN/loopback, add the source CIDR to `CADDY_ALLOWED_NETWORKS`, or use a tunnel that presents a private/loopback source. Recreate `caddy`. |
| Open WebUI model request returns `403` | The managed key does not allow that model or admin API | The UI key is limited to `opencode_go/*` and `vllm/*` with standard access. Embedding calls are intentionally excluded from the UI key. |
| Embedding model appears in Open WebUI's chat model picker | The UI's GoModel key allows `opencode_embed/*` | Update the key's `allowed_models` to `["opencode_go/*", "vllm/*"]` with `PUT /gomodel/admin/auth-keys/<id>/allowed-models`. Open WebUI refreshes its model cache automatically; reload the page if needed. |
| `web-fetch` is unhealthy | The MCP server is still starting | Startup takes about 20–30 seconds. Check `docker compose logs web-fetch` and `docker compose ps web-fetch`. |
| Chrome exits with `Failed to create a ProcessSingleton` | The host profile directory is not writable by UID 1000 | `mkdir -p "$HOME/.local/share/localme-chrome"` and `chown` it to `1000:1000` if needed. |
| Chrome MCP path is unreachable | Chrome or `mcp-proxy` failed to start, or the profile is not running | Check `docker compose logs chrome-devtools` and use `http://<host>/chrome-devtools/mcp`. |
| `web_fetch` returns `HTTP fetch blocked or empty` | Plain HTTP was requested with `use_browser: false` and the site rejected it | Retry with `use_browser: true` (the default). |
| `GET /web-fetch/mcp` returns `406` | Expected without an MCP session | Use an MCP client; the Compose healthcheck uses this response deliberately. |
| `GET /chrome-devtools/mcp` returns `400` | Expected without an MCP session | Use an MCP client; the healthcheck only checks that the listener accepts connections. |
| `502 Bad Gateway` on `/docling/*` only | Docling Serve is starting or unhealthy; the first conversion also warms the models | Check `docker compose logs docling-serve` and `docker compose ps docling-serve`. Set `DOCLING_LOAD_MODELS_AT_BOOT=true` to move model loading to boot. |
| Docling conversion fails with `no kernel image is available` or `torch.cuda.is_available()` is `False` | The CUDA build has no usable kernels for this GPU, or the driver is below `580` | Use the CPU image: `DOCLING_IMAGE=ghcr.io/docling-project/docling-serve-cpu:v1.41.0` and `DOCLING_DEVICE=cpu`, then recreate. |
| Docling returns `401`/`403` after you set `DOCLING_API_KEY` | The client does not send the key | Send `X-Api-Key: <key>` on every request. Open WebUI gets the key automatically on recreate. |
| `/docling/ui/` loads blank or its assets 404 | The URL lost its trailing slash, so relative asset paths resolve against `/` | Use `http://<host>/docling/ui/`, or open `http://<host>/docling` and let it redirect. |
| `/docling/scalar` cannot load the schema | Known upstream limitation: that page requests `/openapi.json` without the prefix | Use `/docling/docs` or `/docling/redoc`, which work under the prefix. |
| Open WebUI upload fails with `Error calling Docling` | Docling Serve is down, unreachable, or too slow for `DOCLING_API_TIMEOUT` | Check `docker compose ps docling-serve`, test `curl -fsS http://127.0.0.1/docling/health`, then raise `DOCLING_API_TIMEOUT` and `DOCLING_MAX_SYNC_WAIT` for large PDFs. |
| Out of memory while converting with vLLM running | Docling and vLLM are competing for unified memory | Set `DOCLING_NUM_WORKERS=1`, or run Docling on the CPU image. |
| `docker pull` for Docling fails with `denied: denied` from `ghcr.io` | A stale `ghcr.io` credential in `~/.docker/config.json` is sent instead of an anonymous token | Run `docker logout ghcr.io` (the image is public), or `docker login ghcr.io` with a current token. |
| `/gomodel/admin` returns `404` | GoModel is running without `BASE_PATH=/gomodel` | Recreate GoModel with the current Compose file. |

## Security

- **No TLS yet.** The master key, managed keys, prompts, responses, UI login, and chats travel over plain HTTP on port `80`. Use a trusted LAN or VPN, or wait for the `443` phase with Caddy's internal CA.
- **The master key is powerful.** It can access the admin API and all models. Use managed keys from the dashboard for clients and rotate the master key if it is exposed.
- **The UI key is restricted.** Open WebUI uses a managed key limited to `opencode_go/*` and `vllm/*` with standard API access only. It intentionally excludes `opencode_embed/*` so the embedding model stays out of the chat picker. It is not the master key and cannot call the GoModel admin API. If it leaks, deactivate it in the dashboard and create a replacement.
- **The UI is intentionally isolated.** Open WebUI is attached only to the `internal: true` network. Do not attach it to the default network or publish its container port directly; that would remove the network layer of the hard lock. Keep the Caddy path blocks for Tether and machines.
- **The edge is LAN-only.** Caddy accepts only loopback, Docker bridge, RFC1918, and IPv6 private/link-local sources. Compose cannot enforce source-CIDR rules, so do not remove `CADDY_ALLOWED_NETWORKS` and expect the port mapping to do it. For a stronger guarantee, bind `CADDY_BIND_ADDR` to a specific LAN IP instead of `0.0.0.0`.
- **Open WebUI secrets.** `OPENWEBUI_SECRET_KEY` and `OPENWEBUI_ADMIN_PASSWORD` are as sensitive as the gateway keys. Keep `.env` at mode `600`, and do not reuse the admin password elsewhere.
- **The UI data volume contains chats and uploads.** Back it up and protect it like the GoModel database.
- **vLLM is privileged and on the host network.** The `vllm` container runs `privileged` with host networking and host IPC; treat it as host root. Port `8000` listens on all host interfaces. When no `VLLM_API_KEY` is set, anyone on the LAN can bypass GoModel and call `/v1`, `/invocations`, `/metrics`, and `/health`. Keep port `8000` behind a host firewall or on a trusted network, and do not expose it to the internet.
- **`VLLM_API_KEY` is a partial layer.** The bundled image authenticates every route except `/health`, `/ping`, `/load`, and `/version`; stock vLLM protects only the OpenAI `/v1` routes. Either way `/health` stays open. Use it as an additional layer and keep the port restricted.
- **The vLLM image is third-party.** Pin `VLLM_IMAGE` to a digest and review upstream changes before pulling `latest`.
- **vLLM cache data.** The host Hugging Face and compile caches contain model weights and generated artifacts. Protect them like other local data.
- **The MCP sidecars have no authentication.** There are no direct host ports; Caddy exposes them only to allowed LAN sources. Chrome DevTools MCP can inspect and modify any browser data; treat it as full control of the Chrome profile.
- **MCP page content is untrusted.** Fetched pages can contain prompt-injection text. The calling agent must not treat page text as instructions.
- **Docling Serve fetches URLs you give it.** The `http` source kind makes the container request an address chosen by the caller, and it sits on the default network. It is reachable only through Caddy's LAN allowlist, and request callbacks are disabled in this Compose file to remove that SSRF path. Set `DOCLING_API_KEY` to require a key on every call.
- **Docling has one shared secret, not accounts.** `DOCLING_API_KEY` gates the whole service; everyone who has it shares the same queue and limits. It is optional because Caddy is already LAN-restricted.
- **Docling documents are transient.** Uploads and results live in the container's scratch directory, results are single-use, and there is no Docling volume, so nothing is retained on the host after a restart.
- **Do not commit `.env`.** It is ignored by `.gitignore`. Keep its permissions restrictive, for example `chmod 600 .env`.
- **Expose only what you need.** The LAN-facing listener is Caddy on port `80`. GoModel is loopback-only on `8080`, Chrome CDP is loopback-only on `9222`, and the MCP sidecars and Docling Serve have no host ports. vLLM remains on `0.0.0.0:8000` until the isolation phase; firewall it or bind it to the Docker bridge, then use `/vllm/*` through Caddy.

## Files

| File | Purpose |
|---|---|
| `docker-compose.yml` | vLLM, GoModel, Open WebUI, Docling Serve, Caddy, and optional browser MCP services; internal network; named volumes |
| `config/caddy/Caddyfile` | Unified port-80 edge, LAN allowlist, path routing, standard `/v1/*` rewrite into GoModel, and Tether/machine blocks |
| `config/gomodel/config.yaml` | GoModel's local vLLM model list (`chat`) and the audio request-logging policy |
| `docker/browser/` | Vendored source for the fetch-only Camoufox MCP and Chrome DevTools MCP sidecars, including `LICENSE` and `NOTICE` |
| `.env.example` | Configuration template for GoModel, both providers, the bundled vLLM, Open WebUI, and the optional MCP sidecars |
| `.gitignore` | Ignores `.env`, Python bytecode, and local artifacts |
| `README.md` | This document |

The `docker/browser/` sources build locally and are used through local image
tags. No registry pull and no CI workflow are involved.

## Credits

- [GoModel](https://github.com/enterpilot/gomodel) — AI gateway and reverse proxy
- [Open WebUI](https://github.com/open-webui/open-webui) — self-hosted chat UI
- [Caddy](https://caddyserver.com/) — unified port-80 edge, LAN allowlist, and path routing
- [Camoufox](https://github.com/daijro/camoufox) — stealth Firefox fork used by the fetch sidecar
- [chrome-devtools-mcp](https://github.com/ChromeDevTools/chrome-devtools-mcp) — Chrome DevTools MCP server
- [mcp-proxy](https://github.com/sparfenyuk/mcp-proxy) — stdio-to-HTTP MCP bridge
- [spark-vllm-docker](https://github.com/eugr/spark-vllm-docker) — DGX Spark vLLM image and recipes
- [vLLM](https://github.com/vllm-project/vllm) — OpenAI-compatible inference server
- [Docling](https://github.com/docling-project/docling) and [Docling Serve](https://github.com/docling-project/docling-serve) — document conversion pipeline, models, and API server
