# AGENTS.md

Maintainer and agent guide for **LocalmE**. The user-facing guide is
[README.md](README.md). This file is the canonical place for invariants,
design decisions, full configuration reference, runbooks, and failure modes.

Read the invariants before changing anything. If a requested change conflicts
with them, stop and confirm with the owner rather than weakening the boundary
silently.

## Contents

1. [Invariants and decisions](#1-invariants-and-decisions)
2. [Architecture and routing](#2-architecture-and-routing)
3. [Configuration sources and precedence](#3-configuration-sources-and-precedence)
4. [Model catalog, IDs, and pricing](#4-model-catalog-ids-and-pricing)
5. [Basalt engine](#5-basalt-engine)
6. [vLLM engine](#6-vllm-engine)
7. [Local embeddings](#7-local-embeddings)
8. [GoModel gateway](#8-gomodel-gateway)
9. [Caddy edge](#9-caddy-edge)
10. [Docling Serve](#10-docling-serve)
11. [Operations runbooks](#11-operations-runbooks)
12. [Verification checklist](#12-verification-checklist)
13. [Troubleshooting](#13-troubleshooting)
14. [Change impact matrix](#14-change-impact-matrix)
15. [Decision log](#15-decision-log)
16. [Repository map](#16-repository-map)

## 1. Invariants and decisions

These are the current design constraints. Treat them as load-bearing.

1. **GoModel is the only client-facing inference gateway.**
   Caddy exposes `/v1/*` and `/gomodel/*`, and both lead to GoModel. Basalt and
   `qwen-embed` have no host ports and no client-facing Caddy routes.
   `/vllm/*` is an operations-only escape hatch, not the client path.

2. **One shared local model name.**
   Clients use `LOCAL_MODEL_ALIAS` (default `qwen3.8-flash-next`), never an
   engine-qualified ID. GoModel redirects that name to the provider selected by
   `LOCAL_ENGINE` (`basalt` by default, `vllm` when switched). Both engines
   serve the same unqualified name.

3. **Basalt is the default local engine.**
   Plain `docker compose up -d` starts Basalt. vLLM ships commented out.

4. **Engine switching is manual and has no failover.**
   Basalt and vLLM both need most of the GB10's unified memory and must never
   run together. If the selected engine is stopped, requests fail; GoModel does
   not silently use the other engine.

5. **vLLM serves only the shared alias.**
   The vLLM command sets `--served-model-name` to `LOCAL_MODEL_ALIAS` only.
   There is no `VLLM_SERVED_MODEL` setting and no vLLM-specific model ID to pin.
   Clients cannot pin vLLM through a qualified ID.

6. **Client-facing model IDs are lowercase with hyphens; version dots remain.**
   Example: `qwen3.8-flash-next`. Display names and upstream repository/file
   names keep their original casing.

7. **Provider names stay stable.**
   The GoModel providers are `vllm`, `basalt`, `local_embed`, `opencode_go`,
   and `opencode_embed`. Do not rename them casually; provider names are part
   of model IDs and client configuration.

8. **Local embeddings are internal-only.**
   Clients reach them only through GoModel at `/v1/embeddings`, using
   `local_embed/qwen3-embedding-4b`. The `qwen-embed` service publishes no host
   port and has no Caddy route. `EMBED_API_KEY` is an internal credential, not
   a client key.

9. **Embedding context and GoModel metadata move together.**
   `EMBED_CONTEXT` in Compose must equal the `local_embed` provider's
   `context_window` in `config/gomodel/config.yaml`. Current values are
   `32768` and `32768`.

10. **The embedding model's published maximum is 32K.**
    Qwen3-Embedding-4B is documented at 32,768 tokens. The GGUF header
    advertises 40,960 positions, but the published 32K limit is authoritative
    here. Do not raise beyond 32K without new model evidence and a memory test.

11. **The embedding physical batch stays smaller than the context.**
    `EMBED_UBATCH=8192` bounds compute buffers. Raising it does not increase
    the usable sequence length.

12. **Embedding output is full-dimensional.**
    llama.cpp returns 2560 dimensions and does not implement OpenAI's
    `dimensions` truncation. Clients needing a smaller MRL dimension must
    truncate and renormalize locally.

13. **HTTP only; port `443` stays closed.**
    Caddy listens on port `80` only. Port `443` is never published or served,
    and must not be added without a deliberate change to this boundary. Treat
    the LAN as trusted LAN or VPN only. Remote HTTPS terminates at Cloudflare
    and the tunnel-to-Caddy hop is plain HTTP inside the private Docker
    network.

14. **`.env` and `.env.cloudflare` are never printed, committed, or copied into
    documentation.**
    Both are ignored by `.gitignore` and should be mode `600`. The tunnel token
    stays in `.env.cloudflare`, never in `.env`, because GoModel loads every
    variable from `.env` through `env_file`.

15. **Request bodies for audio and embeddings are never persisted.**
    `logging.log_audio_bodies` and `logging.log_embedding_bodies` are pinned
    `false` in `config/gomodel/config.yaml`.

16. **One engine owns the GPU at a time.**
    Basalt needs roughly 75 GiB `MemAvailable` before start; vLLM needs roughly
    95 GiB. On cold boot, start Basalt first, wait for health, then start
    `qwen-embed` and the rest so Basalt can size its expert cache first.

17. **vLLM port `8000` remains exposed until an isolation change.**
    The container uses host networking and listens on `0.0.0.0:8000`. Caddy's
    `/vllm/*` route bypasses GoModel. Do not present either path as the client
    surface. Isolating or removing this bypass is a separate, deliberate task.

18. **The first client path is the OpenAI surface.**
    `http://<host>/v1` is the preferred base URL. `/gomodel/v1` is the native
    GoModel-prefixed equivalent. The Anthropic-compatible base is
    `http://<host>/gomodel` without `/v1`. With Cloudflare Tunnel, replace
    `http://<host>` with the public HTTPS tunnel hostname.

19. **Cloudflare Tunnel reaches only Caddy on port `80`.**
    `cloudflared` is a permanent Compose service on the private `tunnel`
    network shared only with Caddy. It publishes no host port, uses
    `--no-autoupdate`, and its published or private-hostname route must target
    `http://caddy:80` (or the equivalent `http://openai.barsana.internal:80`
    alias on Caddy), never another service or `localhost:80`. The remotely
    managed tunnel token is read from `.env.cloudflare`. A public hostname
    routed to Caddy exposes all Caddy paths unless restricted: protect admin
    and Docling paths with Cloudflare Access/edge rules, set `DOCLING_API_KEY`
    for public Docling, and block `/vllm/*` publicly. Caddy's `remote_ip` guard
    sees the connector's Docker IP, not the public client's IP, so it is not a
    public authentication gate.

## 2. Architecture and routing

```text
Internet ──HTTPS──► Cloudflare edge ──tunnel──► cloudflared ──┐ (tunnel network only)
                                                              ▼
Browser ───────────────► Caddy :80 ──► /gomodel  GoModel dashboard
Browser ───────────────► Caddy :80 ──► /basalt   Basalt dashboard
OpenAI SDK / curl ──────► Caddy :80 ──► /v1/*    ─┐ (rewritten to /gomodel/*)
OpenCode / Claude Code ─► Caddy :80 ──► /gomodel ─┴► GoModel ─┬─► OpenCode Go
curl / API client ──────► Caddy :80 ──► /vllm                 ├─► qwen-embed :8080 (local embeddings, internal-only)
curl / Browser ─────────► Caddy :80 ──► /docling  Docling Serve ├─► vLLM :8000 (optional)
                                                               └─► Basalt :8080 (default)
```

Caddy joins both the default Compose network and the private `tunnel` network;
`cloudflared` joins only `tunnel`. Caddy's `tunnel` membership also carries the
`openai.barsana.internal` DNS alias, giving a private-hostname route a stable
origin name. The tunnel can therefore resolve and reach Caddy only, while Caddy
reaches GoModel, Basalt, embeddings, Docling, and vLLM over the default network.
Remote traffic enters the same Caddy path routes over Cloudflare-terminated
HTTPS.

Caddy routes by path on port `80`:

| Path | Upstream | Purpose |
|---|---|---|
| `/` | none | Responds `404`; no UI |
| `/v1` and `/v1/*` | GoModel | Rewritten to `/gomodel/*`; standard OpenAI client surface, including embeddings |
| `/gomodel` and `/gomodel/*` | GoModel | API, health, assets, dashboard |
| `/basalt/*` | Basalt | Dashboard, assets, health, and key-protected read-only data endpoints; prefix stripped |
| `/vllm` and `/vllm/*` | vLLM, direct | Operations only; prefix stripped; bypasses GoModel |
| `/docling/*` | Docling Serve | API, docs, and playground UI; prefix stripped |
| `/caddy/healthz` | Caddy | Edge liveness |

Path rules:

- The root has no UI. Use `/gomodel/admin/dashboard` or `/basalt/`.
- GoModel runs with `BASE_PATH=/gomodel`. Its API, health, assets, and
  dashboard live under `/gomodel/*`. Caddy rewrites `/v1/*` to `/gomodel/v1/*`
  so stock OpenAI clients work at `http://<host>/v1`.
- Bare `/basalt` redirects `308` to `/basalt/` so the dashboard's relative
  URLs resolve. Basalt's model API is deliberately not proxied.
- Bare `/docling` redirects `308` to `/docling/ui/`. The trailing slash matters.
- `/vllm/*` is not the client path. It bypasses GoModel keys and allowlists.
- Caddy enforces `CADDY_ALLOWED_NETWORKS` with `remote_ip` plus `abort` ordered
  before the route handlers. Compose cannot filter published ports by source
  CIDR, so this is the real LAN gate. The `cloudflared` connector's Docker IP
  is inside `172.16.0.0/12`, so the default allows tunnel traffic; if the
  allowlist is narrowed, include the `tunnel` network subnet. Caddy sees the
  connector IP, not the public client IP, so Cloudflare Access or edge rules
  are the public auth gate.
- If Nvidia Sync or another tunnel presents a CGNAT source, add
  `100.64.0.0/10` to `CADDY_ALLOWED_NETWORKS`.
- Cloudflare's published application route points at `http://caddy:80`. The
  token alone does not configure ingress; routes live in the Cloudflare
  dashboard. Do not route the tunnel directly to an internal service.

Network exposure:

| Service | Host exposure | Client path |
|---|---|---|
| Caddy | `<bind>:80` | All LAN clients; public clients through `cloudflared` |
| `cloudflared` | none | Outbound-only connector to Cloudflare; reaches `caddy:80` on `tunnel` |
| GoModel | `127.0.0.1:8080` only | Caddy `/v1` and `/gomodel` |
| Basalt | none | GoModel only; dashboard via Caddy `/basalt/` |
| `qwen-embed` | none | GoModel `/v1/embeddings` only |
| vLLM | `0.0.0.0:8000` with host networking | GoModel `/v1` normally; `/vllm/*` and direct `8000` for operations |
| Docling | none | Caddy `/docling/*` |

### Host requirements

- Linux host, such as a DGX Spark GB10.
- NVIDIA GPU and driver with a working `nvidia-smi`, plus Docker GPU support.
- Docker Engine 20.10+ with Compose v2; the file uses `host-gateway` and GPU
  device reservations.
- Port `80` free. Port `443` is intentionally unpublished and must stay closed.
- Loopback port `8080` for the GoModel fallback, and vLLM port `8000` until
  the isolation phase.
- About 18 GB for the vLLM image, 100 GB for the model cache, a few GB for
  compile caches, and about 9 GB for the Docling Serve CUDA image.
- About 123 GiB for the Basalt `.basalt` pack, plus a multi-GB image and build
  cache. The pack is read-only.
- About 2.7 GiB for the embedding GGUF, roughly 8 GiB resident beside Basalt,
  and a multi-GB llama.cpp image/build cache.
- Docling GPU conversions need an NVIDIA driver `>= 580` (CUDA 13 image).
- An OpenCode Go key is optional for a local-only setup.
- For remote access: a Cloudflare-managed domain/zone and a remotely-managed
  Cloudflare Tunnel token in `.env.cloudflare`. Outbound TCP/UDP `7844` to
  Cloudflare is required if the host firewall restricts egress.
- `curl`; `jq` is optional but used in examples.
- `hf` (Hugging Face CLI) for the Basalt pack and embedding GGUF.
- A modern browser for the GoModel dashboard and Docling playground.

### Client URLs

| What | URL | Notes |
|---|---|---|
| GoModel standard OpenAI client | `http://<host>/v1` | Caddy rewrites to `/gomodel/v1/*`; recommended base URL. |
| GoModel OpenAI-compatible | `http://<host>/gomodel/v1` | Native prefix; same routes. |
| GoModel Anthropic-compatible | `http://<host>/gomodel` | No `/v1`; clients append `/v1/messages`. |
| GoModel dashboard | `http://<host>/gomodel/admin/dashboard` | Sign in with the master key. |
| GoModel health | `http://<host>/gomodel/health` | `/gomodel/healthz` is an alias. |
| Local chat via GoModel | `http://<host>/v1` | Use `qwen3.8-flash-next`. |
| Local embeddings via GoModel | `http://<host>/v1/embeddings` | Use `local_embed/qwen3-embedding-4b`. |
| Basalt dashboard | `http://<host>/basalt/` | Monitoring only; enter `BASALT_API_KEY`. |
| Basalt health | `http://<host>/basalt/health` | No key required. |
| vLLM direct via Caddy | `http://<host>/vllm/v1` | Operations only; bypasses GoModel. |
| vLLM direct host port | `http://<host>:8000/v1` | Exposed until the isolation phase. |
| Docling API | `http://<host>/docling` | Append `/v1/convert/...`, `/v1/status/...`, etc. |
| Docling UI | `http://<host>/docling/ui/` | Trailing slash matters. |
| Docling docs | `http://<host>/docling/docs` | Interactive API reference. |
| Caddy health | `http://<host>/caddy/healthz` | Returns `ok`. |
| Remote OpenAI-compatible base | `https://<tunnel-host>/v1` | Same Caddy route through Cloudflare Tunnel; Cloudflare-terminated TLS. |
| Remote GoModel Anthropic base | `https://<tunnel-host>/gomodel` | No `/v1`; clients append `/v1/messages`. |
| Remote dashboard | `https://<tunnel-host>/gomodel/admin/dashboard` | Protect `/gomodel` with Cloudflare Access as well as GoModel keys. |

## 3. Configuration sources and precedence

| Source | Owns | Notes |
|---|---|---|
| `.env` | Secrets, endpoints, runtime switches, model paths | Never commit. Compose loads it for every container that declares `env_file`. |
| `.env.example` | Documented template and defaults | Safe to commit. Keep comments aligned with runtime behavior. |
| `.env.cloudflare` | Cloudflare Tunnel token | Never commit; mode `600`. Separate from `.env` so GoModel's `env_file` does not receive it. Only `cloudflared` reads it via `env_file`. Template: `.env.cloudflare.example`. |
| `docker-compose.yml` | Service wiring, ports, mounts, health checks, default engine values | Comments explain the memory and safety constraints. |
| `config/gomodel/config.yaml` | Provider model allowlists and metadata, virtual redirect, logging policies | Mounted read-only. Environment variables generally win, but an env `<PROVIDER>_MODELS` list replaces the YAML list and drops metadata. |
| `config/caddy/Caddyfile` | Edge routing and LAN allowlist | Mounted read-only. |
| `docker/*/Dockerfile` and `docker/*/entrypoint.sh` | Pinned builds, validation, command shape | The pins are part of the reproducibility story. |

Precedence rules that matter:

- GoModel provider declarations in `config.yaml` take precedence over the
  env-based registration of the same provider name. Only the YAML declaration
  can attach model metadata such as `modes`, context limits, and prices.
- `OPENCODE_GO_MODELS`, `VLLM_MODELS`, and `BASALT_MODELS` are intentionally
  not passed from Compose. Setting one would shadow the YAML allowlist and drop
  its metadata.
- `OPENCODE_API_KEY` is mapped by Compose to `OPENCODE_GO_API_KEY`, with a
  fallback to an existing `OPENCODE_GO_API_KEY` name for older `.env` files.
- `VLLM_MODEL` is the canonical Hugging Face load path, not the API-facing
  model ID. vLLM serves `LOCAL_MODEL_ALIAS` only.
- `BASALT_MODEL_ALIAS` defaults to `LOCAL_MODEL_ALIAS`. Unless deliberately
  overridden, both engines serve exactly the same name.
- A non-empty `BASALT_API_KEY` is required for GoModel to declare the Basalt
  provider. A blank key makes GoModel skip the declaration.
- A non-empty `EMBED_API_KEY` is required by both GoModel and `qwen-embed`.
  A blank key prevents `qwen-embed` from starting.

Restart vs recreate:

- `docker compose restart <service>` restarts the process but does not reload
  `.env` or a changed `config.yaml`.
- `docker compose up -d --force-recreate <service>` recreates the container and
  picks up environment and mounted config changes.
- Changing `config/gomodel/config.yaml` provider contents requires at least a
  GoModel restart; changing environment or virtual-model sources requires a
  recreate.
- Changing `TUNNEL_TOKEN` in `.env.cloudflare` requires recreating
  `cloudflared`; restarting alone does not reload the env file. Changing the
  Cloudflare dashboard route applies through the remote tunnel config without
  a container restart.

### 3.1 Environment reference

`.env` is the live configuration. `.env.example` is the committed template. Do
not print or commit `.env`. Quote values containing spaces, `#`, or `$`:

```dotenv
OPENCODE_API_KEY='sk-example#value'
```

#### OpenCode Go

| Variable | Required | Meaning |
|---|---|---|
| `OPENCODE_API_KEY` | For cloud | OpenCode key. Compose maps it to `OPENCODE_GO_API_KEY`. Blank disables cloud chat and cloud embeddings. Existing `OPENCODE_GO_API_KEY` files still work through a Compose fallback. |
| `OPENCODE_GO_MESSAGES_MODELS` | No | Comma-separated IDs served only on the Anthropic-native `/messages` route. Default `qwen3.7-max,qwen3.8-flash,qwen4-max,qwen3.8-max`. |
| `OPENCODE_GO_BASE_URL` | No | Default `https://opencode.ai/zen/go/v1`. |

The cloud allowlist, names, context limits, and prices live in
`config/gomodel/config.yaml` (`opencode_go`). Do not set `OPENCODE_GO_MODELS`;
an env list replaces the YAML list and drops metadata.

#### Local model switch

| Variable | Required | Meaning |
|---|---|---|
| `LOCAL_MODEL_ALIAS` | No | One client-facing name for both local engines. Default `qwen3.8-flash-next`. |
| `LOCAL_ENGINE` | No | `basalt` (default) or `vllm`. Must match the uncommented engine block. |

#### vLLM

| Variable | Required | Meaning |
|---|---|---|
| `VLLM_BASE_URL` | For local vLLM | Endpoint including `/v1`. Bundled value: `http://host.docker.internal:8000/v1`. External vLLM: `http://<vllm-host-or-ip>:8000/v1`. |
| `VLLM_MODEL` | For local vLLM | Canonical Hugging Face repo path, `nvidia/Qwen3.8-Flash-Next-FP4-Local`. Keep upstream casing; this is not the API model ID. |
| `VLLM_MODELS_MODE` | No | No longer read. The local list and `chat` mode live in `config/gomodel/config.yaml`. |
| `VLLM_IMAGE` | No | Bundled vLLM image and downloader image. Default `eugr/spark-vllm-b12x:latest`; pin a digest for reproducibility. |
| `VLLM_HF_CACHE` | No | Host Hugging Face cache. Default `$HOME/.cache/huggingface`; use an absolute path if set. |
| `VLLM_UID` / `VLLM_GID` | No | Host UID/GID used by the one-shot downloader to repair cache ownership. Default `1000:1000`. |
| `VLLM_API_KEY` | No | Set the same value for GoModel and vLLM to require auth. Blank disables auth. Bundled image protects every route except `/health`, `/ping`, `/load`, and `/version`; stock vLLM protects only `/v1`. |
| `HF_TOKEN` | No | Do not store in `.env`: GoModel receives every variable from that file. Export it in the shell for `vllm-download` only. |

Do not set `VLLM_MODELS`; it would shadow the YAML allowlist and drop metadata.

#### Basalt

| Variable | Required | Meaning |
|---|---|---|
| `BASALT_IMAGE` | No | Local image tag. Default `localme/basalt:3bb4f956`; build with `docker compose build basalt`. |
| `BASALT_CUDA_TAG` | No | CUDA base image tag. Default `13.0.3`. |
| `BASALT_BUILD_REPO` / `BASALT_BUILD_COMMIT` | No | Fork URL and full commit SHA. Defaults pin `dingzhao100/basalt-arm-sm121-dgxspark` at `3bb4f956ae0752f4d0c460d922ce24baa9fc018e`. |
| `BASALT_BUILD_JOBS` | No | Compile jobs. Default `4`, safe beside a resident engine; raise only after stopping the active engine. |
| `BASALT_MODEL_HOST_DIR` | No | Host directory containing the `.basalt` pack. Default `$HOME/models/basalt`; mounted read-only at `/models`. |
| `BASALT_MODEL_FILE` | No | Pack file name. Default `Qwen3.8-FN-NVFP4-DQ6_K.basalt`. |
| `BASALT_MAX_CONTEXT` | No | Context per slot. Default `262144`; each slot gets full context. |
| `BASALT_PARALLEL` | No | Concurrent slots, 2..8. Default and minimum `2`; entrypoint refuses `1`. |
| `BASALT_KV` | No | `int8` default or `q4_0` fallback. `k8v4` and `nvfp4` are invalid with this pin. |
| `BASALT_API_KEY` | Yes for Basalt | Internal credential shared by GoModel and Basalt. Blank makes GoModel skip the provider declaration. Generate with `openssl rand -hex 32`. |
| `BASALT_BASE_URL` | No | GoModel-to-Basalt endpoint. Default `http://basalt:8080/v1`; keep `/v1`. |
| `BASALT_UMA_CAP_GIB` | No | Optional cap on the fork's MemAvailable expert-cache sizing. Leave unset to use all available memory. |
| `BASALT_UMA_CF` | Never set | Hardcoded `1` in Compose. Never set `0`; the entrypoint refuses it and the MemAvailable patch is required on the GB10. |

Do not set `BASALT_MODELS`; it would shadow the YAML allowlist and drop
metadata.

#### Local embeddings

| Variable | Required | Meaning |
|---|---|---|
| `EMBED_IMAGE` | No | Local image tag. Default `localme/embed:1579b025`; build with `docker compose build qwen-embed`. |
| `EMBED_CUDA_TAG` / `EMBED_BUILD_REPO` / `EMBED_BUILD_COMMIT` / `EMBED_CUDA_ARCH` | No | llama.cpp build inputs. Defaults pin upstream commit `1579b02545274244eb159d204218d8dfab37baf0` (release `v1.1.1`) on CUDA `13.0.3` for `sm_121`. |
| `EMBED_BUILD_JOBS` | No | Compile jobs. Default `4`, safe beside resident Basalt; raise only after stopping the active engine. |
| `EMBED_MODEL_HOST_DIR` | No | Host directory containing the GGUF. Default `$HOME/models/embedding`; mounted read-only at `/models`. |
| `EMBED_MODEL_FILE` | No | GGUF file. Default `Qwen3-Embedding-4B-Q5_K_M.gguf`. Q4_K_M is the lower-memory fallback; Q8_0 is higher quality. |
| `EMBED_MODEL_ALIAS` | No | Served model ID at llama.cpp and through GoModel (`local_embed/<id>`). Default `qwen3-embedding-4b`. |
| `EMBED_API_KEY` | Yes | Internal credential shared by GoModel and `qwen-embed`. Generate with `openssl rand -hex 32`. Blank prevents startup. |
| `EMBED_BASE_URL` | No | GoModel-to-embedding endpoint. Default `http://qwen-embed:8080/v1`; keep `/v1`. |
| `EMBED_CONTEXT` | No | Server context. Default `32768`, must equal the YAML `context_window`. |
| `EMBED_UBATCH` | No | Physical batch. Default `8192`; must be `1..EMBED_CONTEXT`. |
| `EMBED_PARALLEL` | No | Request slots. Entrypoint fixes it at `1`. |
| `EMBED_GPU_LAYERS` | No | Layers to offload. Default `99` (all). Set `0` for CPU-only fallback with vLLM. |
| `EMBED_POOLING` | No | Pooling mode. Default `last`, required by Qwen3-Embedding. |

#### GoModel, Caddy, and runtime

| Variable | Required | Meaning |
|---|---|---|
| `GOMODEL_MASTER_KEY` | Yes | Long random client/dashboard master key. |
| `GOMODEL_PORT` | No | Loopback-only fallback port. Default `8080`. |
| `CADDY_BIND_ADDR` | No | Host interface for port `80`. Default `0.0.0.0`; set a LAN IP for defense in depth. |
| `CADDY_HTTP_PORT` | No | Host port for the edge. Default `80`. |
| `CADDY_ALLOWED_NETWORKS` | No | Space-separated CIDRs Caddy accepts. Default loopback, Docker bridge, RFC1918, and IPv6 private/link-local. Add `100.64.0.0/10` for CGNAT tunnels. |
| `CADDY_VLLM_UPSTREAM` | No | vLLM upstream for `/vllm/*`. Default `host.docker.internal:8000`. |
| `LOG_FORMAT` | No | `text` (default) or `json`. |
| `TZ` | No | Container timezone. Default `UTC`. |

#### Cloudflare Tunnel

Store in `.env.cloudflare` (mode `600`, ignored by git), not in `.env`. Create
it from `.env.cloudflare.example`. The file is only passed to `cloudflared` via
`env_file`. The token is a remotely-managed tunnel credential: rotate it in the
Cloudflare dashboard and disconnect existing replicas if it is ever exposed.

| Variable | Required | Meaning |
|---|---|---|
| `TUNNEL_TOKEN` | Yes for `cloudflared` | Token from Cloudflare dashboard → Networking → Tunnels → tunnel → Overview. Used by `cloudflared tunnel --no-autoupdate run`. Public and private-hostname routes are configured in Cloudflare and target `http://caddy:80`. |

#### Docling Serve

| Variable | Required | Meaning |
|---|---|---|
| `DOCLING_IMAGE` | No | Image. Default `ghcr.io/docling-project/docling-serve-cu13:main` (floating; pin a digest). CPU fallback: `ghcr.io/docling-project/docling-serve-cpu:v1.41.0`. |
| `DOCLING_DEVICE` | No | `cuda`, `cpu`, or `cuda:<n>`. Default `cuda`; set `cpu` with the CPU image. |
| `DOCLING_API_KEY` | No | Optional shared secret sent as `X-Api-Key`. Blank means no auth. |
| `DOCLING_NUM_WORKERS` | No | Local-engine worker threads. Default `2`; lower to `1` if conversions contend or OOM. |
| `DOCLING_LOAD_MODELS_AT_BOOT` | No | `true` warms models at start; default `false` keeps restarts fast. |
| `DOCLING_MAX_SYNC_WAIT` | No | Seconds a synchronous endpoint waits before `504`. Default `300`. |
| `DOCLING_MAX_DOCUMENT_TIMEOUT` | No | Hard per-document cap in seconds. Default `600`. |

Runtime config files bind-mounted into containers live under
`config/<compose-service>/`: `config/caddy/Caddyfile` and
`config/gomodel/config.yaml`. Environment variables still win, with the
model-list exception described above.

## 4. Model catalog, IDs, and pricing

Provider prefixes select the upstream:

| ID | Provider | Mode |
|---|---|---|
| `opencode_go/<model-id>` | OpenCode Go chat | chat |
| `opencode_embed/<model-id>` | OpenCode Go embeddings | embedding |
| `local_embed/qwen3-embedding-4b` | Local llama.cpp | embedding |
| `basalt/qwen3.8-flash-next` | Basalt | chat |
| `vllm/qwen3.8-flash-next` | vLLM | chat |
| `qwen3.8-flash-next` | Virtual redirect to `LOCAL_ENGINE` | chat |

The unqualified name is the client-facing local ID. GoModel returns both
provider-qualified engine IDs and the exact virtual alias. The virtual model has
a `1800` second timeout and a `600` second response-header timeout so long
agent/tool calls are not cut short.

Allowlist behavior:

- `models_mode: allowlist` makes the configured list authoritative.
- Only listed models appear in `/gomodel/v1/models`.
- Any other request returns HTTP `404` with `code: model_not_found`.
- A managed key's `allowed_models` intersects with the provider catalog, so a
  key can see only a subset.
- The master key sees the full catalog, including both embedding models.
- An environment `<PROVIDER>_MODELS` list replaces the YAML list and drops its
  metadata, so do not set one unless intentionally replacing the whole catalog.

Resilience behavior:

- Both local engines use `max_retries: 0`. A stopped engine should fail fast,
  not retry into the same outage.
- The circuit breaker is disabled for both local providers. A breaker left open
  by the engine just stopped must not block the engine just started.
- Basalt retries only `429`, `502`, `503`, and `504` if retries were enabled;
  `400` is deliberately absent so a malformed tool call is never replayed.
- GoModel's Anthropic `/gomodel/v1/messages` route translates into the selected
  OpenAI-compatible provider. It is not another upstream provider.

Current cloud chat allowlist:

`deepseek-v4-pro`, `deepseek-v4.1-flash`, `glm-5.3-flash`, `glm-5.4`,
`mimo-v2.6-flash`, `mimo-v2.6-pro`, `muse-ember-1.1-free`, `qwen3.8-flash`,
`subq-savant-1.4-free`, `qwen4-max`, `qwen3.8-max`.

Cloud embedding: `opencode_embed/qwen3-embedding-8b`.

Local catalog: `local_embed/qwen3-embedding-4b`,
`basalt/qwen3.8-flash-next`, `vllm/qwen3.8-flash-next`, and the exact
`qwen3.8-flash-next` virtual alias. Engine entries remain listed while the
engine is stopped; requests fail rather than fail over.

### Cloud pricing

Prices are USD per million tokens, matching
`GET https://opencode.ai/zen/go/v1/models` and the metadata in
`config/gomodel/config.yaml`. DeepSeek cells are **standard / peak**; peak is
weekdays 01:00-04:00 and 06:00-10:00 UTC.

| Model | Input | Cached input | Output |
|---|---:|---:|---:|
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
`qwen3.8-max` 2.50. Free models are promotional and may change or be restricted
without notice.

GoModel still calls the upstream `/models` endpoint to enrich configured
entries. That call can fail with HTTP `403 Workspace access denied`; the YAML
metadata still applies, so the catalog stays complete. Some upstream models may
be disabled for the workspace or hosted in a region not enabled for the
account. GoModel will accept an allowlisted model and surface the upstream
error; keep the list to models that actually respond.

## 5. Basalt engine

Basalt is the default local engine for the shared `qwen3.8-flash-next` model.
It publishes no host port; GoModel reaches it at `basalt:8080/v1`.

### Why this pin

The image builds `dingzhao100/basalt-arm-sm121-dgxspark` at the full commit
`3bb4f956ae0752f4d0c460d922ce24baa9fc018e`, a short fork branch based on
upstream `63cb68a` (just after v0.4.1). The fork adds:

- Arm64 NEON CPU kernels and compute capability `sm_121` for the GB10.
- The Linux UMA fix that sizes the expert cache from `MemAvailable` instead of
  the misleading `cudaMemGetInfo` reading on integrated Blackwell.
- The `--parallel`, `--slot-full-context`, and `--kv int8|q4_0` behavior this
  runbook depends on.

The image builds only the `qwen4exp` model for `sm_121` on CUDA `13.0.3`. The
Dockerfile fetches the commit by SHA and fails the build if `HEAD` does not
match, so a moved branch cannot silently change the engine.

### Build

Set the internal credential first; without it GoModel skips the Basalt provider
even after the engine starts:

```bash
printf '\nBASALT_API_KEY=%s\n' "$(openssl rand -hex 32)" >> .env
chmod 600 .env
```

Then build. The build needs no GPU and no model file:

```bash
docker compose build basalt
```

The first build is the slow part; later builds reuse the layer cache. Pin the
image tag in `BASALT_IMAGE`. The build accepts `BASALT_CUDA_TAG`,
`BASALT_BUILD_REPO`, `BASALT_BUILD_COMMIT`, and `BASALT_BUILD_JOBS`, but the
defaults are the reviewed pin. The default `BASALT_BUILD_JOBS=4` is deliberate:
nvcc processes are memory-hungry and the host has only about 12-15 GiB free
with a local engine up. Raise it only after stopping the active engine.

### Download the model pack

The pack is `Qwen3.8-FN-NVFP4-DQ6_K.basalt`, `131,681,979,197` bytes
(~122.6 GiB), in `.basalt` format v2. Download only that one file, not the rest
of the repository (about 1.2 TiB of current packs, 2.57 TiB including history):

```bash
mkdir -p "$HOME/models/basalt"
hf download jesdga/Qwen3.8-Flash-Next-Basalt \
  Qwen3.8-FN-NVFP4-DQ6_K.basalt \
  --local-dir "$HOME/models/basalt"
```

If models live elsewhere, set `BASALT_MODEL_HOST_DIR` to that absolute path.
Compose mounts it read-only at `/models`; the pack is never copied into a
writable volume.

### Serving shape

| Setting | Default | Why |
|---|---|---|
| `--max-context` | `262144` | Matches the model's usable long-context window. |
| `--slot-full-context` | on | Each of the two slots gets the whole context, not half. |
| `--parallel` | `2` | Two real slots for agent streams. The entrypoint refuses 1; the fork reports intermittent tool-call `400`s at 4. |
| `--kv` | `int8` | Lossless-enough default at this context. `q4_0` is the only fallback. |
| Speculation | engine default | The pack's MTP drafter stays on with lossless 1-8 token verification. No lossy flags are set. |

Do **not** add `--relaxed-drafting`, `--route-prior`, or `--route-tail-skip`
to the default command: they trade accuracy for speed. `BASALT_KV=k8v4` is
also excluded because this fork lacks shared-window attention across parallel
slots, and `nvfp4` does not exist in this pin. Use `q4_0` only when two full
int8 slots squeeze the expert cache.

At `--parallel 2 --slot-full-context --max-context 262144`, two int8 slots hold
524,288 cells. If both fill, KV growth takes memory from the expert cache; the
engine may start moving experts to the SSD. In that case, stop the stack, set
`BASALT_KV=q4_0`, and switch back to Basalt. Do not lower `--parallel` below 2.

### Memory behavior and fallback

Basalt's start log should show `loaded 68.4GiB` and
`experts live in VRAM 63.3 GiB (100%)`. The engine sizes the cache from the
host's `MemAvailable` because the fork's UMA patch is active
(`BASALT_UMA_CF=1`). The entrypoint refuses `BASALT_UMA_CF=0`; never work around
it.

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
   `--gpu-memory-utilization 0.8` may leave no room for it. If embeddings are
   needed while vLLM is active, set `EMBED_GPU_LAYERS=0` in `.env` first
   (CPU-only). If not needed, omit `qwen-embed` from the start command. Do not
   run both `qwen-embed` and vLLM in GPU mode on this host. When switching back
   to Basalt, restore `EMBED_GPU_LAYERS=99` and recreate `qwen-embed`.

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

All 24,576 experts must be resident: `100%` in VRAM and `0.0 GiB (0%)` from the
SSD. If experts are on the SSD, the UMA sizing is wrong or memory was not
released; see [Troubleshooting](#13-troubleshooting).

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
also prevents a breaker left open by the engine just stopped from blocking the
engine just started. The virtual-model timeout is 1,800 seconds with a
600-second response-header timeout, so long tool-calling agent requests are not
cut short by the gateway's default.

### Migration warning

Do not migrate to upstream Basalt v0.7.3+ yet. Upstream `v0.7.3`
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

## 6. vLLM engine

The `vllm` service is optional and ships as a commented block in
`docker-compose.yml`. Uncomment it and comment out `basalt` when vLLM is
wanted; see [Switching engines](#switching-engines). It runs the same stack as
[`eugr/spark-vllm-docker`](https://github.com/eugr/spark-vllm-docker) in solo
mode:

- Image: `eugr/spark-vllm-b12x:latest` (pin a digest for reproducibility)
- Recipe: `recipes/qwen3.8-flash-next-nvfp4-solo.yaml`
- Model: `nvidia/Qwen3.8-Flash-Next-FP4-Local`
- Host port: `8000` (host networking)
- Runtime: `privileged`, `ipc: host`, all GPUs, 1048576 nofile, unlimited
  memlock

It runs `vllm serve` as the container's foreground process, so Compose owns
restart, logs, health, and graceful shutdown. The cache mounts reuse the
existing host caches:

- `~/.cache/huggingface` -> `/root/.cache/huggingface`
- `~/.cache/vllm`, `~/.cache/flashinfer`, `~/.cache/b12x`
- `~/.triton`, `~/.tilelang`

The service is started with only the shared name, so clients cannot pin a
vLLM-specific ID:

```text
--served-model-name "${LOCAL_MODEL_ALIAS:-qwen3.8-flash-next}"
```

GoModel redirects that name to vLLM when `LOCAL_ENGINE=vllm`. The model is
loaded once; GoModel reaches vLLM at `http://host.docker.internal:8000/v1`.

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

GoModel's vLLM allowlist lives in `config/gomodel/config.yaml`, so the model
stays in the catalog while the engine is stopped. The switch recreates GoModel
with the new `LOCAL_ENGINE`; no other client change is needed.

### Using an external vLLM

The bundled image is the default for the optional service. To use a vLLM
running elsewhere:

1. Do not start the bundled service. Start only the gateway and edge:
   `docker compose up -d gomodel caddy`.
2. Set `VLLM_BASE_URL` to the external endpoint, for example
   `http://<vllm-host-or-ip>:8000/v1`, and `CADDY_VLLM_UPSTREAM` to
   `<vllm-host-or-ip>:8000`.
3. Make the external server serve the shared `LOCAL_MODEL_ALIAS`
   (`qwen3.8-flash-next` by default). Pass that name to
   `--served-model-name`; clients still use it through GoModel.
4. Make sure the external vLLM listens on `0.0.0.0` (not only `127.0.0.1`)
   and that its firewall allows the connection from the Spark.
5. Set `VLLM_API_KEY` to the same value as the external server if it uses
   `--api-key`.
6. Ensure only one process owns port `8000` on the Spark.

## 7. Local embeddings

The always-on `qwen-embed` service runs llama.cpp's `llama-server` against the
official `Qwen/Qwen3-Embedding-4B-GGUF` model. It is additive to the active
generation engine, has no host port, and is reachable inside the Compose
network at `qwen-embed:8080`, the same pattern as Basalt. The client-facing
endpoint is the standard `http://<host>/v1/embeddings`; no Caddy change is
needed. `EMBED_API_KEY` is mandatory and authenticates GoModel to the embedding
service.

### Why llama.cpp and Q5_K_M

llama.cpp is the best fit for the GB10's unified memory because it does not
reserve a fixed GPU percentage. It maps the GGUF with `--load-mode mmap`, uses
one slot, and allocates only the KV cache and compute buffers it needs. Unlike
vLLM, it does not preallocate `--gpu-memory-utilization` away from Basalt, and
unlike a PyTorch/TEI server it does not need BF16 weights or a Python runtime.

The official GGUF sizes are:

| Quant | File size | Approx. resident with 32k context | Use |
|---|---:|---:|---|
| Q4_K_M | 2.33 GiB | ~7.2-7.7 GiB | Absolute-minimum fallback |
| **Q5_K_M** | **2.69 GiB** | **~7.5-8.0 GiB** | **Default: best size/quality balance** |
| Q6_K | 3.08 GiB | ~7.9-8.4 GiB | Small quality step |
| Q8_0 | 3.99 GiB | ~8.8-9.3 GiB | Best quality if memory is not tight |

The served model is `qwen3-embedding-4b` with 2560 output dimensions. The
server context defaults to `32768`, the model's published 32K maximum. The
physical batch remains `8192`; raising `EMBED_UBATCH` increases compute memory
without increasing the usable sequence length. Changing `EMBED_CONTEXT` also
requires updating the provider's `context_window` in
`config/gomodel/config.yaml`.

Observed on the GB10 with the default Q5_K_M file: llama-server uses about
8,008 MiB of GPU memory, and a 32,001-token request succeeds with 2560 output
dimensions. Basalt remains resident at about 71,629 MiB.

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

The `passage: ` and `query: ` examples in AnythingLLM's tooltips are for other
model families; do not use them here. Leaving both blank is valid and still
works, with the small retrieval-quality change Qwen documents when the query
instruction is omitted.

If the deployment sets `GENERIC_OPEN_AI_EMBEDDING_QUERY_PREFIX` through the
container environment, the exact value is:

```text
Instruct: Given a web search query, retrieve relevant passages that answer the query
Query:
```

AnythingLLM prepends the value exactly, including the final colon. Do not set a
passage prefix. If either prefix is changed after documents have been embedded,
re-embed those documents so stored vectors match future queries.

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
`--no-warmup` avoids an extra startup allocation. The service publishes no host
port and has no Caddy route, just like Basalt. GoModel and `qwen-embed` share
`EMBED_API_KEY`.

### Dimensions and MRL

llama.cpp returns the model's full 2560 dimensions and does not implement
OpenAI's `dimensions` truncation. If a vector store needs a smaller
Matryoshka dimension (for example 1024), truncate the returned vector and
renormalize client-side. Do not expect GoModel to do it.

### vLLM and CPU fallback

The vLLM block requests `--gpu-memory-utilization 0.8`, which can leave too
little unified memory for `qwen-embed`. When deliberately switching to vLLM,
either omit `qwen-embed` from the start command, run the embedding server
CPU-only by setting `EMBED_GPU_LAYERS=0`, or lower vLLM's utilization. Basalt
remains the default and has enough headroom for `qwen-embed`.

There is no idle-zero mode: llama.cpp loads the model at startup and stays
resident. That is intentional. The footprint is small next to Basalt, and cold
starts would add latency to every indexing job.

## 8. GoModel gateway

GoModel is the reverse proxy / AI gateway. It runs with `BASE_PATH=/gomodel`,
so its API, health, assets, and dashboard live under `/gomodel/*`. Caddy
additionally rewrites the standard OpenAI surface `/v1/*` onto `/gomodel/v1/*`.

Client surfaces:

- OpenAI-compatible: `/v1/models`, `/v1/chat/completions`, `/v1/responses`,
  `/v1/embeddings`, `/v1/audio/transcriptions`, and related `/v1/*` routes.
- Anthropic-compatible: `/gomodel/v1/messages`.
- Dashboard: `/gomodel/admin/dashboard`.
- Health: `/gomodel/health`; `/gomodel/healthz` is an alias.

Authentication:

- `Authorization: Bearer <master-or-managed-key>`
- `x-api-key: <master-or-managed-key>`

Persistence:

- SQLite at `/app/data/gomodel.db` inside the `gomodel_data` named volume.
- The volume holds dashboard keys, usage records, and the database.
- The dashboard shell is public, but admin data and API operations require
  `GOMODEL_MASTER_KEY` or a managed key with the `admin` API-access group.

Logging:

- `logging.log_audio_bodies: false` keeps audio bytes out of the request log.
- `logging.log_embedding_bodies: false` keeps embedding vectors out of SQLite;
  metadata, status, timing, and usage remain.
- Both require `logging.log_bodies` to remain true for non-audio, non-embedding
  bodies to keep being logged as before.

Provider model metadata:

- `config/gomodel/config.yaml` is the only place that can attach `modes`,
  context limits, and prices cleanly.
- The `vllm`, `basalt`, `local_embed`, `opencode_go`, and `opencode_embed`
  blocks are mounted read-only at `/app/config/config.yaml`.
- Environment variables still win over the file, except that an env
  `<PROVIDER>_MODELS` list replaces the YAML list and drops metadata.

## 9. Caddy edge

Caddy is the only LAN-facing HTTP entry point and the only origin reachable
from the Cloudflare Tunnel connector. HTTP only: port `80` is the sole
published listener, and port `443` is intentionally unpublished and unserved.
Public tunnel traffic uses HTTPS to Cloudflare and plain HTTP from
`cloudflared` to `http://caddy:80` inside the Docker network.

- Root `/` returns `404`.
- `/v1/*` rewrites to `/gomodel/v1/*`.
- `/gomodel/*` proxies to GoModel.
- `/basalt/*` proxies only dashboard assets, health, and read-only data
  endpoints; Basalt's model API is not proxied.
- `/vllm/*` strips the prefix and proxies to `CADDY_VLLM_UPSTREAM`
  (`host.docker.internal:8000` by default). This is an operations escape hatch.
- `/docling/*` strips the prefix and proxies to Docling Serve.
- `/caddy/healthz` returns `ok`.

The LAN guard uses `remote_ip` plus `abort`, ordered before route handlers via
`order abort before handle`. Caddy aborts any source outside
`CADDY_ALLOWED_NETWORKS` without a response body. The default set is loopback,
RFC1918, Docker bridge, and IPv6 private/link-local ranges. Add
`100.64.0.0/10` for CGNAT tunnels. The `tunnel` network is a Docker bridge
(typically in `172.16.0.0/12`), so cloudflared is allowed by the default set.
If `CADDY_ALLOWED_NETWORKS` is narrowed, add the tunnel subnet from
`docker network inspect localme_tunnel`. Caddy sees cloudflared's IP as the
remote address; use Cloudflare Access/rules for public-client identity.

`vLLM` still listens on `0.0.0.0:8000` with host networking. Do not describe
that direct port or `/vllm/*` as the client surface. The isolation phase would
bind vLLM to the Docker bridge and update `CADDY_VLLM_UPSTREAM` to
`172.17.0.1:8000`.

### Security notes

- **No LAN TLS; port `443` stays closed.** On the LAN, master/managed keys,
  prompts, and responses travel over plain HTTP on port `80`. Use a trusted LAN
  or VPN. Caddy never publishes or serves `443`; do not add a TLS listener or
  port mapping. When the Cloudflare Tunnel is used, public clients get HTTPS at
  Cloudflare; the connector-to-Caddy hop is plain HTTP but stays on the private
  Docker network.
- **The master key is powerful.** It can access the admin API and all models.
  Use managed keys from the dashboard for clients and rotate the master key if
  it is exposed.
- **The edge is LAN-gated; public access needs Cloudflare protection.** Caddy
  accepts loopback, Docker bridge, RFC1918, and IPv6 private/link-local sources.
  Compose cannot enforce source-CIDR rules, so do not remove
  `CADDY_ALLOWED_NETWORKS` and expect the port mapping to do it. For stronger
  LAN isolation, bind `CADDY_BIND_ADDR` to a specific LAN IP instead of
  `0.0.0.0`. Tunnel traffic arrives from cloudflared's Docker IP and passes the
  guard; use Cloudflare Access/edge rules for public authentication and protect
  `/gomodel`, `/basalt`, and `/docling` paths. Block `/vllm/*` publicly.
- **Cloudflare Tunnel is outbound-only and Caddy-only.** `cloudflared` joins
  only the private `tunnel` network with Caddy, has no host ports, and its
  published route must target `http://caddy:80`. Do not attach cloudflared to
  the default network or route the tunnel to an internal service. A hostname
  pointed at Caddy exposes every Caddy path unless restricted by Cloudflare
  routes/Access/WAF.
- **The tunnel token is a credential.** Keep `TUNNEL_TOKEN` in
  `.env.cloudflare` (mode `600`, ignored by git), never in `.env` (GoModel
  receives every `.env` variable through `env_file`), documentation, or a
  shell command. Anyone with the token can run a connector for the tunnel.
  Rotate a compromised token in Cloudflare and disconnect existing replicas
  before updating `.env.cloudflare` and recreating `cloudflared`.
- **vLLM is privileged and on the host network.** The container runs
  `privileged` with host networking and host IPC; treat it as host root. Port
  `8000` listens on all host interfaces. When no `VLLM_API_KEY` is set, anyone
  on the LAN can bypass GoModel and call `/v1`, `/invocations`, `/metrics`, and
  `/health`. Keep port `8000` behind a host firewall or on a trusted network,
  and do not expose it to the internet.
- **`VLLM_API_KEY` is a partial layer.** The bundled image authenticates every
  route except `/health`, `/ping`, `/load`, and `/version`; stock vLLM protects
  only the OpenAI `/v1` routes. `/health` stays open either way.
- **The vLLM image is third-party.** Pin `VLLM_IMAGE` to a digest and review
  upstream changes before pulling `latest`.
- **Basalt exposes only its dashboard at the edge.** It has no host port, and
  Caddy proxies only `/basalt/*` dashboard assets, health, and key-protected
  read-only data endpoints. Basalt's model API is not proxied. Set
  `BASALT_API_KEY` and keep `BASALT_UMA_CF=1`.
- **The Basalt image is built from a third-party fork.** The Dockerfile pins
  the full commit SHA and verifies it, but review the fork before rebuilding or
  changing `BASALT_BUILD_COMMIT`. The `.basalt` pack is mounted read-only.
- **`qwen-embed` is internal-only.** It publishes no host port and has no Caddy
  route. `EMBED_API_KEY` is mandatory and authenticates GoModel to llama.cpp,
  but it is an internal credential, not a replacement for GoModel keys. The
  GGUF is mounted read-only and needs no writable volume.
- **vLLM cache data is sensitive.** The host Hugging Face and compile caches
  contain model weights and generated artifacts. Protect them like other local
  data.
- **Docling fetches URLs supplied by the caller.** The `http` source kind makes
  the container request an address chosen by the caller, and it sits on the
  default network. It is reachable only through Caddy's LAN allowlist, and
  request callbacks are disabled to remove that SSRF path. Set
  `DOCLING_API_KEY` to require a key on every call.
- **Docling has one shared secret, not accounts.** `DOCLING_API_KEY` gates the
  whole service; everyone who has it shares the same queue and limits.
- **Docling documents are transient.** Uploads and results live in the
  container's scratch directory, results are single-use, and there is no
  Docling volume, so nothing is retained on the host after a restart.
- **Do not commit `.env` or `.env.cloudflare`.** Both are ignored by
  `.gitignore`. Keep permissions restrictive, for example with `chmod 600` on
  both files.
- **Expose only what you need.** The LAN-facing listener is Caddy on port `80`.
  GoModel is loopback-only on `8080`, Docling has no host port, `qwen-embed` has
  no host port and no Caddy route, and Basalt exposes only its dashboard through
  Caddy. `cloudflared` has no host port and shares only the `tunnel` network
  with Caddy. vLLM remains on `0.0.0.0:8000` until the isolation phase; firewall
  it or bind it to the Docker bridge, then use `/vllm/*` through Caddy. Do not
  expose `/vllm/*` through the Cloudflare Tunnel.

## 10. Docling Serve

The `docling-serve` service runs
[Docling Serve](https://github.com/docling-project/docling-serve) on the GPU. It
converts PDFs, Office documents, HTML, and images into Markdown, HTML, JSON, or
`DoclingDocument`, and is exposed through Caddy at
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

`DOCLING_NUM_WORKERS` defaults to `2`; lower it to `1` if conversions contend
with the active local engine or hit out-of-memory errors. Docling uses the same
GPU as the active local engine, so conversions and inference contend for memory
and compute.

The CUDA image requires NVIDIA driver `>= 580`. The image defaults to
`ghcr.io/docling-project/docling-serve-cu13:main`, which floats because
upstream publishes no release tags for the CUDA builds; pin a digest for
reproducibility. The CPU fallback is:

```dotenv
DOCLING_IMAGE=ghcr.io/docling-project/docling-serve-cpu:v1.41.0
DOCLING_DEVICE=cpu
```

Docling needs no model download for the default pipeline: the layout, table,
and OCR weights are baked into the image at
`/opt/app-root/src/.cache/docling/models`. Optional extra presets download on
first use, which is why the service joins the default network.

Verify:

```bash
docker compose ps docling-serve
curl -fsS http://127.0.0.1/docling/healthz
curl -fsS http://127.0.0.1/docling/ready
curl -fsS http://127.0.0.1/docling/openapi.json | jq -r '.info.title'
```

Expected: the container is `Up (healthy)`, the health endpoints answer, and the
OpenAPI title is `Docling Serve`. To confirm GPU visibility:

```bash
docker compose exec docling-serve python -c \
  "import torch; print(torch.__version__, torch.version.cuda, torch.cuda.is_available(), torch.cuda.get_device_name(0))"
```

Expected on the GB10: a CUDA version and `True` with the device name. If this
reports `False` or `no kernel image is available for execution on the device`,
use the CPU image.

Convert a document synchronously:

```bash
curl -s -X POST http://127.0.0.1/docling/v1/convert/file \
  -F 'files=@./sample.pdf' \
  -F 'to_formats=md' | jq -r '.document.md_content' | head -40
```

Asynchronously, from a URL:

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
which is the quickest way to see whether layout and table detection actually
ran. Results are single-use and expire; re-run the conversion rather than
re-fetching an old `task_id`. When `DOCLING_API_KEY` is set, add
`-H "X-Api-Key: <key>"` to every request; `/docling/health` and
`/docling/ready` stay key-free so the Compose healthcheck keeps working.

Security notes:

- Docling fetches URLs supplied by the caller through the `http` source kind.
  It is reachable only through Caddy's LAN allowlist, and callbacks are
  disabled to remove that SSRF path.
- `DOCLING_API_KEY` is one shared secret, not accounts. Everyone with it shares
  the same queue and limits.
- Uploads and results live in the container's scratch directory, results are
  single-use, and there is no Docling volume, so nothing is retained on the
  host after a restart.

## 11. Operations runbooks

### Cold boot

On a cold boot, start Basalt first and wait for health before starting the
rest. Basalt sizes its expert cache from `MemAvailable`; letting it make that
plan before `qwen-embed` takes its ~8 GiB avoids a reduced initial expert-cache
plan.

```bash
docker compose up -d basalt
docker compose logs -f basalt
# Ctrl-C the log once Basalt reports loaded, then:
docker compose up -d
docker compose ps
```

Expected: `basalt`, `qwen-embed`, `gomodel`, `docling-serve`, `caddy`, and
`cloudflared` are `Up`. vLLM is not started. `cloudflared` needs a valid
`TUNNEL_TOKEN` in `.env.cloudflare`; otherwise it exits/restarts.

### Logs

```bash
docker compose logs -f basalt
docker compose logs -f qwen-embed
docker compose logs -f gomodel caddy
docker compose logs -f docling-serve
docker compose logs -f cloudflared

# After uncommenting the vllm block:
docker compose logs -f vllm
```

### Restart

```bash
docker compose restart basalt
docker compose restart qwen-embed
docker compose restart gomodel caddy
docker compose restart docling-serve
docker compose restart cloudflared

# After uncommenting the vllm block:
docker compose restart vllm
```

Restarting `basalt`, `vllm`, or `qwen-embed` reloads the model, which takes
minutes for the generation engines and a few seconds for embeddings. `restart`
does not reload `.env`, `.env.cloudflare`, or `config/gomodel/config.yaml`.
After changing any of those, recreate the affected containers:

```bash
docker compose up -d --force-recreate basalt
docker compose up -d --force-recreate qwen-embed
docker compose up -d --force-recreate gomodel caddy
docker compose up -d --force-recreate docling-serve
docker compose up -d --force-recreate cloudflared

# After uncommenting the vllm block:
docker compose up -d --force-recreate vllm
```

Changing `BASALT_KV`, `BASALT_PARALLEL`, `BASALT_MAX_CONTEXT`, or
`BASALT_MODEL_FILE` requires recreating Basalt; remember to switch to it first
so vLLM is not resident. Changing `EMBED_CONTEXT`, `EMBED_MODEL_FILE`,
`EMBED_API_KEY`, or another `EMBED_*` value requires recreating `qwen-embed`,
and the GoModel provider must be recreated when `EMBED_BASE_URL`,
`EMBED_MODEL_ALIAS`, or `EMBED_API_KEY` changes.

Editing `providers.vllm` in `config/gomodel/config.yaml` only needs
`docker compose restart gomodel`.

### Cloudflare Tunnel

1. In Cloudflare, confirm the domain/zone is active and open **Networking >
   Tunnels**. Rotate the tunnel token with **Also disconnect existing replicas**
   if it was ever exposed; do not reuse a token shared in chat or logs.
2. Put the current token in `.env.cloudflare` and keep the file mode `600`:

   ```bash
   cp -n .env.cloudflare.example .env.cloudflare
   chmod 600 .env.cloudflare
   # edit TUNNEL_TOKEN=...
   ```

   Do not put the token in `.env`; GoModel reads all of `.env` through
   `env_file`.
3. On the tunnel's **Routes** tab, add a **Published application** route for
   the desired hostname with Service type `HTTP` and Service URL
   `http://caddy:80`. Leave the path blank or restrict paths; do not target any
   other service and do not use `localhost:80`. Saving creates the proxied
   Cloudflare DNS record. For Cloudflare One Client access, add a **Private
   hostname** route instead. Set its origin to `http://caddy:80`; Caddy also
   carries the `openai.barsana.internal` Docker DNS alias on `tunnel` if you
   prefer that origin name. The client device, not the connector, resolves the
   private hostname through Cloudflare One Client.
4. Apply the Compose network/service and start the connector:

   ```bash
   docker compose up -d --force-recreate caddy
   docker compose up -d cloudflared
   docker compose ps caddy cloudflared
   docker compose logs --tail=100 cloudflared
   ```

   Expect `Registered tunnel connection` lines and a Healthy tunnel in
   Cloudflare. Outbound TCP/UDP `7844` may be required if host egress is
   filtered. No router port forwarding is needed.
5. Before relying on the public hostname, protect the full Caddy surface:
   use Cloudflare Access for `/gomodel/*`, `/basalt/*`, and `/docling/*`; set
   `DOCLING_API_KEY` in `.env` and recreate `docling-serve` if Docling is
   reachable; block `/vllm/*` at Cloudflare or keep vLLM off. `/v1/*` still
   requires GoModel keys.

To change the token later, update `.env.cloudflare` and recreate `cloudflared`.
Removing a public or private-hostname route, or an Access policy, is done in
the Cloudflare dashboard and takes effect without recreating the container.

### Upgrade images

```bash
docker compose pull
docker compose up -d --wait --wait-timeout 1800
```

The `vllm` block is commented out by default, so `docker compose pull` skips
it. Uncomment it first if switching to vLLM, then run
`docker compose pull vllm` and start with
`docker compose up -d --wait --wait-timeout 3600`.

GoModel follows `enterpilot/gomodel:latest`. vLLM follows
`eugr/spark-vllm-b12x:latest` by default; pin `VLLM_IMAGE` to a digest if
reproducible pulls matter. Basalt is built locally from the pinned fork;
rebuild it with `docker compose build basalt` after changing
`BASALT_BUILD_COMMIT` or the Dockerfile. `qwen-embed` is built locally from
pinned llama.cpp; rebuild it with `docker compose build qwen-embed` after
changing `EMBED_BUILD_COMMIT` or `docker/embed/Dockerfile`. Docling Serve
follows `DOCLING_IMAGE`, which defaults to the floating
`docling-serve-cu13:main` tag because upstream publishes no release tags for
the CUDA builds; pin a digest to stop `docker compose pull` from moving it
under you. Caddy is pinned (`caddy:2.11.9-alpine`); change the tag deliberately.
`cloudflared` is pinned to `cloudflare/cloudflared:2026.12.0`; change the
tag/digest deliberately. `--no-autoupdate` disables in-container self-updates,
so image updates are manual.

`docker compose pull` pulls every service image, including the roughly 9 GB
Docling CUDA image. To update one service only, name it:
`docker compose pull docling-serve && docker compose up -d docling-serve`.

### Stop

```bash
docker compose down --remove-orphans
```

This stops Basalt, `qwen-embed`, any active vLLM service, `cloudflared`, and
the rest of the stack, disconnects the remote hostname, and frees the GPU.
`--remove-orphans` also removes an engine container whose block is currently
commented out. It keeps the `gomodel_data`, `caddy_data`, `caddy_config`, and
`basalt_data` volumes, including dashboard keys, usage, and future TLS state.
The `.env.cloudflare` token file remains on disk and is not deleted by Compose.
The host Hugging Face, compile, and Basalt engine caches remain on disk. The
`.basalt` model pack and the embedding GGUF are read-only host bind mounts and
are never deleted by Compose.

To delete the remaining data as well:

```bash
docker compose down -v --remove-orphans
```

### Backup and restore

The `gomodel_data` volume holds dashboard keys, usage records, and the SQLite
database. It survives `docker compose down` but not `down -v`,
`docker volume prune`, disk failure, or a host rebuild. Back it up regularly.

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
`~/.cache/flashinfer`, `~/.cache/b12x`, `~/.triton`, and `~/.tilelang` caches
can be regenerated. `docker compose down -v` does not delete these host caches.

## 12. Verification checklist

Run these after a configuration change or a rebuild.

```bash
docker compose config --quiet
docker compose ps

curl -fsS http://127.0.0.1/caddy/healthz
curl -fsS http://127.0.0.1/gomodel/health
curl -fsS http://127.0.0.1/docling/ready
```

Model catalog:

```bash
set -a; . ./.env; set +a
curl -fsS -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  http://127.0.0.1/v1/models | jq -r '.data[].id'
```

Expected: the configured cloud chat IDs, `opencode_embed/qwen3-embedding-8b`,
`local_embed/qwen3-embedding-4b`, `basalt/qwen3.8-flash-next`,
`vllm/qwen3.8-flash-next`, and the exact `qwen3.8-flash-next` alias. The vLLM
entry stays listed even when vLLM is stopped.

Chat:

```bash
curl -fsS http://127.0.0.1/v1/chat/completions \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"qwen3.8-flash-next","messages":[{"role":"user","content":"Reply with exactly: ok"}],"max_tokens":512}' | jq
```

Embeddings:

```bash
curl -fsS http://127.0.0.1/v1/embeddings \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"local_embed/qwen3-embedding-4b","input":"hello"}' \
  | jq '.data[0].embedding | length'
```

Expected: `2560`. For a long-input check, send a roughly 32K-token body and
confirm HTTP `200` and `usage.prompt_tokens` near 32768. The previously
verified test used 143,999 characters / 32,001 tokens and succeeded at 32K
context.

Exposure checks:

```bash
docker port localme-qwen-embed             # no output
docker port localme-cloudflared            # no output
docker port localme-caddy                  # 80/tcp only
ss -ltn | grep -E ':443\b' || echo 443_closed   # no listener
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/qwen-embed   # 404
```

Cloudflare Tunnel checks (replace `<tunnel-host>` with the public hostname):

```bash
docker compose ps caddy cloudflared
docker compose logs --tail=100 cloudflared   # expect Registered tunnel connection
docker network inspect localme_tunnel --format '{{range .Containers}}{{.Name}} {{end}}'
# expect only localme-caddy and localme-cloudflared
docker run --rm --network localme_tunnel busybox:1.37 \
  wget -qO- -T 3 http://openai.barsana.internal/caddy/healthz   # returns ok
curl -fsS https://<tunnel-host>/caddy/healthz
set -a; . ./.env; set +a
curl -fsS -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  https://<tunnel-host>/v1/models | jq -r '.data[].id'
```

From outside the LAN, also confirm `/vllm/*` is blocked or Access-protected
and that admin/Docling paths require the intended Cloudflare Access policy.
`cloudflared` must NOT appear on `localme_default`.

GPU and memory:

```bash
nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv,noheader
docker stats --no-stream --format 'table {{.Name}}\t{{.MemUsage}}' localme-basalt localme-qwen-embed
free -h
```

With Basalt and default embeddings: Basalt around 71-72 GiB GPU, llama-server
around 8 GiB GPU. If experts are on the SSD or memory is below the floor, see
[Troubleshooting](#13-troubleshooting).

## 13. Troubleshooting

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
| GPU out of memory | Other GPU processes or too-large vLLM settings | Stop other GPU workloads; lower `--gpu-memory-utilization`, `--max-model-len`, or `--max-num-seqs` in the compose command. With vLLM active, stop `qwen-embed` or set `EMBED_GPU_LAYERS=0`. |
| `qwen-embed` is unhealthy or restarts | The GGUF is missing, `EMBED_API_KEY` is blank, or the model file name is wrong | Check `docker compose logs qwen-embed`; verify the file under `$HOME/models/embedding` and set `EMBED_MODEL_FILE` / `EMBED_MODEL_HOST_DIR`. The entrypoint refuses a blank key. |
| `/v1/embeddings` returns `401` | GoModel and `qwen-embed` have different `EMBED_API_KEY` values, or the client key is wrong | Use the same `EMBED_API_KEY` for both containers, then recreate `qwen-embed` and `gomodel`; use the GoModel master key or a managed key for the client request. |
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
| Docling returns `401`/`403` after setting `DOCLING_API_KEY` | The client does not send the key | Send `X-Api-Key: <key>` on every request. |
| `/docling/ui/` loads blank or its assets 404 | The URL lost its trailing slash, so relative asset paths resolve against `/` | Use `http://<host>/docling/ui/`, or open `http://<host>/docling` and let it redirect. |
| `/docling/scalar` cannot load the schema | Known upstream limitation: that page requests `/openapi.json` without the prefix | Use `/docling/docs` or `/docling/redoc`, which work under the prefix. |
| Out of memory while converting with vLLM running | Docling and vLLM are competing for unified memory | Set `DOCLING_NUM_WORKERS=1`, or run Docling on the CPU image. |
| `docker pull` for Docling fails with `denied: denied` from `ghcr.io` | A stale `ghcr.io` credential in `~/.docker/config.json` is sent instead of an anonymous token | Run `docker logout ghcr.io` (the image is public), or `docker login ghcr.io` with a current token. |
| `/gomodel/admin` returns `404` | GoModel is running without `BASE_PATH=/gomodel` | Recreate GoModel with the current Compose file. |
| `basalt-entrypoint: model is not readable: /models/...` | Wrong `BASALT_MODEL_HOST_DIR` or file name | Put the pack at `$HOME/models/basalt/Qwen3.8-FN-NVFP4-DQ6_K.basalt`, or set both variables; the mount is read-only. |
| `BASALT_PARALLEL must be between 2 and 8` | Set to 1 or above 8 | Use `2` (the default and minimum) or another value in 2..8. |
| `BASALT_KV must be int8 or q4_0` | `k8v4` or `nvfp4` was requested | Use `int8`; only fall back to `q4_0` if two full slots squeeze the expert cache. |
| `BASALT_UMA_CF must be 1` | `BASALT_UMA_CF=0` was set | Remove it. The MemAvailable patch is required on the GB10. |
| Basalt health stays `starting` for a long time | The model is still loading, or the container is restarting | Follow `docker compose logs -f basalt`; a cold load is slower than a warm one. |
| `experts live in VRAM` is below 100% or `file (SSD)` is nonzero | Not enough free UMA, or the UMA patch is off | Stop vLLM/other GPU work, verify `MemAvailable >= 75 GiB`, keep `BASALT_UMA_CF=1`, and restart Basalt. |
| `400` on a tool call | The fork's intermittent tool-call issue, more likely at 4 slots | Keep `BASALT_PARALLEL=2`. GoModel does not retry `400`; retrying a malformed call would not help. |
| Calls to `qwen3.8-flash-next` fail with an upstream error, but the model is listed | The active engine is stopped, still loading, or unreachable | Wait for health and retry. There is no automatic failover; start the intended engine or follow [Switching engines](#switching-engines). |
| `/gomodel/v1/models` has no `basalt/...` or `qwen3.8-flash-next` | `BASALT_API_KEY` is blank, so GoModel skipped the provider declaration at startup | Set `BASALT_API_KEY` in `.env`, then `docker compose up -d --force-recreate gomodel`. |
| Both `localme-vllm` and `localme-basalt` are running | An engine block was uncommented and started before the other was stopped | Run `docker compose down --remove-orphans`, keep only one engine block uncommented, set `LOCAL_ENGINE` to match, then `docker compose up -d --wait`. |
| Engine start times out or runs out of memory | Another process still holds UMA, or the old engine was not fully stopped | Check `docker stats`, `nvidia-smi`, and `free -h`; wait for `MemAvailable` to reach 75 GiB (Basalt) or 95 GiB (vLLM) before starting. |
| `cloudflared` restarts or tunnel shows Inactive | `TUNNEL_TOKEN` is missing, blank, invalid, or was rotated; `.env.cloudflare` is missing or file permissions/format are wrong | Put the current token in `.env.cloudflare`, then `docker compose up -d --force-recreate cloudflared`; check `docker compose logs --tail=100 cloudflared`. If the token was exposed, rotate it in Cloudflare and disconnect existing replicas first. |
| Public hostname returns `404` or Cloudflare says no route | The tunnel token identifies the connector, but no Published application route exists or the hostname/path does not match | Add or fix the route in **Networking → Tunnels → Routes** with Service URL `http://caddy:80`. Do not add local ingress config for a token-managed tunnel. |
| Public or private hostname returns `502` or connection error | Caddy is unhealthy, not attached to the `tunnel` network, or the route targets `localhost:80`/the wrong service | Use Service URL `http://caddy:80`; confirm `docker network inspect localme_tunnel` shows only Caddy and cloudflared; recreate Caddy after network changes; check `docker compose logs caddy`. |
| Tunnel requests are aborted with no response or Caddy logs the Docker IP | Cloudflared's `tunnel` subnet is outside `CADDY_ALLOWED_NETWORKS` | Keep the default `172.16.0.0/12` or add the subnet from `docker network inspect localme_tunnel`, then recreate Caddy. |
| Public API call redirects to Cloudflare Access login | An Access application protects that path | Send Access service-token headers, add a policy/bypass for `/v1` while keeping GoModel keys, or adjust the Access application. |
| `cloudflared` cannot resolve or reach `gomodel`, `basalt`, `qwen-embed`, or `docling-serve` | Expected: the connector joins only the `tunnel` network shared with Caddy | Do not attach it to the default network. Route only to `http://caddy:80`. |
| `TUNNEL_TOKEN` ended up in `.env` | Main `.env` is loaded into GoModel and other containers through `env_file` | Move the token to `.env.cloudflare`, remove it from `.env`, rotate the token in Cloudflare if exposed, then recreate `gomodel` and `cloudflared`. |

## 14. Change impact matrix

| Change | Also update or verify |
|---|---|
| `LOCAL_MODEL_ALIAS` | Both engines' served names, the GoModel virtual model, client configs, README examples. Recreate `basalt`, `vllm` (if active), and `gomodel`. |
| `LOCAL_ENGINE` | The uncommented engine block in `docker-compose.yml`, the running engine, and the GoModel virtual target. Recreate `gomodel`. |
| `EMBED_CONTEXT` | The `local_embed` provider's `context_window` in `config/gomodel/config.yaml`, README/AGENTS figures, and the `qwen-embed` and `gomodel` containers. |
| `EMBED_UBATCH` | Compute-memory expectations; it must be less than or equal to `EMBED_CONTEXT`. Recreate `qwen-embed`. |
| `EMBED_MODEL_ALIAS` | The local embedding ID in client docs and managed-key allowlists. Recreate `qwen-embed` and `gomodel`. |
| `EMBED_API_KEY` | Both GoModel and `qwen-embed`; recreate both. |
| `EMBED_BASE_URL` | GoModel only; recreate `gomodel`. |
| A provider model list | `config/gomodel/config.yaml`, and never an env `<PROVIDER>_MODELS` list. Recreate `gomodel`. |
| `BASALT_MODEL_ALIAS` | It defaults to `LOCAL_MODEL_ALIAS`; changing it breaks the shared-name guarantee unless both engines follow. Recreate `basalt` and `gomodel`. |
| `BASALT_PARALLEL`, `BASALT_KV`, `BASALT_MAX_CONTEXT` | Basalt memory budget and fallback notes. Recreate `basalt`. |
| `BASALT_BUILD_COMMIT` or Basalt Dockerfile | Image tag/pin, build, and the migration note. Rebuild `basalt`. |
| `BASALT_MODEL_FILE` | Host path and read-only mount. Recreate `basalt`. |
| `VLLM_IMAGE` or vLLM command | Digest pin, host-network assumption, port `8000` exposure, and served name. Recreate `vllm`. |
| `VLLM_BASE_URL` / `CADDY_VLLM_UPSTREAM` | GoModel and Caddy upstreams; recreate `gomodel` and `caddy`. |
| `CADDY_ALLOWED_NETWORKS` | Tunnel source CIDRs. Recreate `caddy`. |
| A Caddy route or port | AGENTS architecture, README endpoint table, and security notes. Recreate `caddy`. |
| `DOCLING_IMAGE`, `DOCLING_DEVICE`, or Docling defaults | README/AGENTS Docling notes and the GPU fallback. Recreate `docling-serve`. |
| Logging policy in `config.yaml` | Confirm vectors and audio are still excluded from SQLite. Restart or recreate `gomodel`. |
| `TUNNEL_TOKEN` / `.env.cloudflare` | Never add it to `.env`. Rotate in Cloudflare if exposed, keep the file mode `600`, and recreate `cloudflared`. Recreate `gomodel` too if the token ever sat in `.env`. |
| `cloudflared` image, command, or network | Keep it outbound-only, no host ports, `--no-autoupdate`, and only on `tunnel` with Caddy. Current image pin: `cloudflare/cloudflared:2026.12.0`. Recreate `cloudflared`. |
| Caddy networks or `tunnel` network | Only Caddy and cloudflared may share `tunnel`; recreate Caddy and cloudflared. Keep Caddy's Docker subnet inside `CADDY_ALLOWED_NETWORKS`. If the `openai.barsana.internal` alias changes, update the Cloudflare route origin and recreate Caddy. |
| Cloudflare public or private-hostname route | Service URL must be `http://caddy:80` (or `http://openai.barsana.internal:80`); configure Access for admin/Docling paths and block `/vllm/*`; update README/AGENTS verification hostname examples. No container recreate needed for dashboard route changes. |
| `.env.example` defaults | Keep aligned with Compose defaults and README/AGENTS counts. |

## 15. Decision log

| Date | Decision | Rationale |
|---|---|---|
| 2026-12-13 | Add local Qwen3-Embedding-4B via llama.cpp (`c4302b1`) | Always-on local embeddings without a fixed GPU reservation beside Basalt. |
| 2026-12-13 | Normalize local model IDs to lowercase with hyphens (`6e3ad0f`) | One consistent client-facing naming rule; version dots retained. |
| 2026-12-13 | Expose only the shared local model name (`4f351a7`) | Clients cannot pin vLLM; one alias routes through `LOCAL_ENGINE`. |
| 2026-12-14 | Raise local embedding context from 8192 to 32768 (`3d02232`) | Use the model's published 32K maximum; keep `EMBED_UBATCH=8192`. |
| 2026-12-14 | Document AnythingLLM prefixes as blank (`6f21c27`) | Qwen wants a newline before `Query:`; AnythingLLM's field is single-line. |
| 2026-12-15 | Add permanent Cloudflare Tunnel connector with token in `.env.cloudflare` | Outbound-only remote access without router port forwarding; connector joins only the private `tunnel` network with Caddy so it can reach only `caddy:80`. Keeping the token out of `.env` prevents GoModel from receiving it through `env_file`. |
| 2026-12-15 | Add the `openai.barsana.internal` Docker DNS alias to Caddy on the `tunnel` network | Gives a Cloudflare private-hostname route a stable origin name while keeping the tunnel restricted to Caddy; the alias is not published to the host or LAN. |
| 2026-12-15 | Keep Caddy HTTP-only and leave port `443` closed | LAN TLS needs a certificate and client trust; remote HTTPS already terminates at Cloudflare. An unused TLS listener or published port would only widen the attack surface. |

Keep this table updated when a behavior or boundary changes. Docs-only commits
do not need an entry unless they change an operating decision.

## 16. Repository map

| File | Purpose |
|---|---|
| `docker-compose.yml` | Basalt (default), `qwen-embed`, optional vLLM, GoModel, Docling Serve, Caddy, and `cloudflared`; named volumes and private `tunnel` network |
| `config/caddy/Caddyfile` | Unified port-80 edge, LAN allowlist, path routing, and the standard `/v1/*` rewrite into GoModel |
| `config/gomodel/config.yaml` | GoModel's local vLLM, Basalt, and local-embedding model lists, the `LOCAL_ENGINE` redirect, and the audio/embedding request-logging policies |
| `docker/basalt/Dockerfile` | Pinned Arm64/sm_121 Basalt build on CUDA 13.0.3 with `qwen4exp` |
| `docker/basalt/entrypoint.sh` | Validates Basalt settings and builds the `basalt serve` command line |
| `docker/embed/Dockerfile` | Pinned Arm64/sm_121 llama.cpp build on CUDA 13.0.3, static llama/ggml libraries |
| `docker/embed/entrypoint.sh` | Validates embedding settings and builds the `llama-server` command line |
| `.env.example` | Configuration template for GoModel, the providers, vLLM, Basalt, local embeddings, Docling Serve, and Cloudflare Tunnel notes |
| `.env.cloudflare.example` | Template for `.env.cloudflare` (tunnel token only; never commit the real file) |
| `.dockerignore` | Keeps `.env`, `.env.cloudflare`, `.git`, models, and local artifacts out of the build context |
| `.gitignore` | Ignores `.env`, `.env.*` (except `.env.example` and `.env.cloudflare.example`), Python bytecode, and local artifacts |
| `README.md` | User-facing setup and usage guide |
| `AGENTS.md` | This maintainer and agent reference |

## Credits

- [GoModel](https://github.com/enterpilot/gomodel) - AI gateway and reverse proxy
- [Caddy](https://github.com/caddyserver/caddy) - unified port-80 edge, LAN allowlist, and path routing
- [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/) - outbound-only remote access to Caddy
- [spark-vllm-docker](https://github.com/eugr/spark-vllm-docker) - DGX Spark vLLM image and recipes
- [vLLM](https://github.com/vllm-project/vllm) - OpenAI-compatible inference server
- [Basalt](https://github.com/jesdga95/basalt) and [the Arm64/sm_121 DGX Spark fork](https://github.com/dingzhao100/basalt-arm-sm121-dgxspark) - default local inference engine
- [Qwen3.8 Flash Next Basalt pack](https://huggingface.co/jesdga/Qwen3.8-Flash-Next-Basalt) - `.basalt` model file
- [llama.cpp](https://github.com/ggml-org/llama.cpp) - local embedding server
- [Qwen3-Embedding-4B-GGUF](https://huggingface.co/Qwen/Qwen3-Embedding-4B-GGUF) - local embedding model weights
- [Docling](https://github.com/docling-project/docling) and [Docling Serve](https://github.com/docling-project/docling-serve) - document conversion pipeline, models, and API server
