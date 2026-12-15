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
the providers, **Basalt** is the default local engine, **vLLM** is an optional
local engine, **Qwen3-Embedding-4B** provides local embeddings through
llama.cpp, and **Docling Serve** converts documents. An outbound-only
**Cloudflare Tunnel** connector can expose Caddy securely to the internet.

## What you get

- One LAN URL for OpenAI-compatible and Anthropic-compatible inference.
- One client-facing local model name, `qwen3.8-flash-next`, whichever local
  engine is active.
- Basalt by default; vLLM available with a manual switch.
- Always-on local embeddings with no host port and no Caddy route.
- Cloud models through OpenCode Go, managed alongside the local models.
- Document conversion at `/docling`, including a browser playground.
- Dashboard keys, usage tracking, and model allowlists in GoModel.
- Optional permanent remote access through Cloudflare Tunnel: outbound-only, no
  router port forwarding, and only Caddy on port `80` is reachable by the
  connector.

## At a glance

| What | URL | Model ID |
|---|---|---|
| OpenAI-compatible API | `http://<host>/v1` | see `/v1/models` |
| GoModel-prefixed API | `http://<host>/gomodel/v1` | same catalog |
| Anthropic-compatible API | `http://<host>/gomodel` | `qwen3.8-flash-next` or cloud ID |
| Local chat | `http://<host>/v1` | `qwen3.8-flash-next` |
| Local embeddings | `http://<host>/v1/embeddings` | `local_embed/qwen3-embedding-4b` |
| Cloud embeddings | `http://<host>/v1/embeddings` | `opencode_embed/qwen3-embedding-8b` |
| GoModel dashboard | `http://<host>/gomodel/admin/dashboard` | - |
| Basalt dashboard | `http://<host>/basalt/` | - |
| Docling API | `http://<host>/docling` | - |
| Docling UI | `http://<host>/docling/ui/` | - |

The local alias is the same name both engines serve. GoModel redirects it to
the provider selected by `LOCAL_ENGINE`. There is no automatic failover: if the
active engine is stopped, the request fails.

## Architecture

```text
Internet ──HTTPS──► Cloudflare edge ──tunnel──► cloudflared ──┐
                                                              ▼
OpenAI SDK / curl ──────► Caddy :80 ──► /v1/*    ─┐ (rewritten to /gomodel/*)
OpenCode / Claude Code ─► Caddy :80 ──► /gomodel ─┴► GoModel ─┬─► OpenCode Go
curl / API client ──────► Caddy :80 ──► /vllm                 ├─► qwen-embed :8080 (internal)
curl / Browser ─────────► Caddy :80 ──► /docling  Docling Serve ├─► vLLM :8000 (optional)
                                                               └─► Basalt :8080 (default)
```

Basalt and `qwen-embed` publish no host ports. GoModel is loopback-only on
`8080`; LAN clients use Caddy. `/vllm/*` and direct port `8000` are operations
escape hatches, not the client path. The `cloudflared` connector joins a private
`tunnel` network shared only with Caddy and publishes no host port, so it cannot
reach the internal services directly. Remote clients use the same Caddy paths
over HTTPS through the Cloudflare hostname.

## Requirements

- Linux host, such as a DGX Spark GB10, with a working NVIDIA GPU and driver.
- Docker Engine 20.10+ with Compose v2 and GPU support.
- Port `80` free. Port `443` is intentionally unpublished and must stay closed.
- About 123 GiB for the Basalt pack, 2.7 GiB for the embedding GGUF, and space
  for images and build caches.
- Roughly 75 GiB `MemAvailable` before Basalt, or 95 GiB before vLLM.
- `curl`, `jq` (optional but used below), and the Hugging Face CLI `hf`.
- An OpenCode Go API key if you want cloud models. A local-only setup does not
  need one.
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
openssl rand -hex 32
```

Paste the generated value into `GOMODEL_MASTER_KEY` in `.env`. Put the current
Cloudflare Tunnel token in `.env.cloudflare` as `TUNNEL_TOKEN=...` (never in the
main `.env`, which GoModel receives through `env_file`). If a tunnel token was
ever shared in chat, logs, or a commit, rotate it in the Cloudflare dashboard
first and disconnect existing replicas. Then set:

```dotenv
# Optional: cloud chat and cloud embeddings
OPENCODE_API_KEY=sk-...

# Required: internal credentials shared with GoModel
BASALT_API_KEY=<another random value>
EMBED_API_KEY=<another random value>

# The one local model name clients use
LOCAL_MODEL_ALIAS=qwen3.8-flash-next
LOCAL_ENGINE=basalt
```

`BASALT_API_KEY` and `EMBED_API_KEY` can each be generated with
`openssl rand -hex 32`. A blank `BASALT_API_KEY` makes GoModel skip the Basalt
provider; a blank `EMBED_API_KEY` prevents `qwen-embed` from starting.

For the complete variable list, see [`.env.example`](.env.example). For design
notes and the full reference, see [AGENTS.md](AGENTS.md).

### 2. Download the models

```bash
mkdir -p "$HOME/models/basalt" "$HOME/models/embedding"

hf download jesdga/Qwen3.8-Flash-Next-Basalt \
  Qwen3.8-FN-NVFP4-DQ6_K.basalt --local-dir "$HOME/models/basalt"

hf download Qwen/Qwen3-Embedding-4B-GGUF \
  Qwen3-Embedding-4B-Q5_K_M.gguf --local-dir "$HOME/models/embedding"
```

If the files live elsewhere, set `BASALT_MODEL_HOST_DIR` and
`EMBED_MODEL_HOST_DIR` to their absolute paths.

### 3. Build the local images

```bash
docker compose build basalt qwen-embed
```

The builds need no GPU and no model file. The first build is the slow part.

### 4. Start Basalt first

```bash
docker compose up -d basalt
docker compose logs -f basalt
```

Wait for Basalt to report loaded, then press `Ctrl-C`.

Basalt sizes its expert cache from `MemAvailable`, so it gets first claim on
memory before `qwen-embed` starts. A cold load can take minutes.

### 5. Start the rest

```bash
docker compose up -d
docker compose ps
```

Expected services: `basalt`, `qwen-embed`, `gomodel`, `docling-serve`, `caddy`,
and `cloudflared` are up. vLLM is not started. `cloudflared` only becomes
healthy/connected after `.env.cloudflare` has a valid tunnel token and a public
or private-hostname route exists in Cloudflare.

### 6. Verify

```bash
curl -fsS http://127.0.0.1/caddy/healthz
curl -fsS http://127.0.0.1/gomodel/health
curl -fsS http://127.0.0.1/docling/ready

set -a; . ./.env; set +a
curl -fsS -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  http://127.0.0.1/v1/models | jq -r '.data[].id'
```

The model list should contain the cloud models, both embedding models,
`basalt/qwen3.8-flash-next`, `vllm/qwen3.8-flash-next`, and the exact
`qwen3.8-flash-next` alias. The vLLM entry stays listed even while vLLM is
stopped.

### 7. Send a chat request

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

The local model is a reasoning model, so give it room to think. With a very
small token budget, the answer can be spent on `reasoning_content` and
`content` comes back empty.

### 8. Open the dashboard

```text
http://<host>/gomodel/admin/dashboard
```

Log in with `GOMODEL_MASTER_KEY`. Create managed keys for clients there.

### 9. Optional: use vLLM

vLLM ships commented out. Stop the stack, swap the engine blocks in
`docker-compose.yml`, set `LOCAL_ENGINE=vllm`, and start with a long timeout.
The full procedure, including the embedding GPU caveat, is in
[AGENTS.md](AGENTS.md#switching-engines).

### 10. Remote access with Cloudflare Tunnel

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
   the Cloudflare dashboard. If the host firewall is restrictive, allow outbound
   TCP/UDP `7844` to Cloudflare. No router port forwarding is needed.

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
  `/gomodel/*`, `/basalt/*`, `/docling/*`, and `/vllm/*`. Protect admin and
  document paths with **Cloudflare Access** (or path-specific routes/WAF rules).
- Set `DOCLING_API_KEY` in `.env` if Docling is reachable; it has no built-in
  auth otherwise.
- Do not expose `/vllm/*` publicly; it bypasses GoModel. Block it at Cloudflare
  or ensure `VLLM_API_KEY` is set and Access-protected.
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

## Configuration essentials

| Variable | Required | Purpose |
|---|---|---|
| `GOMODEL_MASTER_KEY` | Yes | Dashboard and client master key. |
| `OPENCODE_API_KEY` | For cloud | OpenCode Go chat and embeddings. Leave blank for local-only. |
| `LOCAL_MODEL_ALIAS` | No | The one local model name clients use. Default `qwen3.8-flash-next`. |
| `LOCAL_ENGINE` | No | `basalt` (default) or `vllm`. Must match the uncommented engine block. |
| `BASALT_API_KEY` | Yes | Internal credential shared by GoModel and Basalt. |
| `EMBED_API_KEY` | Yes | Internal credential shared by GoModel and `qwen-embed`. |
| `BASALT_MODEL_HOST_DIR` | No | Host directory containing the `.basalt` pack. |
| `EMBED_MODEL_HOST_DIR` | No | Host directory containing the GGUF. |
| `EMBED_CONTEXT` | No | Server context, default `32768` (the model's 32K maximum). |
| `EMBED_UBATCH` | No | Physical batch, default `8192`; lower it only if compute memory is tight. |
| `CADDY_ALLOWED_NETWORKS` | No | Source CIDRs Caddy accepts. Add `100.64.0.0/10` for CGNAT tunnels. |
| `DOCLING_API_KEY` | No | Optional shared key for Docling. |
| `TUNNEL_TOKEN` (in `.env.cloudflare`) | For remote access | Remotely-managed Cloudflare Tunnel token. Never put it in `.env` or commit it. |

`EMBED_CONTEXT` must match the `local_embed` provider's `context_window` in
`config/gomodel/config.yaml`. The provider model lists and pricing live in that
file, not in `.env`.

## Use it

### OpenAI-compatible chat

Use `http://<host>/v1` as the base URL and a GoModel master or managed key.

```bash
set -a; . ./.env; set +a
curl -fsS http://127.0.0.1/v1/chat/completions \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "qwen3.8-flash-next",
    "messages": [{"role": "user", "content": "Say hi"}],
    "max_tokens": 128
  }' | jq
```

Cloud models use their provider-qualified IDs from `/v1/models`, for example
`opencode_go/qwen3.8-flash` or `opencode_go/glm-5.3`.

### Anthropic-compatible requests

Use `http://<host>/gomodel` without `/v1`; clients append `/v1/messages`.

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

### Embeddings

The local model is independent of the active generation engine and returns
2560 dimensions:

```bash
set -a; . ./.env; set +a
curl -fsS http://127.0.0.1/v1/embeddings \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "local_embed/qwen3-embedding-4b",
    "input": ["hello", "world"]
  }' | jq '.data | {count: length, dimensions: (.[0].embedding | length)}'
```

The route is plural: `/v1/embeddings`. The server context is 32K tokens,
matching the model's published maximum. Output is full-dimensional; clients
that need a smaller Matryoshka dimension must truncate and renormalize the
vector themselves.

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
        "qwen3.8-flash-next": {
          "modelID": "qwen3.8-flash-next",
          "name": "Qwen3.8 Flash Next (local)",
          "limit": { "context": 262144, "output": 32768 }
        }
      }
    }
  },
  "model": "gomodel/qwen3.8-flash-next"
}
```

Replace `spark.local` with the Spark's hostname or IP. Export
`GOMODEL_API_KEY` with a master or managed key.

### Claude Code

```bash
export ANTHROPIC_BASE_URL=http://spark.local/gomodel
export ANTHROPIC_AUTH_TOKEN='<master-or-managed-key>'
export ANTHROPIC_MODEL=qwen3.8-flash-next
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
docker compose logs -f gomodel caddy
docker compose logs -f docling-serve
docker compose logs -f cloudflared
```

### Restart and recreate

`restart` does not reload `.env` or `config/gomodel/config.yaml`:

```bash
docker compose restart gomodel caddy
docker compose up -d --force-recreate gomodel caddy
```

Recreate `basalt` or `vllm` after changing their serving settings; recreate
`qwen-embed` after changing `EMBED_*`; recreate `gomodel` after changing model
aliases, provider endpoints, or credentials. After changing the token in
`.env.cloudflare`, recreate `cloudflared` with
`docker compose up -d --force-recreate cloudflared`. Recreate `caddy` after
changing its networks.

After editing the Cloudflare dashboard route or rotating the token, check
`docker compose logs --tail=100 cloudflared` and the tunnel status in
Cloudflare.

### Update images

```bash
docker compose pull
docker compose up -d --wait --wait-timeout 1800
```

The vLLM block is skipped while commented out. Basalt and `qwen-embed` are
built locally; rebuild them when their pins change. `cloudflared` is pinned to
`cloudflare/cloudflared:2026.12.0`; change the tag/digest deliberately.
`--no-autoupdate` disables in-container self-updates.

### Switch the local engine

```bash
docker compose down --remove-orphans
# Swap the commented basalt/vllm blocks in docker-compose.yml.
# Set LOCAL_ENGINE=vllm (or basalt) in .env.
docker compose up -d --wait --wait-timeout 3600
```

The embedding service normally uses the GPU. If embeddings are needed while
vLLM is active, set `EMBED_GPU_LAYERS=0` first for CPU-only embeddings, or omit
`qwen-embed`. Restore `EMBED_GPU_LAYERS=99` when returning to Basalt. Never run
both engines.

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

### Stop

```bash
docker compose down --remove-orphans
```

Add `-v` only when you also want to delete the named data volumes.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `401 Unauthorized` | Use `Authorization: Bearer <key>` or `x-api-key: <key>`. Confirm the key in `.env` or the dashboard. |
| `503 model registry not ready` | Wait for GoModel to start; check `docker compose logs gomodel` for provider errors. |
| No `opencode_go/...` models | Set a valid `OPENCODE_API_KEY` and recreate GoModel. |
| No `vllm/...` models | `VLLM_BASE_URL` is blank or GoModel was not recreated. The entry stays listed while vLLM is stopped. |
| Local chat fails but the model is listed | The selected engine is stopped, loading, or unreachable. There is no failover; start the intended engine. |
| `qwen-embed` unhealthy | Check `docker compose logs qwen-embed`; verify the GGUF path, `EMBED_MODEL_FILE`, and a non-empty `EMBED_API_KEY`. |
| Embeddings return `401` | GoModel and `qwen-embed` must share the same `EMBED_API_KEY`. Recreate both. |
| Embedding dimensions are not 2560 | Check `EMBED_MODEL_FILE` and `EMBED_MODEL_ALIAS`; another GGUF or alias is being served. |
| Connection closed with no response | The client source is outside `CADDY_ALLOWED_NETWORKS`. Add its CIDR and recreate Caddy. |
| Port `8000` already in use | Stop the old vLLM process before starting the Compose service. Never run both engines. |
| Docling reports `no kernel image` | Use the CPU image and `DOCLING_DEVICE=cpu`, or update the NVIDIA driver. |
| Port `80` already in use | Change `CADDY_HTTP_PORT` in `.env`, then recreate Caddy. |
| `cloudflared` restarts or tunnel is Inactive | `.env.cloudflare` is missing/blank or the token was rotated. Put the current token in `.env.cloudflare`, then `docker compose up -d --force-recreate cloudflared`. |
| Cloudflare hostname returns `404` or tunnel has no route | Add a Published application route in Cloudflare with Service URL `http://caddy:80`; the token alone does not define ingress. |
| Cloudflare hostname returns `502`/bad gateway | `caddy` is unhealthy, not on the `tunnel` network, or the route uses `localhost:80`. Use `http://caddy:80` and recreate Caddy. |
| Tunnel appears as the client in Caddy or LAN guard blocks it | Docker network is outside `CADDY_ALLOWED_NETWORKS`. Keep the default `172.16.0.0/12` or add the Compose tunnel subnet, then recreate Caddy. |
| Public request redirects to Cloudflare Access login | An Access app protects that path. Use Access credentials/service token or allow the API path per your policy. |

The full troubleshooting table, including Basalt memory and expert-cache
failures, is in [AGENTS.md](AGENTS.md#13-troubleshooting).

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
  with Cloudflare Access/rules; block `/vllm/*` publicly and set
  `DOCLING_API_KEY`.
- **vLLM is privileged and on the host network.** Port `8000` listens on all
  host interfaces and `/vllm/*` bypasses GoModel. Keep it on a trusted network
  or firewall it. This isolation is a future change.
- **Basalt and `qwen-embed` are internal-only.** They have no host ports.
  `EMBED_API_KEY` and `BASALT_API_KEY` are internal credentials, not client
  keys.
- **Docling fetches URLs you give it.** Callbacks are disabled, but the `http`
  source kind still makes the container request caller-chosen addresses. On the
  LAN the Caddy allowlist is the gate; for public access set `DOCLING_API_KEY`
  and/or require Cloudflare Access.
- **Do not commit `.env` or `.env.cloudflare`.** Keep both mode `600`.

## Files

| File | Purpose |
|---|---|
| `docker-compose.yml` | Services, ports, volumes, engine blocks, and the private Cloudflare `tunnel` network |
| `config/caddy/Caddyfile` | Port-80 edge, LAN allowlist, and path routing |
| `config/gomodel/config.yaml` | Model allowlists, metadata, pricing, redirect, logging policies |
| `docker/basalt/` | Pinned Basalt image and entrypoint |
| `docker/embed/` | Pinned llama.cpp image and entrypoint |
| `.env.example` | Environment template |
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
- [spark-vllm-docker](https://github.com/eugr/spark-vllm-docker) - DGX Spark vLLM image and recipes
- [vLLM](https://github.com/vllm-project/vllm) - OpenAI-compatible inference server
- [Basalt](https://github.com/jesdga95/basalt) and [the Arm64/sm_121 DGX Spark fork](https://github.com/dingzhao100/basalt-arm-sm121-dgxspark) - default local inference engine
- [Qwen3.8 Flash Next Basalt pack](https://huggingface.co/jesdga/Qwen3.8-Flash-Next-Basalt) - `.basalt` model file
- [llama.cpp](https://github.com/ggml-org/llama.cpp) - local embedding server
- [Qwen3-Embedding-4B-GGUF](https://huggingface.co/Qwen/Qwen3-Embedding-4B-GGUF) - local embedding weights
- [Docling](https://github.com/docling-project/docling) and [Docling Serve](https://github.com/docling-project/docling-serve) - document conversion
