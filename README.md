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

Docker Compose stack with a single LAN entry point on **port `80`**. Caddy fronts **GoModel**, the **Basalt dashboard**, and **Docling Serve**; inference to **Basalt or vLLM** and **local embeddings** goes through GoModel:

- **OpenCode Go** (cloud chat and cloud embeddings)
- **Basalt** (local default, bundled in this Compose project) using the pinned DGX Spark Arm64/sm_121 fork
- **vLLM** (optional local engine, commented out by default) using the [`eugr/spark-vllm-docker`](https://github.com/eugr/spark-vllm-docker) Single Spark Qwen3.8 Flash Next FP4 Local recipe
- **Qwen3-Embedding-4B** (always-on local embeddings through llama.cpp, internal-only, no fixed memory preallocation)

GoModel is the reverse proxy / AI gateway for five upstream providers: OpenCode Go chat, its embedding endpoint, the local Qwen3-Embedding-4B service, and the two local generation engines. vLLM and Basalt are mutually exclusive: only one runs at a time, and Basalt is what plain `docker compose up -d` starts. Both engines serve the same `qwen3.8-flash-next` model name, and GoModel redirects that name to the engine selected by `LOCAL_ENGINE`, so clients never change configuration when you switch. Switching is manual: swap the commented engine blocks in `docker-compose.yml`, set `LOCAL_ENGINE`, and restart. There is no automatic failover. The embedding service is additive: llama.cpp memory-maps a quantized GGUF and stays around 5 GiB resident beside Basalt, with no GPU-memory percentage reservation. Docling Serve converts PDFs, Office documents, HTML, and images into Markdown, JSON, or `DoclingDocument`; it is usable directly at `/docling`.

## Scope

| In scope | Out of scope |
|---|---|
| Caddy edge on port `80` for inference and document conversion | Public internet ingress |
| GoModel container behind Caddy | Building a custom vLLM image |
| OpenCode Go provider | Multi-node vLLM or multiple local generation models |
| Bundled Basalt serving the shared `qwen3.8-flash-next` name | Running vLLM and Basalt at the same time |
| Local Qwen3-Embedding-4B served by llama.cpp, internal to GoModel | Direct LAN access to the embedding service |
| Optional vLLM engine, commented out in Compose by default | Additional upstream providers (OpenAI, Gemini, Ollama, OpenRouter, etc.) |
| Docling Serve container behind Caddy | TLS on port `443` (reserved for a later phase) |
| LAN source allowlist | Docling API authentication beyond an optional shared API key |
| Standard OpenAI surface at `/v1/*` (Caddy rewrite into GoModel) | Web search (`web_search`, search engines, parsers) |
| Local vLLM and Basalt models categorized for the dashboard (`chat`) | `config.yaml` beyond the local model lists and the audio/embedding logging policies |
| `.env` plus per-service runtime config under `config/` | Speech-to-text, speech-to-speech, and other audio models |
| Dashboard keys and usage persistence | Browser automation and page-fetch tooling |

Caddy is the only LAN-facing HTTP entry point. GoModel, the Basalt dashboard, and Docling Serve are reached through it.

The Anthropic-compatible `/gomodel/v1/messages` endpoint is a client-facing protocol, not an extra upstream provider: requests still route to `opencode_go`, `vllm`, or `basalt`.

## Architecture

```text
Browser ───────────────► Caddy :80 ──► /gomodel  GoModel dashboard
Browser ───────────────► Caddy :80 ──► /basalt   Basalt dashboard
OpenAI SDK / curl ──────► Caddy :80 ──► /v1/*    ─┐ (rewritten to /gomodel/*)
OpenCode / Claude Code ─► Caddy :80 ──► /gomodel ─┴► GoModel ─┬─► OpenCode Go
curl / API client ──────► Caddy :80 ──► /vllm                 ├─► qwen-embed :8080 (local embeddings, internal-only)
curl / Browser ─────────► Caddy :80 ──► /docling  Docling Serve ├─► vLLM :8000 (optional)
                                                               └─► Basalt :8080 (default)
```

Caddy routes by path on port `80`:

| Path | Upstream |
|---|---|
| `/` | No UI; responds `404` |
| `/v1` and `/v1/*` | GoModel (rewritten to `/gomodel/*`; standard OpenAI client surface, including `/v1/embeddings`) |
| `/gomodel` and `/gomodel/*` | GoModel API, health, dashboard, and assets |
| `/basalt/*` | Basalt dashboard, assets, health, and key-protected data endpoints (prefix stripped; inference paths excluded) |
| `/vllm` and `/vllm/*` | vLLM direct (prefix stripped; operations only, not the client path) |
| `/docling/*` | Docling Serve API, docs, and UI (prefix stripped) |
| `/caddy/healthz` | Caddy |

GoModel runs with `BASE_PATH=/gomodel`, so its API, health, assets, and
dashboard live under `/gomodel/*`. Caddy additionally rewrites the standard
OpenAI surface: requests to `/v1/*` land on `/gomodel/v1/*`, so stock
OpenAI-compatible clients can use `http://<host>/v1` as their base URL while
the gateway keeps its keys, allowlists, logging, and usage tracking. Docling
Serve runs with `UVICORN_ROOT_PATH=/docling` and Caddy strips the prefix before
forwarding, so both its generated documentation links and its UI keep working
under the prefix.

GoModel selects the upstream from the model ID prefix:

- `opencode_go/<model-id>` → OpenCode Go chat
- `opencode_embed/<model-id>` → OpenCode Go embeddings
- `local_embed/qwen3-embedding-4b` → local llama.cpp embeddings (internal-only service)
- `basalt/qwen3.8-flash-next` → default local Basalt engine
- `vllm/qwen3.8-flash-next` → optional local vLLM engine
- `qwen3.8-flash-next` → plain redirect to `LOCAL_ENGINE`: `basalt/qwen3.8-flash-next` by default, `vllm/qwen3.8-flash-next` after switching

GoModel returns provider-qualified IDs for both engines (`basalt/...` and
`vllm/...`) plus the exact `qwen3.8-flash-next` virtual alias. The virtual alias
is the client-facing name: GoModel redirects it to the provider named by
`LOCAL_ENGINE`, so clients do not have to know which local engine is active.
Both engines serve that same unqualified name, which keeps the response `model`
field consistent. There is no automatic failover: if the active engine is
stopped, the request fails instead of silently using the other one.

The bundled vLLM uses host networking and listens on port `8000`. GoModel
reaches it at `http://host.docker.internal:8000/v1`, so client inference stays
on `/v1` with `/gomodel` keys, allowlists, and usage tracking. Caddy also
exposes `/vllm/*` as an operations escape hatch, but that path bypasses GoModel
and should not be used by clients. Direct vLLM on `8000` is still exposed on
the LAN until the optional isolation phase.

Basalt publishes no host port. It joins the Compose default network and is
reachable only at `basalt:8080` inside it; Caddy exposes just the dashboard
under `/basalt/` for monitoring. Basalt's model API is not proxied, so all
inference goes through GoModel's `/v1` and `/gomodel` surfaces.

The `qwen-embed` service follows the same pattern as Basalt: it joins the
Compose default network, publishes no host port, and has no Caddy route. GoModel
reaches it inside the network at `qwen-embed:8080`, so `/v1/embeddings` through
GoModel is the only client path. llama.cpp memory-maps the read-only GGUF, uses
no `--gpu-memory-utilization`-style reservation, and loads one slot at 32768
context, the model's published 32K maximum.

Docling Serve is attached to the Compose default network so `http` and
`https` document sources and model downloads work. It publishes no host port;
Caddy at `/docling/*` is its only LAN entry point. It uses the same GPU as
the active local engine, so conversions and inference contend for memory and
compute.

Compose cannot filter a published port by source CIDR. It can only bind the port
to a host interface (`127.0.0.1`, a LAN IP, or `0.0.0.0`). The private-source
allowlist is therefore enforced by Caddy, not by the Compose port mapping.

## URL paths to configure

Use these exact URLs in clients. Replace `<host>` with the Spark's hostname or
LAN IP.

| What you are configuring | URL to enter | Path notes |
|---|---|---|
| GoModel — standard OpenAI client | `http://<host>/v1` | Caddy rewrites `/v1/*` to `/gomodel/v1/*`. Clients append `/models`, `/chat/completions`, `/responses`, `/audio/transcriptions`, etc. Recommended for OpenAI SDKs. |
| GoModel — OpenAI-compatible client | `http://<host>/gomodel/v1` | Base URL includes `/gomodel/v1`; clients append `/models`, `/chat/completions`, `/responses`, etc. Same routes as above. |
| GoModel — Anthropic-compatible client | `http://<host>/gomodel` | Base URL has no `/v1`; Claude Code appends `/v1/messages`. |
| GoModel — dashboard | `http://<host>/gomodel/admin/dashboard` | Nested under the GoModel prefix. |
| vLLM — via Caddy | `http://<host>/vllm/v1` | `/vllm` is stripped before forwarding to vLLM. |
| Basalt — inference via GoModel | `http://<host>/v1` | Use model ID `qwen3.8-flash-next`. Basalt has no host port; inference is only through GoModel. |
| Basalt — dashboard | `http://<host>/basalt/` | Hardware, speed, slots, experts, and logs. Enter `BASALT_API_KEY` when prompted. Monitoring only; Basalt's model API is not proxied. |
| Basalt health | `http://<host>/basalt/health` | Dashboard health; no key required. |
| Docling — API base | `http://<host>/docling` | Clients append `/v1/convert/source`, `/v1/convert/file`, `/v1/status/poll/{id}`, `/v1/result/{id}`, etc. |
| Docling — playground UI | `http://<host>/docling/ui/` | Browser UI for trying conversions. `/docling` redirects here. |
| Docling — API docs | `http://<host>/docling/docs` | Interactive reference. `/docling/openapi.json` serves the schema. |
| GoModel health | `http://<host>/gomodel/health` | Native GoModel health. `/gomodel/healthz` is an alias. |
| vLLM health | `http://<host>/vllm/health` | Native vLLM health. `/vllm/healthz` is an alias. |
| Docling health | `http://<host>/docling/health` | Liveness. `/docling/healthz` is an alias; `/docling/ready` also waits for the models to load. |
| Caddy health | `http://<host>/caddy/healthz` | Edge liveness, returns `ok`. |

Path rules:

- The root (`/`) has no UI and returns `404`. Use the GoModel dashboard at
  `/gomodel/admin/dashboard` or the Basalt dashboard at `/basalt/`.
- GoModel runs with `BASE_PATH=/gomodel`; its API, dashboard, assets, and health
  are all under `/gomodel/*`. Caddy additionally rewrites the standard surface
  `/v1/*` onto `/gomodel/v1/*`; the admin dashboard and health stay exclusive
  to `/gomodel/*`.
- `/vllm/*` is an operations-only direct path; it bypasses GoModel's keys and
  model allowlists. Client inference must use `/v1` with the shared alias. Set
  `VLLM_API_KEY` if the direct endpoint must be authenticated.
- Basalt has no host port. Caddy exposes only its dashboard, assets, health,
  and key-protected read-only data endpoints under `/basalt/*`; Basalt's
  model API is not proxied, so inference stays on `/v1` through GoModel with
  the unqualified `qwen3.8-flash-next` alias (or the qualified
  `basalt/qwen3.8-flash-next` ID). The bare `/basalt` redirects to `/basalt/`
  so the dashboard's relative asset and API URLs resolve.
- Local embeddings use the same `/v1` surface at `/v1/embeddings` and model ID
  `local_embed/qwen3-embedding-4b`. The `qwen-embed` container publishes no
  host port and has no Caddy route, exactly like Basalt. Use the GoModel master
  key or a managed key scoped to `local_embed/*`; the upstream `EMBED_API_KEY`
  never leaves the Docker host.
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
- Loopback port `8080` (GoModel fallback)
- vLLM port `8000` (currently on all host interfaces until the isolation phase)
- About 18 GB for the vLLM image, 100 GB for the model cache, a few GB for compile caches, and about 9 GB for the Docling Serve CUDA image
- For the default Basalt engine: about 123 GiB for the single `.basalt` pack, plus a multi-GB image and build cache; the model pack is read-only
- For local embeddings: about 2.7 GiB for the Q5_K_M GGUF, roughly 5 GiB resident while Basalt runs, and a multi-GB llama.cpp image/build cache
- Docling GPU conversions need an NVIDIA driver `>= 580` (the CUDA 13 image requirement)
- An OpenCode Go API key (optional if you only use a local engine)
- `curl`; `jq` is optional but used in the examples
- `hf` (Hugging Face CLI) to download the Basalt pack and the embedding GGUF
- A modern browser for the GoModel dashboard and Docling playground UI

The GPU is required only for the bundled vLLM, Basalt, and local embedding
service. GoModel can run cloud-only on a host without a GPU by omitting those
services.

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

### Local model name

| Variable | Required | What to put there |
|---|---|---|
| `LOCAL_MODEL_ALIAS` | No | The one name clients send to GoModel, whichever engine is active. Defaults to `qwen3.8-flash-next`. Both engines serve it and the GoModel redirect uses it. Change it here to rename the local model everywhere; clients do not change when you switch engines. |
| `LOCAL_ENGINE` | No | Which local provider the shared name redirects to: `basalt` (default) or `vllm`. It must match the engine block that is uncommented in `docker-compose.yml`. There is no automatic failover. |

Client-facing model IDs are lowercase with hyphens instead of CamelCase;
version dots are retained (`qwen3.8-flash-next`). Display names and upstream
repository or file names keep their original casing.

### vLLM (optional local engine)

The `vllm` service is commented out in `docker-compose.yml` by default. Plain
`docker compose up -d` starts Basalt, not vLLM. The bundled image is started
with `--served-model-name` set to `LOCAL_MODEL_ALIAS` only, so there is no
vLLM-specific ID to pin. Clients use the shared name through GoModel, which
redirects it to whichever engine `LOCAL_ENGINE` selects.

| Variable | Required | What to put there |
|---|---|---|
| `VLLM_BASE_URL` | Yes, for local | The vLLM OpenAI-compatible endpoint, including `/v1`. The bundled vLLM uses host networking, so use `http://host.docker.internal:8000/v1` on this Spark. For an external vLLM, use `http://<vllm-host-or-ip>:8000/v1`. |
| `VLLM_MODEL` | Yes, for local | Canonical Hugging Face repo path used to download and load the model, currently `nvidia/Qwen3.8-Flash-Next-FP4-Local`. Keep the upstream casing; this is not the API-facing model ID. vLLM serves `LOCAL_MODEL_ALIAS` only. |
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

### Basalt (default local engine)

Plain `docker compose up -d` starts Basalt. The vLLM block is commented out.
Both need most of the GB10's unified memory and must never run together; see
[Switching engines](#switching-engines) for the manual procedure.

The Basalt dashboard is at `http://<host>/basalt/`; enter `BASALT_API_KEY`
when prompted. Caddy exposes only the dashboard and its read-only data
endpoints; Basalt's model API is not proxied, so inference still goes through
GoModel at `/v1`.

| Variable | Required | What to put there |
|---|---|---|
| `BASALT_IMAGE` | No | Local image tag. Defaults to `localme/basalt:3bb4f956`; build it with `docker compose build basalt`. |
| `BASALT_CUDA_TAG` | No | CUDA base image tag for the multi-stage build. Defaults to `13.0.3`, matching the host toolkit. |
| `BASALT_BUILD_REPO` / `BASALT_BUILD_COMMIT` | No | Fork URL and full commit SHA. Defaults pin `dingzhao100/basalt-arm-sm121-dgxspark` at `3bb4f956ae0752f4d0c460d922ce24baa9fc018e`. |
| `BASALT_BUILD_JOBS` | No | Compile jobs for the image build. Defaults to `4`, which is safe while a local engine is resident; raise it only after stopping the active engine. |
| `BASALT_MODEL_HOST_DIR` | No | Host directory containing the `.basalt` pack. Defaults to `$HOME/models/basalt`; mounted read-only at `/models`. |
| `BASALT_MODEL_FILE` | No | File name inside that directory. Defaults to `Qwen3.8-FN-NVFP4-DQ6_K.basalt`. |
| `BASALT_MAX_CONTEXT` | No | Context per slot. Defaults to `262144`; every slot gets the full context. |
| `BASALT_PARALLEL` | No | Concurrent request slots, 2..8. Defaults to `2` and the entrypoint refuses 1. |
| `BASALT_KV` | No | `int8` (default) or `q4_0` (fallback). `k8v4` and `nvfp4` are not valid with this pin. |
| `BASALT_API_KEY` | Yes for the Basalt provider | Credential shared by GoModel and the Basalt dashboard. Generate one with `openssl rand -hex 32`. Blank makes GoModel skip the provider declaration and leaves the dashboard's data endpoints unauthenticated; the service still has no host port. |
| `BASALT_BASE_URL` | No | GoModel-to-Basalt endpoint. Defaults to `http://basalt:8080/v1`. Keep the `/v1` suffix. |
| `BASALT_UMA_CAP_GIB` | No | Optional cap on the fork's MemAvailable sizing. Leave unset to use all available unified memory. Never set `BASALT_UMA_CF=0`; the entrypoint refuses it. |

### Local embeddings (Qwen3-Embedding-4B)

The always-on `qwen-embed` service runs llama.cpp against the official
`Qwen/Qwen3-Embedding-4B-GGUF` Q5_K_M file. It is additive to the active
generation engine, has no host port, and is reachable inside the Compose
network at `qwen-embed:8080`, the same pattern as Basalt. The client-facing
endpoint is the standard `http://<host>/v1/embeddings`; no Caddy change is
needed.
`EMBED_API_KEY` is mandatory and authenticates GoModel to the embedding
service.

| Variable | Required | What to put there |
|---|---|---|
| `EMBED_IMAGE` | No | Local image tag. Defaults to `localme/embed:1579b025`; build it with `docker compose build qwen-embed`. |
| `EMBED_CUDA_TAG` / `EMBED_BUILD_REPO` / `EMBED_BUILD_COMMIT` / `EMBED_CUDA_ARCH` | No | llama.cpp build inputs. Defaults pin upstream commit `1579b02545274244eb159d204218d8dfab37baf0` (release `v1.1.1`) on CUDA `13.0.3` for `sm_121`. |
| `EMBED_BUILD_JOBS` | No | Compile jobs. Defaults to `4`, safe beside resident Basalt; raise it only after stopping the active engine. |
| `EMBED_MODEL_HOST_DIR` | No | Host directory containing the GGUF. Defaults to `$HOME/models/embedding`; mounted read-only at `/models`. |
| `EMBED_MODEL_FILE` | No | GGUF file name. Defaults to `Qwen3-Embedding-4B-Q5_K_M.gguf`. Q4_K_M is the lower-memory fallback; Q8_0 is the higher-quality option. |
| `EMBED_MODEL_ALIAS` | No | Served model ID, both at llama.cpp and through GoModel (`local_embed/<id>`). Defaults to `qwen3-embedding-4b`. |
| `EMBED_API_KEY` | Yes | Internal credential shared by GoModel and qwen-embed. Generate one with `openssl rand -hex 32`; the service has no host port. |
| `EMBED_BASE_URL` | No | GoModel-to-embedding endpoint. Defaults to `http://qwen-embed:8080/v1`; keep the `/v1` suffix. |
| `EMBED_CONTEXT` / `EMBED_UBATCH` | No | Server context defaults to `32768`, the model's published 32K maximum; physical batch defaults to `8192`. The provider's `context_window` in `config/gomodel/config.yaml` must match `EMBED_CONTEXT`. |
| `EMBED_PARALLEL` | No | Request slots. Fixed at `1` by the entrypoint to keep KV/compute memory minimal. |
| `EMBED_GPU_LAYERS` | No | Layers to offload, default `99` (all). Set `0` only for the CPU-only fallback. |
| `EMBED_POOLING` | No | Pooling mode, default `last`, which Qwen3-Embedding requires. |

The Q5_K_M file is about 2.69 GiB. With mmap loading, one 32k slot, and the
CUDA compute buffers, expect roughly **7.5–8 GiB resident**. That still leaves
headroom beside Basalt. llama.cpp does not reserve a fixed GPU percentage and
does not `mlock` the file. The trade-off is that the model is resident after
startup; it is not lazily loaded or unloaded on idle.

On a cold boot, start Basalt first and wait for its health before starting the
rest. Basalt sizes its expert cache from `MemAvailable`; letting it make that
plan before qwen-embed takes its ~5 GiB avoids a reduced initial expert-cache
plan. Once Basalt is healthy, qwen-embed can start and both stay resident
within the current headroom:

```bash
docker compose up -d basalt
docker compose up -d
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

### Docling Serve

| Variable | Required | What to put there |
|---|---|---|
| `DOCLING_IMAGE` | No | Container image. Defaults to `ghcr.io/docling-project/docling-serve-cu13:main`. CUDA builds have no release tags upstream, so `:main` floats; pin a digest for reproducibility. Use `ghcr.io/docling-project/docling-serve-cpu:v1.41.0` to run without a GPU. |
| `DOCLING_DEVICE` | No | `cuda`, `cpu`, or `cuda:<n>`. Defaults to `cuda`; set `cpu` when using the CPU image. |
| `DOCLING_API_KEY` | No | Optional shared secret. When set, every request must send `X-Api-Key`. Blank means no auth. |
| `DOCLING_NUM_WORKERS` | No | Local-engine worker threads. Defaults to `2`; lower to `1` if conversions contend with the active local engine or hit out-of-memory errors. |
| `DOCLING_LOAD_MODELS_AT_BOOT` | No | `true` warms the models at start instead of on the first conversion. Defaults to `false` so restarts stay fast. |
| `DOCLING_MAX_SYNC_WAIT` | No | Seconds a synchronous endpoint waits before returning `504`. Defaults to `300`. |
| `DOCLING_MAX_DOCUMENT_TIMEOUT` | No | Hard per-document cap in seconds; a conversion past it fails rather than pinning a worker. Defaults to `600`. |

Docling Serve needs no model download: the layout, table, and OCR weights are
baked into the image at `/opt/app-root/src/.cache/docling/models`. Optional
extra presets (for example the VLM pipeline) download on first use, which is why
the service joins the default network.

Runtime config files that are bind-mounted into containers live under
`config/<compose-service>/`: `config/caddy/Caddyfile` and
`config/gomodel/config.yaml` (the local generation and embedding model lists,
the local-model redirect, and the audio/embedding request-logging policies;
environment variables still win).

### Where to put the values

- **Upstream, gateway, and edge settings:** `.env` in this repository.
- **After editing `.env`:** recreate the affected container so it receives the new environment:

  ```bash
  docker compose up -d --force-recreate gomodel caddy
  ```

- **vLLM service settings:** changes to `VLLM_IMAGE`, `VLLM_MODEL`, `VLLM_HF_CACHE`, or `VLLM_API_KEY` require the `vllm` block to be uncommented. Then `docker compose up -d --force-recreate vllm gomodel`. This reloads the model and refreshes the served name.
- **Managed client keys and usage:** the GoModel dashboard at
  `/gomodel/admin/dashboard`. These are stored in the `gomodel_data` volume,
  not in `.env`.
- **HF token:** keep `HF_TOKEN` out of `.env`, because `gomodel` receives every variable from that file. Export it only for the downloader command.
- **`config.yaml`, the one exception:** `config/gomodel/config.yaml` declares both local generation models with their `chat` modes, the local embedding provider with its `embedding` mode, the single-target local redirect, and the audio/embedding request-logging policies. Everything else stays env-first; environment variables win over that file, except that the file's `models` metadata is what gives the local models a dashboard category.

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

3. Confirm the shared local model name and Basalt values in `.env`:

   ```dotenv
   LOCAL_MODEL_ALIAS=qwen3.8-flash-next
   BASALT_IMAGE=localme/basalt:3bb4f956
   BASALT_API_KEY=...
   EMBED_IMAGE=localme/embed:1579b025
   EMBED_API_KEY=...
   ```

   `LOCAL_MODEL_ALIAS` is the only generation model name clients send; both
   engines serve it. Generate `BASALT_API_KEY` and `EMBED_API_KEY` with
   `openssl rand -hex 32`. A blank `BASALT_API_KEY` makes GoModel skip the
   Basalt provider entirely; a blank `EMBED_API_KEY` prevents `qwen-embed`
   from starting.

4. Download the Basalt pack and embedding GGUF (skip either if present):

   ```bash
   mkdir -p "$HOME/models/basalt" "$HOME/models/embedding"
   hf download jesdga/Qwen3.8-Flash-Next-Basalt \
     Qwen3.8-FN-NVFP4-DQ6_K.basalt --local-dir "$HOME/models/basalt"
   hf download Qwen/Qwen3-Embedding-4B-GGUF \
     Qwen3-Embedding-4B-Q5_K_M.gguf --local-dir "$HOME/models/embedding"
   ```

   The Basalt pack is about 123 GiB; the embedding GGUF is about 2.7 GiB.
   Compose mounts both read-only at `/models`. Set
   `BASALT_MODEL_HOST_DIR` or `EMBED_MODEL_HOST_DIR` if you keep them
   elsewhere.

5. Build the local images:

   ```bash
   docker compose build basalt qwen-embed
   ```

   The builds need no GPU and no model file. The first build is the slow part;
   later builds reuse the layer cache.

6. Start Basalt first, then the rest after it is healthy:

   ```bash
   docker compose up -d basalt
   docker compose logs -f basalt
   # Ctrl-C the log once Basalt reports loaded, then:
   docker compose up -d
   docker compose ps
   ```

   Basalt sizes its expert cache from `MemAvailable`, so it gets first claim on
   memory before qwen-embed starts. Expected: `basalt`, `qwen-embed`,
   `gomodel`, `docling-serve`, and `caddy` are `Up`. Basalt's health check
   requires `status=ok` **and** `loaded=true`; a warm load is about 20 seconds,
   a cold load can take minutes. vLLM is not started.

7. Verify the gateway and document converter through Caddy:

    ```bash
    curl -fsS http://127.0.0.1/caddy/healthz
    curl -fsS http://127.0.0.1/gomodel/health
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
    `opencode_embed/qwen3-embedding-8b`, `local_embed/qwen3-embedding-4b`,
    `basalt/qwen3.8-flash-next`, `vllm/qwen3.8-flash-next`, and the virtual
    alias `qwen3.8-flash-next`. The vLLM entry stays listed while vLLM is
    stopped. See
    [Model selection](#model-selection-and-allowlists) to change the list.

8. Send a chat request with the shared name:

    ```bash
    set -a; . ./.env; set +a
    curl -fsS http://127.0.0.1/v1/chat/completions \
      -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
      -H "Content-Type: application/json" \
      -d '{
        "model": "qwen3.8-flash-next",
        "messages": [{"role": "user", "content": "Reply with exactly: ok"}],
        "max_tokens": 512
      }' | jq
    ```

    With Basalt healthy this is served by Basalt. If Basalt is stopped, the
    request fails with a provider error; there is no automatic failover. To
    use vLLM, follow the switch procedure below.

    Local embeddings are independent of the active generation engine:

    ```bash
    set -a; . ./.env; set +a
    curl -fsS http://127.0.0.1/v1/embeddings \
      -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
      -H "Content-Type: application/json" \
      -d '{"model":"local_embed/qwen3-embedding-4b","input":"hello"}' \
      | jq '.data[0].embedding | length'
    ```

    Expected: `2560`. See [Embeddings](#embeddings) for dimensions and query
    instructions.

9. Open the dashboard:

    ```text
    http://<spark-host>/gomodel/admin/dashboard
    ```

    Sign in with `GOMODEL_MASTER_KEY`. Create managed keys for other clients
    there.

10. Optional: run vLLM instead. Download its model first; this works while
    the vLLM service block is still commented out:

    ```bash
    mkdir -p ~/.cache/{vllm,flashinfer,b12x} ~/.triton ~/.tilelang
    docker compose --profile setup run --rm vllm-download
    ```

    The download is about 96 GB; if the model is already cached, this is a
    quick verification and ownership repair. Export `HF_TOKEN` on the download
    command only if the model is gated. Then follow
    [Switching engines](#switching-engines) to uncomment the `vllm` block, comment
    out `basalt`, and set `LOCAL_ENGINE=vllm`.

## Bundled vLLM service

The `vllm` service is optional and ships as a commented block in
`docker-compose.yml`. Uncomment it and comment out `basalt` when you want vLLM
instead; see [Switching engines](#switching-engines). It runs the same stack as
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
qwen3.8-flash-next
```

The service is started with only the shared name, so clients cannot pin a
vLLM-specific ID. GoModel redirects that name to whichever engine
`LOCAL_ENGINE` selects. The model is loaded once; GoModel reaches vLLM at
`http://host.docker.internal:8000/v1`.

GoModel's vLLM allowlist lives in `config/gomodel/config.yaml`, so the model
stays in the catalog while the engine is stopped. The switch recreates GoModel
with the new `LOCAL_ENGINE`; no other client change is needed.

### Using an external vLLM instead

The bundled image is the default for the optional service. To use a vLLM running elsewhere:

1. Do not start the bundled service. Start only the gateway and edge:
   `docker compose up -d gomodel caddy`.
2. Set `VLLM_BASE_URL` to the external endpoint, for example
   `http://<vllm-host-or-ip>:8000/v1`, and `CADDY_VLLM_UPSTREAM` to
   `<vllm-host-or-ip>:8000`.
3. Make the external server serve the shared `LOCAL_MODEL_ALIAS`
   (`qwen3.8-flash-next` by default). Pass that name to
   `--served-model-name`; clients still use it through GoModel.
4. Make sure the external vLLM listens on `0.0.0.0` (not only `127.0.0.1`) and
   that its firewall allows the connection from the Spark.
5. Set `VLLM_API_KEY` to the same value as the external server if it uses
   `--api-key`.
6. Ensure only one process owns port `8000` on the Spark.

## Basalt engine (default)

Basalt is the default local engine for the shared `qwen3.8-flash-next` model.
Plain `docker compose up -d` starts it; the vLLM block is commented out.
Basalt and vLLM both need most of the GB10's unified memory and must never run
together. Basalt has no host port; GoModel is its only client entry point.

### Why this pin

The image builds `dingzhao100/basalt-arm-sm121-dgxspark` at the full commit
`3bb4f956ae0752f4d0c460d922ce24baa9fc018e`, a short fork branch based on
upstream `63cb68a` (just after v0.4.1). That fork adds:

- Arm64 NEON CPU kernels and compute capability `sm_121` for the GB10.
- The Linux UMA fix that sizes the expert cache from `MemAvailable` instead of
  the misleading `cudaMemGetInfo` reading on integrated Blackwell.
- The `--parallel`, `--slot-full-context`, and `--kv int8|q4_0` behavior this
  runbook depends on.

The image builds only the `qwen4exp` model for `sm_121` on CUDA 13.0.3. The
Dockerfile fetches the commit by SHA and fails the build if `HEAD` does not
match, so a moved branch cannot silently change the engine.

### Build the image

Set the internal credential first; without it GoModel skips the Basalt
provider even after the engine starts:

```bash
printf '\nBASALT_API_KEY=%s\n' "$(openssl rand -hex 32)" >> .env
chmod 600 .env
```

Then build. The build needs no GPU and no model file; it clones the fork,
compiles the engine, and installs the Python server's venv:

```bash
docker compose build basalt
```

The first build is the slow part; later builds reuse the layer cache. Pin the
digest or tag you deploy in `BASALT_IMAGE`. The build accepts
`BASALT_CUDA_TAG`, `BASALT_BUILD_REPO`, `BASALT_BUILD_COMMIT`, and
`BASALT_BUILD_JOBS`, but the defaults are the reviewed pin. The default
`BASALT_BUILD_JOBS=4` is deliberate: nvcc processes are memory-hungry and the
host has only about 12-15 GiB free with a local engine up. Raise it only after stopping the active engine.

### Download the model pack

The pack is `Qwen3.8-FN-NVFP4-DQ6_K.basalt`, `131,681,979,197` bytes
(~122.6 GiB), in `.basalt` format v2. Download only that one file, not the
rest of the repository (about 1.2 TiB of current packs, 2.57 TB including
history):

```bash
mkdir -p "$HOME/models/basalt"
hf download jesdga/Qwen3.8-Flash-Next-Basalt \
  Qwen3.8-FN-NVFP4-DQ6_K.basalt \
  --local-dir "$HOME/models/basalt"
```

If you keep models elsewhere, set `BASALT_MODEL_HOST_DIR` in `.env` to that
absolute path. The Compose file mounts it read-only at `/models`; the pack is
never copied into a writable volume.

### Switching engines

Basalt is active by default. Switching is manual because both engines need most
of the GB10's unified memory and must never run together. The `vllm` service is
kept in a commented block in `docker-compose.yml`; the `basalt` service is
active. The block is marked with a banner and every line starts with `# `.

To switch from Basalt to vLLM:

1. Stop the stack and remove the old engine container:

   ```bash
   docker compose down --remove-orphans
   ```

   Wait a few seconds for unified memory to be released. `free -h` should show
   roughly 95 GiB of `MemAvailable` before vLLM starts.

   The embedding service normally uses the GPU, and vLLM's
   `--gpu-memory-utilization 0.8` may leave no room for it. If you need
   embeddings while vLLM is active, set `EMBED_GPU_LAYERS=0` in `.env` first
   (CPU-only). If you do not need them, omit `qwen-embed` from the start
   command. Do not run both qwen-embed and vLLM in GPU mode on this host. When
   switching back to Basalt, restore `EMBED_GPU_LAYERS=99` and recreate
   qwen-embed.

2. In `docker-compose.yml`, comment out the whole `basalt:` service and
   uncomment the whole `vllm:` block (remove the leading `# ` from each line).

3. In `.env`, set `LOCAL_ENGINE=vllm`.

4. Start the stack and wait for health:

   ```bash
   docker compose up -d --wait --wait-timeout 3600
   ```

5. Confirm only vLLM is running:

   ```bash
   docker compose ps
   docker ps --filter name=localme-basalt
   ```

To switch back to Basalt, set `LOCAL_ENGINE=basalt`, comment out the `vllm`
block, uncomment `basalt`, and repeat steps 1 and 4 with
`--wait-timeout 1800`.

There is no automatic failover. If the active engine is stopped, requests to
`qwen3.8-flash-next` fail with the provider error; start the engine or switch
back. GoModel is recreated by `docker compose up -d` when `LOCAL_ENGINE`
changes, so no separate restart is needed.

Before starting either engine, confirm the other container is gone:

```bash
docker ps --filter name=localme-vllm
docker ps --filter name=localme-basalt
free -h
```

### Verify the load

Watch the first boot:

```bash
docker compose logs -f basalt
```

The expected load lines on the GB10 are:

```text
loaded   68.4GiB ...
experts live in VRAM 63.3 GiB (100%) ... file (SSD) 0.0 GiB (0%)
```

All 24,576 experts must be resident: `100%` in VRAM and `0.0 GiB (0%)` from
the SSD. If experts are on the SSD, the UMA sizing is wrong or memory was not
released; see the troubleshooting table below.

Health and routing:

```bash
docker inspect --format '{{.State.Health.Status}}' localme-basalt

docker exec localme-basalt python3 -c \
  "import json, urllib.request; print(json.load(urllib.request.urlopen('http://127.0.0.1:8080/health')))"

set -a; . ./.env; set +a
curl -fsS -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  http://127.0.0.1/gomodel/v1/models | jq -r '.data[].id' \
  | grep -E '^(basalt/|vllm/|qwen3\.8-flash-next$)'
```

Expected: health is `healthy`; the JSON says `"status": "ok"` and
`"loaded": true`; the model list contains `basalt/qwen3.8-flash-next`,
`vllm/qwen3.8-flash-next`, and the unqualified `qwen3.8-flash-next` virtual
model.

Chat and tool calls go through the normal GoModel surface:

```bash
set -a; . ./.env; set +a
curl -fsS http://127.0.0.1/v1/chat/completions \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "qwen3.8-flash-next",
    "messages": [{"role": "user", "content": "Reply with exactly: ok"}],
    "max_tokens": 512
  }' | jq
```

Give the model room to think: it is a reasoning model and emits
`reasoning_content` before `content`. With a 16-token budget the answer is
spent on reasoning and `content` comes back empty with
`finish_reason: "length"`.

The Anthropic-compatible route uses the same alias; no Basalt-specific client
configuration is needed:

```bash
curl -fsS http://127.0.0.1/gomodel/v1/messages \
  -H "x-api-key: $GOMODEL_MASTER_KEY" \
  -H "anthropic-version: 2023-06-01" \
  -H "content-type: application/json" \
  -d '{
    "model": "qwen3.8-flash-next",
    "max_tokens": 64,
    "messages": [{"role": "user", "content": "Say hi"}]
  }' | jq
```

GoModel does not retry either local engine at the provider layer
(`max_retries: 0`) and runs both with the circuit breaker disabled. The
single-target redirect sends every request to `LOCAL_ENGINE`; a stopped engine
returns a fast failure instead of trying the other one. Keeping the breaker off
also prevents a breaker left open by the engine you just stopped from blocking
the engine you just started. The virtual-model timeout is 1,800 seconds with a
600-second response-header timeout, so long tool-calling agent requests are not
cut short by the gateway's default.

### Context, parallelism, KV, and speculation

The Compose service pins the intended serving shape:

| Setting | Default | Why |
|---|---|---|
| `--max-context` | `262144` | Matches the model's usable long-context window. |
| `--slot-full-context` | on | Each of the two slots gets the whole context, not half. |
| `--parallel` | `2` | Two real slots for agent streams. The entrypoint refuses 1; the fork reports intermittent tool-call `400`s at 4. |
| `--kv` | `int8` | Lossless-enough default at this context. `q4_0` is the only fallback. |
| Speculation | engine default | The pack's MTP drafter stays on with lossless 1-8 token verification. No lossy flags are set. |

Do **not** add `--relaxed-drafting`, `--route-prior`, or `--route-tail-skip` to
the default command: they trade accuracy for speed. `BASALT_KV=k8v4` is also
excluded because this fork lacks shared-window attention across parallel slots,
and `nvfp4` does not exist in this pin. Use `q4_0` only when two full int8 slots
would squeeze the expert cache.

At `--parallel 2 --slot-full-context --max-context 262144`, two int8 slots hold
524,288 cells. If both fill, KV growth takes memory from the expert cache; the
engine may start moving experts to the SSD. In that case, stop the stack, set
`BASALT_KV=q4_0`, and switch back to Basalt. Do not lower `--parallel` below 2.

### Memory behavior and fallback

Basalt's start log should show `loaded 68.4GiB` and `experts live in VRAM
63.3 GiB (100%)`. The engine sizes the cache from the host's `MemAvailable`
because the fork's UMA patch is active (`BASALT_UMA_CF=1`). The entrypoint
refuses `BASALT_UMA_CF=0`; never work around it.

Before starting Basalt, check for at least 75 GiB of `MemAvailable` (95 GiB
before vLLM). If the floor is not reached:

- Confirm vLLM stopped: `docker ps --filter name=localme-vllm`.
- Check `docker stats --no-stream` for Docling or another GPU workload.
- Check `nvidia-smi` and `free -h`.
- Do not start Basalt while vLLM is still resident.

Docling Serve shares the GPU. It is lazy by default
(`DOCLING_LOAD_MODELS_AT_BOOT=false`), so an idle Docling should not block the
switch; a conversion running during the switch can. Let it finish, or lower
`DOCLING_NUM_WORKERS` to `1`.

### Basalt troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `basalt-entrypoint: model is not readable: /models/...` | Wrong `BASALT_MODEL_HOST_DIR` or file name | Put the pack at `$HOME/models/basalt/Qwen3.8-FN-NVFP4-DQ6_K.basalt`, or set both variables; the mount is read-only. |
| `BASALT_PARALLEL must be between 2 and 8` | Set to 1 or above 8 | Use `2` (the default and minimum) or another value in 2..8. |
| `BASALT_KV must be int8 or q4_0` | `k8v4` or `nvfp4` was requested | Use `int8`; only fall back to `q4_0` if two full slots squeeze the expert cache. |
| `BASALT_UMA_CF must be 1` | `BASALT_UMA_CF=0` was set | Remove it. The MemAvailable patch is required on the GB10. |
| Health stays `starting` for a long time | The model is still loading, or the container is restarting | Follow `docker compose logs -f basalt`; a cold load is slower than a warm one. |
| `experts live in VRAM` is below 100% or `file (SSD)` is nonzero | Not enough free UMA, or the UMA patch is off | Stop vLLM/other GPU work, verify `MemAvailable >= 75 GiB`, keep `BASALT_UMA_CF=1`, and restart Basalt. |
| `400` on a tool call | The fork's intermittent tool-call issue, more likely at 4 slots | Keep `BASALT_PARALLEL=2`. GoModel does not retry `400`; retrying a malformed call would not help. |
| Calls to `qwen3.8-flash-next` fail with an upstream error, but the model is listed | The active engine is stopped, still loading, or unreachable | Wait for health and retry. There is no automatic failover; start the intended engine or follow [Switching engines](#switching-engines). |
| `/gomodel/v1/models` has no `basalt/...` or `qwen3.8-flash-next` | `BASALT_API_KEY` is blank, so GoModel skipped the provider declaration at startup | Set `BASALT_API_KEY` in `.env`, then `docker compose up -d --force-recreate gomodel`. |
| Both `localme-vllm` and `localme-basalt` are running | An engine block was uncommented and started before the other was stopped | Run `docker compose down --remove-orphans`, keep only one engine block uncommented, set `LOCAL_ENGINE` to match, then `docker compose up -d --wait`. |
| Engine start times out or runs out of memory | Another process still holds UMA, or the old engine was not fully stopped | Check `docker stats`, `nvidia-smi`, and `free -h`; wait for `MemAvailable` to reach 75 GiB (Basalt) or 95 GiB (vLLM) before starting. |

### Future migration to upstream v0.7.3+

Do not migrate yet. Upstream `v0.7.3`
(`fc721dec25adfb0ea7fb1dcbc2bd05c6508599af`) adds native Arm64/sm_121 work and
`--kv nvfp4`, but it removes `--parallel` and `--slot-full-context` in favor of
`--max-running` and `--no-kv-pool`. Open issues
[#2454](https://github.com/jesdga95/basalt/issues/2454) and
[#2344](https://github.com/jesdga95/basalt/issues/2344) describe 0.7.3
regressions under batch load and a large expert-tier OOM, and its MemAvailable
UMA sizing on the GB10 is not confirmed. The `.basalt` pack is format v2 and
remains compatible with 0.2.0+, so the model file itself does not need
reconversion. Re-evaluate only after those issues close and the replacement
flags are tested on the GB10.

## Local embeddings

The `qwen-embed` service runs llama.cpp's `llama-server` against the official
`Qwen/Qwen3-Embedding-4B-GGUF` model. It is always on, adds local embeddings
without replacing the cloud `opencode_embed` model, and has no host port. The
only client path is GoModel's standard `/v1/embeddings` route.

### Why llama.cpp and Q5_K_M

llama.cpp is the best fit for the GB10's unified memory because it does not
reserve a fixed GPU percentage. It maps the GGUF with `--load-mode mmap`, uses
one slot, and allocates only the KV cache and compute buffers it needs. Unlike
vLLM, it does not preallocate `--gpu-memory-utilization` away from Basalt, and
unlike a PyTorch/TEI server it does not need BF16 weights or a Python runtime.

The official GGUF sizes are:

| Quant | File size | Approx. resident with 32k context | Use |
|---|---:|---:|---|
| Q4_K_M | 2.33 GiB | ~7.2–7.7 GiB | Absolute-minimum fallback |
| **Q5_K_M** | **2.69 GiB** | **~7.5–8.0 GiB** | **Default: best size/quality balance** |
| Q6_K | 3.08 GiB | ~7.9–8.4 GiB | Small quality step |
| Q8_0 | 3.99 GiB | ~8.8–9.3 GiB | Best quality if memory is not tight |

The served model is `qwen3-embedding-4b` with 2560 output dimensions. The
server context defaults to 32768, the model's published 32K maximum. The
physical batch remains 8192; raising `EMBED_UBATCH` increases compute memory
without increasing the usable sequence length. Changing `EMBED_CONTEXT` also
requires updating the provider's `context_window` in
`config/gomodel/config.yaml`.

### Query and passage formatting

Qwen3-Embedding is instruction-aware, but the prefix is applied by the client.
Neither llama.cpp nor GoModel adds one automatically.

- **Queries:** prepend a task instruction in the model's documented format:

  ```text
  Instruct: Given a web search query, retrieve relevant passages that answer the query
  Query: What is the capital of China?
  ```

- **Passages/documents:** send the text as-is. Do not add `Instruct:` or
  `Query:` to documents.
- **Symmetric tasks** such as clustering or classification: use no instruction,
  or a task-specific one. Do not use the retrieval query prefix.

For example, one batch can contain a formatted query and an unformatted
passage:

```bash
curl -fsS http://127.0.0.1/v1/embeddings \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "local_embed/qwen3-embedding-4b",
    "input": [
      "Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery: What is the capital of China?",
      "The capital of China is Beijing."
    ]
  }'
```

### AnythingLLM

In AnythingLLM's **Generic OpenAI** embedding provider:

| Field | Qwen3-Embedding-4B |
|---|---|
| Passage prefix | Leave blank. Passages are embedded as-is. |
| Query prefix | Leave blank in the UI. The field is single-line, but Qwen's instruction format needs a newline before `Query:`. |

The `passage: ` and `query: ` examples in AnythingLLM's tooltips are for
other model families; do not use them here. Leaving both blank is valid and
still works, with the small retrieval-quality change Qwen documents when the
query instruction is omitted.

If your deployment sets
`GENERIC_OPEN_AI_EMBEDDING_QUERY_PREFIX` through the container environment, the
exact value is:

```text
Instruct: Given a web search query, retrieve relevant passages that answer the query
Query:
```

AnythingLLM prepends the value exactly, including the final colon. Do not set a
passage prefix.

### Download and build

```bash
mkdir -p "$HOME/models/embedding"
hf download Qwen/Qwen3-Embedding-4B-GGUF \
  Qwen3-Embedding-4B-Q5_K_M.gguf --local-dir "$HOME/models/embedding"

docker compose build qwen-embed
```

The image pins upstream llama.cpp release `v1.1.1` at commit
`1579b02545274244eb159d204218d8dfab37baf0`, builds only `llama-server` for
`sm_121` on CUDA `13.0.3`, and verifies the fetched commit. The GGUF is mounted
read-only at `/models`; it is never copied into the image or a named volume.
Set `EMBED_MODEL_HOST_DIR` in `.env` if the file lives elsewhere.

### Runtime shape

The entrypoint launches:

```text
llama-server -m /models/$EMBED_MODEL_FILE \
  --host 0.0.0.0 --port 8080 \
  --alias qwen3-embedding-4b \
  --embedding --pooling last \
  -c 32768 -ub 8192 -np 1 -ngl 99 \
  --load-mode mmap --no-warmup --no-webui \
  --api-key $EMBED_API_KEY
```

`--pooling last` is required by Qwen3-Embedding. `-np 1` keeps KV minimal.
`--no-warmup` avoids an extra startup allocation. The service publishes no
host port and has no Caddy route, just like Basalt. GoModel and qwen-embed
share `EMBED_API_KEY`.

### Verify

```bash
set -a; . ./.env; set +a
curl -fsS http://127.0.0.1/v1/embeddings \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"local_embed/qwen3-embedding-4b","input":"hello"}' \
  | jq '.data[0].embedding | length'       # 2560
```

Confirm the service is not exposed directly:

```bash
docker port localme-qwen-embed             # no output
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/qwen-embed   # 404
```

Check the resident footprint and the effect on Basalt:

```bash
docker stats --no-stream localme-qwen-embed localme-basalt
free -h
```

### Dimensions and retrieval instructions

llama.cpp returns the model's full 2560 dimensions and does not implement
OpenAI's `dimensions` truncation. If a vector store needs a smaller Matryoshka
dimension (for example 1024), truncate the returned vector and renormalize
client-side. Do not expect GoModel to do it.

For retrieval, Qwen3-Embedding performs best when queries use
`Instruct: <task>\nQuery: <text>`; documents should be embedded raw. GoModel
passes the text through unchanged, so the caller owns that formatting.

### vLLM and CPU fallback

The current vLLM block requests `--gpu-memory-utilization 0.8`, which can leave
too little unified memory for qwen-embed. When deliberately switching to vLLM,
either omit `qwen-embed` from the start command, run the embedding server
CPU-only by setting `EMBED_GPU_LAYERS=0`, or lower vLLM's utilization. Basalt
remains the default and has enough headroom for qwen-embed.

There is no idle-zero mode: llama.cpp loads the model at startup and stays
resident. That is intentional. The footprint is small next to Basalt, and cold
starts would add latency to every indexing job.

## Docling Serve

The `docling-serve` service runs [Docling Serve](https://github.com/docling-project/docling-serve)
on the GPU. It converts PDFs, Office documents, HTML, and images into Markdown,
HTML, JSON, or `DoclingDocument`, and is exposed through Caddy at
`http://<host>/docling/*`, including a playground UI at `/docling/ui/`.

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

Conversions are slower but correct. Raise `DOCLING_MAX_SYNC_WAIT` if large
documents start timing out.

## Reverse-proxy behavior

Caddy is the LAN entry point on port `80`:

- **Root:** `/` has no UI and returns `404`.
- **Standard OpenAI surface:** `/v1/*` is rewritten to `/gomodel/v1/*` and proxied to GoModel, so stock OpenAI clients use `http://<host>/v1`. The dashboard stays exclusive to `/gomodel/*`.
- **GoModel:** `/gomodel/*` for the API, health, assets, and dashboard.
- **vLLM:** `/vllm/*`; Caddy strips `/vllm` before forwarding.
- **Docling Serve:** `/docling/*`; Caddy strips `/docling` before forwarding.
  The bare `/docling` redirects to `/docling/ui/`.

GoModel remains the inference reverse proxy:

- **OpenAI-compatible routes:** `/gomodel/v1/models`,
  `/gomodel/v1/chat/completions`, `/gomodel/v1/responses`,
  `/gomodel/v1/embeddings`, `/gomodel/v1/audio/transcriptions`, and related
  `/gomodel/v1/*` routes (also reachable as `/v1/*` via the Caddy rewrite).
- **Anthropic-compatible route:** `/gomodel/v1/messages`.
- **Provider selection:** the model ID prefix selects the upstream (`opencode_go/...`, `opencode_embed/...`, `local_embed/...`, `basalt/...`, or `vllm/...`); the unqualified `qwen3.8-flash-next` uses the single-target redirect selected by `LOCAL_ENGINE`.
- **Authentication:** `Authorization: Bearer <master-or-managed-key>` or `x-api-key: <master-or-managed-key>`.
- **Persistence:** SQLite at `/app/data/gomodel.db` inside the `gomodel_data` named volume.
- **Config file:** `config/gomodel/config.yaml` (mounted at `/app/config/config.yaml`) declares the local generation and embedding model lists, the single-target local redirect, and pins `logging.log_audio_bodies: false` plus `logging.log_embedding_bodies: false`; environment variables still take precedence over it.

Caddy accepts only configured LAN, loopback, and Docker bridge sources. A
request from any other source is aborted without a response body. This is
enforced with `remote_ip` plus an `abort` handler ordered before the route
handlers.

**vLLM direct access remains on `0.0.0.0:8000`** until the optional isolation
phase. GoModel and Caddy use `host.docker.internal:8000`; LAN clients should use
`/vllm/*`. If you do not need direct access, bind vLLM to the Docker bridge and
update `CADDY_VLLM_UPSTREAM` in a later maintenance window.

Port `443` is not enabled yet. A later phase will add HTTPS with Caddy's
internal CA and hostname certificates; a bare `:443` listener cannot issue a
certificate.

## Model selection and allowlists

You choose the catalog. The stack does not auto-populate it.

The provider allowlists live in `config/gomodel/config.yaml`:

- `opencode_go` lists the 11 cloud chat models. Each entry carries the Go
  catalog display name, context limits, and USD per-million-token prices, so
  the dashboard and usage accounting match the subscription.
- `opencode_embed` exposes `qwen3-embedding-8b` through the Go embedding
  endpoint. The native `opencode_go` provider does not implement embeddings,
  so this is a separate OpenAI-compatible provider using the same key.
- `local_embed` exposes the local Qwen3-Embedding-4B service through the same
  Go embedding endpoint. It is an OpenAI-compatible provider pointed at
  `qwen-embed` on the Compose network, with model ID
  `local_embed/qwen3-embedding-4b`.
- `vllm` lists the shared `LOCAL_MODEL_ALIAS` with its `chat` mode; it expands
  from `LOCAL_MODEL_ALIAS`. `VLLM_MODEL` remains the canonical Hugging Face
  load path. There is no vLLM-specific catalog entry to pin.
- `basalt` lists the default Basalt model and its `chat` mode; it expands from
  `BASALT_MODEL_ALIAS`, which itself defaults to `LOCAL_MODEL_ALIAS`.
- The top-level `virtual_models` entry maps the exact unqualified
  `qwen3.8-flash-next` alias to a single `target` selected by `LOCAL_ENGINE`:
  `basalt/qwen3.8-flash-next` by default, `vllm/qwen3.8-flash-next` after a
  switch. It also carries the long agent timeouts.

An environment `<PROVIDER>_MODELS` list replaces the YAML list and drops its
metadata, so Compose deliberately does not pass `OPENCODE_GO_MODELS`,
`VLLM_MODELS`, or `BASALT_MODELS`.

When a provider list is non-empty, allowlist mode makes it authoritative:

- Only listed models appear in `/gomodel/v1/models`.
- Requests for any other model return HTTP `404` with
  `code: model_not_found`.
- Edit the `opencode_go`, `opencode_embed`, `local_embed`, `vllm`, or `basalt`
  block, then recreate GoModel:

  ```bash
  docker compose up -d --force-recreate gomodel
  ```

A managed key's `allowed_models` list intersects with the catalog, so a key can
see only a subset of the configured providers. The master key sees the full
catalog, including `opencode_embed/qwen3-embedding-8b` and
`local_embed/qwen3-embedding-4b`. To restrict an existing key, update its
`allowed_models` with
`PUT /gomodel/admin/auth-keys/<id>/allowed-models`.

The current setup pins these cloud models:

`deepseek-v4-pro`, `deepseek-v4.1-flash`, `glm-5.3-flash`, `glm-5.4`,
`mimo-v2.6-flash`, `mimo-v2.6-pro`, `muse-ember-1.1-free`, `qwen3.8-flash`,
`subq-savant-1.4-free`, `qwen4-max`, `qwen3.8-max`, and
`qwen3-embedding-8b`.

The local catalog adds `local_embed/qwen3-embedding-4b`,
`vllm/qwen3.8-flash-next`, `basalt/qwen3.8-flash-next`, and the exact
`qwen3.8-flash-next` virtual alias.
The engine entries stay listed even while their engine is stopped, because the
providers use allowlists. Requests for the shared alias go to the engine named
by `LOCAL_ENGINE`; there is no failover. Local embedding usage is unpriced
because no cloud tokens are consumed.

### Cloud pricing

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
             "modelID": "qwen3.8-flash-next",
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

   The OpenCode reference is `gomodel/<key>`; the `modelID` field is the ID sent to GoModel. For example, `gomodel/qwen3.8-flash-next` sends the shared `qwen3.8-flash-next` alias, which GoModel routes to the engine selected by `LOCAL_ENGINE`.

## Optional: Claude Code

Claude Code can use GoModel's Anthropic-compatible endpoint. This is a client protocol, not an additional provider: requests still route to `opencode_go`, `vllm`, or `basalt`.

```bash
export ANTHROPIC_BASE_URL=http://spark.local/gomodel
export ANTHROPIC_AUTH_TOKEN='<master-key-or-managed-key>'
export ANTHROPIC_MODEL=qwen3.8-flash-next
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

### Chat with the local engine (shared alias)

Both engines serve `qwen3.8-flash-next`, and GoModel redirects that name to the
engine selected by `LOCAL_ENGINE`. With the default stack, Basalt answers.
There is no automatic failover: if the selected engine is stopped, the request
fails. No client-side engine selection is involved:

```bash
set -a; . ./.env; set +a
curl -fsS http://127.0.0.1/gomodel/v1/chat/completions \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "qwen3.8-flash-next",
    "messages": [{"role": "user", "content": "Reply with exactly: ok"}],
    "max_tokens": 512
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

Both embedding providers use the standard **`/v1/embeddings`** path (plural;
the singular `/v1/embedding` is not a route). The local model is independent of
the active generation engine and returns 2560 dimensions:

```bash
set -a; . ./.env; set +a
curl -fsS http://127.0.0.1/v1/embeddings \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "local_embed/qwen3-embedding-4b",
    "input": [
      "The quick brown fox jumps over the lazy dog.",
      "Pack my box with five dozen liquor jugs."
    ]
  }' | jq '.data | {count: length, dimensions: (.[0].embedding | length)}'
```

The cloud model remains available through the separate `opencode_embed`
provider. Use the master key or a managed key that allows
`opencode_embed/*`:

```bash
curl -fsS http://127.0.0.1/v1/embeddings \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "opencode_embed/qwen3-embedding-8b",
    "input": "The quick brown fox jumps over the lazy dog."
  }' | jq
```

The local service has no host port and no Caddy route, like Basalt. The
upstream IDs `qwen-embed` and `EMBED_API_KEY` are never exposed to LAN clients.

### Anthropic-compatible request

```bash
set -a; . ./.env; set +a
curl -fsS http://127.0.0.1/gomodel/v1/messages \
  -H "x-api-key: $GOMODEL_MASTER_KEY" \
  -H "anthropic-version: 2023-06-01" \
  -H "content-type: application/json" \
  -d '{
    "model": "qwen3.8-flash-next",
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
docker compose logs -f basalt
docker compose logs -f qwen-embed
docker compose logs -f gomodel caddy
docker compose logs -f docling-serve

# After uncommenting the vllm block:
docker compose logs -f vllm
```

### Restart

```bash
docker compose restart basalt
docker compose restart qwen-embed
docker compose restart gomodel caddy
docker compose restart docling-serve

# After uncommenting the vllm block:
docker compose restart vllm
```

Restarting `basalt`, `vllm`, or `qwen-embed` reloads the model, which takes
minutes for the generation engines and a few seconds for embeddings. `restart`
does not reload `.env` or `config/gomodel/config.yaml`. After changing either,
recreate the affected containers:

```bash
docker compose up -d --force-recreate basalt
docker compose up -d --force-recreate qwen-embed
docker compose up -d --force-recreate gomodel caddy
docker compose up -d --force-recreate docling-serve

# After uncommenting the vllm block:
docker compose up -d --force-recreate vllm
```

Changing `BASALT_KV`, `BASALT_PARALLEL`, `BASALT_MAX_CONTEXT`, or
`BASALT_MODEL_FILE` requires recreating Basalt; remember to switch to it first
so vLLM is not resident. Changing `EMBED_CONTEXT`, `EMBED_MODEL_FILE`,
`EMBED_API_KEY`, or another `EMBED_*` value requires recreating qwen-embed, and
the GoModel provider must be recreated when `EMBED_BASE_URL`,
`EMBED_MODEL_ALIAS`, or `EMBED_API_KEY` changes.

Editing `providers.vllm` in `config/gomodel/config.yaml` only needs
`docker compose restart gomodel`.

### Upgrade images

```bash
docker compose pull
docker compose up -d --wait --wait-timeout 1800
```

The `vllm` block is commented out by default, so `docker compose pull` skips
it. Uncomment it first if you are switching to vLLM, then run
`docker compose pull vllm` and start with
`docker compose up -d --wait --wait-timeout 3600`.

GoModel follows `enterpilot/gomodel:latest`. vLLM follows
`eugr/spark-vllm-b12x:latest` by default; pin `VLLM_IMAGE` to a digest if you
want reproducible pulls.
Basalt is built locally from the pinned fork; rebuild it with
`docker compose build basalt` after changing `BASALT_BUILD_COMMIT` or the
Dockerfile. qwen-embed is built locally from pinned llama.cpp; rebuild it with
`docker compose build qwen-embed` after changing `EMBED_BUILD_COMMIT` or
`docker/embed/Dockerfile`. Docling Serve follows `DOCLING_IMAGE`, which defaults to
the floating `docling-serve-cu13:main` tag because upstream publishes no release
tags for the CUDA builds; pin a digest to stop `docker compose pull` from moving
it under you. Caddy is pinned (`caddy:2.11.9-alpine`); change the tag in
`docker-compose.yml` deliberately when you want a newer proxy.

`docker compose pull` pulls every service image, including the roughly 9 GB
Docling CUDA image. To update one service only,
name it:
`docker compose pull docling-serve && docker compose up -d docling-serve`.

### Stop

```bash
docker compose down --remove-orphans
```

This stops Basalt, qwen-embed, any active vLLM service, and the rest of the
stack, and frees the GPU. `--remove-orphans` also removes an engine container
whose block is currently commented out. It keeps the `gomodel_data`,
`caddy_data`, `caddy_config`, and `basalt_data` volumes, including dashboard
keys, usage, and future TLS state. The host Hugging Face, compile, and Basalt
engine caches remain on disk. The `.basalt` model pack and the embedding GGUF
are read-only host bind mounts and are never deleted by Compose.

To delete the remaining data as well:

```bash
docker compose down -v --remove-orphans
```

### Backup and restore

The `gomodel_data` volume holds dashboard keys, usage records, and the SQLite
database. It survives `docker compose down` but not `down -v`, `docker volume
prune`, disk failure, or a host rebuild. Back it up regularly.

Dump (a brief GoModel stop keeps SQLite consistent):

```bash
docker compose stop gomodel
mkdir -p backups
docker run --rm \
  -v localme_gomodel_data:/data:ro \
  -v "$PWD/backups":/backup \
  alpine tar czf /backup/gomodel-$(date +%Y%m%d-%H%M).tgz -C /data .
docker compose start gomodel
```

Restore (replaces the current volume contents):

```bash
docker compose stop gomodel
docker run --rm \
  -v localme_gomodel_data:/data \
  -v "$PWD/backups":/backup \
  alpine sh -c 'rm -rf /data/* /data/.[!.]*; tar xzf /backup/gomodel-YYYYmmdd-HHMM.tgz -C /data'
docker compose start gomodel
```

The `caddy_data` and `caddy_config` volumes hold proxy state. They are managed
by Compose and can be recreated; back them up only if future TLS state matters.

The `basalt_data` volume holds Basalt's engine log, conversation cache, and
learned expert placement. It can be recreated; the `.basalt` model pack is a
read-only host bind mount and is not part of the volume.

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
| `/gomodel/v1/models` has no `vllm/...` entries | `VLLM_BASE_URL` is blank, so GoModel skipped the provider | Check `.env`, then `docker compose up -d --force-recreate gomodel`. The allowlist keeps the entries listed even while vLLM is stopped. |
| Local chat fails but the model is listed | Neither engine is healthy, the active engine is still loading, or the model ID does not match | Wait for the active engine, then retry. Both engines serve `LOCAL_MODEL_ALIAS`; confirm it matches the IDs in `/v1/models`. |
| `connection refused` to vLLM | vLLM is stopped, commented out, or did not bind port `8000` | Follow [Switching engines](#switching-engines) to enable the `vllm` block, then check `docker compose logs vllm` and `ss -ltnp \| grep ':8000'`. |
| Port `8000` already in use | The old `vllm_node`/launch script or another service owns the port | Stop it (`docker stop vllm_node` or Ctrl-C the launcher), then switch to vLLM. Do not run both. |
| `Conflict. The container name "/localme-..." is already in use` | A stale container, or a second copy of the stack, holds the pinned `container_name`. `compose down` cannot remove a container the project does not own | `docker rm -f localme-<service>`, then `docker compose up -d`. To run a second copy side by side, use a distinct project and drop or rename the `container_name` entries. |
| `vllm` container is restarting | Port conflict, GPU not visible, model download failure, or OOM | Check `docker compose logs --tail=200 vllm` (after uncommenting the block); verify `nvidia-smi`, the model cache, and that port `8000` is free. |
| vLLM stays unhealthy for a long time | Cold AOT compile or model loading | Warm starts take about 4 minutes; cold starts can take much longer. Watch `docker compose logs -f vllm` for startup progress. |
| Model download fails | Missing `HF_TOKEN` for a gated model, network failure, or disk full | Export `HF_TOKEN` for the downloader, check `df -h`, then rerun `docker compose --profile setup run --rm vllm-download`. |
| GPU out of memory | Other GPU processes or too-large vLLM settings | Stop other GPU workloads; lower `--gpu-memory-utilization`, `--max-model-len`, or `--max-num-seqs` in the compose command. With vLLM active, stop qwen-embed or set `EMBED_GPU_LAYERS=0`. |
| `qwen-embed` is unhealthy or restarts | The GGUF is missing, `EMBED_API_KEY` is blank, or the model file name is wrong | Check `docker compose logs qwen-embed`; verify the file under `$HOME/models/embedding` and set `EMBED_MODEL_FILE` / `EMBED_MODEL_HOST_DIR`. The entrypoint refuses a blank key. |
| `/v1/embeddings` returns `401` | GoModel and qwen-embed have different `EMBED_API_KEY` values, or the client key is wrong | Use the same `EMBED_API_KEY` for both containers, then recreate `qwen-embed` and `gomodel`; use the GoModel master key or a managed key for the client request. |
| `/v1/embeddings` has no `local_embed/...` model | GoModel was started before `EMBED_API_KEY` / `EMBED_BASE_URL` were set, or the provider allowlist is stale | Set the `EMBED_*` values in `.env`, then `docker compose up -d --force-recreate gomodel`. |
| Local embedding returns a dimension other than 2560 | A different GGUF or model alias is being served | Check `EMBED_MODEL_FILE` and `EMBED_MODEL_ALIAS`; Qwen3-Embedding-4B returns 2560 full dimensions. |
| vLLM returns `401` | `VLLM_API_KEY` is set on the server but not in GoModel, or the values differ | Set the same `VLLM_API_KEY` in `.env`, then recreate with `docker compose up -d --force-recreate vllm gomodel`. |
| Cache permission errors | Root-owned files from a previous container | Run the downloader to repair ownership, or `sudo chown -R "$(id -u):$(id -g)" ~/.cache/huggingface`. |
| Dashboard loads but data requests fail | Not logged in, or the master key is wrong | Log in with `GOMODEL_MASTER_KEY`. Admin API calls need `Authorization: Bearer <master-key>`. |
| `.env` changes have no effect | The container was restarted instead of recreated | Run `docker compose up -d --force-recreate gomodel caddy`. |
| Port `8080` already in use | Another service owns the loopback fallback port | Change `GOMODEL_PORT` in `.env`, then recreate GoModel. |
| A model shows under Models but not under Chat/Audio | The model has no `modes` metadata: it is absent from the ai-model-list catalog and its id matches no heuristic token | Declare `metadata: modes: [chat]` or `[audio_transcription]` on its entry in `config/gomodel/config.yaml`, then `docker compose up -d --force-recreate gomodel`. Note that an env `<PROVIDER>_MODELS` list shadows the file's model list and drops its metadata. |
| A model returns `404 model_not_found` | The model is not in the provider allowlist | Add the exact ID to the `opencode_go`, `opencode_embed`, `local_embed`, `vllm`, or `basalt` block in `config/gomodel/config.yaml`, then recreate GoModel. |
| Port `80` already in use | Another service is bound to the edge port | Change `CADDY_HTTP_PORT` in `.env`, then recreate `caddy`. |
| `502 Bad Gateway` from Caddy | The target is still starting or unhealthy | Check `docker compose ps` and the target log. |
| `502 Bad Gateway` on `/vllm/*` only | vLLM is optional and currently commented out, or it is not healthy | Use `/v1` with `qwen3.8-flash-next`, or follow [Switching engines](#switching-engines) to enable vLLM. |
| Connection closed with no response | The client source is not in `CADDY_ALLOWED_NETWORKS` | Connect from the LAN/loopback, add the source CIDR to `CADDY_ALLOWED_NETWORKS`, or use a tunnel that presents a private/loopback source. Recreate `caddy`. |
| `502 Bad Gateway` on `/docling/*` only | Docling Serve is starting or unhealthy; the first conversion also warms the models | Check `docker compose logs docling-serve` and `docker compose ps docling-serve`. Set `DOCLING_LOAD_MODELS_AT_BOOT=true` to move model loading to boot. |
| Docling conversion fails with `no kernel image is available` or `torch.cuda.is_available()` is `False` | The CUDA build has no usable kernels for this GPU, or the driver is below `580` | Use the CPU image: `DOCLING_IMAGE=ghcr.io/docling-project/docling-serve-cpu:v1.41.0` and `DOCLING_DEVICE=cpu`, then recreate. |
| Docling returns `401`/`403` after you set `DOCLING_API_KEY` | The client does not send the key | Send `X-Api-Key: <key>` on every request. |
| `/docling/ui/` loads blank or its assets 404 | The URL lost its trailing slash, so relative asset paths resolve against `/` | Use `http://<host>/docling/ui/`, or open `http://<host>/docling` and let it redirect. |
| `/docling/scalar` cannot load the schema | Known upstream limitation: that page requests `/openapi.json` without the prefix | Use `/docling/docs` or `/docling/redoc`, which work under the prefix. |
| Out of memory while converting with vLLM running | Docling and vLLM are competing for unified memory | Set `DOCLING_NUM_WORKERS=1`, or run Docling on the CPU image. |
| `docker pull` for Docling fails with `denied: denied` from `ghcr.io` | A stale `ghcr.io` credential in `~/.docker/config.json` is sent instead of an anonymous token | Run `docker logout ghcr.io` (the image is public), or `docker login ghcr.io` with a current token. |
| `/gomodel/admin` returns `404` | GoModel is running without `BASE_PATH=/gomodel` | Recreate GoModel with the current Compose file. |

## Security

- **No TLS yet.** The master key, managed keys, prompts, and responses travel over plain HTTP on port `80`. Use a trusted LAN or VPN, or wait for the `443` phase with Caddy's internal CA.
- **The master key is powerful.** It can access the admin API and all models. Use managed keys from the dashboard for clients and rotate the master key if it is exposed.
- **The edge is LAN-only.** Caddy accepts only loopback, Docker bridge, RFC1918, and IPv6 private/link-local sources. Compose cannot enforce source-CIDR rules, so do not remove `CADDY_ALLOWED_NETWORKS` and expect the port mapping to do it. For a stronger guarantee, bind `CADDY_BIND_ADDR` to a specific LAN IP instead of `0.0.0.0`.
- **vLLM is privileged and on the host network.** The `vllm` container runs `privileged` with host networking and host IPC; treat it as host root. Port `8000` listens on all host interfaces. When no `VLLM_API_KEY` is set, anyone on the LAN can bypass GoModel and call `/v1`, `/invocations`, `/metrics`, and `/health`. Keep port `8000` behind a host firewall or on a trusted network, and do not expose it to the internet.
- **`VLLM_API_KEY` is a partial layer.** The bundled image authenticates every route except `/health`, `/ping`, `/load`, and `/version`; stock vLLM protects only the OpenAI `/v1` routes. Either way `/health` stays open. Use it as an additional layer and keep the port restricted.
- **The vLLM image is third-party.** Pin `VLLM_IMAGE` to a digest and review upstream changes before pulling `latest`.
- **Basalt exposes only its dashboard at the edge.** It has no host port, and Caddy proxies only `/basalt/*` dashboard assets, health, and key-protected read-only data endpoints. Basalt's model API is not proxied; inference goes through GoModel. Set `BASALT_API_KEY` to require a key on the dashboard's data endpoints, and keep `BASALT_UMA_CF=1`.
- **The Basalt image is built from a third-party fork.** The Dockerfile pins the full commit SHA and verifies it, but review the fork before rebuilding or changing `BASALT_BUILD_COMMIT`. The `.basalt` pack is mounted read-only.
- **qwen-embed is internal-only.** It publishes no host port and has no Caddy route, like Basalt. `EMBED_API_KEY` is mandatory and authenticates GoModel to llama.cpp, but it is an internal credential, not a replacement for GoModel keys. The GGUF is mounted read-only and the service needs no writable volume.
- **vLLM cache data.** The host Hugging Face and compile caches contain model weights and generated artifacts. Protect them like other local data.
- **Docling Serve fetches URLs you give it.** The `http` source kind makes the container request an address chosen by the caller, and it sits on the default network. It is reachable only through Caddy's LAN allowlist, and request callbacks are disabled in this Compose file to remove that SSRF path. Set `DOCLING_API_KEY` to require a key on every call.
- **Docling has one shared secret, not accounts.** `DOCLING_API_KEY` gates the whole service; everyone who has it shares the same queue and limits. It is optional because Caddy is already LAN-restricted.
- **Docling documents are transient.** Uploads and results live in the container's scratch directory, results are single-use, and there is no Docling volume, so nothing is retained on the host after a restart.
- **Do not commit `.env`.** It is ignored by `.gitignore`. Keep its permissions restrictive, for example `chmod 600 .env`.
- **Expose only what you need.** The LAN-facing listener is Caddy on port `80`. GoModel is loopback-only on `8080`, Docling Serve has no host port, qwen-embed has no host port and no Caddy route, and Basalt exposes only its dashboard through Caddy. vLLM remains on `0.0.0.0:8000` until the isolation phase; firewall it or bind it to the Docker bridge, then use `/vllm/*` through Caddy.

## Files

| File | Purpose |
|---|---|
| `docker-compose.yml` | Basalt (default), qwen-embed, optional vLLM, GoModel, Docling Serve, and Caddy; named volumes |
| `config/caddy/Caddyfile` | Unified port-80 edge, LAN allowlist, path routing, and the standard `/v1/*` rewrite into GoModel |
| `config/gomodel/config.yaml` | GoModel's local vLLM, Basalt, and local-embedding model lists, the `LOCAL_ENGINE` redirect, and the audio/embedding request-logging policies |
| `docker/basalt/Dockerfile` | Pinned Arm64/sm_121 Basalt build on CUDA 13.0.3 with `qwen4exp` |
| `docker/basalt/entrypoint.sh` | Validates Basalt settings and builds the `basalt serve` command line |
| `docker/embed/Dockerfile` | Pinned Arm64/sm_121 llama.cpp build on CUDA 13.0.3, static llama/ggml libraries |
| `docker/embed/entrypoint.sh` | Validates embedding settings and builds the `llama-server` command line |
| `.env.example` | Configuration template for GoModel, the providers, vLLM, Basalt, local embeddings, and Docling Serve |
| `.dockerignore` | Keeps `.env`, `.git`, models, and local artifacts out of the build context |
| `.gitignore` | Ignores `.env`, Python bytecode, and local artifacts |
| `README.md` | This document |


## Credits

- [GoModel](https://github.com/enterpilot/gomodel) — AI gateway and reverse proxy
- [Caddy](https://caddyserver.com/) — unified port-80 edge, LAN allowlist, and path routing
- [spark-vllm-docker](https://github.com/eugr/spark-vllm-docker) — DGX Spark vLLM image and recipes
- [vLLM](https://github.com/vllm-project/vllm) — OpenAI-compatible inference server
- [Basalt](https://github.com/jesdga95/basalt) and [the Arm64/sm_121 DGX Spark fork](https://github.com/dingzhao100/basalt-arm-sm121-dgxspark) — default local inference engine
- [Qwen3.8 Flash Next Basalt pack](https://huggingface.co/jesdga/Qwen3.8-Flash-Next-Basalt) — `.basalt` model file
- [llama.cpp](https://github.com/ggml-org/llama.cpp) — local embedding server
- [Qwen3-Embedding-4B-GGUF](https://huggingface.co/Qwen/Qwen3-Embedding-4B-GGUF) — local embedding model weights
- [Docling](https://github.com/docling-project/docling) and [Docling Serve](https://github.com/docling-project/docling-serve) — document conversion pipeline, models, and API server
