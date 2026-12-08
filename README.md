# spark-llm-proxy

Docker Compose stack that runs **GoModel** on port `8080` as the reverse proxy / AI gateway for exactly two upstream providers:

- **OpenCode Go** (cloud)
- **vLLM** (local, bundled in this Compose project) using the [`eugr/spark-vllm-docker`](https://github.com/eugr/spark-vllm-docker) Single Spark Qwen3.8 Flash Next FP4 Local recipe

It also runs **Open WebUI** on port `3000` as a bundled chat UI that is hard-locked to GoModel: every chat goes through the gateway, and the UI cannot add or reach another model provider. vLLM runs as part of the stack on the host network and is managed by Compose.

Two optional, independent browser MCP sidecars are vendored in this repository:
**`codefreedom-web`** (`web_fetch`) and **`codefreedom-chrome`** (Chrome
DevTools MCP). They are not connected to GoModel, Open WebUI, or Caddy.

## Scope

| In scope | Out of scope |
|---|---|
| GoModel container on port `8080` | Building a custom vLLM image |
| OpenCode Go provider | Multi-node vLLM or multiple local models |
| Bundled vLLM container serving Qwen3.8-Flash-Next-FP4-Local | Additional upstream providers (OpenAI, Gemini, Ollama, OpenRouter, etc.) |
| Open WebUI container on port `3000` | A reverse proxy for GoModel inference or TLS termination |
| Caddy sidecar that publishes the UI to loopback/LAN sources | Redis or PostgreSQL |
| Optional `codefreedom-web` fetch-only MCP sidecar | Web search (`web_search`, search engines, parsers) |
| Optional `codefreedom-chrome` Chrome DevTools MCP sidecar | Authentication or TLS on the MCP endpoints |
| `.env` plus per-service runtime config under `config/` | `config.yaml` |
| Dashboard keys and usage persistence | Caddy proxying for vLLM or MCP |
| Open WebUI data persistence | |
| Vendored MCP container source for future CI builds | |

The only extra proxy is a small Caddy sidecar that publishes Open WebUI to loopback and private-network sources. GoModel remains the inference reverse proxy. Caddy does not proxy vLLM or the MCP sidecars.

The Anthropic-compatible `/v1/messages` endpoint is a client-facing protocol, not a third upstream provider: requests still route to `opencode_go` or `vllm`.

## Architecture

```text
Browser ──► Caddy :3000 ──► Open WebUI ──┐
                                         │ internal Docker network
                                         ▼
OpenCode / Claude Code / curl ──────► GoModel :8080
                                         │
                         ┌───────────────┴───────────────┐
                         ▼                               ▼
                   OpenCode Go (cloud)           vllm :8000
                                                 host network
                                                 eugr/spark-vllm-b12x
                                                 Qwen3.8-Flash-Next-FP4-Local
```

GoModel selects the upstream from the model ID prefix:

- `opencode_go/<model-id>` → OpenCode Go
- `vllm/nvidia/Qwen3.8-Flash-Next-FP4-Local` → local vLLM

GoModel also accepts the unqualified upstream ID, but the qualified form is what `/v1/models` returns and is what this README uses.

Open WebUI is a client, not a provider. It has one OpenAI-compatible connection,
`http://gomodel:8080/v1`, and lives only on the `gomodel_internal` network with
GoModel. That network is `internal: true`, so the UI has no route to the
internet, the host, or vLLM. A small Caddy sidecar joins the internal and default
networks, publishes port `3000`, accepts only loopback/private source addresses,
and blocks Open WebUI's Tether/machine endpoints. Caddy does not proxy GoModel
inference traffic.

The bundled vLLM uses host networking and listens on port `8000`. GoModel
reaches it at `http://host.docker.internal:8000/v1`; Open WebUI, which is only on
the internal network, cannot reach it.

The optional MCP sidecars are separate from the inference path:

```text
MCP client ──► 127.0.0.1:8420/mcp ──► codefreedom-web (Camoufox)
MCP client ──► 127.0.0.1:9223/mcp ──► codefreedom-chrome (Chrome DevTools MCP)
MCP client ──► 127.0.0.1:9222      ──► Chrome CDP (direct)
```

They join the Compose default network but are not attached to
`gomodel_internal`, and Caddy does not front them. Their build source lives
under `docker/codefreedom/`; per-service runtime config lives under `config/`.

Compose cannot filter a published port by source CIDR. It can only bind the port
to a host interface (`127.0.0.1`, a LAN IP, or `0.0.0.0`). The private-source
allowlist is therefore enforced by Caddy, not by the Compose port mapping.

## Requirements

- Linux host, such as a DGX Spark GB10
- NVIDIA GPU and driver with a working `nvidia-smi`, plus Docker GPU support (`--gpus all`)
- Docker Engine 20.10+ with Compose v2 (the Compose file uses `host-gateway` and GPU device reservations)
- Ports `8080` (GoModel), `3000` (Open WebUI), and `8000` (vLLM) free on the host
- Optional sidecars: ports `8420` (web MCP), `9222` (Chrome CDP), and `9223` (Chrome MCP) free on the host
- About 18 GB for the vLLM image, 100 GB for the model cache, a few GB for compile caches, and 2 GB for Open WebUI
- Sidecar resources: about 2 GB RAM for `codefreedom-web` and 512 MB shared memory for `codefreedom-chrome`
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
| `OPENCODE_GO_API_KEY` | Yes, for cloud | Your OpenCode Go key. Leave blank to disable the cloud provider. |
| `OPENCODE_GO_MODELS` | No | Comma-separated list of the cloud models you want to expose, for example `glm-5.3,glm-5.4,qwen3.8-flash`. Only these models are served; any other cloud model returns `404 model_not_found`. Leave blank to discover everything the upstream exposes. |
| `OPENCODE_GO_MODELS_MODE` | No | How the list combines with discovery. The Compose default is `allowlist`, which makes the list authoritative. `fallback` and `merge` are also accepted by GoModel. |
| `OPENCODE_GO_BASE_URL` | No | Defaults to `https://opencode.ai/zen/go/v1`. Only change it if you need a different endpoint. |

### vLLM (local)

| Variable | Required | What to put there |
|---|---|---|
| `VLLM_BASE_URL` | Yes, for local | The vLLM OpenAI-compatible endpoint, including `/v1`. The bundled vLLM uses host networking, so use `http://host.docker.internal:8000/v1` on this Spark. For an external vLLM, use `http://<vllm-host-or-ip>:8000/v1`. |
| `VLLM_MODEL` | Yes, for local | The exact `id` returned by the vLLM `/v1/models` endpoint. This is also the model served by the bundled service, currently `nvidia/Qwen3.8-Flash-Next-FP4-Local`. |
| `VLLM_MODELS` | No | Comma-separated list of the local models you want to expose. Falls back to `VLLM_MODEL` when blank. Other vLLM models return `404 model_not_found`. |
| `VLLM_MODELS_MODE` | No | Same as `OPENCODE_GO_MODELS_MODE`. The Compose default is `allowlist`. |
| `VLLM_IMAGE` | No | Image for the bundled vLLM service and the one-shot downloader. Defaults to `eugr/spark-vllm-b12x:latest`; pin the digest for reproducibility. |
| `VLLM_HF_CACHE` | No | Host path for the shared Hugging Face cache. Defaults to `$HOME/.cache/huggingface`. If set, use an absolute path. |
| `VLLM_UID` / `VLLM_GID` | No | Host UID/GID used by the one-shot downloader to repair cache ownership. Defaults to `1000:1000`; find yours with `id -u` and `id -g`. |
| `VLLM_API_KEY` | No | Set the same value for GoModel and vLLM. This protects `/v1` only, not `/invocations`, `/metrics`, or `/health`. |
| `HF_TOKEN` | No | Do not store it in `.env`: `gomodel` receives every variable from that file. Export it in the shell for the downloader only. |

Discover the real model ID directly from vLLM:

```bash
curl -s http://127.0.0.1:8000/v1/models | jq -r '.data[].id'
```

### GoModel gateway

| Variable | Required | What to put there |
|---|---|---|
| `GOMODEL_MASTER_KEY` | Yes | A long random string, for example the output of `openssl rand -hex 32`. Used by clients and the dashboard admin API. |
| `GOMODEL_BIND_ADDR` | No | Host interface for the gateway: `0.0.0.0` (default), a specific LAN IP, or `127.0.0.1` for local-only access. GoModel has no source-CIDR filter. |
| `GOMODEL_PORT` | No | Host port. Defaults to `8080`. |
| `LOG_FORMAT` | No | `text` (default) or `json`. |
| `TZ` | No | Container timezone. Defaults to `UTC`. |

### Open WebUI

| Variable | Required | What to put there |
|---|---|---|
| `OPENWEBUI_GOMODEL_API_KEY` | Yes | A GoModel **managed key** restricted to `opencode_go/*` and `vllm/*`. Create it after GoModel starts (see [Quick start](#quick-start)). Do not use the master key. |
| `OPENWEBUI_SECRET_KEY` | Yes | Random secret for Open WebUI sessions. Generate with `openssl rand -hex 32`. |
| `OPENWEBUI_ADMIN_EMAIL` | Yes | Email for the single admin account created on first start. |
| `OPENWEBUI_ADMIN_PASSWORD` | Yes | Strong password for that admin. Quote it in `.env` if it contains `#`, `$`, or spaces. |
| `OPENWEBUI_ADMIN_NAME` | No | Display name for the admin. Defaults to `Admin`. |
| `OPENWEBUI_BIND_ADDR` | No | Host interface for the UI: `0.0.0.0` (default), a specific LAN IP, or `127.0.0.1` for local-only access. |
| `OPENWEBUI_PORT` | No | Host port for the UI. Defaults to `3000`. |
| `OPENWEBUI_ALLOWED_NETWORKS` | No | Space-separated CIDRs Caddy accepts. Defaults to loopback, `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, and IPv6 private/link-local ranges. Other sources get HTTP `403`. |

Open WebUI does **not** receive `GOMODEL_MASTER_KEY`, `OPENCODE_GO_API_KEY`, or
`VLLM_API_KEY`. It gets only the restricted managed key.

### Browser MCP sidecars (optional)

| Variable | Required | What to put there |
|---|---|---|
| `CODEFREEDOM_WEB_IMAGE` | No | Image for the fetch sidecar. Defaults to `spark-codefreedom-web:local` (built from `docker/codefreedom/web/`). |
| `CODEFREEDOM_WEB_BIND_ADDR` | No | Host interface for the web MCP port. Defaults to `127.0.0.1`. |
| `CODEFREEDOM_WEB_PORT` | No | Host port for the web MCP endpoint. Defaults to `8420`. |
| `CODEFREEDOM_CHROME_IMAGE` | No | Image for the Chrome sidecar. Defaults to `spark-codefreedom-chrome:local` (built from `docker/codefreedom/chrome/`). |
| `CODEFREEDOM_CHROME_BIND_ADDR` | No | Host interface for the CDP and MCP ports. Defaults to `127.0.0.1`. |
| `CODEFREEDOM_CHROME_CDP_PORT` | No | Host CDP port. Defaults to `9222`; maps to container socat port `9220`. |
| `CODEFREEDOM_CHROME_MCP_PORT` | No | Host MCP port. Defaults to `9223`. |
| `CODEFREEDOM_CHROME_PROFILE` | No | Host directory for Chrome's persistent profile. Defaults to `$HOME/.codefreedom/spark-chrome`; must be writable by UID 1000. |

Runtime config files that are bind-mounted into containers live under
`config/<compose-service>/`. The only one today is
`config/open-webui-proxy/Caddyfile`. The MCP sidecars are configured entirely
through the variables above.

### Where to put the values

- **Upstream, gateway, and UI settings:** `.env` in this repository.
- **After editing `.env`:** recreate the affected container so it receives the new environment:

  ```bash
  docker compose up -d --force-recreate gomodel open-webui
  ```

- **vLLM service settings:** changes to `VLLM_IMAGE`, `VLLM_MODEL`, `VLLM_HF_CACHE`, or `VLLM_API_KEY` require `docker compose up -d --force-recreate vllm gomodel`. This reloads the model.
- **Managed client keys and usage:** the GoModel dashboard at `/admin/dashboard`. These are stored in the `gomodel_data` volume, not in `.env`.
- **Open WebUI chats and settings:** the `open_webui_data` volume, not in `.env`.
- **HF token:** keep `HF_TOKEN` out of `.env`, because `gomodel` receives every variable from that file. Export it only for the downloader command.
- **No `config.yaml`.** This stack is env-first by design.

Quote `.env` values that contain spaces, `#`, or `$`. For example:

```dotenv
OPENCODE_GO_API_KEY='sk-example#value'
```

## Quick start

1. Copy the template and generate a master key:

   ```bash
   cp .env.example .env
   openssl rand -hex 32
   ```

   Paste the generated value into `GOMODEL_MASTER_KEY` in `.env`.

2. Set your OpenCode Go key in `.env`:

   ```dotenv
   OPENCODE_GO_API_KEY=sk-...
   ```

3. Confirm the local vLLM values in `.env`:

   ```dotenv
   VLLM_BASE_URL=http://host.docker.internal:8000/v1
   VLLM_MODEL=nvidia/Qwen3.8-Flash-Next-FP4-Local
   VLLM_MODELS=nvidia/Qwen3.8-Flash-Next-FP4-Local
   VLLM_IMAGE=eugr/spark-vllm-b12x:latest
   ```

   The bundled vLLM uses host networking, so GoModel reaches it through
   `host.docker.internal`. For an external vLLM, replace that host with the
   external machine's hostname or IP.

4. Pre-create the host cache directories:

   ```bash
   mkdir -p ~/.cache/{vllm,flashinfer,b12x} ~/.triton ~/.tilelang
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
   curl -fsS http://127.0.0.1:8080/health
   ```

   ```bash
   set -a; . ./.env; set +a
   curl -fsS -X POST http://127.0.0.1:8080/admin/auth-keys \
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

8. Set the Open WebUI secret and admin password in `.env`:

   ```bash
   openssl rand -hex 32
   ```

   Paste the value into `OPENWEBUI_SECRET_KEY`. Choose a strong
   `OPENWEBUI_ADMIN_PASSWORD`; quote it in `.env` if it contains `#`, `$`, or
   spaces.

9. Start the full stack:

   ```bash
   docker compose up -d
   docker compose ps
   ```

   Expected: `vllm`, `gomodel`, `open-webui`, and `open-webui-proxy` are `Up`.
   `vllm` can take several minutes to become healthy; the UI and cloud models
   are available before the local model finishes loading.

10. Verify the gateway and UI:

    ```bash
    curl -fsS http://127.0.0.1:8080/health
    curl -fsS http://127.0.0.1:3000/health
    ```

    ```bash
    set -a; . ./.env; set +a
    curl -fsS -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
      http://127.0.0.1:8080/v1/models | jq -r '.data[].id'
    ```

    Expected: one `opencode_go/*` ID per model in `OPENCODE_GO_MODELS`, plus
    `vllm/nvidia/Qwen3.8-Flash-Next-FP4-Local`. If `OPENCODE_GO_MODELS` is blank,
    GoModel lists everything the upstream exposes. See
    [Model selection](#model-selection-and-allowlists) to choose the list.

11. Open the UI and dashboard:

    ```text
    http://<spark-host>:3000
    http://<spark-host>:8080/admin/dashboard
    ```

    Sign in to the UI with `OPENWEBUI_ADMIN_EMAIL` /
    `OPENWEBUI_ADMIN_PASSWORD`. Sign in to the dashboard with
    `GOMODEL_MASTER_KEY`. Create managed keys for other clients there.

12. Optional: start the browser MCP sidecars:

    ```bash
    mkdir -p "$HOME/.codefreedom/spark-chrome"

    docker compose --profile browser build codefreedom-web codefreedom-chrome
    docker compose --profile browser up -d codefreedom-web codefreedom-chrome
    docker compose ps codefreedom-web codefreedom-chrome
    ```

    `docker compose up -d` does not start them because they are gated behind
    the `browser` profile. See
    [Browser MCP sidecars](#browser-mcp-sidecars-optional).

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

Verify it directly:

```bash
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/v1/models | jq -r '.data[].id'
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

1. Do not start the bundled service. Start only the gateway and UI:
   `docker compose up -d gomodel open-webui open-webui-proxy`.
2. Set `VLLM_BASE_URL` to the external endpoint, for example
   `http://<vllm-host-or-ip>:8000/v1`.
3. Make sure the external vLLM listens on `0.0.0.0` (not only `127.0.0.1`) and
   that its firewall allows the connection from the Spark.
4. Set `VLLM_API_KEY` to the same value as the external server if it uses
   `--api-key`.
5. Ensure only one process owns port `8000` on the Spark.

## Reverse-proxy behavior

GoModel is the inference reverse proxy:

- **Ingress:** port `8080` on the host.
- **OpenAI-compatible routes:** `/v1/models`, `/v1/chat/completions`, `/v1/responses`, `/v1/embeddings`, and related `/v1/*` routes.
- **Anthropic-compatible route:** `/v1/messages`.
- **Provider selection:** the model ID prefix selects the upstream (`opencode_go/...` or `vllm/...`).
- **Authentication:** `Authorization: Bearer <master-or-managed-key>` or `x-api-key: <master-or-managed-key>`.
- **Persistence:** SQLite at `/app/data/gomodel.db` inside the `gomodel_data` named volume.

The only other proxy is the Caddy sidecar that publishes Open WebUI on port
`3000`. It does not proxy GoModel traffic. It forwards the UI to
`open-webui:8080`, accepts only loopback/private source addresses, and returns
`404` for `/api/v1/tether*` and `/api/v1/machines*`, closing Open WebUI's
bring-your-own-connection paths. Non-private sources get `403 Forbidden`.

**vLLM is not behind Caddy.** It uses host networking on port `8000`, and
GoModel is its only client at `http://host.docker.internal:8000/v1`. The
optional MCP sidecars are also not behind Caddy: clients connect directly to
`127.0.0.1:8420/mcp` and `127.0.0.1:9223/mcp`. Caddy is the Open WebUI edge,
not a general-purpose ingress.

Caddy sees host-published traffic as the Docker bridge gateway (`172.16.0.0/12`),
so requests from the Docker host and the LAN are allowed. A request from a
public source is rejected unless you deliberately add that source to
`OPENWEBUI_ALLOWED_NETWORKS`.

No separate reverse proxy is included for GoModel inference or vLLM. If you
need TLS termination or a public hostname, put an external reverse proxy
(Caddy, nginx, Traefik, or a load balancer) in front of ports `8080` and `3000`
in a later phase. It must forward `/v1`, `/admin`, and `/health` for GoModel
and preserve the `Authorization` or `x-api-key` header. Do not add a proxy in
front of vLLM or the MCP sidecars without adding authentication first.

## Open WebUI (GoModel-only UI)

Open WebUI is a chat UI bundled with the stack. It is a client, not a provider:
every model request goes through GoModel, and the UI cannot add or reach another
model provider.

### Hard lock

The lock has four layers:

1. **One model backend.** `OPENAI_API_BASE_URL=http://gomodel:8080/v1` is the
   only OpenAI-compatible connection. Ollama is disabled
   (`ENABLE_OLLAMA_API=false`).
2. **Environment wins.** `ENABLE_PERSISTENT_CONFIG=false` makes the env vars
   authoritative. Admin UI changes apply only to the running session and revert
   on restart. This is intentional.
3. **No bypass paths.** `ENABLE_WEBSOCKET_SUPPORT=false` hides Tether, and the
   Caddy sidecar blocks `/api/v1/tether*` and `/api/v1/machines*` with `404`.
   Caddy also rejects source addresses outside loopback and RFC1918.
4. **No network route.** Open WebUI is attached only to `gomodel_internal`
   (`internal: true`). It cannot reach the internet, the host, or vLLM; it can
   reach only GoModel and Caddy on that network.

Authentication is also locked down: `ENABLE_SIGNUP=false`,
`DEFAULT_USER_ROLE=pending`, and a single admin is created from
`OPENWEBUI_ADMIN_EMAIL` / `OPENWEBUI_ADMIN_PASSWORD` on first start.

The UI's GoModel credential is a managed key limited to `opencode_go/*` and
`vllm/*` with standard API access only. It cannot use the GoModel admin API, and
it does not see providers added later unless they are explicitly allowed.

### Why the full image

The stack pins `openwebui/open-webui:0.13.5` (full, not `-slim`). The full image
bundles the embedding model needed to start on an isolated network. The slim
image tries to download the embedding model and hangs when there is no internet.
`OFFLINE_MODE=true` also disables update checks and runtime installs.

### Model selection and allowlists

You choose the catalog. The stack does not auto-populate it.

`OPENCODE_GO_MODELS` is the list of cloud models served by GoModel, and
`VLLM_MODELS` is the equivalent for the local provider. When a list is
non-empty, the Compose defaults (`OPENCODE_GO_MODELS_MODE=allowlist` and
`VLLM_MODELS_MODE=allowlist`) make it authoritative:

- Only listed models appear in `/v1/models` and in Open WebUI.
- Requests for any other model return HTTP `404` with
  `code: model_not_found`.
- Add or remove IDs in `.env`, then recreate GoModel:

  ```bash
  docker compose up -d --force-recreate gomodel
  ```

- The current local setup pins the 15 cloud models enabled in the OpenCode
  workspace, plus `vllm/nvidia/Qwen3.8-Flash-Next-FP4-Local`.

Leaving a list blank disables the allowlist and lets GoModel discover the
provider's models. For the cloud provider, discovery can be unreliable:
OpenCode Zen's `/models` endpoint currently returns HTTP `403`
`Workspace access denied` when called with `Authorization: Bearer`, which is how
GoModel discovers models. In that case GoModel falls back to a built-in subset
of 15 cloud models. Chat still works with Bearer auth; only discovery is
affected.

If you leave the cloud list blank and want to know which IDs the upstream
currently advertises, query it directly with `x-api-key` (this is informational;
copy only the models you want into `.env`):

```bash
curl -s https://opencode.ai/zen/go/v1/models \
  -H "x-api-key: $OPENCODE_GO_API_KEY" | jq -r '.data[].id'
```

Some upstream models may still be disabled for the workspace or hosted in a
region you have not enabled. GoModel will accept a model that is in your
allowlist and then surface the upstream error; it cannot make a disabled model
work. Keep the list to models that actually respond for your account.

### Verify the lock

```bash
# The UI is healthy through Caddy.
curl -fsS http://127.0.0.1:3000/health

# Tether and machine endpoints are blocked.
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:3000/api/v1/tether
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:3000/api/v1/machines
# Expected: 404 for both.

# Non-private sources are rejected by Caddy.
# From a host outside 127/8, 10/8, 172.16/12, and 192.168/16:
curl -s -o /dev/null -w '%{http_code}\n' http://<spark-host>:3000/health
# Expected: 403.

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
  curl -sS -o /dev/null -w '%{http_code}\n' http://gomodel:8080/health
# Expected: 200.
```

To test the config lock, change the OpenAI base URL in
**Admin > Settings > Connections**, then restart:

```bash
docker compose restart open-webui
```

The connection must return to `http://gomodel:8080/v1` after the restart.

### Data and limits

- Open WebUI data is stored in `open_webui_data` at `/app/backend/data`
  (SQLite database, chats, uploads, and the embedding cache).
- The admin account is created only when the database has no users. Changing
  `OPENWEBUI_ADMIN_PASSWORD` later does not update an existing admin.
- The UI has no internet access by design. Features that require external
  services (web search, update checks, community sharing) are disabled or
  unavailable.
- There is no TLS on port `3000`. Bind to `127.0.0.1` or put a TLS proxy/VPN in
  front for remote access.

## Browser MCP sidecars (optional)

Two standalone MCP sidecars provide browser access to MCP clients. They are
independent of the inference stack: no GoModel, Open WebUI, Caddy, or proxy
integration, and no shared network with the UI.

| Service | Endpoint | Purpose |
|---|---|---|
| `codefreedom-web` | `http://127.0.0.1:8420/mcp` | Fetch page text with Camoufox |
| `codefreedom-chrome` | `http://127.0.0.1:9223/mcp` | Chrome DevTools MCP (29 tools) |
| `codefreedom-chrome` | `http://127.0.0.1:9222` | Chrome CDP for Playwright/Puppeteer |

Both services are profile-gated. The default `docker compose up -d` does not
build or start them.

### Build and start

```bash
mkdir -p "$HOME/.codefreedom/spark-chrome"

docker compose --profile browser build codefreedom-web codefreedom-chrome
docker compose --profile browser up -d codefreedom-web codefreedom-chrome
docker compose ps codefreedom-web codefreedom-chrome
```

The images are built locally from the vendored source by default. After the
next-phase CI workflow publishes images, set `CODEFREEDOM_WEB_IMAGE` and
`CODEFREEDOM_CHROME_IMAGE` to the published references.

Chrome runs as UID `1000`. The host profile directory must be writable by UID
1000, or Chrome exits with `Failed to create a ProcessSingleton`:

```bash
stat -c '%u:%g' "$HOME/.codefreedom/spark-chrome"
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
        "url": "http://127.0.0.1:8420/mcp",
        "oauth": false,
        "protocol": "legacy"
      },
      "chrome-devtools": {
        "type": "remote",
        "url": "http://127.0.0.1:9223/mcp",
        "oauth": false,
        "protocol": "legacy"
      }
    }
  }
}
```

`protocol: "legacy"` is required for these Streamable HTTP servers. The old
top-level `mcp` server entries are the V1 format.

### Claude Code

```bash
claude mcp add --transport http web-fetch http://127.0.0.1:8420/mcp
claude mcp add --transport http chrome-devtools http://127.0.0.1:9223/mcp
```

### `web_fetch` behavior

`codefreedom-web` exposes exactly one tool:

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
docker compose logs -f codefreedom-web
docker compose logs -f codefreedom-chrome

docker compose restart codefreedom-web codefreedom-chrome

docker compose --profile browser build --no-cache codefreedom-web codefreedom-chrome
docker compose --profile browser up -d codefreedom-web codefreedom-chrome

docker compose stop codefreedom-web codefreedom-chrome
```

Health checks:

```bash
docker compose ps codefreedom-web codefreedom-chrome
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8420/mcp  # 406 is expected
curl -fsS http://127.0.0.1:9222/json/version
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:9223/mcp  # 400 is expected
```

### Security

- Neither endpoint has authentication. Both bind to `127.0.0.1` by default.
- Do not publish them to `0.0.0.0` or an untrusted network.
- Chrome DevTools MCP can inspect and modify any data in the browser. Treat it
  as full control of the browser profile.
- Fetched pages are untrusted content. Prompt-injection text in a page is still
  untrusted input to the calling agent.
- The Chrome profile contains cookies and local storage. Protect
  `$HOME/.codefreedom/spark-chrome` like other local credentials.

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
         "name": "Spark GoModel",
         "env": ["GOMODEL_API_KEY"],
         "package": "@opencode/ai/providers/openai-compatible",
         "settings": {
           "baseURL": "http://spark.local:8080/v1"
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

3. Replace `spark.local` with the Spark's hostname or IP. If OpenCode runs on the Spark itself, use `http://127.0.0.1:8080/v1`.

4. The cloud model entry is an example. List the real IDs and use the ones you want:

   ```bash
   set -a; . ./.env; set +a
   curl -s -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
     http://127.0.0.1:8080/v1/models | jq -r '.data[].id'
   ```

   The OpenCode reference is `gomodel/<key>`; the `modelID` field is the ID sent to GoModel. For example, `gomodel/qwen3.8-flash-next` sends `vllm/nvidia/Qwen3.8-Flash-Next-FP4-Local`.

## Optional: Claude Code

Claude Code can use GoModel's Anthropic-compatible endpoint. This is a client protocol, not an additional provider: requests still route to `opencode_go` or `vllm`.

```bash
export ANTHROPIC_BASE_URL=http://spark.local:8080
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
  http://127.0.0.1:8080/v1/models | jq
```

### Chat with the local vLLM

```bash
set -a; . ./.env; set +a
curl -fsS http://127.0.0.1:8080/v1/chat/completions \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "vllm/nvidia/Qwen3.8-Flash-Next-FP4-Local",
    "messages": [{"role": "user", "content": "Reply with exactly: ok"}],
    "max_tokens": 16
  }' | jq
```

### Chat with OpenCode Go

Replace `<cloud-model>` with an ID from `/v1/models`:

```bash
set -a; . ./.env; set +a
curl -fsS http://127.0.0.1:8080/v1/chat/completions \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "opencode_go/<cloud-model>",
    "messages": [{"role": "user", "content": "Reply with exactly: ok"}],
    "max_tokens": 16
  }' | jq
```

### Anthropic-compatible request

```bash
set -a; . ./.env; set +a
curl -fsS http://127.0.0.1:8080/v1/messages \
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
http://<spark-host>:8080/admin/dashboard
```

- Log in with `GOMODEL_MASTER_KEY`.
- Create managed keys for individual clients or tools.
- Managed keys and usage records persist in the `gomodel_data` named volume.
- Admin API calls require `Authorization: Bearer <GOMODEL_MASTER_KEY>`.

The dashboard shell is public, but admin data and API operations require the master key.

## Operations

### Logs

```bash
docker compose logs -f vllm
docker compose logs -f gomodel
docker compose logs -f open-webui open-webui-proxy
docker compose logs -f codefreedom-web codefreedom-chrome
```

### Restart

```bash
docker compose restart vllm
docker compose restart gomodel
docker compose restart open-webui open-webui-proxy
docker compose restart codefreedom-web codefreedom-chrome
```

Restarting `vllm` reloads the model, which takes minutes. `restart` does not
reload `.env`. After changing `.env`, recreate the affected containers:

```bash
docker compose up -d --force-recreate vllm
docker compose up -d --force-recreate gomodel open-webui
```

### Upgrade images

```bash
docker compose pull
docker compose up -d
```

GoModel follows `enterpilot/gomodel:latest`. vLLM follows
`eugr/spark-vllm-b12x:latest` by default; pin `VLLM_IMAGE` to a digest if you
want reproducible pulls. Open WebUI and Caddy are pinned
(`openwebui/open-webui:0.13.5` and `caddy:2.11.9-alpine`); change the tags in
`docker-compose.yml` deliberately when you want a newer UI or proxy. Back up
`open_webui_data` before a major Open WebUI upgrade.

### Stop

```bash
docker compose down
```

This stops vLLM and frees the GPU, and keeps the `gomodel_data`,
`open_webui_data`, and `codefreedom_web_data` volumes, including dashboard
keys, usage, chats, UI accounts, and the Camoufox profile. The host Hugging
Face and compile caches remain on disk. The Chrome profile is a host bind
mount at `$HOME/.codefreedom/spark-chrome` by default.

To delete all data as well:

```bash
docker compose down -v
```

### Backup the data volumes

Stop the container first so SQLite is not writing during the copy:

```bash
docker compose stop gomodel open-webui
docker run --rm \
  -v spark-llm-proxy_gomodel_data:/data \
  -v "$PWD":/backup \
  alpine tar czf /backup/gomodel-data.tgz -C /data .
docker run --rm \
  -v spark-llm-proxy_open_webui_data:/data \
  -v "$PWD":/backup \
  alpine tar czf /backup/openwebui-data.tgz -C /data .
docker compose start gomodel open-webui
```

Restore by stopping the containers and extracting the archives back into the
volumes. Stop `open-webui` before restoring its volume; the Caddy proxy can stay
up.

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
| `/v1/models` has no `opencode_go/...` entries | `OPENCODE_GO_API_KEY` is blank or invalid | Set a valid key in `.env`, then `docker compose up -d --force-recreate gomodel`. |
| `/v1/models` has no `vllm/...` entries | vLLM is unreachable, or `VLLM_BASE_URL`/`VLLM_MODEL` is blank | Check `docker compose ps vllm`, test `curl http://127.0.0.1:8000/v1/models`, check `.env`, then recreate GoModel. |
| Local chat fails but the model is listed | GoModel can list the model before vLLM is ready, or the model ID does not match | Wait for vLLM to finish loading, then retry. Confirm `VLLM_MODEL` matches the vLLM `/v1/models` ID exactly. |
| `connection refused` to vLLM | vLLM is stopped, crashed, or did not bind port `8000` | Check `docker compose logs vllm` and `ss -ltnp \| grep ':8000'`. Restart with `docker compose up -d vllm`. |
| Port `8000` already in use | The old `vllm_node`/launch script or another service owns the port | Stop it (`docker stop vllm_node` or Ctrl-C the launcher), then `docker compose up -d vllm`. Do not run both. |
| `vllm` container is restarting | Port conflict, GPU not visible, model download failure, or OOM | Check `docker compose logs --tail=200 vllm`; verify `nvidia-smi`, the model cache, and that port `8000` is free. |
| vLLM stays unhealthy for a long time | Cold AOT compile or model loading | Warm starts take about 4 minutes; cold starts can take much longer. Watch `docker compose logs -f vllm` for startup progress. |
| Model download fails | Missing `HF_TOKEN` for a gated model, network failure, or disk full | Export `HF_TOKEN` for the downloader, check `df -h`, then rerun `docker compose --profile setup run --rm vllm-download`. |
| GPU out of memory | Other GPU processes or too-large vLLM settings | Stop other GPU workloads; lower `--gpu-memory-utilization`, `--max-model-len`, or `--max-num-seqs` in the compose command. |
| vLLM returns `401` | `VLLM_API_KEY` is set on the server but not in GoModel, or the values differ | Set the same `VLLM_API_KEY` in `.env`, then recreate `vllm` and `gomodel`. |
| Cache permission errors | Root-owned files from a previous container | Run the downloader to repair ownership, or `sudo chown -R "$(id -u):$(id -g)" ~/.cache/huggingface`. |
| Dashboard loads but data requests fail | Not logged in, or the master key is wrong | Log in with `GOMODEL_MASTER_KEY`. Admin API calls need `Authorization: Bearer <master-key>`. |
| `.env` changes have no effect | The container was restarted instead of recreated | Run `docker compose up -d --force-recreate gomodel open-webui`. |
| Port `8080` already in use | Another service is bound to the port | Change `GOMODEL_PORT` in `.env`, then recreate the container. |
| Open WebUI shows fewer cloud models than expected | `OPENCODE_GO_MODELS` restricts the list, or discovery returned 403 and GoModel fell back to its built-in 15 | Edit `OPENCODE_GO_MODELS` (see [Model selection](#model-selection-and-allowlists)), then `docker compose up -d --force-recreate gomodel`. |
| A model returns `404 model_not_found` | The model is not in the provider allowlist | Add the exact ID to `OPENCODE_GO_MODELS` or `VLLM_MODELS`, then recreate GoModel. |
| Open WebUI exits at startup | `OPENWEBUI_GOMODEL_API_KEY`, `OPENWEBUI_SECRET_KEY`, or `OPENWEBUI_ADMIN_PASSWORD` is blank | Check `docker compose logs open-webui`, fill `.env`, then `docker compose up -d --force-recreate open-webui`. |
| Login fails after changing `OPENWEBUI_ADMIN_PASSWORD` | The admin is created only when the database has no users | Use the original password, or reset `open_webui_data` (destructive). |
| Admin UI changes revert after restart | Expected with `ENABLE_PERSISTENT_CONFIG=false` | This is the lock. Change the environment in `.env` and recreate the container. |
| Cannot add a provider or use Tether | Intended; Tether and machine endpoints are blocked, and the UI has no internet | Add providers in GoModel, not in Open WebUI. |
| Port `3000` already in use | Another service is bound to the port | Change `OPENWEBUI_PORT` in `.env`, then recreate `open-webui-proxy`. |
| `502 Bad Gateway` from Caddy | Open WebUI is still starting or unhealthy | Wait for `docker compose ps` to show healthy, then check `docker compose logs open-webui`. |
| `403 Forbidden` from Caddy | The client source address is not in `OPENWEBUI_ALLOWED_NETWORKS` | Connect from the LAN/loopback, add the source CIDR to `OPENWEBUI_ALLOWED_NETWORKS`, or use a tunnel that presents a private/loopback source. Recreate `open-webui-proxy`. |
| Open WebUI model request returns `403` | The managed key does not allow that model or admin API | The UI key is limited to `opencode_go/*` and `vllm/*` with standard access. |
| `codefreedom-web` is unhealthy | The MCP server is still starting, or port `8420` is in use | Startup takes about 20–30 seconds. Check `docker compose logs codefreedom-web`; change `CODEFREEDOM_WEB_PORT` if the host port is taken. |
| Chrome exits with `Failed to create a ProcessSingleton` | The host profile directory is not writable by UID 1000 | `mkdir -p "$HOME/.codefreedom/spark-chrome"` and `chown` it to `1000:1000` if needed. |
| Chrome MCP on `9223` is unreachable | Chrome or `mcp-proxy` failed to start, or the port is already in use | Check `docker compose logs codefreedom-chrome` and `docker compose ps codefreedom-chrome`; change `CODEFREEDOM_CHROME_MCP_PORT` if needed. |
| `web_fetch` returns `HTTP fetch blocked or empty` | Plain HTTP was requested with `use_browser: false` and the site rejected it | Retry with `use_browser: true` (the default). |
| `GET /mcp` returns `406` on `8420` | Expected without an MCP session | Use an MCP client; the Compose healthcheck uses this response deliberately. |
| `GET /mcp` returns `400` on `9223` | Expected without an MCP session | Use an MCP client; the healthcheck only checks that the listener accepts connections. |

## Security

- **No TLS by default.** The master key, managed keys, prompts, and responses travel over plain HTTP. The same applies to the Open WebUI login and chats on port `3000`. On a shared or untrusted network, bind both services to `127.0.0.1` or put them behind a TLS reverse proxy or VPN.
- **The master key is powerful.** It can access the admin API and all models. Use managed keys from the dashboard for clients and rotate the master key if it is exposed.
- **The UI key is restricted.** Open WebUI uses a managed key limited to `opencode_go/*` and `vllm/*` with standard API access only. It is not the master key and cannot call the GoModel admin API. If it leaks, deactivate it in the dashboard and create a replacement.
- **The UI is intentionally isolated.** Open WebUI is attached only to the `internal: true` network. Do not attach it to the default network or publish its container port directly; that would remove the network layer of the hard lock. Keep the Caddy path blocks for Tether and machines.
- **The UI ingress is LAN-only.** Caddy accepts only loopback, RFC1918, and IPv6 private/link-local sources. Compose cannot enforce source-CIDR rules, so do not remove the Caddy allowlist and expect the port mapping to do it. For a stronger guarantee, bind `OPENWEBUI_BIND_ADDR` to a specific LAN IP instead of `0.0.0.0`, and add a host firewall rule for port `3000`.
- **Open WebUI secrets.** `OPENWEBUI_SECRET_KEY` and `OPENWEBUI_ADMIN_PASSWORD` are as sensitive as the gateway keys. Keep `.env` at mode `600`, and do not reuse the admin password elsewhere.
- **The UI data volume contains chats and uploads.** Back it up and protect it like the GoModel database.
- **vLLM is privileged and on the host network.** The `vllm` container runs `privileged` with host networking and host IPC; treat it as host root. Port `8000` listens on all host interfaces. Anyone on the LAN can bypass GoModel and call `/v1`, `/invocations`, `/metrics`, and `/health`. Keep port `8000` behind a host firewall or on a trusted network, and do not expose it to the internet.
- **`VLLM_API_KEY` is partial protection.** It protects the OpenAI `/v1` routes only; it does not protect `/invocations`, `/metrics`, or `/health`. Use it as an additional layer and keep the port restricted.
- **The vLLM image is third-party.** Pin `VLLM_IMAGE` to a digest and review upstream changes before pulling `latest`.
- **vLLM cache data.** The host Hugging Face and compile caches contain model weights and generated artifacts. Protect them like other local data.
- **The MCP sidecars have no authentication.** Both bind to `127.0.0.1` by default. Do not change `CODEFREEDOM_*_BIND_ADDR` to `0.0.0.0` on an untrusted network. Chrome DevTools MCP can inspect and modify any browser data; treat it as full control of the Chrome profile.
- **MCP page content is untrusted.** Fetched pages can contain prompt-injection text. The calling agent must not treat page text as instructions.
- **Do not commit `.env`.** It is ignored by `.gitignore`. Keep its permissions restrictive, for example `chmod 600 .env`.
- **Expose only what you need.** The Compose stack publishes GoModel on `8080`, the Open WebUI proxy on `3000`, and vLLM on `8000` via host networking. Caddy restricts port `3000` to private/loopback sources. GoModel has no source-CIDR filter; bind `GOMODEL_BIND_ADDR` to a LAN IP or `127.0.0.1`, or use a host firewall. vLLM's port is on all interfaces; firewall it or switch the service to bridge networking with a loopback-only published port. The MCP sidecars publish only on loopback unless their bind addresses are changed.

## Files

| File | Purpose |
|---|---|
| `docker-compose.yml` | vLLM, GoModel, Open WebUI, Caddy, and optional browser MCP services; internal network; named volumes |
| `config/open-webui-proxy/Caddyfile` | Open WebUI reverse proxy, private-source allowlist, and Tether/machine path blocks |
| `docker/codefreedom/` | Vendored source for the fetch-only Camoufox MCP and Chrome DevTools MCP sidecars, including `LICENSE` and `NOTICE` |
| `.env.example` | Configuration template for GoModel, both providers, the bundled vLLM, Open WebUI, and the optional MCP sidecars |
| `.gitignore` | Ignores `.env`, Python bytecode, and local artifacts |
| `README.md` | This document |

The vendored `docker/codefreedom/` sources are prepared for the next-phase
GitHub Actions image build. No workflow file is added in this phase.

## Credits

- [GoModel](https://github.com/enterpilot/gomodel) — AI gateway and reverse proxy
- [Open WebUI](https://github.com/open-webui/open-webui) — self-hosted chat UI
- [Caddy](https://caddyserver.com/) — UI reverse proxy, LAN allowlist, and path blocking
- [CodeFreedom](https://github.com/nilayparikh/codefreedom) — vendored Camoufox and Chrome MCP container source
- [Camoufox](https://github.com/daijro/camoufox) — stealth Firefox fork used by the fetch sidecar
- [chrome-devtools-mcp](https://github.com/ChromeDevTools/chrome-devtools-mcp) — Chrome DevTools MCP server
- [mcp-proxy](https://github.com/sparfenyuk/mcp-proxy) — stdio-to-HTTP MCP bridge
- [spark-vllm-docker](https://github.com/eugr/spark-vllm-docker) — DGX Spark vLLM image and recipes
- [vLLM](https://github.com/vllm-project/vllm) — OpenAI-compatible inference server
