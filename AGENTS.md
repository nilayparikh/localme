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
6. [External vLLM and `/vllm/*`](#6-external-vllm-and-vllm)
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
17. [Cognee shared research memory](#17-cognee-shared-research-memory)

## 1. Invariants and decisions

These are the current design constraints. Treat them as load-bearing.

1. **GoModel is the only client-facing inference gateway.**
   Caddy exposes `/v1/*` and `/gomodel/*`, and both lead to GoModel. Basalt,
   `qwen-embed`, `nemotron-nim`, and `asr-bridge` have no host ports and no
   client-facing Caddy routes. `/vllm/*` is an operations-only escape hatch for
   an external server, not the client path. There is no bundled vLLM service.

2. **One shared local chat model name.**
   Clients use `LOCAL_MODEL_ALIAS` (default `local-llm`), never an
   engine-qualified ID. GoModel redirects that name to the `basalt` provider.
   The `basalt` provider serves the same unqualified name.

3. **Basalt v0.11.0 serving Mistral 5 Nano is the only bundled local chat
   generation engine.**
   Plain `docker compose up -d` starts Basalt (cold boot starts it before the
   other services). There is no alternate local chat engine block and no engine
   switching flag. The retired Qwen 3.8 / vLLM setup is not part of the active
   stack. The local ASR service (invariant 21) is a separate speech-recognition
   NIM, not a second chat generation engine.

4. **One deliberate failover chain: `local-llm` → Hy4.1 flash.**
   GoModel declares `local-llm` as a `strategy: failover` virtual model with
   targets `basalt/<LOCAL_MODEL_ALIAS>` then `opencode-go/hy4-flash`, `timeout:
   300` and `response_header_timeout: 300` per attempt, and
   `session_affinity: false` so it returns to Basalt as soon as Basalt recovers.
   Every client using `local-llm` — including Cognee through its restricted
   managed key — can therefore send prompts and stored memory content to
   OpenCode Go and incur cloud usage cost during a local outage or timeout.
   `local-embeddings`, `local-asr`, and `local-tts` remain fail-fast; Basalt
   uses `max_retries: 0` and a disabled circuit breaker so a stopped engine
   fails fast locally and a breaker cannot get stuck open. See invariant 26.

5. **The local chat alias and GoModel metadata move together.**
   GoModel exposes `basalt/<LOCAL_MODEL_ALIAS>` and the exact virtual
   `<LOCAL_MODEL_ALIAS>` (now a failover virtual model with a `300` second
   per-attempt timeout and `session_affinity: false`; see invariant 4).
   The Basalt metadata advertises `context_window: 393216`, chat mode,
   display name `Mistral 5 Nano (Basalt)`, and vision/tools/structured-output/
   reasoning/prompt-caching capabilities.

6. **Model IDs and provider keys use lowercase with hyphens; version dots
   remain.**
   Unqualified client-facing aliases (`local-llm`, `local-embeddings`,
   `local-asr`, `local-tts`) and GoModel provider-qualified model IDs
   (`basalt/...`, `llama-cpp/...`, `nemotron-nim/...`, `qwen3-tts/...`,
   `opencode-go/...`, `opencode-embed/...`) use hyphens, never underscores.
   Environment variable names and GoModel provider `type` values remain
   uppercase/snake_case as required by GoModel and Compose (for example
   `OPENCODE_GO_API_KEY` and `type: opencode_go`). Display names and upstream
   repository/file names keep their original casing.

7. **Provider names stay stable once chosen.**
   The GoModel providers are `basalt`, `llama-cpp`, `nemotron-nim`,
   `qwen3-tts`, `opencode-go`, and `opencode-embed`. The old `vllm` provider is retired.
   The underscore provider keys `local_embed`, `opencode_go`, and
   `opencode_embed` were normalized to lowercase-hyphen names; no compatibility
   aliases are kept.
   GoModel may still resolve a provider by its internal `type` name (for
   example `opencode_go`), but that is not a supported client ID; clients and
   managed-key allowlists must use the hyphenated provider key. Do not rename
   providers casually; provider names are part of model IDs and client
   configuration.

8. **Local embeddings are internal-only.**
   Clients reach them only through GoModel at `/v1/embeddings`, using the exact
   virtual alias `LOCAL_EMBEDDINGS_ALIAS` (default `local-embeddings`), which
   redirects to `llama-cpp/<EMBED_MODEL_ALIAS>` (default
   `llama-cpp/qwen3-embedding-4b`). The virtual model has a `600` second timeout
   and a `600` second response-header timeout. The embedding metadata advertises
   `context_window: 32768`, embedding mode, and display name
   `Qwen3 Embedding 4B (llama.cpp)`. The `qwen-embed` service publishes no host
   port and has no Caddy route. `EMBED_API_KEY` is an internal credential, not
   a client key.

9. **Embedding context and GoModel metadata move together.**
   `EMBED_CONTEXT` in Compose must equal the `llama-cpp` provider's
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

14. **`.env`, `.env.postgres`, `.env.cognee`, `.env.cloudflare`, and `.env.ngc`
    are never printed, committed, or copied into documentation.**
    All are ignored by `.gitignore` and should be mode `600`. The tunnel token
    stays in `.env.cloudflare`, the NGC key in `.env.ngc`, the PostgreSQL
    cluster admin password in `.env.postgres`, and Cognee's database/API/JWT/
    GoModel-key secrets in `.env.cognee`, never in `.env`, because GoModel loads
    every variable from `.env` through `env_file`. Commit only the matching
    `.example` templates.

15. **Request bodies for audio and embeddings are never persisted.**
    `logging.log_audio_bodies` and `logging.log_embedding_bodies` are pinned
    `false` in `config/gomodel/config.yaml`.

16. **One generation engine owns the GPU at a time, and 384K has a memory
    budget.**
    Validated on 2026-12-22, the 384K Mistral 5 Nano stack kept all routed
    experts on the GPU tier (`0.00 GiB` in RAM or file), used about `52.7 GiB`
    for Basalt in `nvidia-smi`, and left about `50 GiB` `MemAvailable` on the
    121 GiB DGX Spark GB10 after the full default stack started (Docling idle).
    The conservative planning budget remains ~79-80 GiB for Basalt and 92-94 GiB
    for the whole stack, leaving about 28-32 GiB headroom for the OS, the
    embedding server (~8 GiB), Docling under load, and the local ASR NIM
    (~8-12 GiB budget; measured ~9 GiB for `batch_size=32`), and the Qwen3-TTS
    0.6B CustomVoice bridge (~4-6 GiB estimated). Start Basalt first
    on a cold boot and confirm
    roughly 85 GiB `MemAvailable` before starting it at 384K. Never run a second
    generation engine beside Basalt. Fall back to 256K only if 384K is not
    viable; update the GoModel `context_window` when changing the context.

17. **Mistral 5 on Basalt v0.11.0 has a fixed serving shape.**
    `BASALT_MAX_CONTEXT` defaults to `393216` (384K), `BASALT_MAX_RUNNING` to
    `2`, `BASALT_KV` to `fp8` (or `int8`), `BASALT_KV_POOL` must be `on`,
    `BASALT_VISION` must be `dynamic`, and `BASALT_MEDIA_CACHE=true`.
    Prefix/checkpoint caching is enabled with `--prompt-cache 6` and
    `--checkpoint-pool-mib 4096`; conversation caches default to `0` MiB RAM
    and disk. Legacy fork settings and lossy routing flags are rejected. See
    [Basalt engine](#5-basalt-engine).

18. **Basalt v0.11.0 is wrapped from the official prebuilt release archive.**
    Do not compile Basalt or CUDA locally. `docker/basalt/Dockerfile` pins the
    official arm64/sm_121 archive, `uv`, and the CUDA runtime base by checksum.
    The runtime omits FFmpeg because Mistral 5 Nano supports images only, runs
    as uid/gid `1000`, keeps `/opt/basalt` root-owned and read-only, mounts
    `/models` read-only, and writes runtime state only under `/data`.

19. **The first client path is the OpenAI surface.**
    `http://<host>/v1` is the preferred base URL. `/gomodel/v1` is the native
    GoModel-prefixed equivalent. The Anthropic-compatible base is
    `http://<host>/gomodel` without `/v1`. With Cloudflare Tunnel, replace
    `http://<host>` with the public HTTPS tunnel hostname.

20. **Cloudflare Tunnel reaches only Caddy on port `80`.**
    `cloudflared` is a permanent Compose service on the private `tunnel`
    network shared only with Caddy. It publishes no host port, uses
    `--no-autoupdate`, and its published or private-hostname route must target
    `http://caddy:80` (or the equivalent `http://openai.barsana.internal:80`
    alias on Caddy), never another service or `localhost:80`. The remotely
    managed tunnel token is read from `.env.cloudflare`. A public hostname
    routed to Caddy exposes all Caddy paths unless restricted: protect admin
    and Docling paths with Cloudflare Access/edge rules, set `DOCLING_API_KEY`
    for public Docling, and block `/vllm/*` and `/cognee/*` publicly. Caddy's
    `remote_ip` guard sees the connector's Docker IP, not the public client's
    IP, so it is not a public authentication gate. In particular, Cognee's
    `/cognee` path is LAN-only memory even though it shares the catch-all site;
    an API key does not replace blocking it at the edge.

21. **Local ASR is the NVIDIA Speech NIM behind an OpenAI-compatible bridge.**
    `nemotron-nim` serves `nvidia/nemotron-3.5-asr-streaming-0.6b` with the
    `type=multi,batch_size=32` INT8 TensorRT profile on GB10 (cc 12.1), needing
    NVAIE and `NGC_API_KEY` in `.env.ngc`. It speaks Riva gRPC only, so the
    internal `asr-bridge` translates OpenAI `/v1/audio/transcriptions` and
    `/v1/realtime?intent=transcription` to `StreamingRecognize` with 16 kHz mono
    PCM16 input and auto language detection by default. Clients use the exact
    virtual alias `LOCAL_ASR_ALIAS` (default `local-asr`), which redirects to
    `nemotron-nim/nemotron-3.5-asr-streaming-0.6b`. Both containers publish no
    host port and have no Caddy route; `ASR_BRIDGE_API_KEY` is an internal
    credential. There is no bypass/passthrough route for live audio: realtime
    transcription goes through GoModel's `/v1/realtime` with GoModel keys,
    allowlists, and usage tracking.

22. **Local TTS is Qwen3-TTS 0.6B CustomVoice behind an OpenAI-compatible bridge.**
    `tts-bridge` runs `Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice` in bfloat16 on CUDA
    13 with the official `qwen-tts` package (9 preset speakers, 24 kHz mono
    output) and serves `/v1/audio/speech`, `/v1/audio/voices`, and `/v1/models`.
    Clients use the exact virtual alias `LOCAL_TTS_ALIAS` (default `local-tts`),
    which redirects to `qwen3-tts/<TTS_MODEL_ALIAS>` (default
    `qwen3-tts/qwen3-tts-0.6b-customvoice`), through GoModel's `/v1/audio/speech`.
    `tts-bridge` publishes no host port and has no Caddy route;
    `TTS_BRIDGE_API_KEY` is an internal credential. There is no bypass route and
    no failover; `logging.log_audio_bodies: false` keeps generated audio out of
    the GoModel request log.

23. **PostgreSQL is one shared, application-agnostic server with per-application
    isolation.**
    `postgres` runs `pgvector/pgvector:1.0.0-pg17` pinned by digest, listens only
    on `127.0.0.1:5432`, and persists `postgres_data`. It starts with only the
    admin role and maintenance database; nothing is mounted into
    `docker-entrypoint-initdb.d`, so the cluster has no default application
    schema or extension. `scripts/postgres/provision-app.sh` is the reusable,
    idempotent provisioner: it creates an application database owned by the
    admin, a non-admin login role with a connection limit, a schema owned by
    that role, pins `search_path` to that schema, revokes `CONNECT`/`CREATE` from
    `PUBLIC`, revokes `CREATE` on the database and `public` schema from the app
    role by default, and optionally installs `vector` inside the application's
    own schema. Cognee's first tenant is `cognee_db` / `cognee_user` / relational
    schema `cognee`, with role limit 24 and database limit 32 against
    `max_connections=100`. Because Cognee's per-dataset PostgreSQL handlers
    create `ds_<dataset_id>` schemas inside `cognee_db`, Cognee receives
    `APP_ALLOW_CREATE_SCHEMA=1` (CREATE on `cognee_db` **only** — it still cannot
    create databases or roles), `APP_SEARCH_PATH="cognee, public"`, and
    `APP_VECTOR_SCHEMA=public`: its shared `vector` extension lives in `public`
    with `USAGE` (never `CREATE`) so the per-dataset handlers can resolve
    `halfvec`, while **no Cognee tables are ever created in `public`**. Future
    applications use the defaults (vector in their own schema, no CREATE on the
    database) instead of writing into `cognee_db` or `public`. Do not run any
    backend as the admin role or put application credentials in `.env`.

24. **Cognee runs as a backend plus a same-origin UI on the server; MCP stays local.**
    `cognee/cognee:1.6.21` (pinned by digest) is the only Cognee backend
    container, and `cognee-ui` serves the official 1.6.21 frontend rebuilt with
    `basePath=/cognee/ui` (`docker/cognee-ui/Dockerfile`). Neither publishes a
    host port, and there is no `cognee-mcp` service. Caddy exposes
    `http://<host>/cognee/api/v1/*`, `/cognee/health`, and `/cognee/ui`,
    stripping `/cognee` before `cognee:8000`, rewriting root-relative `/api/`
    `Location` redirects and the `auth_token_refresh` `Set-Cookie` path back
    under `/cognee`, and passing `/cognee/ui` through untouched so Next.js's
    `basePath` matches. No new hostname or DNS record is required. MCP is never
    hosted on the server: OpenCode launches `uvx --from cognee-mcp==1.0.1
    cognee-mcp` as a local stdio server in API mode with
    `COGNEE_BASE_URL=http://<host>/cognee`, an API key,
    `COGNEE_API_AUTH_SCHEME=x-api-key`, and OpenCode MCP
    `protocol: "2026-07-28"`. Only the backend owns Alembic/data migrations and
    database credentials; the UI and MCP have no DB connection. Canonical Caddy
    path `/cognee` is the only client entry. Caddy does not depend on Cognee or
    Cognee UI health, so either outage cannot block the inference stack.

25. **Cognee uses PostgreSQL for every store, with real dataset isolation,
    one shared authenticated account, and no Markdown archive.**
    The backend env (`.env.cognee`, mode 600) sets relational Postgres,
    `VECTOR_DB_PROVIDER=pgvector` +
    `VECTOR_DATASET_DATABASE_HANDLER=pgvector_shared`,
    `GRAPH_DATABASE_PROVIDER=postgres_demo` +
    `GRAPH_DATASET_DATABASE_HANDLER=postgres_graph_shared`,
    `CACHE_BACKEND=postgres`, and explicit provider credentials pointing at
    `cognee_db`/`cognee_user`. Relational/auth tables stay in schema `cognee`,
    and each dataset gets its own `ds_<dataset_id>` schema for vector and graph
    tables inside `cognee_db`. **`ENABLE_BACKEND_ACCESS_CONTROL=true` is required**
    in Cognee 1.6.x (validated on 1.6.19) for dataset-scoped vector search: with it off, Cognee runs
    search without dataset context and one dataset's `recall` can return another
    dataset's chunks. All datasets are owned by the one default user, so
    agents still recall across projects by omitting `dataset_ids`; authentication
    remains required (`REQUIRE_AUTHENTICATION=true`) with API keys/login.
    Postgres graph is a demo adapter: graph writes are serialized behind an
    advisory lock, reads are concurrent, and Cypher / `NATURAL_LANGUAGE` searches
    are unsupported; this is accepted for the solo workload, and Neo4j would be
    required to lift it. `cognee_data` holds raw uploaded bytes/derived text and
    `cognee_system` holds runtime state; there is no separate Markdown archive.
    Backups are `pg_dump` of `cognee_db` plus the `cognee_data` volume
    (`scripts/cognee/backup.sh`), restored with `scripts/cognee/restore.sh`.
    Losing `cognee_data` loses stored source text; losing the dump loses
    graph/vector/metadata.

26. **Cognee's LLM and embeddings go through GoModel with a restricted managed
    key.**
    Cognee uses `LLM_MODEL=openai/local-llm` (the exact virtual alias
    `local-llm`, which GoModel redirects to `basalt/<LOCAL_MODEL_ALIAS>`) and
    reaches GoModel at `http://gomodel:8080/gomodel/v1` with a managed key
    (`cognee-backend`) allowlisted only for `local-llm` and
    `llama-cpp/qwen3-embedding-4b`; do not use the GoModel master key or widen
    the key to `*` as a shortcut. Because `local-llm` is a failover virtual
    model (invariant 4), GoModel covers its `opencode-go/hy4-flash` target for
    this key too: when Basalt fails or exceeds 300 seconds, Cognee extraction
    and completion searches may send stored memory content to OpenCode Go and
    incur usage cost. Cognee's own `FALLBACK_MODEL` only handles content-policy
    refusals, not outages; failover lives in GoModel. Embeddings use
    `EMBEDDING_PROVIDER=openai_compatible` against the same GoModel URL, model
    `llama-cpp/qwen3-embedding-4b`, full `2560` dimensions, chunk cap `4096`,
    and batch size 8; `openai_compatible` never sends an unsupported
    `dimensions` parameter and costs no per-token embedding fees.

27. **Shared research memory is dataset-scoped, attributed, and stored without
    workspace Markdown files.**
    The local `cognee-memory` MCP (server name in OpenCode) is the agent
    interface; global instructions are symlinked from
    `config/opencode/AGENTS.md` to `~/.config/opencode/AGENTS.md`, and the
    local OpenCode config launches the pinned stdio MCP in a fixed `cwd` so a
    project `.env` cannot be loaded by Cognee and override credentials. Agents
    recall **without `dataset_ids`** before research/parsing to search every
    dataset, then optionally scope to a project dataset. Datasets are named
    `project-<repo-slug>` (lowercase letters, digits, hyphens), with `general`
    for non-project work. Parsed documents use Docling first and are stored
    directly in Cognee with attribution lines `Agent:`, `Source:`, and
    `Source-SHA256:`; no `.md` intermediate or archive is written to the
    workspace. MCP `remember` handles notes and small extracts (dataset UUID
    from `list_datasets`/`create_dataset`, NodeSets such as `project-<slug>`
    and `kind-decision`, no `session_id` for permanent memory, and
    `self_improvement=false` for routine notes). Long `remember` calls should
    pass `background: true` and poll `cognify_status`, since local extraction
    can outlast an interactive MCP tool window. Larger documents use
    `scripts/cognee/ingest.py`, which keeps the Markdown in memory, calls
    Docling's async endpoint, then Cognee `add` + synchronous `cognify`.
    Current MCP `recall` scopes by `dataset_ids`, not `node_name`/NodeSets; the
    HTTP search API still supports NodeSet filtering, and NodeSet tags are
    retained on stored chunks. Never store secrets in memory.

## 2. Architecture and routing

```text
Internet ──HTTPS──► Cloudflare edge ──tunnel──► cloudflared ──┐ (tunnel network only)
                                                              ▼
Browser ───────────────► Caddy :80 ──► /gomodel  GoModel dashboard
Browser ───────────────► Caddy :80 ──► /basalt   Basalt dashboard
OpenAI SDK / curl ──────► Caddy :80 ──► /v1/*    ─┐ (rewritten to /gomodel/*)
OpenCode / Claude Code ─► Caddy :80 ──► /gomodel ─┴► GoModel ─┬─► OpenCode Go
                                                              ├─► Basalt :8080 (Mistral 5 Nano)
                                                              ├─► qwen-embed :8080 (internal)
                                                               ├─► tts-bridge :8000 (internal)
                                                              └─► asr-bridge :8000 ─► nemotron-nim :50051 (gRPC, internal)
curl / API client ──────► Caddy :80 ──► /vllm    external ops server (optional)
curl / Browser ─────────► Caddy :80 ──► /docling  Docling Serve
OpenCode/uvx MCP ───────► Caddy :80 ──► /cognee/api/v1/* ─► cognee:8000 ─┬─► postgres:5432 (cognee_db/cognee + ds_*)
ingest helper ──────────► Caddy :80 ──► /cognee/api/v1/*                 └─► GoModel (local-llm, local embeddings)
Browser ───────────────► Caddy :80 ──► /cognee/ui ──────► cognee-ui:3000
```

The Cognee backend and its same-origin UI are the only Cognee server
containers; MCP runs on the developer machine as a local stdio process
(`uvx cognee-mcp`) pointed at Caddy `/cognee`. The backend calls GoModel for
embeddings and for the `local-llm` chat model; the UI calls the backend
same-origin at `http://<host>/cognee`. There is no Markdown archive: Docling
output goes straight into Cognee, and backups cover `cognee_db` plus the
`cognee_data` volume. See [section 17](#17-cognee-shared-research-memory).

Caddy joins both the default Compose network and the private `tunnel` network;
`cloudflared` joins only `tunnel`. Caddy's `tunnel` membership also carries the
`openai.barsana.internal` DNS alias, giving a private-hostname route a stable
origin name. The tunnel can therefore resolve and reach Caddy only, while Caddy
reaches GoModel, Basalt, embeddings, Docling, and an external `/vllm` target
over the host/default network. Remote traffic enters the same Caddy path
routes over Cloudflare-terminated HTTPS.

Caddy routes by path on port `80`:

| Path | Upstream | Purpose |
|---|---|---|
| `/` | none | Responds `404`; no UI |
| `/v1` and `/v1/*` | GoModel | Rewritten to `/gomodel/*`; standard OpenAI client surface, including embeddings, audio transcriptions/speech, and `/v1/realtime` WebSocket transcription |
| `/gomodel` and `/gomodel/*` | GoModel | API, health, assets, dashboard |
| `/basalt/*` | Basalt | Dashboard, assets, health, and key-protected read-only data endpoints; prefix stripped |
| `/vllm` and `/vllm/*` | external ops server | Operations only; prefix stripped; bypasses GoModel; no bundled service |
| `/docling/*` | Docling Serve | API, docs, and playground UI; prefix stripped |
| `/cognee/api/v1/*`, `/cognee/health` | Cognee backend | Backend API and health only; prefix stripped; `/api/` redirect locations and `auth_token_refresh` `Set-Cookie` path rewritten under `/cognee`; no Swagger |
| `/cognee/ui`, `/cognee/ui/*` | `cognee-ui` | Same-origin Cognee UI (Next.js `basePath=/cognee/ui`); prefix passed through untouched; no host port |
| `/caddy/healthz` | Caddy | Edge liveness |

Path rules:

- The root has no UI. Use `/gomodel/admin/dashboard`, `/basalt/`, or
  `/cognee/ui`.
- `/cognee` exposes the Cognee backend API, health, and UI for LAN/agent
  clients. There is no MCP path or published Cognee host port. The path shares
  the catch-all site, so block `/cognee/*` at Cloudflare edge; Caddy's LAN
  guard cannot distinguish tunnel traffic from LAN traffic.
- `/cognee/api/v1/*` responses with a root-relative `Location: /api/...` (for
  example FastAPI's trailing-slash redirect on dataset collection) are rewritten
  to `/cognee/api/...` so clients such as MCP never leave the prefix.
- GoModel runs with `BASE_PATH=/gomodel`. Its API, health, assets, and
  dashboard live under `/gomodel/*`. Caddy rewrites `/v1/*` to `/gomodel/v1/*`
  so stock OpenAI clients work at `http://<host>/v1`.
- Bare `/basalt` redirects `308` to `/basalt/` so the dashboard's relative
  URLs resolve. The dashboard proxies only assets, health, and key-protected
  read-only data endpoints from the Basalt v0.11.0 server; Basalt's model API
  and mutating controls are deliberately not proxied.
- Bare `/docling` redirects `308` to `/docling/ui/`. The trailing slash matters.
- `/vllm/*` is not the client path. It bypasses GoModel keys and allowlists,
  and there is no bundled server behind it by default.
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
| `nemotron-nim` | none | `asr-bridge` gRPC `50051` only; health on internal `9000` |
| `asr-bridge` | none | GoModel `/v1/audio/transcriptions` and `/v1/realtime` only |
| `tts-bridge` | none | GoModel `/v1/audio/speech` and `/v1/audio/voices` only |
| Docling | none | Caddy `/docling/*` |
| `postgres` | `127.0.0.1:5432` only | Shared cluster; per-app DB/role/schema; Cognee uses `cognee_db`/`cognee_user`/`cognee` |
| `cognee` | none | Caddy `/cognee/api/v1/*` and `/cognee/health` only; no published host port |
| `cognee-ui` | none | Caddy `/cognee/ui` only; no published host port; no DB credentials |
| Cognee MCP (dev machine) | none on server | Local `uvx` stdio pointed at `http://<host>/cognee` |
| external `/vllm` server | host port `8000` if run separately | Operations only; never the client path |

### Host requirements

- Linux Arm64 host, specifically a DGX Spark GB10 (compute capability 12.1).
- NVIDIA GPU and driver with a working `nvidia-smi`, plus Docker GPU support.
  The Basalt v0.11.0 archive requires CUDA 13 and driver `>= 580.95.05`; the
  runtime base is `nvidia/cuda:13.0.2-runtime-ubuntu24.04`.
- Docker Engine 20.10+ with Compose v2; the file uses `host-gateway` and GPU
  device reservations.
- Port `80` free. Port `443` is intentionally unpublished and must stay closed.
- Loopback port `8080` for the GoModel fallback and `5432` for PostgreSQL.
  Cognee publishes no host port; Caddy is the only server entry point.
- `.env.postgres` and `.env.cognee` exist (mode `600`) in addition to `.env`;
  Compose refuses to load the stack without them. Create them from
  `.env.postgres.example` and `.env.cognee.example`.
- About 55.15 GiB for the Mistral 5 Nano `.basalt` pack, 2.7 GiB for the
  embedding GGUF, ~3 GiB for the NIM's cached `type=multi,batch_size=32` INT8
  model profile, and space for images, Python wheels, and build caches.
- Around 121 GiB of unified memory on the GB10. The conservative 384K budget
  is ~79-80 GiB for Basalt and ~92-94 GiB total, leaving ~28-32 GiB headroom
  for the OS, embeddings, Docling, and the local ASR NIM (measured ~9 GiB for
  `batch_size=32`: ~5.9 GiB container RSS plus ~4 GiB GPU). The 2026-12-22
  live validation measured ~52.7 GiB for Basalt and ~50 GiB `MemAvailable`
  before ASR; with NIM up, ~41 GiB `MemAvailable` remains. Confirm roughly 85
  GiB `MemAvailable` before a cold Basalt start.
- An NVIDIA AI Enterprise (NVAIE) license and `NGC_API_KEY` for the Speech NIM,
  stored only in `.env.ngc` (mode `600`).
- Docling GPU conversions need an NVIDIA driver `>= 580` (CUDA 13 image).
- An `OC_API_KEY` in your interactive shell (`~/.bashrc`) is optional but
  required for the `local-llm` cloud failover leg to `opencode-go/hy4-flash`.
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
| Cognee backend API | `http://<host>/cognee` | Base URL for MCP and ingestion; REST under `/cognee/api/v1/*`; health at `/cognee/health`. No docs/Swagger under this prefix. |
| Cognee UI | `http://<host>/cognee/ui` | Same-origin UI built with `basePath=/cognee/ui`; sign in with `DEFAULT_USER_EMAIL` / `DEFAULT_USER_PASSWORD`. No host port. |
| Local Cognee MCP | OpenCode server `cognee-memory` | Local `uvx --from cognee-mcp==1.0.1 cognee-mcp` over stdio, `protocol: "2026-07-28"`, `COGNEE_BASE_URL=http://<host>/cognee`, API key via `COGNEE_API_KEY`, scheme `x-api-key`. |
| Local chat via GoModel | `http://<host>/v1` | Use `local-llm`. |
| Local embeddings via GoModel | `http://<host>/v1/embeddings` | Use `local-embeddings` (or `llama-cpp/qwen3-embedding-4b`). |
| Local ASR batch via GoModel | `http://<host>/v1/audio/transcriptions` | Use `local-asr` (or `nemotron-nim/nemotron-3.5-asr-streaming-0.6b`). `json`, `text`, `verbose_json` (word timestamps), and `stream=true` SSE. |
| Local ASR live via GoModel | `ws://<host>/v1/realtime?intent=transcription&model=local-asr` | OpenAI Realtime transcription events over WebSocket with a GoModel key; 16 kHz mono PCM16. |
| Local TTS via GoModel | `http://<host>/v1/audio/speech` | Use `local-tts`; 9 preset voices (default `vivian`), `wav`/`mp3`/`flac`/`pcm`/`aac`/`opus`. |
| Local TTS voices via GoModel | `http://<host>/v1/audio/voices?model=local-tts` | GoModel voice discovery extension; requires a GoModel key. |
| Basalt dashboard | `http://<host>/basalt/` | Monitoring only; enter `BASALT_API_KEY` for protected views. |
| Basalt health | `http://<host>/basalt/health` | No key required. |
| External `/vllm` via Caddy | `http://<host>/vllm/v1` | Operations only; bypasses GoModel; no bundled service. |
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
| `.env` | Secrets, endpoints, runtime switches, model paths | Never commit. Compose loads it for every container that declares `env_file` and for `${...}` interpolation. |
| `.env.example` | Documented template and defaults | Safe to commit. Keep comments aligned with runtime behavior. |
| `.env.cloudflare` | Cloudflare Tunnel token | Never commit; mode `600`. Separate from `.env` so GoModel's `env_file` does not receive it. Only `cloudflared` reads it via `env_file`. Template: `.env.cloudflare.example`. |
| `.env.ngc` | `NGC_API_KEY` for the Speech NIM | Never commit; mode `600`. Separate from `.env` so GoModel's `env_file` does not receive the NVIDIA credential. Only `nemotron-nim` reads it via `env_file`. |
| `.env.postgres` | PostgreSQL cluster admin password (`POSTGRES_PASSWORD`) | Never commit; mode `600`. Template: `.env.postgres.example`. Read only by `postgres` and the one-shot provisioning jobs; never passed to GoModel or application containers. |
| `.env.cognee` | Cognee backend config and secrets (DB password, initial login password, JWT secrets, GoModel managed key, model/store settings) | Never commit; mode `600`. Template: `.env.cognee.example`. Read by `cognee` and `cognee-db-init`; never passed to GoModel. `DB_PASSWORD`, `VECTOR_DB_PASSWORD`, and `GRAPH_DATABASE_PASSWORD` must match. |
| `config/opencode/opencode.jsonc.example` + `AGENTS.md` | Local OpenCode MCP server template and global memory rules | Installed on the dev machine (`~/.config/opencode/opencode.jsonc`, and `AGENTS.md` symlinked); MCP is local `uvx` stdio, not a server container. |
| `scripts/postgres/provision-app.sh` | Reusable per-application Postgres provisioning | Idempotent; invoked by `cognee-db-init`; future apps pass their own `APP_*` values. |
| `scripts/cognee/ingest.py`, `backup.sh`, `restore.sh` | Local document ingestion, Cognee backup, destructive restore | No Markdown archive; backup = `pg_dump` + `cognee_data` volume. |
| `docker-compose.yml` | Service wiring, ports, mounts, health checks, Basalt/embedding/NIM/defaults, shared Postgres, Cognee backend | Comments explain the memory and safety constraints. |
| `config/gomodel/config.yaml` | Provider model allowlists and metadata, virtual redirect, logging policies | Mounted read-only. Environment variables generally win, but an env `<PROVIDER>_MODELS` list replaces the YAML list and drops metadata. |
| `config/caddy/Caddyfile` | Edge routing and LAN allowlist | Mounted read-only. |
| `docker/*/Dockerfile` and `docker/*/entrypoint.sh` | Pinned builds, validation, command shape | The pins are part of the reproducibility story. |

Precedence rules that matter:

- GoModel provider declarations in `config.yaml` take precedence over the
  env-based registration of the same provider name. Only the YAML declaration
  can attach model metadata such as `modes`, capabilities, context limits, and
  prices.
- `OPENCODE_GO_MODELS`, `BASALT_MODELS`, and the retired `VLLM_MODELS` are
  intentionally not passed from Compose. Setting one would shadow the YAML
  allowlist and drop its metadata. Remove stale `VLLM_*`, `LOCAL_ENGINE`, and
  legacy Basalt fork variables from an existing `.env`.
- `OC_API_KEY` exported by the operator's interactive shell (for example from
  `~/.bashrc`) is preferred and mapped by Compose to `OPENCODE_GO_API_KEY`;
  run `source ~/.bashrc` before `docker compose up -d --force-recreate gomodel`
  so the container receives it. `OPENCODE_API_KEY` / `OPENCODE_GO_API_KEY` in
  `.env` remain optional fallbacks for older setups.
- `BASALT_MODEL_ALIAS` defaults to `LOCAL_MODEL_ALIAS`. Keep both names
  identical (`local-llm` by default).
- A non-empty `BASALT_API_KEY` is required for GoModel to declare the Basalt
  provider and for Basalt's protected dashboard/API routes. A blank key makes
  GoModel skip the declaration and leaves Basalt unprotected.
- A non-empty `EMBED_API_KEY` is required by both GoModel and `qwen-embed`.
  A blank key prevents `qwen-embed` from starting.
- `BASALT_MODEL_HOST_DIR` is mounted read-only at `/models`; the wrapper image
  contains no model file. `EMBED_MODEL_HOST_DIR` is likewise read-only at
  `/models` for `qwen-embed`.
- `.env.postgres` and `.env.cognee` are separate from `.env` on purpose: GoModel
  receives every variable from `.env` through `env_file`. Do not move database
  passwords, Cognee login/JWT secrets, or the Cognee-managed GoModel key into
  `.env`. `.env.cognee` is read by the backend and the one-shot init job only;
  `.env.postgres` by Postgres and the init job only.
- Cognee's `DB_PASSWORD` is duplicated as `VECTOR_DB_PASSWORD` and
  `GRAPH_DATABASE_PASSWORD` in `.env.cognee` so each store is explicitly
  configured; all three values must match. The role's `search_path` is managed
  by the provisioner, not by `.env.cognee`.
- `docker compose up -d` fails early if `.env.postgres` or `.env.cognee` is
  missing because every Compose command loads service `env_file` entries. Create
  both from their templates first; see the Cognee section for generation
  commands.

Restart vs recreate:

- `docker compose restart <service>` restarts the process but does not reload
  `.env` files. Prefer recreate for any config change.
- `docker compose up -d --force-recreate <service>` recreates the container and
  picks up environment and mounted config changes.
- Changing `.env.postgres` requires recreating `postgres` (or recreating the
  cluster only when rotating its admin password deliberately); changing
  `.env.cognee` requires recreating `cognee`. Re-run the provisioner with
  `docker compose run --rm cognee-db-init` after changing `DB_PASSWORD`; it
  resets the role password from `.env.cognee` and reapplies grants/limits.
- Changing `scripts/postgres/provision-app.sh`, `APP_*`, or the provisioning job
  requires `docker compose run --rm cognee-db-init`; its output is idempotent.
- Changing `config/gomodel/config.yaml` provider contents, model metadata, or
  local route aliases requires recreating `gomodel`. Removing the managed
  GoModel key allowlist entry for `local-llm` or
  `llama-cpp/qwen3-embedding-4b` breaks Cognee ingestion/search.
- Changing `BASALT_MAX_CONTEXT`, `BASALT_MAX_RUNNING`, `BASALT_KV`,
  `BASALT_MODEL_FILE`, `BASALT_PROMPT_CACHE`, or another `BASALT_*` value
  requires recreating `basalt`. Changing the Basalt context also requires
  updating the `context_window` in `config/gomodel/config.yaml` and recreating
  `gomodel`.
- Changing `EMBED_CONTEXT`, `EMBED_MODEL_FILE`, `EMBED_API_KEY`, or another
  `EMBED_*` value requires recreating `qwen-embed`; recreate `gomodel` when
  `EMBED_BASE_URL`, `EMBED_MODEL_ALIAS`, or `EMBED_API_KEY` changes.
- Changing `TUNNEL_TOKEN` in `.env.cloudflare` requires recreating
  `cloudflared`; restarting alone does not reload the env file. Changing the
  Cloudflare dashboard route applies through the remote tunnel config without
  a container restart.
- Changing `config/caddy/Caddyfile` requires recreating `caddy`.

### 3.1 Environment reference

`.env` is the live configuration. `.env.example` is the committed template. Do
not print or commit `.env`. Quote values containing spaces, `#`, or `$`:

```dotenv
OPENCODE_API_KEY='sk-example#value'
```

#### OpenCode Go

| Variable | Required | Meaning |
|---|---|---|
| `OC_API_KEY` (shell / `~/.bashrc`) | For cloud failover | Preferred OpenCode Go key, exported in the operator's shell and mapped by Compose to `OPENCODE_GO_API_KEY` when recreating `gomodel`. Never store it in `.env`. Optional `OPENCODE_API_KEY` / `OPENCODE_GO_API_KEY` in `.env` remain as fallbacks; blank disables the cloud failover leg. |
| `OPENCODE_GO_MESSAGES_MODELS` | No | Optional comma-separated IDs served only on the Anthropic-native `/messages` route. Empty by default; the cloud allowlist is `deepseek-v4.1-flash` and `hy4-flash`. |
| `OPENCODE_GO_BASE_URL` | No | Default `https://opencode.ai/zen/go/v1`. |

The cloud allowlist, names, context limits, and prices live in
`config/gomodel/config.yaml` (`opencode-go`). Do not set `OPENCODE_GO_MODELS`;
an env list replaces the YAML list and drops metadata.

#### Local model names

| Variable | Required | Meaning |
|---|---|---|
| `LOCAL_MODEL_ALIAS` | No | One client-facing name for the local chat engine. Default `local-llm`. Both Basalt and the GoModel virtual redirect use it. |
| `LOCAL_EMBEDDINGS_ALIAS` | No | One client-facing name for local embeddings. Default `local-embeddings`. The GoModel virtual redirect targets `llama-cpp/<EMBED_MODEL_ALIAS>`. |
| `LOCAL_ASR_ALIAS` | No | One client-facing name for local ASR. Default `local-asr`. The GoModel virtual redirect targets `nemotron-nim/<ASR_MODEL_ALIAS>`. |

`LOCAL_ENGINE` is retired; remove it from old `.env` files. There is no local
engine switch.

#### Basalt v0.11.0 (Mistral 5 Nano)

| Variable | Required | Meaning |
|---|---|---|
| `BASALT_IMAGE` | No | Local image tag. Default `localme/basalt:0.11.0`; build with `docker compose build basalt`. |
| `BASALT_CUDA_TAG` | No | CUDA runtime base tag. Default `13.0.2` (`nvidia/cuda:13.0.2-runtime-ubuntu24.04`). |
| `BASALT_VERSION` | No | Official Basalt release version. Default `0.11.0`. |
| `BASALT_COMMIT` | No | Release commit recorded in the image label. Default `14a54d72362ff3c92d15acc19fd3054cf20bc3b6`. |
| `BASALT_ARCHIVE_SHA256` | No | SHA-256 of `basalt-v0.11.0-linux-arm64.tar.gz`. Default `bb0a8b880d118b54238ae6a092bdcb74f05839545360c92849776731c3321bdb`. |
| `BASALT_MODEL_HOST_DIR` | No | Host directory containing the `.basalt` pack. Default `$HOME/models/basalt`; mounted read-only at `/models`. |
| `BASALT_MODEL_FILE` | No | Pack file name. Default `Mistral-5-Nano-Preview-MXFP4.basalt`. Must be a plain file name, not a path. |
| `BASALT_MODEL_ALIAS` | No | Served model ID. Defaults to `LOCAL_MODEL_ALIAS` (`local-llm`). Keep both identical. |
| `BASALT_MAX_CONTEXT` | No | Context per slot. Default `393216` (384K). Fallback `262144` (256K) only if 384K is not viable. |
| `BASALT_MAX_RUNNING` | No | Concurrent running requests, `1..64`. Default `2`. |
| `BASALT_KV` | No | KV storage: `fp8` (default) or `int8` for Mistral 5 Nano. |
| `BASALT_KV_POOL` | No | Must be `on`. Basalt v0.11.0 refuses `N`/`full` for Mistral 5; `--kv-pool on` grows the single full-context pool as needed. |
| `BASALT_VISION` | No | Must be `dynamic`; Mistral 5 Nano supports images only and refuses other vision modes. |
| `BASALT_MEDIA_CACHE` | No | `true` (default) enables the in-memory image embedding cache for dynamic vision. |
| `BASALT_PROMPT_CACHE` | No | Conversation prompt checkpoints to keep. Default `6`. |
| `BASALT_CHECKPOINT_POOL_MIB` | No | Shared page-locked checkpoint pool. Default `4096` MiB. |
| `BASALT_CONVERSATION_CACHE_MIB` | No | RAM conversation cache. Default `0` (off). |
| `BASALT_CONVERSATION_CACHE_DISK_MIB` | No | Disk conversation cache. Default `0` (off). |
| `BASALT_VRAM_RESERVE_MIB` | No | Reserved VRAM left outside the engine; default `12288` MiB. |
| `BASALT_RAM_RESERVE_MIB` | No | Reserved RAM left outside the engine; default `4096` MiB. |
| `BASALT_API_KEY` | Yes for Basalt | Internal credential shared by GoModel and Basalt, and used by the Basalt dashboard. Generate with `openssl rand -hex 32`. Blank makes GoModel skip the provider declaration. |
| `BASALT_BASE_URL` | No | GoModel-to-Basalt endpoint. Default `http://basalt:8080/v1`; keep `/v1`. |

Legacy fork variables are rejected by the entrypoint and must be removed:
`BASALT_PARALLEL`, `BASALT_SLOT_FULL_CONTEXT`, `BASALT_UMA_CF`,
`BASALT_UMA_CAP_GIB`, `BASALT_KV_RESIDENT`, `BASALT_BUILD_REPO`,
`BASALT_BUILD_COMMIT`, and `BASALT_BUILD_JOBS`. There is no `BASALT_UMA_CF=1`
requirement in v0.11.0, and `BASALT_KV=q4_0` is not valid for Mistral 5.

#### Local embeddings

| Variable | Required | Meaning |
|---|---|---|
| `EMBED_IMAGE` | No | Local image tag. Default `localme/embed:1.2.0`; build with `docker compose build qwen-embed`. |
| `EMBED_CUDA_TAG` / `EMBED_BUILD_REPO` / `EMBED_BUILD_COMMIT` / `EMBED_CUDA_ARCH` | No | llama.cpp build inputs. Defaults pin upstream commit `7b923e60af99239b876f33c192b736623ab573cf` (release `v1.2.0`) on CUDA `13.0.3` for `sm_121`. |
| `EMBED_BUILD_JOBS` | No | Compile jobs. Default `4`, safe beside resident Basalt; raise only after stopping the active engine. |
| `EMBED_MODEL_HOST_DIR` | No | Host directory containing the GGUF. Default `$HOME/models/embedding`; mounted read-only at `/models`. |
| `EMBED_MODEL_FILE` | No | GGUF file. Default `Qwen3-Embedding-4B-Q5_K_M.gguf`. Q4_K_M is the lower-memory fallback; Q8_0 is higher quality. |
| `EMBED_MODEL_ALIAS` | No | Served model ID at llama.cpp and provider-qualified GoModel ID (`llama-cpp/<id>`). Default `qwen3-embedding-4b`. Clients use the separate `local-embeddings` virtual alias. |
| `EMBED_API_KEY` | Yes | Internal credential shared by GoModel and `qwen-embed`. Generate with `openssl rand -hex 32`. Blank prevents startup. |
| `EMBED_BASE_URL` | No | GoModel-to-embedding endpoint. Default `http://qwen-embed:8080/v1`; keep `/v1`. |
| `EMBED_CONTEXT` | No | Server context. Default `32768`, must equal the YAML `context_window`. |
| `EMBED_UBATCH` | No | Physical batch. Default `8192`; must be `1..EMBED_CONTEXT`. |
| `EMBED_PARALLEL` | No | Request slots. Entrypoint fixes it at `1`. |
| `EMBED_GPU_LAYERS` | No | Layers to offload. Default `99` (all). Set `0` for CPU-only fallback if memory is tight. |
| `EMBED_POOLING` | No | Pooling mode. Default `last`, required by Qwen3-Embedding. |

#### Local ASR (NVIDIA Nemotron 3.5 ASR Streaming NIM)

| Variable | Required | Meaning |
|---|---|---|
| `NGC_API_KEY` | Yes (in `.env.ngc`) | NVIDIA NGC key for pulling and running the Speech NIM. Requires an NVAIE license. Stored only in `.env.ngc` (mode `600`), never in `.env`. |
| `NIM_IMAGE` | No | NIM image tag. Default `nvcr.io/nim/nvidia/nemotron-asr-streaming:1.5` (arm64). |
| `NIM_TAGS_SELECTOR` | No | Profile selector. Default `name=nemotron-asr-streaming,type=multi,batch_size=32` (INT8 TensorRT on GB10, ~9 GiB total). |
| `ASR_BRIDGE_IMAGE` | No | Local bridge image tag. Default `localme/asr-bridge:nim-1.5`; build with `docker compose build asr-bridge`. |
| `ASR_MODEL_ALIAS` | No | Model ID served by the bridge and its provider-qualified GoModel ID (`nemotron-nim/<ASR_MODEL_ALIAS>`). Default `nemotron-3.5-asr-streaming-0.6b`. |
| `ASR_BRIDGE_API_KEY` | Yes | Internal credential shared by GoModel and `asr-bridge`. Generate with `openssl rand -hex 32`. |
| `ASR_BRIDGE_BASE_URL` | No | GoModel-to-bridge endpoint. Default `http://asr-bridge:8000/v1`. |
| `RIVA_URI` | No | Bridge-to-NIM gRPC endpoint. Default `nemotron-nim:50051`. |

#### Local TTS (Qwen3-TTS 0.6B CustomVoice)

| Variable | Required | Meaning |
|---|---|---|
| `TTS_BRIDGE_IMAGE` | No | Local image tag. Default `localme/tts-bridge:qwen3-tts-0.6b`; build with `docker compose build tts-bridge`. |
| `TTS_MODEL_HOST_DIR` | No | Host directory containing the checkpoint subdirectory. Default `$HOME/models/tts`; mounted read-only at `/models`. |
| `TTS_MODEL_DIR` | No | Checkpoint subdirectory name under `/models`. Default `Qwen3-TTS-12Hz-0.6B-CustomVoice`. |
| `LOCAL_TTS_ALIAS` | No | One client-facing name for local TTS. Default `local-tts`. GoModel redirects it to `qwen3-tts/<TTS_MODEL_ALIAS>`. |
| `TTS_MODEL_ALIAS` | No | Model ID served by the bridge and its provider-qualified GoModel ID (`qwen3-tts/<id>`). Default `qwen3-tts-0.6b-customvoice`. |
| `TTS_BRIDGE_API_KEY` | Yes | Internal credential shared by GoModel and `tts-bridge`. Generate with `openssl rand -hex 32`. |
| `TTS_BRIDGE_BASE_URL` | No | GoModel-to-bridge endpoint. Default `http://tts-bridge:8000/v1`. |
| `TTS_DEFAULT_VOICE` | No | Default built-in speaker. Default `vivian` (bright young female; `serena` is the other young female, `ryan`/`aiden` are English-native male). GoModel injects `voice: "alloy"` when omitted; the bridge maps `alloy` to `TTS_DEFAULT_VOICE`. |
| `TTS_DEFAULT_LANGUAGE` | No | Default language. Default `Auto`; accepts one of the 10 supported languages. |

#### GoModel, Caddy, and runtime

| Variable | Required | Meaning |
|---|---|---|
| `GOMODEL_MASTER_KEY` | Yes | Long random client/dashboard master key. |
| `GOMODEL_PORT` | No | Loopback-only fallback port. Default `8080`. |
| `CADDY_BIND_ADDR` | No | Host interface for published port `80`. Default `0.0.0.0`; narrowing to one LAN IP breaks `127.0.0.1` verification, secondary LAN IPs, and IPv6 resolution of this multi-homed host, so keep `0.0.0.0` unless all clients use that address. |
| `CADDY_HTTP_PORT` | No | Host port for the edge. Default `80`. |
| `CADDY_ALLOWED_NETWORKS` | No | Space-separated CIDRs Caddy accepts. Default loopback, Docker bridge, RFC1918, and IPv6 private/link-local. Add `100.64.0.0/10` for CGNAT tunnels. |
| `CADDY_VLLM_UPSTREAM` | No | External operations-only upstream for `/vllm/*`. Default `host.docker.internal:8000`. There is no bundled vLLM service. |
| `LOG_FORMAT` | No | `text` (default) or `json`. |
| `TZ` | No | Container timezone. Default `UTC`. |
| `POSTGRES_PORT` | No | Loopback host port for shared PostgreSQL. Default `5432`. |
| `GOMODEL_IMAGE`, `POSTGRES_IMAGE`, `COGNEE_IMAGE`, `COGNEE_UI_IMAGE` | No | Optional image overrides; defaults pin the multi-arch digests of `enterpilot/gomodel`, `pgvector/pgvector:1.0.0-pg17`, and `cognee/cognee:1.6.21`; `COGNEE_UI_IMAGE` defaults to the locally built `localme/cognee-ui:1.6.21`. |
| `COGNEE_UI_BACKEND_URL` | No | Browser-reachable backend base URL injected into `cognee-ui` (`COGNEE_BACKEND_URL`). Default `http://barsana/cognee`; must share the UI's origin for cookie auth. |

#### PostgreSQL and Cognee

Secrets for these services are deliberately **not** in `.env` (GoModel reads
all of `.env`). `.env.postgres` (mode `600`, template `.env.postgres.example`)
contains only `POSTGRES_PASSWORD` for the cluster admin. `.env.cognee` (mode
`600`, template `.env.cognee.example`) is read only by `cognee` and
`cognee-db-init`; its main variables:

| Variable | Required | Meaning |
|---|---|---|
| `DB_PASSWORD` | Yes | Password for `cognee_user`; generate with `openssl rand -hex 32`. Duplicate as `VECTOR_DB_PASSWORD` and `GRAPH_DATABASE_PASSWORD` in the same file. |
| `DEFAULT_USER_PASSWORD` | Yes | Initial password for `DEFAULT_USER_EMAIL` (`cognee@localme.example.com`); used once to create the loginable default user. |
| `FASTAPI_USERS_JWT_SECRET`, `FASTAPI_USERS_RESET_PASSWORD_TOKEN_SECRET`, `FASTAPI_USERS_VERIFICATION_TOKEN_SECRET` | Recommended | Stable auth secrets so login/API-key sessions survive backend restarts. |
| `LLM_API_KEY`, `EMBEDDING_API_KEY` | Yes | The same GoModel managed key (`cognee-backend`), allowlisted only for `local-llm` and `llama-cpp/qwen3-embedding-4b`. Never the GoModel master key. |
| `DB_PROVIDER`, `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USERNAME`, `VECTOR_DB_*`, `GRAPH_DATABASE_*` | Yes | All point at `postgres:5432`, `cognee_db`, `cognee_user`; `VECTOR_DB_PROVIDER=pgvector`, `VECTOR_DATASET_DATABASE_HANDLER=pgvector_shared`; `GRAPH_DATABASE_PROVIDER=postgres_demo`, `GRAPH_DATASET_DATABASE_HANDLER=postgres_graph_shared`; `CACHE_BACKEND=postgres`. Explicit connections avoid implicit fallback warnings. |
| `ENABLE_BACKEND_ACCESS_CONTROL`, `REQUIRE_AUTHENTICATION` | Yes | `true` / `true`: per-dataset context isolation with one shared default user; authentication required for API/UI/MCP. Do **not** turn access control off: Cognee 1.6.x (validated on 1.6.19) then skips dataset context and dataset-scoped vector searches leak across projects. |
| `AUTH_TOKEN_COOKIE_SECURE` | Yes for HTTP LAN | `false` so the same-origin UI login/refresh cookies work over plain HTTP port `80`. |
| `LLM_PROVIDER`, `LLM_MODEL`, `LLM_ENDPOINT`, `LLM_MAX_CONCURRENT_REQUESTS` | Yes | `custom`, `openai/local-llm`, `http://gomodel:8080/gomodel/v1`, `2`. |
| `EMBEDDING_PROVIDER`, `EMBEDDING_MODEL`, `EMBEDDING_ENDPOINT`, `EMBEDDING_DIMENSIONS`, `EMBEDDING_MAX_COMPLETION_TOKENS`, `EMBEDDING_ENCODING_FORMAT`, `EMBEDDING_BATCH_SIZE` | Yes | `openai_compatible`, `llama-cpp/qwen3-embedding-4b`, `http://gomodel:8080/gomodel/v1`, `2560`, `4096`, `float`, `8`. |
| `POOL_ARGS`, `VECTOR_POOL_ARGS` | Yes | Bounded pools matching `cognee_user`'s connection limit 24 and database limit 32. |

One-shot provisioning (`cognee-db-init`) takes `APP_NAME`, `APP_DB`, `APP_ROLE`,
`APP_SCHEMA`, `APP_VECTOR`, `APP_VECTOR_SCHEMA`, `APP_SEARCH_PATH`,
`APP_ALLOW_CREATE_SCHEMA`, `APP_ROLE_CONNECTION_LIMIT`, and
`APP_DB_CONNECTION_LIMIT`; the script accepts `APP_PASSWORD` or falls back to
`DB_PASSWORD`. Cognee's job sets `APP_VECTOR_SCHEMA=public`,
`APP_SEARCH_PATH="cognee, public"`, and `APP_ALLOW_CREATE_SCHEMA=1` so
`pgvector_shared` can create `ds_<dataset_id>` schemas and resolve `halfvec`
from the shared extension in `public` (USAGE only, no CREATE). Future
applications run the same image/script with their own values and the strict
defaults (vector in their own schema, no CREATE on the database) and never
share `cognee`'s role or schema.

No `VLLM_BASE_URL`, `VLLM_MODEL`, `VLLM_API_KEY`, `VLLM_IMAGE`, `VLLM_HF_CACHE`,
`VLLM_UID`, `VLLM_GID`, `VLLM_MODELS`, `VLLM_MODELS_MODE`, or
`VLLM_BUILD_*` variables are used. Remove stale ones from `.env`. `HF_TOKEN` is
not stored in `.env` because GoModel receives every variable from that file.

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
| `opencode-go/<model-id>` | OpenCode Go chat | chat |
| `opencode-embed/<model-id>` | OpenCode Go embeddings | embedding |
| `llama-cpp/qwen3-embedding-4b` | Local llama.cpp | embedding |
| `local-embeddings` | Virtual redirect to `llama-cpp/qwen3-embedding-4b` | embedding |
| `basalt/local-llm` | Basalt (Mistral 5 Nano) | chat, vision |
| `local-llm` | Virtual redirect to `basalt/local-llm` | chat, vision |
| `nemotron-nim/nemotron-3.5-asr-streaming-0.6b` | Nemotron ASR NIM via `asr-bridge` | audio_transcription |
| `local-asr` | Virtual redirect to `nemotron-nim/nemotron-3.5-asr-streaming-0.6b` | audio_transcription |
| `qwen3-tts/qwen3-tts-0.6b-customvoice` | Qwen3-TTS 0.6B CustomVoice via `tts-bridge` | audio_speech |
| `local-tts` | Virtual redirect to `qwen3-tts/qwen3-tts-0.6b-customvoice` | audio_speech |

The unqualified `local-llm`, `local-embeddings`, `local-asr`, and `local-tts`
names are the client-facing local IDs. GoModel returns both the provider-qualified
`basalt/local-llm`, `llama-cpp/qwen3-embedding-4b`,
`nemotron-nim/nemotron-3.5-asr-streaming-0.6b`, and
`qwen3-tts/qwen3-tts-0.6b-customvoice` and the exact virtual aliases `local-llm`,
`local-embeddings`, `local-asr`, and `local-tts`. The chat virtual model has an
`1800` second timeout and a `600` second response-header timeout so long
agent/tool calls are not cut short. The embedding, ASR, and TTS virtual models
each have a `600` second timeout and a `600` second response-header timeout. There
is no `local_embed/...`, `audiocpp/...`, or `vllm/...` catalog entry.

Basalt provider metadata in `config/gomodel/config.yaml`:

- `display_name: "Mistral 5 Nano (Basalt)"`
- `modes: [chat]`
- `context_window: 393216`
- `capabilities`: `vision`, `function_calling`, `structured_output`,
  `reasoning`, `prompt_caching` all `true`.

Nemotron ASR provider metadata in `config/gomodel/config.yaml`:

- `display_name: "Nemotron 3.5 ASR Streaming 0.6B (NIM)"`
- `family: nemotron_asr`
- `modes: [audio_transcription]`
- `capabilities`: `streaming: true`.

Qwen3-TTS provider metadata in `config/gomodel/config.yaml`:

- `display_name: "Qwen3-TTS 0.6B CustomVoice"`
- `family: qwen3_tts`
- `modes: [audio_speech]`.

Allowlist behavior:

- `models_mode: allowlist` makes the configured list authoritative.
- Only listed models appear in `/gomodel/v1/models`.
- Any other request returns HTTP `404` with `code: model_not_found`.
- A managed key's `allowed_models` intersects with the provider catalog, so a
  key can see only a subset.
- The master key sees the full catalog, including both embedding models and
  the local ASR model.
- An environment `<PROVIDER>_MODELS` list replaces the YAML list and drops its
  metadata, so do not set one unless intentionally replacing the whole catalog.

Resilience behavior:

- `local-llm` is the one `strategy: failover` virtual model:
  `basalt/<LOCAL_MODEL_ALIAS>` → `opencode-go/hy4-flash`, `timeout: 300` and
  `response_header_timeout: 300` per attempt, `session_affinity: false`.
  Basalt is always preferred when available; on a retryable error or a 300s
  attempt timeout, GoModel retries against Hy4.1 flash and returns to Basalt
  once it recovers. This affects every `local-llm` client, including Cognee.
- Basalt, `llama-cpp`, and `nemotron-nim` use `max_retries: 0` and a disabled
  circuit breaker.
  A stopped engine should fail fast locally, not retry into the same outage; a
  breaker left open by a restart must not block the next engine start.
- `/v1/messages` (Anthropic-compatible) translates into the selected
  OpenAI-compatible provider. It is not another upstream provider.

The Cognee backend uses a dedicated GoModel managed key named `cognee-backend`
with `allowed_models: ["local-llm", "llama-cpp/qwen3-embedding-4b"]` (GoModel
allows the exact virtual alias `local-llm` by name and covers both its Basalt
and `opencode-go/hy4-flash` failover targets). Create or rotate it through
`POST /gomodel/admin/auth-keys`; never
reuse the master key. The key is stored only in `.env.cognee` as both
`LLM_API_KEY` and `EMBEDDING_API_KEY`.

Current cloud chat allowlist (explicit, two models):

`deepseek-v4.1-flash` (DeepSeek V4.1 Flash 1214) and `hy4-flash`
(Hy4.1 flash). Do not switch the `opencode-go` provider to `merge` or
`fallback`; the allowlist is intentionally narrow.

Cloud embedding: `opencode-embed/qwen3-embedding-8b`.

Local catalog: `llama-cpp/qwen3-embedding-4b`, `basalt/local-llm`,
`nemotron-nim/nemotron-3.5-asr-streaming-0.6b`,
`qwen3-tts/qwen3-tts-0.6b-customvoice`, the exact `local-embeddings`,
`local-llm`, `local-asr`, and `local-tts` virtual aliases. `local-llm` is a
failover virtual model (`basalt/local-llm` → `opencode-go/hy4-flash`, 300s per
attempt, `session_affinity: false`); Cognee uses the same alias as every other
client.

### Cloud pricing

Prices are USD per million tokens, matching
`GET https://opencode.ai/zen/go/v1/models` and the metadata in
`config/gomodel/config.yaml`. DeepSeek cells are **standard / peak**; peak is
weekdays 01:00-04:00 and 06:00-10:00 UTC.

| Model | Input | Cached input | Output |
|---|---:|---:|---:|
| `deepseek-v4.1-flash` | 0.15 / 0.30 | 0.003 / 0.006 | 0.60 / 1.20 |
| `hy4-flash` | 0.07 | 0.003 | 0.281 |
| `qwen3-embedding-8b` | 0.01 | - | 0 |

`hy4-flash` is the upstream ID for the model displayed as **Hy4.1 flash**
(canonical `tencent/hy4-flash`). Its cloud chat ID through GoModel is
`opencode-go/hy4-flash`.

GoModel still calls the upstream `/models` endpoint to enrich configured
entries. That call can fail with HTTP `403 Workspace access denied`; the YAML
metadata still applies, so the catalog stays complete. Some upstream models may
be disabled for the workspace or hosted in a region not enabled for the
account. GoModel will accept an allowlisted model and surface the upstream
error; keep the list to models that actually respond.

## 5. Basalt engine

Basalt v0.11.0 (`14a54d72362ff3c92d15acc19fd3054cf20bc3b6`, released
2026-12-23) is the only bundled local engine. It serves **Mistral 5 Nano** from
the `Mistral-5-Nano-Preview-MXFP4.basalt` pack. It publishes no host port;
GoModel reaches it at `basalt:8080/v1`.

### Why this pin and wrapper

Upstream publishes a prebuilt Arm64 release archive for `sm_121`, but no
container image. The official archive is `basalt-v0.11.0-linux-arm64.tar.gz`:

- Size: `108,422,552` bytes.
- SHA-256: `bb0a8b880d118b54238ae6a092bdcb74f05839545360c92849776731c3321bdb`.
- Built for `sm_121` with CUDA `13.0.2`; minimum NVIDIA driver `580.95.05`.

This replaces the legacy `dingzhao100/basalt-arm-sm121-dgxspark` fork pin
(`3bb4f956`) and its Qwen 3.8 Flash Next setup. Upstream v0.11.0 has the flags
and packaging this stack needs, so the wrapper image compiles nothing:

- `nvidia/cuda:13.0.2-runtime-ubuntu24.04` supplies cuBLAS 13, glibc 2.38,
  and the driver-library path inherited from the base image.
- The archive (which contains `bin/`, `data/`, `serve/`, `tools/`, `docs/`,
  `pyproject.toml`, `uv.lock`, `LICENSE`, `THIRD_PARTY_LICENSES`) is extracted
  to `/opt/basalt`.
- `uv 0.12.19` (aarch64 SHA-256
  `0804e9b164c64b6914182d5920c08551958a095986f10a3731056df701126436`) builds
  `/opt/basalt/.venv` from the archive's `uv.lock` using Ubuntu 24.04's
  system Python 3.12 (`>=3.12,<3.15`) with `uv sync --locked --inexact
  --project /opt/basalt`.
- Python bytecode is precompiled. The runtime omits FFmpeg because Mistral 5
  Nano accepts images only, not video.
- The image runs as uid/gid `1000` (`basalt`), keeps `/opt/basalt` root-owned
  and read-only, sets `HOME=/data`, and exposes `/data` (named volume
  `basalt_data`) and `/models` (read-only host mount).
- `basalt` (`bin/basalt`) is an ELF launcher that finds `.venv/bin/python` in
  its source tree and runs `serve/`; `basalt doctor` verifies the NVIDIA driver,
  Blackwell GPU, cuBLAS, Python environment against `uv.lock`, model files, and
  the server port. The image sets `PATH=/opt/basalt/bin:$PATH` and
  `WORKDIR /opt/basalt`.

### Build

The build needs no GPU and no model file. The first build downloads the pinned
GitHub release archive, `uv`, and the Python wheels:

```bash
docker compose build basalt
```

`docker/basalt/Dockerfile` uses `ADD --checksum=sha256:...` for both downloads
and re-verifies with `sha256sum` in a `RUN`. Build arguments in Compose default
to the reviewed pins (`BASALT_VERSION`, `BASALT_COMMIT`,
`BASALT_ARCHIVE_SHA256`, `BASALT_CUDA_TAG`). Override only when deliberately
moving versions. Verify the result:

```bash
docker run --rm --entrypoint basalt localme/basalt:0.11.0 --version
```

After the model file is present, run the doctor preflight (it checks the
groups, cuBLAS, environment, model file, and port):

```bash
docker compose run --rm --entrypoint basalt basalt \
  doctor /models/Mistral-5-Nano-Preview-MXFP4.basalt
```

### Download the model pack

The pack is `Mistral-5-Nano-Preview-MXFP4.basalt`, `59,214,119,810` bytes
(~55.15 GiB), SHA-256
`a4112e8130f4ac34979a4e3b41ef93327786e5cb85a8ccc64d8a25a653fcc200`, from
`jesdga/Mistral-5-Nano-Basalt` (source model
`mistralai/NemoChonk-Nano-95B-A7B-Preview` revision
`9cd610c3f4de49ebdaed5ca745acee74757713d6`). Download only that one file:

```bash
mkdir -p "$HOME/models/basalt"
hf download jesdga/Mistral-5-Nano-Basalt \
  Mistral-5-Nano-Preview-MXFP4.basalt \
  --local-dir "$HOME/models/basalt"
```

If models live elsewhere, set `BASALT_MODEL_HOST_DIR` to that absolute path.
Compose mounts it read-only at `/models`; the pack is never copied into a
writable volume.

### Serving shape

| Setting | Default | Why |
|---|---|---|
| `--max-context` | `393216` | Approved 384K context target. |
| `--max-running` | `2` | Two concurrent request slots; the rest queue as the pool has room. |
| `--kv` | `fp8` | Mistral 5 compressed-attention default; `int8` is the alternative. |
| `--kv-pool` | `on` | v0.11.0 refuses `N`/`full` for Mistral 5: the pool holds one conversation of the context and the slots' state; no floor. |
| `--vision` | `dynamic` | Mistral 5 Nano supports images only, and `dynamic` encodes inside the engine. `cpu`/GPU sidecar modes are refused for this model. |
| `--media-cache` | on | Reuses in-memory image embeddings with dynamic vision. |
| `--prompt-cache` | `6` | Keeps six prompt checkpoints per conversation for prefix reuse. |
| `--checkpoint-pool-mib` | `4096` | Shared page-locked checkpoint pool. |
| `--conversation-cache-mib` | `0` | Conversation parking in RAM stays off. |
| `--conversation-cache-disk-mib` | `0` | Conversation parking on disk stays off. |
| `--vram-reserve-mib` | `12288` | Approved headroom for other services/host on unified memory. |
| `--ram-reserve-mib` | `4096` | Approved host RAM headroom. |
| `--health-loading` | `503` | `/health` answers 503 while loading and 200 with `loaded: true` when ready. |
| `--spec` | omitted | Keeps the pack's default MTP drafter (`--spec 4`); lossless verification. No lossy routing flags. |
| `--host` / `--port` | `0.0.0.0` / `8080` | Internal Compose-network listener; no host port is published. |
| `--api-key` | `BASALT_API_KEY` | Internal key required by GoModel and the dashboard; blank leaves `/v1` unprotected. |

`--prompt-cache` plus `--checkpoint-pool-mib` is the prefix/prompt caching
mechanism. There is no separate `--enable-prefix-caching`; `--prompt-cache-every`
belongs to Flash-Next, not Mistral 5. `--relaxed-drafting`, `--route-prior`,
`--route-tail-skip`, `--parallel`, `--slot-full-context`, and the old UMA flags
must not be added. The entrypoint rejects the legacy environment variables named
in [3.1 Environment reference](#31-environment-reference).

### Memory behavior and fallback

Mistral 5 Nano has 8 SDSA layers plus MTP, at `6,436` bytes per position. At
393,216 positions the KV cells are about `2.36 GiB`; at 262,144 positions about
`1.57 GiB`. With `--max-running 2`, the slots share one full-context KV pool
plus slot state; they do **not** each hold a separate full 384K context.

The 2026-12-22 live validation measured:

- Basalt/Mistral 5 Nano: `55,840,930,684` bytes loaded, `46.22 GiB` MXFP4
  experts (512 of 512 experts per layer on the main card, `0.00 GiB` in RAM or
  file), 2 slots, a `2863 MiB` KV pool, and `61,792 MiB` VRAM free after load.
- Process view: `nvidia-smi` reported about `52.7 GiB` for `basalt` and
  `8,008 MiB` for `qwen-embed`; `free -h` showed about `70 GiB` used and
  `50 GiB` available with all six services up and Docling idle.

The conservative planning budget remains:

- Basalt/Mistral 5 Nano: ~79-80 GiB.
- Whole stack including local embeddings and Docling: ~92-94 GiB.
- Headroom on the 121 GiB GB10: ~28-32 GiB for the OS, Docling under load, and
  a future local ASR model (~8-12 GiB budget).

The approved reserves are `BASALT_VRAM_RESERVE_MIB=12288` and
`BASALT_RAM_RESERVE_MIB=4096`. Before starting Basalt, check for roughly 85 GiB
`MemAvailable` (`free -h`). If it is below the floor:

- Confirm no old engine, extra GPU workload, or container is still resident.
- Check `docker stats --no-stream` and `nvidia-smi`.
- Do not start Basalt beside another generation engine.

On a cold boot, start Basalt first, wait for health, then start the remaining
services. If 384K is not viable on the host, stop the stack, set
`BASALT_MAX_CONTEXT=262144`, update `context_window` in
`config/gomodel/config.yaml` to `262144`, recreate `basalt` and `gomodel`, and
restart. The 256K fallback saves about 0.8 GiB of KV cells; it does not give two
simultaneous full 256K conversations. Do not change `--kv-pool` away from `on`.

### Loading and health

`basalt serve` runs the `basalt doctor` checks first and stops with their error
lines if one fails. Watch the first boot:

```bash
docker compose logs -f basalt
```

Expected at load: the engine reports the model loaded and all routed experts
resident in UMA, with zero expert spill, KV pool, or slot scratch failure.
Confirm the health response and Compose health status:

```bash
docker inspect --format '{{.State.Health.Status}}' localme-basalt
docker compose exec -T basalt python3 -c \
  "import json, urllib.request; print(json.load(urllib.request.urlopen('http://127.0.0.1:8080/health')))"
```

With `--health-loading 503`, a loading server answers `503` with
`status: "loading"` and progress; once ready it answers `200` with
`"status": "ok"`, `"loaded": true`, and `"service": "basalt"`. Compose's
healthcheck requires `status == ok` and `loaded is True`.

Protected status for verification (requires the internal key; no host port):

```bash
docker compose exec -T basalt python3 -c \
  "import json, os, urllib.request; k=os.environ['BASALT_API_KEY']; r=urllib.request.Request('http://127.0.0.1:8080/v1/status', headers={'Authorization': 'Bearer '+k}); print(json.load(urllib.request.urlopen(r)))"
```

`/props` and `/v1/status` expose the served context and pool details;
`/slots` exposes slot usage. They are read-only and proxied through Caddy only
under `/basalt/...` with the Basalt key (except `/basalt/health`).

### Migration from the legacy fork

The previous stack ran `localme/basalt:3bb4f956` built from the third-party
`dingzhao100/basalt-arm-sm121-dgxspark` fork serving Qwen 3.8 Flash Next
(`Qwen3.8-FN-NVFP4-DQ6_K.basalt`). That fork's flags and UMA variables are
incompatible with v0.10.0 and are rejected by the new entrypoint.

Migration order (already applied to the live host, keep for future rebuilds):

1. Update `.env`: set `LOCAL_MODEL_ALIAS=local-llm`, add the new `BASALT_*`
   values, remove legacy fork variables, `LOCAL_ENGINE`, and `VLLM_*`.
2. Build `localme/basalt:0.10.0` and verify the archive/uv pins and
   `basalt doctor`.
3. Stop the old stack (`docker compose down --remove-orphans`), wait for
   unified memory release, and fix `basalt_data` ownership if needed:
   `docker run --rm -v localme_basalt_data:/data alpine chown -R 1000:1000 /data`.
4. Cold-start Basalt alone, verify zero spill and health, then start the rest
   and run the verification checklist.
5. Only after validation, remove the old containers/images and the obsolete
   `Qwen3.8-FN-NVFP4-DQ6_K.basalt` pack to recover disk space.

## 6. External vLLM and `/vllm/*`

The old bundled vLLM service, `vllm-download` profile, `vllm` GoModel
provider, and Qwen 3.8 vLLM metadata have been removed. There is no
`vllm/...` model in `/v1/models`, no `VLLM_*` environment in `.env.example` or
Compose, and no vLLM image built or pulled by this stack.

Caddy retains `/vllm` and `/vllm/*` as an operations-only escape hatch. It
strips the prefix and proxies to `CADDY_VLLM_UPSTREAM` (default
`host.docker.internal:8000`), bypassing GoModel authentication, allowlists, and
usage tracking. It is never a client path; block it at the Cloudflare edge and
keep host port `8000` firewalled or on a trusted network if an external server
is run manually. There is no `vllm-download` helper or host cache mount in
Compose for it anymore.

## 7. Local embeddings

The always-on `qwen-embed` service runs llama.cpp's `llama-server` against the
official `Qwen/Qwen3-Embedding-4B-GGUF` model. It is additive to Basalt, has no
host port, and is reachable inside the Compose network at `qwen-embed:8080`,
the same pattern as Basalt. The client-facing endpoint is the standard
`http://<host>/v1/embeddings`; no Caddy change is needed. `EMBED_API_KEY` is
mandatory and authenticates GoModel to the embedding service. GoModel declares
the provider as `llama-cpp`, serving `llama-cpp/qwen3-embedding-4b`, and exposes
the exact virtual alias `local-embeddings` (default `LOCAL_EMBEDDINGS_ALIAS`).
There is no automatic failover: if this service stops, embedding requests fail.

### Why llama.cpp and Q5_K_M

llama.cpp is the best fit for the GB10's unified memory because it does not
reserve a fixed GPU percentage. It maps the GGUF with `--load-mode mmap`, uses
one slot, and allocates only the KV cache and compute buffers it needs. Unlike
a PyTorch/TEI server it does not need BF16 weights or a Python runtime.

The official GGUF sizes are:

| Quant | File size | Approx. resident with 32k context | Use |
|---|---:|---:|---|
| Q4_K_M | 2.33 GiB | ~7.2-7.7 GiB | Absolute-minimum fallback |
| **Q5_K_M** | **2.69 GiB** | **~7.5-8.0 GiB** | **Default: best size/quality balance** |
| Q6_K | 3.08 GiB | ~7.9-8.4 GiB | Small quality step |
| Q8_0 | 3.99 GiB | ~8.8-9.3 GiB | Best quality if memory is not tight |

llama.cpp serves the model alias `qwen3-embedding-4b` with 2560 output
dimensions; GoModel exposes it as `llama-cpp/qwen3-embedding-4b` and
`local-embeddings`. The server context defaults to `32768`, the model's
published 32K maximum. The
physical batch remains `8192`; raising `EMBED_UBATCH` increases compute memory
without increasing the usable sequence length. Changing `EMBED_CONTEXT` also
requires updating the provider's `context_window` in
`config/gomodel/config.yaml`.

Observed on the GB10 with the default Q5_K_M file: llama-server uses about
8,008 MiB of GPU memory, and a 32,001-token request succeeds with 2560 output
dimensions.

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
    "model": "local-embeddings",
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

AnythingLLM prepends the value exactly, including the final colon. Do not set
a passage prefix. If either prefix is changed after documents have been
embedded, re-embed those documents so stored vectors match future queries.

### Download and build

```bash
mkdir -p "$HOME/models/embedding"
hf download Qwen/Qwen3-Embedding-4B-GGUF \
  Qwen3-Embedding-4B-Q5_K_M.gguf --local-dir "$HOME/models/embedding"

docker compose build qwen-embed
```

The image pins upstream llama.cpp release `v1.2.0` at commit
`7b923e60af99239b876f33c192b736623ab573cf`, builds only `llama-server` for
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

### GPU and CPU fallback

`qwen-embed` defaults to `EMBED_GPU_LAYERS=99` and uses about 8 GiB beside
Basalt, which fits within the 384K stack's ~28-32 GiB headroom. If memory is
tight (for example during heavy Docling conversion or an unexpected
allocation), set `EMBED_GPU_LAYERS=0` in `.env` for CPU-only embeddings and
recreate `qwen-embed`.

There is no idle-zero mode: llama.cpp loads the model at startup and stays
resident. That is intentional. The footprint is small next to Basalt, and cold
starts would add latency to every indexing job.

### 7.1 Local ASR (NVIDIA Speech NIM + `asr-bridge`)

The always-on `nemotron-nim` service runs NVIDIA's Speech NIM
(`nvcr.io/nim/nvidia/nemotron-asr-streaming:1.5`, arm64) serving
`nvidia/nemotron-3.5-asr-streaming-0.6b` with the
`name=nemotron-asr-streaming,type=multi,batch_size=32` INT8 TensorRT profile,
which is prebuilt for the GB10 (cc 12.1). Requires an NVIDIA AI Enterprise
license and `NGC_API_KEY` in `.env.ngc` (mode `600`); GoModel never receives
that key. The NIM downloads its cached model profile into the `nim_cache`
volume on first boot (uid/gid `1000` fixed by `nim-cache-init`) and measures
about 9 GiB total (~5.9 GiB container RSS plus ~4 GiB GPU) at `batch_size=32`.
This fits the ~8-12 GiB local ASR budget. The `batch_size=128` profile needs
about 12 GiB GPU + 9 GiB CPU; `batch_size=512` requires 48 GiB-class GPUs.

Nemotron ASR Streaming NIM serves Riva gRPC `StreamingRecognize` (50051) and
an incomplete Realtime WebSocket surface, but no OpenAI file-upload endpoint.
The internal `asr-bridge` container translates both GoModel surfaces into
`StreamingRecognize`:

- `POST /v1/audio/transcriptions` — accepts any ffmpeg-decodable upload
  (WAV, MP3, M4A, FLAC, OGG, WebM), normalizes to 16 kHz mono PCM16 s16le,
  streams in 100 ms chunks, and returns `json`, `text`, or `verbose_json`
  (with `words` when `timestamp_granularities[]=word`). `stream=true` emits
  OpenAI-shaped `transcript.text.delta` / `transcript.text.done` / `[DONE]`
  SSE events.
- `GET /v1/realtime?intent=transcription` — accepts GoModel/OpenAI GA
  transcription events (`session.update`, `input_audio_buffer.append`,
  `commit`, `done`, `clear`), streams 16 kHz mono PCM16 over one gRPC session,
  and returns incremental `conversation.item.input_audio_transcription.delta`
  plus `.completed` with `words` and `usage: {"type": "duration", "seconds": ...}`
  so GoModel's realtime usage tap records the session.

`language` defaults to `auto` (the model's multilingual language-ID prompt
conditioning); clients can force a locale such as `en-US` or `hi-IN`.
`ASR_BRIDGE_API_KEY` authenticates GoModel to the bridge. Neither container
publishes a host port or has a Caddy route, and no passthrough/bypass route is
enabled: GoModel's `/v1/audio/transcriptions` and `/v1/realtime` are the only
client paths, so keys, allowlists, `log_audio_bodies: false`, and usage
tracking apply to both.

### 7.2 Local TTS (Qwen3-TTS 0.6B CustomVoice + `tts-bridge`)

The always-on `tts-bridge` service runs the official
`Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice` checkpoint (~2.4 GiB on disk) with
`qwen-tts==0.1.1` and `torch==2.9.1+cu130` in bfloat16 on CUDA 13 (GB10 sm_121).
It uses PyTorch SDPA attention rather than compiling FlashAttention on Arm64,
and serializes generation with an asyncio lock because one GPU model is
resident. It publishes no host port and has no Caddy route; GoModel reaches it
at `tts-bridge:8000/v1` and exposes `/v1/audio/speech` plus the voice-discovery
extension `/v1/audio/voices?model=local-tts`.

Endpoints implemented by the bridge (all authenticated with the internal
`TTS_BRIDGE_API_KEY`, except `/health`):

- `POST /v1/audio/speech` — OpenAI JSON body (`input`, optional `voice`,
  `language`, `response_format`, `speed`, `instructions`, `max_new_tokens`).
  `input` is capped at 4000 characters. GoModel's injected `alloy` is mapped to
  `TTS_DEFAULT_VOICE` (`vivian`); everything else is validated against the
  checkpoint's 9 built-in speakers (`vivian`, `serena`,
  `uncle_fu`, `dylan`, `eric`, `ryan`, `aiden`, `ono_anna`, `sohee`), with
  `ryan` and `aiden` English-native. `language` defaults to `Auto` and
  accepts any of the 10 supported languages. `response_format` supports `wav`
  (default), `mp3`, `flac`, `pcm`, `aac`, and `opus` (non-WAV/PCM encoding and
  `speed` 0.25-4.0 use ffmpeg). `instructions` is passed as `instruct`
  best-effort: the 0.6B CustomVoice checkpoint does not advertise instruction
  style control. Audio is 24 kHz mono.
- `GET /v1/audio/voices?model=...` — GoModel voice discovery shape
  `{"voices": [{"id": ..., "name": ...}]}`.
- `GET /v1/models` — single allowlisted model ID.
- `GET /health` — `503` while loading, `200` with `status: ok` and
  `loaded: true` once ready (matches the Compose healthcheck).

Download the checkpoint once (the `speech_tokenizer` directory is included in
the same repo, so no separate tokenizer download is needed):

```bash
mkdir -p "$HOME/models/tts"
hf download Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice \
  --local-dir "$HOME/models/tts/Qwen3-TTS-12Hz-0.6B-CustomVoice"
docker compose build tts-bridge
```

`$HOME/models/tts` is mounted read-only at `/models`; the image contains no
model weights and runs as uid/gid `1000` with `HOME=/data`. Expected VRAM
footprint is ~4-6 GiB (2.4 GiB bfloat16 weights plus CUDA/torch runtime),
inside the headroom beside 384K Basalt (~52.7 GiB), `qwen-embed` (~8 GiB), and
the ASR NIM (~9 GiB). There is no automatic failover, and
`logging.log_audio_bodies: false` keeps synthesized audio out of GoModel's
SQLite request log. Clients use the exact virtual alias `LOCAL_TTS_ALIAS`
(default `local-tts`), which redirects to `qwen3-tts/<TTS_MODEL_ALIAS>`;
managed keys must allow the provider-qualified target ID.

## 8. GoModel gateway

GoModel is the reverse proxy / AI gateway. It runs with `BASE_PATH=/gomodel`,
so its API, health, assets, and dashboard live under `/gomodel/*`. Caddy
additionally rewrites the standard OpenAI surface `/v1/*` onto `/gomodel/v1/*`.

Client surfaces:

- OpenAI-compatible: `/v1/models`, `/v1/chat/completions`, `/v1/responses`,
  `/v1/embeddings`, `/v1/audio/transcriptions`, and related `/v1/*` routes.
- Realtime transcription: `GET /v1/realtime?intent=transcription&model=local-asr`
  WebSocket upgrade (OpenAI Realtime transcription events).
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
  context limits, capabilities, and prices cleanly.
- The `basalt`, `llama-cpp`, `nemotron-nim`, `qwen3-tts`, `opencode-go`, and
  `opencode-embed` blocks are mounted read-only at `/app/config/config.yaml`.
  There is no `vllm` or `audiocpp` block.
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
- `/basalt/*` proxies only dashboard assets, health, and key-protected read-only
  data/status endpoints; Basalt's model API and mutating controls are not
  proxied. This includes the v0.11.0 dashboard's relative `web/`, `fonts/`,
  `api/state/stream`, `api/monitor`, `api/logs`, `props`, and `v1/status`
  routes used by the console.
- `/vllm/*` strips the prefix and proxies to `CADDY_VLLM_UPSTREAM`
  (`host.docker.internal:8000` by default). This is an operations escape hatch
  with no bundled service.
- `/docling/*` strips the prefix and proxies to Docling Serve.
- `/cognee/api/v1/*` and `/cognee/health` strip `/cognee` and proxy to the
  Cognee backend; `Location: /api/...` response headers are rewritten to
  `/cognee/api/...`. No UI, Swagger, or MCP route is exposed.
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
- **`local-llm` can fall over to the cloud.** A local outage or a 300-second
  attempt timeout sends prompts — including Cognee memory extraction — to
  `opencode-go/hy4-flash`, so content leaves the machine and incurs usage cost.
  `OC_API_KEY` lives only in the operator's shell (`~/.bashrc`) and is passed to
  `gomodel` at container creation; never put it in `.env` (which GoModel loads
  into every container via `env_file`). Recreate `gomodel` from an interactive
  shell after changing the key.
- **The edge is LAN-gated; public access needs Cloudflare protection.** Caddy
  accepts loopback, Docker bridge, RFC1918, and IPv6 private/link-local sources.
  Compose cannot enforce source-CIDR rules, so do not remove
  `CADDY_ALLOWED_NETWORKS` and expect the port mapping to do it. For stronger
  LAN isolation, bind `CADDY_BIND_ADDR` to a specific LAN IP instead of
  `0.0.0.0` only if loopback verification, all LAN IPs, and IPv6 clients of
  `barsana` use that address (on this multi-homed host `0.0.0.0` is safer).
  Tunnel traffic arrives from cloudflared's Docker IP and passes the
  guard; use Cloudflare Access/edge rules for public authentication and protect
  `/gomodel`, `/basalt`, and `/docling` paths. Block `/vllm/*` and `/cognee/*` publicly.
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
- **`/vllm/*` bypasses GoModel, and `/cognee/*` bypasses GoModel's model
  allowlists.**
  There is no bundled vLLM service and no vLLM key in `.env.example`. If an
  external server listens on host port `8000`, keep it behind a host firewall
  or trusted network and never expose `/vllm/*` through the Cloudflare Tunnel.
  Cognee's API is protected by its own login/API keys, not GoModel keys, and
  lives on the same catch-all Caddy site, so block `/cognee/*` at the
  Cloudflare edge (or route no public hostname to Caddy). Do not attach it to
  the tunnel.
- **Cognee backend and UI are on the server; MCP is local.** There is no
  `cognee-mcp` container, extra hostname, or published Cognee host port.
  The UI is built from the official 1.6.21 frontend with `basePath=/cognee/ui`
  and no DB/env secrets; it calls the backend same-origin at
  `http://<host>/cognee`. Caddy rewrites the `/api/` `Location` headers and the
  `auth_token_refresh` cookie path under `/cognee`. MCP is a local `uvx` stdio
  process; never give it the database credentials.
- **The NGC key is a credential.** Keep `NGC_API_KEY` in `.env.ngc` (mode
  `600`, ignored by git), never in `.env`, documentation, or a shell command.
  GoModel receives every `.env` variable through `env_file` and must not
  receive the NGC key. Rotate it in NGC if exposed and recreate
  `nemotron-nim`. `ASR_BRIDGE_API_KEY` is a separate internal credential
  shared only by `gomodel` and `asr-bridge`; clients always use GoModel keys.
- **`tts-bridge` is internal-only.** It publishes no host port and has no Caddy
  route; `TTS_BRIDGE_API_KEY` authenticates GoModel to the bridge only, and
  clients always use GoModel keys at `/v1/audio/speech`. Speech inputs/outputs
  are excluded from the request log by `logging.log_audio_bodies: false`.
  The 0.6B CustomVoice checkpoint is a read-only host mount, and the image
  runs as uid/gid `1000` with PyTorch 2.9.1+cu130, `qwen-tts==0.1.1`, and
  bfloat16 SDPA attention.
- **Live ASR stays behind GoModel.** `/v1/realtime?intent=transcription`
  upgrades through Caddy to GoModel's WebSocket relay and then to
  `asr-bridge`; no passthrough provider or direct Caddy route to `asr-bridge`
  or `nemotron-nim` is enabled.
- **Basalt exposes only its dashboard at the edge.** It has no host port, and
  Caddy proxies `/basalt/*` dashboard assets, health, and key-protected
  read-only endpoints. Basalt's model API and mutating controls are not
  proxied. Set `BASALT_API_KEY` and mount `/models` read-only. The wrapper
  image runs as uid 1000 with a read-only install tree and no FFmpeg; the
  official release archive and `uv` are pinned by SHA-256 in the Dockerfile.
- **Mistral 5 Nano is image-only.** `--vision dynamic` accepts images; video is
  not supported by this model/pack. Through GoModel, remote `http(s)` image
  URLs are not enabled; clients must send `data:` URLs. The media cache is
  in-memory only.
- **`qwen-embed` is internal-only.** It publishes no host port and has no Caddy
  route. `EMBED_API_KEY` is mandatory and authenticates GoModel to llama.cpp,
  but it is an internal credential, not a replacement for GoModel keys. The
  GGUF is mounted read-only and needs no writable volume.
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
  no host port and no Caddy route, and Basalt exposes only its dashboard
  through Caddy. `cloudflared` has no host port and shares only the `tunnel`
  network with Caddy.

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
with Basalt or hit out-of-memory errors. Docling uses the same GPU as Basalt,
so conversions and inference contend for memory and compute.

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
rest. Basalt sizes its expert cache and unified-memory plan from `MemAvailable`;
letting it make that plan before `qwen-embed` (~8 GiB), `nemotron-nim`
(~9 GiB), PostgreSQL (1 GiB cap), and Cognee (4 GiB cap) take their memory
avoids a reduced initial plan. Create `.env.postgres` and `.env.cognee` from
their templates before the first start (mode 600); Compose will not load
without them.

```bash
docker compose up -d basalt
docker compose ps basalt
# wait for healthy, or watch logs briefly:
docker compose logs -f basalt
# Ctrl-C the log once Basalt reports loaded and healthy, then:
docker compose up -d
docker compose ps
```

Expected: `basalt`, `qwen-embed`, `nim-cache-init` (Exited 0),
`nemotron-nim`, `asr-bridge`, `tts-bridge`, `gomodel`, `docling-serve`,
`postgres`, `cognee-db-init` (Exited 0), `cognee`, `caddy`, and `cloudflared`
are `Up` (the one-shot services completed). `postgres` starts with no
application schema; `cognee-db-init` provisions `cognee_db`/`cognee_user`/
`cognee` before `cognee` starts. `cloudflared` needs a valid `TUNNEL_TOKEN` in
`.env.cloudflare`; `nemotron-nim` needs `NGC_API_KEY` in `.env.ngc` and
downloads its model profile into `nim_cache` on first boot, so initial startup
can take several minutes.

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

The local MCP logs are not Compose logs; run them on the dev machine.
Cognee startup logs can include a tokenizer lookup warning for the local
embedding alias (`llama-cpp/qwen3-embedding-4b` is not a Hugging Face repo); it
falls back to approximate token counts and is benign.

### Restart and recreate

```bash
docker compose restart basalt
docker compose restart qwen-embed
docker compose restart nemotron-nim asr-bridge
docker compose restart tts-bridge
docker compose restart gomodel caddy
docker compose restart postgres cognee
docker compose restart docling-serve
docker compose restart cloudflared
```

Restarting `basalt` or `qwen-embed` reloads the model, which takes minutes for
Basalt and a few seconds for embeddings. `restart` does not reload `.env`,
`.env.postgres`, `.env.cognee`, `.env.ngc`, or `.env.cloudflare`. After changing
any of those files, `config/gomodel/config.yaml`, or `config/caddy/Caddyfile`,
recreate the affected containers:

```bash
docker compose up -d --force-recreate basalt
docker compose up -d --force-recreate qwen-embed
docker compose up -d --force-recreate nemotron-nim asr-bridge
docker compose up -d --force-recreate tts-bridge
docker compose up -d --force-recreate gomodel caddy
docker compose up -d --force-recreate postgres
docker compose up -d --force-recreate cognee
docker compose up -d --force-recreate docling-serve
docker compose up -d --force-recreate cloudflared
```

Changing `.env.cognee` requires recreating `cognee`; after changing
`DB_PASSWORD`, rerun `docker compose run --rm cognee-db-init` first so the role
password matches. After changing `.env.postgres`, recreate `postgres`. Run
`docker compose run --rm cognee-db-init` after changing the provisioner or its
`APP_*` values. Rotating the GoModel managed key requires updating both
`LLM_API_KEY` and `EMBEDDING_API_KEY` in `.env.cognee` and recreating
`cognee`.

Changing `BASALT_MAX_CONTEXT`, `BASALT_MAX_RUNNING`, `BASALT_KV`,
`BASALT_MODEL_FILE`, or another `BASALT_*` value requires recreating Basalt.
When changing `BASALT_MAX_CONTEXT`, also update the Basalt `context_window` in
`config/gomodel/config.yaml` and recreate `gomodel`. Changing `EMBED_CONTEXT`,
`EMBED_MODEL_FILE`, `EMBED_API_KEY`, or another `EMBED_*` value requires
recreating `qwen-embed`, and `gomodel` must be recreated when `EMBED_BASE_URL`,
`EMBED_MODEL_ALIAS`, or `EMBED_API_KEY` changes. Changing `NIM_TAGS_SELECTOR`,
`NGC_API_KEY`, or `NIM_IMAGE` requires recreating `nemotron-nim`; changing
`ASR_BRIDGE_API_KEY`, `ASR_MODEL_ALIAS`, `ASR_BRIDGE_BASE_URL`, or
`docker/asr-bridge/app.py` requires rebuilding/recreating `asr-bridge` and
recreating `gomodel` when its endpoint or key changes. Changing
`TTS_MODEL_DIR`, `TTS_MODEL_HOST_DIR`, `TTS_DEFAULT_VOICE`, or
`TTS_BRIDGE_API_KEY` requires recreating `tts-bridge`, and recreating `gomodel`
when the key or `TTS_MODEL_ALIAS` changes; changing `docker/tts-bridge/app.py`
or `requirements.txt` requires rebuilding/recreating `tts-bridge`.

If `basalt_data` was created by an older image with a different UID, fix its
ownership before starting the new image:

```bash
docker run --rm -v localme_basalt_data:/data alpine chown -R 1000:1000 /data
```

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
   Cloudflare. Allow outbound TCP **and** UDP `7844` in the host firewall;
   cloudflared 2026.12.2's precheck reports both TCP (HTTP/2) and UDP (QUIC)
   7844 passing on this host, with QUIC as the primary protocol. No router
   port forwarding is needed.
5. Before relying on the public hostname, protect the full Caddy surface:
   use Cloudflare Access for `/gomodel/*`, `/basalt/*`, and `/docling/*`; set
   `DOCLING_API_KEY` in `.env` and recreate `docling-serve` if Docling is
   reachable; block `/vllm/*` and `/cognee/*` at Cloudflare or leave no server
   behind them. `/v1/*` still requires GoModel keys; `/cognee/*` is protected by
   Cognee API keys/login but must not be public.

To change the token later, update `.env.cloudflare` and recreate `cloudflared`.
Removing a public or private-hostname route, or an Access policy, is done in
the Cloudflare dashboard and takes effect without recreating the container.

### Upgrade images

```bash
docker compose pull
docker compose up -d --wait --wait-timeout 1800
```

GoModel is pinned by digest (`GOMODEL_IMAGE` override available). Basalt is built locally from the
official v0.11.0 release archive pin in `docker/basalt/Dockerfile`; rebuild it
with `docker compose build basalt` after changing `BASALT_VERSION`,
`BASALT_ARCHIVE_SHA256`, the `uv` pin, or the Dockerfile. `qwen-embed` is built
locally from pinned llama.cpp; rebuild it with `docker compose build qwen-embed`
after changing `EMBED_BUILD_COMMIT` or `docker/embed/Dockerfile`. `asr-bridge`
and `tts-bridge` are local Python images; rebuild them after changing their
code, requirements, or pinned versions. GoModel, Docling Serve, Caddy,
`cloudflared`, `postgres`, `cognee`, the NIM, and `nim-cache-init` all default
to image digests in Compose (`GOMODEL_IMAGE` / `DOCLING_IMAGE` / `NIM_IMAGE`
overrides available), so `docker compose pull` does not move them underneath
you; move versions and digests deliberately, and run a Cognee schema and
restore check before upgrading its image. The local dev MCP is pinned
separately to `cognee-mcp==1.0.1`.
`--no-autoupdate` disables in-container self-updates, so image updates are
manual.

`docker compose pull` pulls every service image, including the roughly 9 GB
Docling CUDA image. To update one service only, name it:
`docker compose pull docling-serve && docker compose up -d docling-serve`.
A Cognee upgrade must preserve the provisioner's schema and ownership; run a
backup first, update the pinned image, recreate `cognee`, watch migrations, and
verify no tables appeared in `public`.

### Stop

```bash
docker compose down --remove-orphans
```

This stops Basalt, `qwen-embed`, `cloudflared`, `postgres`, `cognee`, and the
rest of the stack, disconnects the remote hostname, and frees the GPU.
`--remove-orphans` also removes stale containers from the retired vLLM service
if one still exists. It keeps the `gomodel_data`, `caddy_data`, `caddy_config`,
`basalt_data`, `postgres_data`, `cognee_data`, and `cognee_system` volumes,
including dashboard keys, usage, Cognee's database, and its stored source
bytes. The `.env.cloudflare` token file and the other secret env files remain on
disk and are not deleted by Compose. The host model files and build caches
remain on disk. The `.basalt` model pack and the embedding GGUF are read-only
host bind mounts and are never deleted by Compose.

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
The `basalt_data` volume holds Basalt's engine log and runtime state under
`HOME=/data`. It can be recreated; the `.basalt` model pack is a read-only host
bind mount and is not part of the volume.

### Cognee backup and restore

Cognee's persistent state is **PostgreSQL `cognee_db` plus the `cognee_data`
volume**. There is no Markdown archive; `cognee_data` stores the raw uploaded
source bytes and derived text. `cognee_system` is runtime state and is not
backed up. Both scripts use Docker and the live containers/volumes; run them
from the repository root.

```bash
# Consistent logical dump + data-volume archive under backups/cognee-<UTC>/
scripts/cognee/backup.sh

# Destructive restore from a specific backup; stops cognee, drops/recreates
# cognee_db, restores the dump, reprovisions grants/search_path/limits,
# replaces cognee_data, and waits for backend health.
scripts/cognee/restore.sh backups/cognee-YYYYmmddTHHMMSSZ --yes
```

The backup directory holds `cognee_db.dump` (`pg_dump -Fc`), `cognee_data.tgz`,
and `SHA256SUMS`. `restore.sh` verifies the checksums, requires `--yes`, removes
the provisioned empty schema before restoring, and re-runs `cognee-db-init`
afterward to enforce role/database settings. Stop local MCP/helper writes before a
restore. Do not restore by copying `/var/lib/postgresql/data`; logical dumps
keep the shared server's other databases untouched. Test a restore drill before
a Cognee image upgrade and after changing the provisioner.

The embedding GGUF is a read-only host bind mount. The host build caches for
`qwen-embed` can be regenerated. `docker compose down -v` does not delete host
model files or build caches, but it **does delete `postgres_data` and
`cognee_data`**: keep a current backup before using `-v`.

## 12. Verification checklist

Run these after a configuration change or a rebuild.

```bash
docker compose config --quiet
docker compose ps

curl -fsS http://127.0.0.1/caddy/healthz
curl -fsS http://127.0.0.1/gomodel/health
curl -fsS http://127.0.0.1/docling/ready
curl -fsS http://127.0.0.1/basalt/health
docker compose ps tts-bridge
curl -fsS http://127.0.0.1/v1/audio/voices?model=local-tts \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY"
```

Basalt health and doctor:

```bash
docker inspect --format '{{.State.Health.Status}}' localme-basalt
docker compose run --rm --entrypoint basalt basalt doctor \
  /models/Mistral-5-Nano-Preview-MXFP4.basalt
```

Expected: Compose health `healthy`; `/basalt/health` returns `status: ok`,
`loaded: true`, `service: basalt` (HTTP 503 with `status: loading` while it
loads). The doctor checks the NVIDIA driver, GB10 GPU, cuBLAS 13, Python
environment against `uv.lock`, model file, and server port.

Model catalog:

```bash
set -a; . ./.env; set +a
curl -fsS -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  http://127.0.0.1/v1/models | jq -r '.data[].id'
```

Expected: the configured cloud chat IDs, `opencode-embed/qwen3-embedding-8b`,
`llama-cpp/qwen3-embedding-4b`, `local-embeddings`, `basalt/local-llm`, the
exact `local-llm` alias, `nemotron-nim/nemotron-3.5-asr-streaming-0.6b`, and
`local-asr`. There is no `local_embed/...`, `audiocpp/...`, or `vllm/...` entry.
Check Basalt metadata:

```bash
curl -fsS -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  http://127.0.0.1/v1/models/local-llm | jq '.metadata // .data.metadata // .'
```

Expected metadata includes `display_name: "Mistral 5 Nano (Basalt)"`,
`context_window: 393216`, and `vision`/`function_calling`/`reasoning`/
`prompt_caching` capabilities. The catalog also includes `local-tts` and
`qwen3-tts/qwen3-tts-0.6b-customvoice`.

Chat:

```bash
curl -fsS http://127.0.0.1/v1/chat/completions \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"local-llm","messages":[{"role":"user","content":"Reply with exactly: ok"}],"max_tokens":512}' | jq
```

Anthropic-compatible route:

```bash
curl -fsS http://127.0.0.1/gomodel/v1/messages \
  -H "x-api-key: $GOMODEL_MASTER_KEY" \
  -H "anthropic-version: 2023-06-01" \
  -H "content-type: application/json" \
  -d '{"model":"local-llm","max_tokens":64,"messages":[{"role":"user","content":"Say hi"}]}' | jq
```

Vision (image input): send a small PNG as a base64 `data:` URL through
`/v1/chat/completions` with `local-llm`; expect an answer describing the image.
Mistral 5 Nano is image-only (no video); remote `http(s)` image URLs are
disabled through GoModel.

Concurrency and context: check `/v1/status` and `/props` inside the Basalt
container. Two concurrent requests to `local-llm` should both run (one queued
if the pool is busy) with `--max-running 2`; `/props` should report
`max_context: 393216` and `/v1/status` the single full-context KV pool and
slots. Repeat a long-prefix request and inspect timings/cache counters to
confirm prompt checkpoint reuse.

Embeddings:

```bash
curl -fsS http://127.0.0.1/v1/embeddings \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"local-embeddings","input":"hello"}' \
  | jq '.data[0].embedding | length'
```

Expected: `2560`. The `local-embeddings` alias and
`llama-cpp/qwen3-embedding-4b` should both work; metadata reports
`context_window: 32768` and embedding mode. For a long-input check, send a
roughly 32K-token body and
confirm HTTP `200` and `usage.prompt_tokens` near 32768. The previously
verified test used 143,999 characters / 32,001 tokens and succeeded at 32K
context.

Local ASR (batch, SSE, and live WebSocket through GoModel):

```bash
# NIM readiness and bridge health (no host ports)
docker compose exec -T nemotron-nim curl -fsS http://127.0.0.1:9000/v1/health/ready
docker compose exec -T asr-bridge python3 -c \
  "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/health').read().decode())"

# Batch transcription (auto language detection, 16 kHz mono WAV sample)
curl -fsS http://127.0.0.1/v1/audio/transcriptions \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  -F model=local-asr -F file=@sample.wav

# Word timestamps or stream=true SSE (transcript.text.delta / done / [DONE])
curl -fsS http://127.0.0.1/v1/audio/transcriptions \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  -F model=local-asr -F response_format=verbose_json \
  -F 'timestamp_granularities[]=word' -F file=@sample.wav

# Live streaming: 16 kHz mono PCM16 over GoModel's realtime WebSocket
ffmpeg -i sample.wav -ar 16000 -ac 1 -f s16le - | python3 -c '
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

Expected: the English sample returns `"What is natural language processing?"` and
the Hindi sample returns `"वे एक साथ खेल रहे हैं।"` with `language` omitted;
live deltas appear during streaming and `.completed` carries `words` and
`usage: {"type": "duration", "seconds": ...}`. MP3/M4A uploads decode via
ffmpeg. `log_audio_bodies: false` keeps the uploaded bytes out of SQLite.

Local TTS (through GoModel):

```bash
# Voice discovery and WAV synthesis (9 preset voices, default vivian)
curl -fsS "http://127.0.0.1/v1/audio/voices?model=local-tts" \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY"
curl -fsS http://127.0.0.1/v1/audio/speech \
  -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"local-tts","input":"Hello from LocalmE.","voice":"vivian","response_format":"wav"}' \
  --output /tmp/opencode/speech.wav
```

Expected: `/v1/audio/voices` lists 9 IDs (`aiden`, `dylan`, `eric`,
`ono_anna`, `ryan`, `serena`, `sohee`, `uncle_fu`, `vivian`); speech returns
24 kHz mono PCM WAV (or the requested `mp3`/`flac`/`pcm`/`aac`/`opus`) with
reasonable volume and no clipping. `tts-bridge` uses ~2.7 GiB GPU in `nvidia-smi`.

Cognee backend and PostgreSQL:

```bash
curl -fsS http://127.0.0.1/cognee/health
# Unauthenticated API calls must be refused.
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/cognee/api/v1/datasets   # expect 401
# Trailing-slash redirects must stay under /cognee (expect Location .../cognee/api/v1/datasets).
TOKEN="$(cat ~/.config/opencode/secrets/cognee-memory-api-key)"
curl -s -D - -o /dev/null http://127.0.0.1/cognee/api/v1/datasets/ -H "X-Api-Key: $TOKEN" | grep -i '^location:'
curl -fsSL http://127.0.0.1/cognee/api/v1/datasets -H "X-Api-Key: $TOKEN" | jq -r '.[].name'

# Same-origin UI login, refresh, and protected API calls (no "Session expired").
curl -s -o /dev/null -w 'ui=%{http_code}\n' http://127.0.0.1/cognee/ui
curl -fsS http://127.0.0.1/cognee/ui/api/runtime-config   # {"backendUrl":"http://barsana/cognee"}
set -a; . ./.env.cognee; set +a
jar=/tmp/opencode/cognee-ui-cookies.txt; rm -f "$jar"
curl -s -c "$jar" -o /dev/null -w 'login=%{http_code}\n' -X POST http://127.0.0.1/cognee/api/v1/auth/login \
  -H 'Content-Type: application/x-www-form-urlencoded' \
  --data-urlencode "username=$DEFAULT_USER_EMAIL" --data-urlencode "password=$DEFAULT_USER_PASSWORD"
# Refresh cookie must be scoped to /cognee/api/v1/auth.
grep auth_token_refresh "$jar"
for p in /api/v1/users/me /api/v1/activity/agents /api/v1/datasets; do
  curl -s -b "$jar" -o /dev/null -w "$p=%{http_code}\n" "http://127.0.0.1/cognee$p"
done
curl -s -b "$jar" -o /dev/null -w 'refresh=%{http_code}\n' -X POST http://127.0.0.1/cognee/api/v1/auth/refresh

docker compose ps postgres cognee cognee-ui
docker compose exec -T postgres psql -X -U postgres -d cognee_db -At -c \
  "SELECT schemaname, count(*) FROM pg_tables WHERE schemaname NOT IN ('pg_catalog','information_schema') GROUP BY 1 ORDER BY 1; \
   SELECT count(*) FROM pg_tables WHERE schemaname='public'; \
   SELECT e.extname, n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace WHERE e.extname='vector';"
# Expect only cognee tables plus one ds_<dataset_id> schema per dataset,
# 0 public tables, and vector in public (Cognee's shared dataset handlers).
# For Cognee, has_database_privilege('cognee_user','cognee_db','CREATE') = t
# is required for schema creation only; rolcreatedb remains false and
# has_schema_privilege('cognee_user','public','CREATE') must be f (USAGE=t).

docker compose exec -T postgres psql -X -U postgres -d postgres -At -c \
  "SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, rolconnlimit FROM pg_roles WHERE rolname='cognee_user'; \
   SELECT has_schema_privilege('cognee_user','public','CREATE'), has_database_privilege('cognee_user','cognee_db','CREATE');"
# Expect f f f 24 and t|f (CREATE on cognee_db for ds_* schemas only;
# no CREATE on public, USAGE on public for the vector type). A CREATE TABLE
# public.x as cognee_user must still fail.

opencode mcp list   # expect cognee-memory connected (local uvx stdio)
```

Local ingestion smoke test (no workspace file is written):

```bash
scripts/cognee/ingest.py ./sample.pdf --project my-project --agent opencode/research
# Then confirm the Agent/Source/Source-SHA256 prefix appears in Cognee chunks and
# recall works across datasets through the local cognee-memory MCP tools.
```

Failover note: Cognee uses `local-llm`, which tries Basalt first and can fail
over to `opencode-go/hy4-flash` after 300 seconds or on a retryable local
failure. Verify with `docker compose stop basalt`, a `local-llm` request
(expect `"provider":"opencode-go"`), then `docker compose start basalt` and
confirm it returns to `"provider":"basalt"`. Embeddings have no failover.

Exposure checks:

```bash
docker port localme-basalt                   # no output
docker port localme-qwen-embed               # no output
docker port localme-nemotron-nim             # no output
docker port localme-asr-bridge               # no output
docker port localme-tts-bridge               # no output
docker port localme-cloudflared              # no output
docker port localme-caddy                    # 80/tcp only
docker port localme-postgres                 # 127.0.0.1:5432 only
docker port localme-cognee                   # no output
docker port localme-cognee-ui                # no output
ss -ltn | grep -E ':443\b' || echo 443_closed   # no listener
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/qwen-embed   # 404
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/asr-bridge   # 404
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/tts-bridge   # 404
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/nemotron-nim # 404
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/cognee/docs  # 404 (not proxied)
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/cognee       # 404 (base has no UI)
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
docker stats --no-stream --format 'table {{.Name}}\t{{.MemUsage}}' \
  localme-basalt localme-qwen-embed localme-nemotron-nim localme-asr-bridge
free -h
```

With Basalt and default embeddings, the 2026-12-22 validation observed about
`52.7 GiB` for `basalt` and `8,008 MiB` for `llama-server` in `nvidia-smi`,
and about `50 GiB` `MemAvailable` with the six-service stack up and Docling
idle. With the ASR NIM (`type=multi,batch_size=32`) and bridge added, observed
container RSS is ~5.9 GiB for `nemotron-nim` and ~43 MiB for `asr-bridge`, and
~41 GiB `MemAvailable` remains with the full stack idle. The conservative
~28-32 GiB headroom budget remains the planning floor for the OS and Docling
under load. If experts spill or memory is below the floor, see
[Troubleshooting](#13-troubleshooting).

## 13. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `401 Unauthorized` | Missing or wrong key, or wrong header | Use `Authorization: Bearer <key>` or `x-api-key: <key>`. Confirm the key in `.env` or the dashboard. |
| `503 model registry not ready: no models have been loaded yet` | GoModel is still starting, or no provider is reachable | Wait a few seconds and retry. Check `docker compose logs gomodel` for provider errors. |
| `/gomodel/v1/models` has no `opencode-go/...` entries, or `local-llm` fails over with `403 Workspace access denied` | `OC_API_KEY` was not exported in the shell when `gomodel` was recreated, or the key lacks Go workspace access | Run `source ~/.bashrc`, verify `OC_API_KEY` is set, then `docker compose up -d --force-recreate gomodel`. Keep the key out of `.env`. |
| Upstream returns `403 Workspace access denied` | The key's workspace has no Go access, or the model is not enabled for it | Verify the Go subscription and enabled models in the OpenCode Console, and use a key from that workspace. |
| `vllm/...` no longer appears in `/v1/models` | Expected: the vLLM provider and bundled service were retired | Use `local-llm` through GoModel. `/vllm/*` is only an ops escape hatch for an external server. |
| `local-llm` unexpectedly answers from `opencode-go` | Basalt is stopped/loading, a local attempt exceeded 300s (including long streamed agent/tool calls), or GoModel's provider health marked Basalt unavailable | Check `localme-basalt` health and `docker compose logs gomodel`; once Basalt is healthy, `session_affinity: false` returns requests to `"provider":"basalt"` automatically. If legitimate long local generations cut over, tune `timeout` vs `response_header_timeout` on the `local-llm` virtual model in `config/gomodel/config.yaml` (each applies per attempt; a larger `timeout` delays failover on a hung local engine). |
| `/basalt/health` returns `503` | The model is loading (`--health-loading 503`) | Wait; check progress in the JSON or Basalt logs. A cold load can take minutes. |
| `/basalt/health` returns `200` but `loaded` is false or Compose stays unhealthy | Model still loading or engine restarting | Follow `docker compose logs -f basalt`; verify the model file and memory floor. |
| `basalt` container is restarting | Model missing/unreadable, legacy env var rejection, port conflict, CUDA/cuBLAS mismatch, or OOM | Check `docker compose logs --tail=200 basalt`. Run `basalt doctor`; remove legacy `BASALT_*`; confirm `nvidia-smi` and model path. |
| `basalt-entrypoint: model is not readable: /models/...` | Wrong `BASALT_MODEL_HOST_DIR` or `BASALT_MODEL_FILE` | Put the pack at the expected host path or set both variables; the mount is read-only. |
| `basalt-entrypoint: BASALT_KV must be fp8 or int8` | `q4_0` or an old fork KV value was requested | Use `fp8` (default) or `int8` for Mistral 5 Nano. |
| `basalt-entrypoint: BASALT_KV_POOL must be on` | `N` or `full` was requested | Set `BASALT_KV_POOL=on`; v0.11.0 refuses N\|full for Mistral 5 because the pool holds one full-context conversation plus slot state. |
| `basalt-entrypoint: BASALT_VISION must be dynamic` | `cpu` or a GPU sidecar was requested | Set `BASALT_VISION=dynamic`; Mistral 5 Nano is image-only. |
| `basalt-entrypoint: ... belongs to the legacy Basalt fork` | Old fork env vars (`BASALT_PARALLEL`, `BASALT_UMA_CF`, `BASALT_BUILD_*`, etc.) are still present | Remove them from `.env` or overrides and recreate Basalt. |
| Permission error writing `/data` or `~/.cache/basalt` | `basalt_data` was created with another UID, or the mount is wrong | `docker run --rm -v localme_basalt_data:/data alpine chown -R 1000:1000 /data`, then recreate Basalt. |
| `basalt doctor` says the Python environment lacks packages or has wrong versions | `.venv` was not built from `uv.lock` or the image is stale | Rebuild with `docker compose build --no-cache basalt`; do not install packages into the image manually. |
| `basalt doctor` cannot find CUDA 13/cuBLAS, or reports no Blackwell GPU | Image cannot see the GPU/driver libraries, or host driver too old | Confirm `nvidia-smi` on the host, driver `>= 580.95.05`, and Compose GPU reservation; keep the base image's `LD_LIBRARY_PATH`. |
| `basalt doctor` reports port 8080 busy | Another process/server already holds the port in the container | Stop the stale container/process or recreate Basalt; the service does not publish host port 8080. |
| Basalt image build fails on archive or uv checksum | Upstream asset changed, download truncated, or build arg wrong | Verify the pins in `docker/basalt/Dockerfile` and re-run `docker compose build basalt`. |
| Basalt start fails or runs out of memory at 384K | Insufficient unified memory, another GPU workload still resident, or reserves too low | `docker compose down --remove-orphans`, wait for memory release, check `free -h` (~85 GiB `MemAvailable`), `docker stats`, `nvidia-smi`; keep reserves `12288`/`4096`. |
| Experts spill or host memory is below floor | Not enough free UMA, another service competing, or reduced reserves | Stop other GPU workloads/Docling conversion, confirm cold-start order (Basalt first), verify reserves, restart Basalt. |
| 384K is not viable / repeated OOM | The 384K working set does not fit beside other host workloads | Set `BASALT_MAX_CONTEXT=262144`, update `context_window` in `config/gomodel/config.yaml` to `262144`, recreate `basalt` and `gomodel`. Do not use `BASALT_KV_POOL=full` or `N`. |
| `qwen-embed` is unhealthy or restarts | The GGUF is missing, `EMBED_API_KEY` is blank, or the model file name is wrong | Check `docker compose logs qwen-embed`; verify the file under `$HOME/models/embedding` and set `EMBED_MODEL_FILE` / `EMBED_MODEL_HOST_DIR`. The entrypoint refuses a blank key. |
| `/v1/embeddings` returns `401` | GoModel and `qwen-embed` have different `EMBED_API_KEY` values, or the client key is wrong | Use the same `EMBED_API_KEY` for both containers, then recreate `qwen-embed` and `gomodel`; use the GoModel master key or a managed key for the client request. |
| `/v1/embeddings` has no `llama-cpp/...` or `local-embeddings` model | GoModel was started before `EMBED_API_KEY` / `EMBED_BASE_URL` were set, or the provider allowlist is stale | Set the `EMBED_*` values in `.env`, then `docker compose up -d --force-recreate gomodel`. The retired `local_embed/...` ID returns `404 model_not_found`. |
| Local embedding returns a dimension other than 2560 | A different GGUF or model alias is being served | Check `EMBED_MODEL_FILE` and `EMBED_MODEL_ALIAS`; Qwen3-Embedding-4B returns 2560 full dimensions. |
| `nemotron-nim` fails to start or cannot download its model | Missing/invalid `NGC_API_KEY` in `.env.ngc`, missing NVAIE license, root-owned `nim_cache`, or profile mismatch on GB10 | Check `docker compose logs nemotron-nim`; create `.env.ngc` with mode `600`, confirm NGC access, verify `NIM_TAGS_SELECTOR` includes `type=multi,batch_size=32` for GB10, and recreate `nim-cache-init` then `nemotron-nim` to fix volume ownership. |
| `asr-bridge` is unhealthy or `/v1/audio/transcriptions` returns `502` | `ASR_BRIDGE_API_KEY` mismatch, NIM gRPC not ready, or bridge container rebuilt with mismatched key | Check `docker compose logs asr-bridge` and `/health`; use the same `ASR_BRIDGE_API_KEY` for `gomodel` and `asr-bridge` and recreate both. |
| `local-asr` returns `404 model_not_found` | Model alias omitted from managed key allowlist or GoModel was not recreated after config change | Managed keys resolve virtual aliases to their targets: allow `nemotron-nim/nemotron-3.5-asr-streaming-0.6b`, then recreate `gomodel`. |
| ASR upload fails with `400 could not decode audio` or an empty transcript | Unsupported/corrupt container or not 16 kHz mono speech after normalization | Upload WAV, MP3, M4A, FLAC, OGG, or WebM; the bridge decodes to 16 kHz mono PCM16 via ffmpeg. For live WebSocket, send 16 kHz mono PCM16 `s16le` (declared in the client; no header is present on raw PCM). |
| Live `/v1/realtime?intent=transcription` returns `502` or closes with `1008` | Wrong GoModel key, unsupported `intent`, or Caddy buffering | Use `Authorization: Bearer <gomodel-key>` and `intent=transcription`; Caddy `/v1/*` uses `flush_interval -1`. Only GoModel's `/v1/realtime` is supported; there is no passthrough or direct port. |
| ASR container memory pressure or Basalt expert spill after enabling NIM | `batch_size=128` (12 GiB GPU + 9 GiB CPU) or larger competing with Basalt/Docling | Keep `NIM_TAGS_SELECTOR=name=nemotron-asr-streaming,type=multi,batch_size=32`, start Basalt first on cold boot, and check `free -h` (~41 GiB `MemAvailable` with full stack idle). |
| `/v1/audio/speech` returns `503` or `502` | `tts-bridge` is loading (~2.4 GiB checkpoint, ~15 s) or unhealthy; check `docker compose logs tts-bridge` and `docker compose ps tts-bridge`. |
| `/v1/audio/speech` returns `401` | GoModel and `tts-bridge` have different `TTS_BRIDGE_API_KEY` values, or the client key is wrong. Use the same internal key for both and recreate both; clients use GoModel keys. |
| `/v1/audio/speech` returns `400 unknown voice` or `unsupported language` | Use a voice ID from `GET /v1/audio/voices?model=local-tts` and one of the 10 supported languages (or `Auto`). GoModel injects `voice: "alloy"` when a client omits `voice`; the bridge maps `alloy` to `TTS_DEFAULT_VOICE` (`vivian`). Any other unsupported voice returns 400 (AnythingLLM swallows upstream errors and shows only "failed to play"). |
| `local-tts` returns `404 model_not_found` | Managed keys must allow `qwen3-tts/qwen3-tts-0.6b-customvoice` (virtual aliases resolve to targets first); recreate `gomodel` after config changes. |
| `tts-bridge` fails to start with `model config not found` | Download `Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice` into `$HOME/models/tts/Qwen3-TTS-12Hz-0.6B-CustomVoice` or set `TTS_MODEL_HOST_DIR` / `TTS_MODEL_DIR` and recreate `tts-bridge`. |
| PyTorch warns about GPU capability 12.1 vs max 12.0 | `torch==2.9.1+cu130` falls back to PTX JIT on GB10 sm_121; generation is verified working (~2.7 GiB GPU). Do not treat the warning as a failure. |
| Vision request fails on an `http(s)` image URL | Remote URL fetching is not enabled through GoModel to Basalt | Send the image as a `data:image/...;base64,...` URL; image-only for Mistral 5 Nano. |
| Vision request fails on video input | Mistral 5 Nano is image-only and the image has no FFmpeg | Use images, not video. Do not add FFmpeg unless deliberately changing the wrapper/model policy. |
| Dashboard loads but data requests fail | Not logged in, or the master key is wrong | Log in with `GOMODEL_MASTER_KEY`. Admin API calls need `Authorization: Bearer <master-key>`. Basalt protected data views need `BASALT_API_KEY`. |
| `/basalt/` was cached from an older image or assets 404 | Wrong URL missing trailing slash, or old/unbuilt image | Use `http://<host>/basalt/`; rebuild/recreate Basalt; check `config/caddy/Caddyfile` routes the v0.11.0 dashboard endpoints. |
| `.env` changes have no effect | The container was restarted instead of recreated | Run `docker compose up -d --force-recreate gomodel caddy` (and the affected service). |
| Port `8080` already in use on the host | Another service owns the loopback fallback port | Change `GOMODEL_PORT` in `.env`, then recreate GoModel. |
| A model shows under Models but not under Chat/Audio | The model has no `modes` metadata: it is absent from the ai-model-list catalog and its id matches no heuristic token | Declare `metadata: modes: [chat]` or `[audio_transcription]` on its entry in `config/gomodel/config.yaml`, then `docker compose up -d --force-recreate gomodel`. Note that an env `<PROVIDER>_MODELS` list shadows the file's model list and drops its metadata. |
| A model returns `404 model_not_found` | The model is not in the provider allowlist | Add the exact ID to the `basalt`, `llama-cpp`, `opencode-go`, or `opencode-embed` block in `config/gomodel/config.yaml`, then recreate GoModel. |
| Port `80` already in use | Another service is bound to the edge port | Change `CADDY_HTTP_PORT` in `.env`, then recreate `caddy`. |
| `502 Bad Gateway` from Caddy | The target is still starting or unhealthy | Check `docker compose ps` and the target log. |
| `502 Bad Gateway` on `/vllm/*` only | No external server is listening on `CADDY_VLLM_UPSTREAM` (default host port 8000); no bundled vLLM exists | This is expected without an external ops server. Use `/v1` with `local-llm` for inference. |
| Connection closed with no response | The client source is not in `CADDY_ALLOWED_NETWORKS` | Connect from the LAN/loopback, add the source CIDR to `CADDY_ALLOWED_NETWORKS`, or use a tunnel that presents a private/loopback source. Recreate `caddy`. |
| `502 Bad Gateway` on `/docling/*` only | Docling Serve is starting or unhealthy; the first conversion also warms the models | Check `docker compose logs docling-serve` and `docker compose ps docling-serve`. Set `DOCLING_LOAD_MODELS_AT_BOOT=true` to move model loading to boot. |
| Docling conversion fails with `no kernel image is available` or `torch.cuda.is_available()` is `False` | The CUDA build has no usable kernels for this GPU, or the driver is below `580` | Use the CPU image: `DOCLING_IMAGE=ghcr.io/docling-project/docling-serve-cpu:v1.41.0` and `DOCLING_DEVICE=cpu`, then recreate. |
| Docling returns `401`/`403` after setting `DOCLING_API_KEY` | The client does not send the key | Send `X-Api-Key: <key>` on every request. |
| `/docling/ui/` loads blank or its assets 404 | The URL lost its trailing slash, so relative asset paths resolve against `/` | Use `http://<host>/docling/ui/`, or open `http://<host>/docling` and let it redirect. |
| `/docling/scalar` cannot load the schema | Known upstream limitation: that page requests `/openapi.json` without the prefix | Use `/docling/docs` or `/docling/redoc`, which work under the prefix. |
| Out of memory while converting with Basalt running | Docling and Basalt are competing for unified memory | Set `DOCLING_NUM_WORKERS=1`, set `EMBED_GPU_LAYERS=0` if needed, or run Docling on the CPU image. |
| `docker pull` for Docling fails with `denied: denied` from `ghcr.io` | A stale `ghcr.io` credential in `~/.docker/config.json` is sent instead of an anonymous token | Run `docker logout ghcr.io` (the image is public), or `docker login ghcr.io` with a current token. |
| `/gomodel/admin` returns `404` | GoModel is running without `BASE_PATH=/gomodel` | Recreate GoModel with the current Compose file. |
| `cloudflared` restarts or tunnel shows Inactive | `TUNNEL_TOKEN` is missing, blank, invalid, or was rotated; `.env.cloudflare` is missing or file permissions/format are wrong | Put the current token in `.env.cloudflare`, then `docker compose up -d --force-recreate cloudflared`; check `docker compose logs --tail=100 cloudflared`. If the token was exposed, rotate it in Cloudflare and disconnect existing replicas first. |
| Public hostname returns `404` or Cloudflare says no route | The tunnel token identifies the connector, but no Published application route exists or the hostname/path does not match | Add or fix the route in **Networking → Tunnels → Routes** with Service URL `http://caddy:80`. Do not add local ingress config for a token-managed tunnel. |
| Public or private hostname returns `502` or connection error | Caddy is unhealthy, not attached to the `tunnel` network, or the route targets `localhost:80`/the wrong service | Use Service URL `http://caddy:80`; confirm `docker network inspect localme_tunnel` shows only Caddy and cloudflared; recreate Caddy after network changes; check `docker compose logs caddy`. |
| Tunnel requests are aborted with no response or Caddy logs the Docker IP | Cloudflared's `tunnel` subnet is outside `CADDY_ALLOWED_NETWORKS` | Keep the default `172.16.0.0/12` or add the subnet from `docker network inspect localme_tunnel`, then recreate Caddy. |
| Public API call redirects to Cloudflare Access login | An Access application protects that path | Send Access service-token headers, add a policy/bypass for `/v1` while keeping GoModel keys, or adjust the Access application. |
| `cloudflared` cannot resolve or reach `gomodel`, `basalt`, `qwen-embed`, or `docling-serve` | Expected: the connector joins only the `tunnel` network shared with Caddy | Do not attach it to the default network. Route only to `http://caddy:80`. |
| `TUNNEL_TOKEN` ended up in `.env` | Main `.env` is loaded into GoModel and other containers through `env_file` | Move the token to `.env.cloudflare`, remove it from `.env`, rotate the token in Cloudflare if exposed, then recreate `gomodel` and `cloudflared`. |
| Old `localme-basalt` image/container or Qwen pack is still present | Post-migration cleanup not completed | After validating the new stack, remove stale containers/images and `Qwen3.8-FN-NVFP4-DQ6_K.basalt` to recover disk. Do not remove the Mistral pack. |
| Compose fails with missing `.env.postgres` or `.env.cognee` | New secret files not created | Copy `.env.postgres.example` and `.env.cognee.example`, fill secrets, `chmod 600`. Never put them in `.env`; GoModel would receive them. |
| `cognee` restarts with `DEFAULT_USER_EMAIL` validation error | `.local`/reserved domain rejected by email validation | Use `cognee@localme.example.com` (default) or another valid address; recreate `cognee`. |
| `cognee-db-init` fails at `ALTER DATABASE` syntax or role/db exists | Old provisioner bug or partially applied run | Update to the current script; it is idempotent and can be rerun with `docker compose run --rm cognee-db-init`. |
| `cognee` healthy but API says `401 Authentication required` | Missing/wrong `X-Api-Key` or no login cookie | Use `X-Api-Key: <Cognee API key>` for scripts/MCP; sign in with `DEFAULT_USER_EMAIL`/`DEFAULT_USER_PASSWORD` for UI. `REQUIRE_AUTHENTICATION=true` always requires a credential. |
| API calls through Caddy redirect to `/api/v1/...` and lose `/cognee` | Trailing-slash 307 from FastAPI | Caddy must keep `header_down Location /api/ /cognee/api/` in the `/cognee` handler. Verify with `curl -D - /cognee/api/v1/datasets/ -H "X-Api-Key: $TOKEN"`; `Location` must start `/cognee/api/`. |
| `/cognee/*` reachable from the public tunnel hostname | Catch-all Caddy site also serves the LAN path | Add a Cloudflare edge rule blocking `/cognee/*` (and ideally `/v1` Access policy as needed). Caddy's `remote_ip` guard cannot tell `cloudflared` from LAN. |
| Tables appeared in schema `public` or `cognee_user` can create objects there | Provisioner not run, wrong role, or manual SQL | Run `docker compose run --rm cognee-db-init`; verify role attributes/privileges (`rolsuper/createdb/createrole = f`, `rolconnlimit=24`) and `has_schema_privilege(...,'public','CREATE') = f`. Never grant `CREATE` on `public` or run Cognee as `postgres`. |
| `vector` extension in `cognee` or missing, or `type "halfvec" does not exist` during cognify | Database initialized with old settings, or `cognee_user` lacks `USAGE` on `public` | Cognee's `pgvector_shared` handlers pin `search_path = ds_<id>, public`, so `vector`/`halfvec` must be in `public` and `cognee_user` needs `USAGE` (not `CREATE`) on `public`. Re-run `docker compose run --rm cognee-db-init` with the current provisioner; verify `pg_extension.extnamespace` and `has_schema_privilege('cognee_user','public','USAGE') = t`. |
| Dataset-scoped `recall` returns chunks from other datasets | `ENABLE_BACKEND_ACCESS_CONTROL=false` (Cognee 1.6.x skips dataset context) | Keep `ENABLE_BACKEND_ACCESS_CONTROL=true`, `VECTOR_DATASET_DATABASE_HANDLER=pgvector_shared`, and `GRAPH_DATASET_DATABASE_HANDLER=postgres_graph_shared`; recreate `cognee`. Never disable access control to reduce token overhead on this stack. |
| `cognify` fails with `UndefinedObjectError: type "halfvec" does not exist` | `cognee_user` lacks USAGE on `public` or vector not in `public` | Re-run provisioning; check `SET search_path = ds_<dataset>, public; SELECT 'halfvec'::regtype` as `cognee_user`. |
| Cognee image starts then exits; logs mention tokenizer `llama-cpp/qwen3-embedding-4b is not a local folder` | Benign local embedding alias tokenizer fallback to TikToken | Ignore the warning; embeddings still resolve through GoModel with 2560 dimensions. It is not a database or model connection failure. |
| Cognee extraction is slow or switches to `opencode-go` | Basalt's two slots are busy with agent chat or a local attempt exceeded 300s; `local-llm` fails over to `opencode-go/hy4-flash` | Expected local-first tradeoff. Reduce concurrent load or wait for Basalt; `session_affinity: false` returns requests to Basalt once healthy. Watch cloud usage/cost, since Cognee content may leave the machine on failover. |
| MCP starts but connects to the wrong DB/auth or reads project `.env` | `cognee-mcp` launched without fixed `cwd`; Cognee library loads `.env` found upward and overrides env | Keep `cwd` set to `/home/nilayparikh/.config/opencode` in the OpenCode MCP config (or an equally clean directory with no `.env`), and pass `COGNEE_BASE_URL`, `COGNEE_API_KEY`, `COGNEE_API_AUTH_SCHEME=x-api-key` in `environment`. |
| MCP tools missing after changing OpenCode config | `uvx` first-run dependency install is still running or the `COGNEE_API_KEY` file substitution is empty | Pre-warm with `uvx --from cognee-mcp==1.0.1 cognee-mcp --help`; verify `opencode mcp list` shows connected and the key file is non-empty mode 600. Code Mode exposes server tools under `cognee-memory`. |
| Cognee UI shows `Session expired` on `/api/v1/...` | Refresh cookie path `/api/v1/auth` or hardcoded `/local-login` redirects lost under the `/cognee` prefix | Keep Caddy's `header_down Set-Cookie Path=/api/v1/auth Path=/cognee/api/v1/auth`, `AUTH_TOKEN_COOKIE_SECURE=false` in `.env.cognee`, and the `basePath` + local-login patches in `docker/cognee-ui/Dockerfile` / `patch-base-path.js`; rebuild `cognee-ui` and recreate `cognee` + `caddy`. Do not run an unpatched local `uvx` UI against `/cognee` from a different origin. |
| `/cognee/ui` assets or routes return `404` | Caddy stripped `/cognee/ui` before proxying, so Next.js `basePath=/cognee/ui` did not match | Pass `/cognee/ui/*` to `cognee-ui:3000` untouched (no `uri strip_prefix`); recreate `caddy`. |
| Cognee UI cannot reach the backend or CORS errors | `COGNEE_BACKEND_URL` set to the internal service name or a different origin without CORS | Set `COGNEE_BACKEND_URL=http://<host>/cognee` (browser-reachable canonical path, same origin as the UI) and recreate `cognee-ui`. |
| `scripts/cognee/backup.sh` says `pg_dump: command not found` / service error | `docker compose exec` was used instead of `docker exec` (fixed in repo) or wrong container name | Use the current script; it runs `docker exec localme-postgres pg_dump ...`. Override `POSTGRES_CONTAINER`/`COGNEE_VOLUME` only if names differ. |
| `restore.sh` fails with `schema "cognee" already exists` or constraint drop errors | Provisioned schema not cleared, or old `--clean` restore | Current script drops `vector`/schema after pre-provisioning, restores without `--clean`, then reprovisions. Always pass `--yes`; use a backup whose checksums verify. |
| Need to add another app to the shared Postgres | No per-app objects should share `cognee` | Reuse `scripts/postgres/provision-app.sh` with new `APP_NAME`, `APP_DB`, `APP_ROLE`, `APP_SCHEMA`, `APP_PASSWORD`; optionally `APP_VECTOR=1`. Do not reuse `cognee_user` or create tables in `public`. |

## 14. Change impact matrix

| Change | Also update or verify |
|---|---|
| `LOCAL_MODEL_ALIAS` | Basalt served alias, GoModel provider metadata, virtual model source/target, client configs, README examples. Recreate `basalt` and `gomodel`. |
| `BASALT_MODEL_ALIAS` | Defaults to `LOCAL_MODEL_ALIAS`; changing it breaks the shared-name guarantee unless both Basalt and GoModel metadata/virtual target follow. Recreate `basalt` and `gomodel`. |
| `LOCAL_EMBEDDINGS_ALIAS` | GoModel virtual model source, client configs, managed-key allowlists, and README/AGENTS examples. Recreate `gomodel`. |
| `LOCAL_ASR_ALIAS` | GoModel virtual model source, client configs, managed-key allowlists, and README/AGENTS examples. Recreate `gomodel`. |
| `ASR_MODEL_ALIAS` | Model ID served by `asr-bridge`, `nemotron-nim` provider metadata/virtual target, client examples, managed-key allowlists, and usage labels. Recreate `asr-bridge` and `gomodel`. |
| `ASR_BRIDGE_API_KEY` | GoModel and `asr-bridge`; recreate both. |
| `ASR_BRIDGE_BASE_URL` / `RIVA_URI` | GoModel or `asr-bridge` only; recreate affected service(s). |
| `NIM_TAGS_SELECTOR`, `NIM_IMAGE`, or `.env.ngc` (`NGC_API_KEY`) | NIM profile memory estimate (8-12 GiB budget), NGC credential isolation, README/AGENTS figures. Recreate `nemotron-nim`; never put `NGC_API_KEY` in `.env`. |
| `docker/asr-bridge/app.py` or `requirements.txt` | Rebuild `asr-bridge`, verify batch + SSE + live WebSocket through GoModel. |
| `LOCAL_TTS_ALIAS` | GoModel virtual model source, client configs, managed-key allowlists, and README/AGENTS examples. Recreate `gomodel`. |
| `TTS_MODEL_ALIAS` | Model ID served by `tts-bridge`, `qwen3-tts` provider metadata/virtual target, client examples, managed-key allowlists, and usage labels. Recreate `tts-bridge` and `gomodel`. |
| `TTS_BRIDGE_API_KEY` | GoModel and `tts-bridge`; recreate both. |
| `TTS_BRIDGE_BASE_URL`, `TTS_MODEL_DIR`, `TTS_MODEL_HOST_DIR`, `TTS_DEFAULT_VOICE`, `TTS_DEFAULT_LANGUAGE` | Recreate `tts-bridge`; recreate `gomodel` when the base URL changes. |
| `docker/tts-bridge/app.py` or `requirements.txt` | Rebuild `tts-bridge`, verify voice discovery + WAV/MP3 speech through GoModel. |
| `EMBED_CONTEXT` | The `llama-cpp` provider's `context_window` in `config/gomodel/config.yaml`, README/AGENTS figures, and `qwen-embed` and `gomodel` containers. |
| `EMBED_UBATCH` | Compute-memory expectations; it must be less than or equal to `EMBED_CONTEXT`. Recreate `qwen-embed`. |
| `EMBED_MODEL_ALIAS` | Served model ID at llama.cpp, provider-qualified `llama-cpp/<id>` ID, virtual target for `local-embeddings`, client docs, and managed-key allowlists. Recreate `qwen-embed` and `gomodel`. |
| `EMBED_API_KEY` | Both GoModel and `qwen-embed`; recreate both. |
| `EMBED_BASE_URL` | GoModel only; recreate `gomodel`. |
| A provider key or provider-qualified model prefix | `config/gomodel/config.yaml` provider blocks and virtual model targets, client configs, managed-key allowlists, README/AGENTS IDs, and usage history labels. Recreate `gomodel`. |
| A provider model list or metadata | `config/gomodel/config.yaml`, and never an env `<PROVIDER>_MODELS` list. Recreate `gomodel`. |
| `BASALT_MAX_CONTEXT` | The Basalt `context_window` in `config/gomodel/config.yaml`, memory estimates, README/AGENTS figures, and `basalt` and `gomodel` containers. Default remains 384K unless fallback approved. |
| `BASALT_MAX_RUNNING`, `BASALT_KV`, `BASALT_KV_POOL`, `BASALT_VISION`, `BASALT_MEDIA_CACHE` | Basalt memory/serving behavior; recreate `basalt`. Keep `BASALT_KV_POOL=on` and `BASALT_VISION=dynamic` for Mistral 5 Nano. |
| `BASALT_PROMPT_CACHE`, `BASALT_CHECKPOINT_POOL_MIB`, conversation cache settings | Prefix-caching/memory behavior; recreate `basalt`. Conversation cache defaults stay 0/0. |
| `BASALT_VRAM_RESERVE_MIB`, `BASALT_RAM_RESERVE_MIB` | Host headroom for OS, embeddings, Docling, and the local ASR NIM; recreate `basalt`. |
| `BASALT_VERSION`, `BASALT_COMMIT`, `BASALT_ARCHIVE_SHA256`, `BASALT_CUDA_TAG`, or Basalt Dockerfile | Image tag/pin, release archive/uv checksums, build, and doctor verification. Rebuild `basalt`. |
| `BASALT_MODEL_FILE` or `BASALT_MODEL_HOST_DIR` | Host path and read-only `/models` mount; recreate `basalt`. Filename must be a plain file name. |
| `BASALT_API_KEY` | GoModel and Basalt (and dashboard key); recreate both. |
| A Caddy route or `CADDY_VLLM_UPSTREAM` | AGENTS architecture, README endpoint table, security notes, and public-block rules. Recreate `caddy`. |
| `CADDY_ALLOWED_NETWORKS` | Tunnel source CIDRs. Recreate `caddy`. |
| `DOCLING_IMAGE`, `DOCLING_DEVICE`, or Docling defaults | README/AGENTS Docling notes and the GPU fallback. Recreate `docling-serve`. |
| Logging policy in `config.yaml` | Confirm vectors and audio are still excluded from SQLite. Recreate `gomodel`. |
| `TUNNEL_TOKEN` / `.env.cloudflare` | Never add it to `.env`. Rotate in Cloudflare if exposed, keep the file mode `600`, and recreate `cloudflared`. Recreate `gomodel` too if the token ever sat in `.env`. |
| `cloudflared` image, command, or network | Keep it outbound-only, no host ports, `--no-autoupdate`, and only on `tunnel` with Caddy. Current image pin: `cloudflare/cloudflared@sha256:1984c699f48667554b8249e4f4953bf3d217ec20a9f6974a3770fb79712087e4` (2026.12.2). Recreate `cloudflared`. |
| Caddy networks or `tunnel` network | Only Caddy and cloudflared may share `tunnel`; recreate Caddy and cloudflared. Keep Caddy's Docker subnet inside `CADDY_ALLOWED_NETWORKS`. If the `openai.barsana.internal` alias changes, update the Cloudflare route origin and recreate Caddy. |
| Cloudflare public or private-hostname route | Service URL must be `http://caddy:80` (or `http://openai.barsana.internal:80`); configure Access for admin/Docling paths and block `/vllm/*` and `/cognee/*`; update README/AGENTS verification hostname examples. No container recreate needed for dashboard route changes. |
| `.env.example` defaults | Keep aligned with Compose defaults and README/AGENTS counts. |
| `.env.postgres` / `postgres` image or admin password | Recreate `postgres` only for deliberate rotation; existing `postgres_data` is preserved. Never move these secrets into `.env`. |
| `scripts/postgres/provision-app.sh`, `APP_*`, or `.env.cognee` `DB_PASSWORD` | Rerun `docker compose run --rm cognee-db-init` first (resets role password/grants/limits), then recreate affected app container. Keep `VECTOR_DB_PASSWORD` and `GRAPH_DATABASE_PASSWORD` in sync. |
| Adding another PostgreSQL application | Reuse the provisioner with its own `APP_NAME`, `APP_DB`, `APP_ROLE`, `APP_SCHEMA`, `APP_PASSWORD`; never reuse `cognee_user` or write to `public`. Back up each app database separately. |
| Cognee backend `.env.cognee` or `COGNEE_IMAGE` | Recreate `cognee`; run migrations; verify no tables in `public` and `vector` in `public` with USAGE. Managed-key rotation updates both `LLM_API_KEY` and `EMBEDDING_API_KEY`. If `AUTH_TOKEN_COOKIE_SECURE` changes, verify UI login/refresh over HTTP. |
| `COGNEE_UI_IMAGE`, `docker/cognee-ui/Dockerfile`, or `patch-base-path.js` | Rebuild `cognee-ui`; verify `/cognee/ui`, `/cognee/ui/api/runtime-config`, asset loads, login, refresh, and `/api/v1/activity/agents` + `/api/v1/datasets` with the browser cookie jar. |
| Caddy `/cognee` or `/cognee/ui` route | Recreate `caddy`; verify `/api/` `Location` and `auth_token_refresh` `Set-Cookie` stay under `/cognee`, and that `/cognee/ui/*` is passed to `cognee-ui:3000` without stripping its prefix. Block `/cognee/*` at Cloudflare edge. |
| `ENABLE_BACKEND_ACCESS_CONTROL`, `VECTOR_DATASET_DATABASE_HANDLER`, `GRAPH_DATASET_DATABASE_HANDLER`, `APP_VECTOR_SCHEMA`, `APP_SEARCH_PATH`, or `APP_ALLOW_CREATE_SCHEMA` | Keep access control `true` and shared handlers; disabling it leaks dataset-scoped vector search. Changing schema/vector layout requires reprovisioning and a restore/drill; verify `halfvec` under `ds_<id>, public`. |
| `.env.cognee` `LLM_MODEL`, the `cognee-backend` allowlist, or `local-llm` failover targets | Keep `LLM_MODEL=openai/local-llm` and the key allowlist `["local-llm", "llama-cpp/qwen3-embedding-4b"]`; recreate `gomodel` with `OC_API_KEY` exported and `cognee`, then test a completion plus an embedding with Basalt up and stopped. |
| `OC_API_KEY` in `~/.bashrc` | Recreate `gomodel` from an interactive shell (`source ~/.bashrc`) so Compose passes it as `OPENCODE_GO_API_KEY`; never move it into `.env`. |
| `config/caddy/Caddyfile` Cognee route or redirect rewrite | Recreate `caddy`; verify `/cognee/health`, 401 without key, and a trailing-slash dataset call keeps `Location` under `/cognee`. Block `/cognee/*` at Cloudflare for LAN-only memory. |
| `config/opencode/AGENTS.md`, `opencode.jsonc.example`, MCP version, or API key | Sync the global symlink/config, keep `cwd` clean of project `.env`, re-check `opencode mcp list` and `cognee-memory` tools, and rotate/revoke the Cognee key on exposure. |
| `scripts/cognee/ingest.py` or dataset naming/attribution rules | Update global instructions, README, and this matrix; test Docling conversion and inspect stored chunks for `Agent:`/`Source:`/`Source-SHA256:`. |
| Cognee backup/restore/provisioner or volume names | Run a fresh backup and destructive restore drill; verify `pg_dump` + `cognee_data.tgz` checksums, datasets/search, and zero `public` tables after restore. |

## 15. Decision log

| Date | Decision | Rationale |
|---|---|---|
| 2026-12-13 | Add local Qwen3-Embedding-4B via llama.cpp (`c4302b1`) | Always-on local embeddings without a fixed GPU reservation beside Basalt. |
| 2026-12-13 | Normalize local model IDs to lowercase with hyphens (`6e3ad0f`) | One consistent client-facing naming rule; version dots retained. |
| 2026-12-13 | Expose only the shared local model name (`4f351a7`) | Clients cannot pin an engine; one alias routes through GoModel. |
| 2026-12-14 | Raise local embedding context from 8192 to 32768 (`3d02232`) | Use the model's published 32K maximum; keep `EMBED_UBATCH=8192`. |
| 2026-12-14 | Document AnythingLLM prefixes as blank (`6f21c27`) | Qwen wants a newline before `Query:`; AnythingLLM's field is single-line. |
| 2026-12-15 | Add permanent Cloudflare Tunnel connector with token in `.env.cloudflare` | Outbound-only remote access without router port forwarding; connector joins only the private `tunnel` network with Caddy so it can reach only `caddy:80`. Keeping the token out of `.env` prevents GoModel from receiving it through `env_file`. |
| 2026-12-15 | Add the `openai.barsana.internal` Docker DNS alias to Caddy on the `tunnel` network | Gives a Cloudflare private-hostname route a stable origin name while keeping the tunnel restricted to Caddy; the alias is not published to the host or LAN. |
| 2026-12-15 | Keep Caddy HTTP-only and leave port `443` closed | LAN TLS needs a certificate and client trust; remote HTTPS already terminates at Cloudflare. An unused TLS listener or published port would only widen the attack surface. |
| 2026-12-22 | Replace the legacy Basalt fork and Qwen 3.8 Flash Next with official Basalt v0.10.0 wrapping the prebuilt `sm_121` release archive and Mistral 5 Nano | Native Arm64/sm_121 release artifacts remove local compilation and the legacy fork pin; Mistral 5 Nano fits a 384K, two-slot, vision, prefix-cached configuration with roughly 28-32 GiB headroom. |
| 2026-12-22 | Rename the shared local client alias to `local-llm` | Keep one engine-agnostic client name across the model and engine replacement; update GoModel virtual redirect and metadata together. |
| 2026-12-22 | Set Basalt serving defaults: 384K, `--max-running 2`, `fp8` KV, `--kv-pool on`, dynamic image-only vision, media cache, 6 checkpoints/4096 MiB pool, 0 conversation cache, 12 GiB VRAM + 4 GiB RAM reserves | Matches approved serving shape and memory budget; v0.10.0 refuses full/N pools for Mistral 5 and image-only vision avoids video/FFmpeg needs. |
| 2026-12-22 | Retire the bundled vLLM service/downloader and GoModel `vllm` provider; keep Caddy `/vllm/*` as an operations-only escape hatch | Removes the Qwen-specific second engine and env surface while preserving an explicit, non-client path for an external server. |
| 2026-12-22 | Remove the obsolete Qwen 3.8 model pack and old containers/images after validation | Recover about 123 GiB of disk only after the Mistral 5 stack passes health, chat, embeddings, vision, concurrency, prompt-cache, and memory checks. |
| 2026-12-22 | Normalize all GoModel provider keys to lowercase hyphens: `local_embed` -> `llama-cpp`, `opencode_go` -> `opencode-go`, `opencode_embed` -> `opencode-embed`; add the exact `local-embeddings` virtual alias and migrate active managed-key allowlists | One naming rule for both unqualified client model IDs and provider-qualified IDs: lowercase with hyphens. The provider name identifies llama.cpp's `llama-server` as the hosting engine, while `local-embeddings` mirrors `local-llm` as the engine-agnostic client ID. Clean cutover; no compatibility aliases for old IDs. |




| 2026-12-27 | Add permanent local ASR: NVIDIA Speech NIM `nemotron-asr-streaming:1.5` (`type=multi,batch_size=32`, INT8 TensorRT on GB10) serving `nvidia/nemotron-3.5-asr-streaming-0.6b`, plus an internal OpenAI-compatible `asr-bridge` translating `/v1/audio/transcriptions` and `/v1/realtime?intent=transcription` to NIM's Riva gRPC `StreamingRecognize`. Expose as `local-asr` → `nemotron-nim/nemotron-3.5-asr-streaming-0.6b` through GoModel with auto language detection, `ASR_BRIDGE_API_KEY` internal auth, and `NGC_API_KEY` isolated in `.env.ngc`. | User chose NVIDIA NIM over audio.cpp/NeMo while requiring both batch and live streaming through GoModel; the bridge gives both modes GoModel keys, allowlists, usage tracking, and `log_audio_bodies: false` without enabling any passthrough/bypass route. Measured ~9 GiB total for the ASR profile fits the planned 8-12 GiB budget, leaving ~41 GiB `MemAvailable` beside 384K Basalt. |
| 2026-12-27 | Remove all hinglish-dub / VaniDub Studio additions: Caddy `/dub` route and tunnel-subnet abort, the `../pyvideotrans/run` bind mount, all README/AGENTS docs, the sibling `~/.sources/hinglish-dub` repo, and the dub commits/artifacts in `~/.sources/pyvideotrans` (reset to upstream `89f5ba6`) | User asked to remove all dub work and keep the rest of the stack unchanged; no host dub process was running and ~26 GiB of disk was freed. |
| 2026-12-27 | Add local TTS: Qwen3-TTS 12Hz 0.6B CustomVoice via an internal OpenAI-compatible `tts-bridge` (official `qwen-tts==0.1.1`, `torch==2.9.1+cu130`, bfloat16 SDPA), exposed as `local-tts` → `qwen3-tts/qwen3-tts-0.6b-customvoice` through GoModel `/v1/audio/speech` and `/v1/audio/voices` | User chose CustomVoice over Base cloning and vLLM-Omni for a predictable ~2.7 GiB GPU footprint beside 384K Basalt, qwen-embed, and the ASR NIM; the bridge reuses the internal-credential + GoModel-only pattern so keys, allowlists, usage, and `log_audio_bodies: false` apply without a bypass route. |
| 2026-12-27 | Restrict the `opencode-go` cloud allowlist to `deepseek-v4.1-flash` (DeepSeek V4.1 Flash 1214) and `hy4-flash` (displayed as Hy4.1 flash, `opencode-go/hy4-flash`) | User asked for an explicit narrow allowlist; GoModel allowlist mode can still enrich metadata and capabilities without adding upstream models. |
| 2026-12-28 | Add a shared, application-agnostic PostgreSQL 17 + pgvector server (`pgvector/pgvector:1.0.0-pg17`, loopback only) with an idempotent per-application provisioner; provision Cognee as `cognee_db` / `cognee_user` / relational schema `cognee`, pinned `search_path`, no `public` tables, bounded pools/limits (final Cognee extension/schema placement refined below) | User wanted one Postgres server reusable by other capabilities without a default application schema or schema collisions; one database/role/schema per app gives stronger isolation than sharing a database and lets each app upgrade independently. |
| 2026-12-28 | Run only the Cognee backend (`cognee/cognee:1.6.19`) on the server with no published host port; expose only `/cognee/api/v1/*` and `/cognee/health` through the existing catch-all Caddy site with a `/api/` Location rewrite; run MCP locally via `uvx --from cognee-mcp==1.0.1 cognee-mcp` stdio; drop the optional UI/tunnel | User disallowed new hostnames/DNS and SSH tunneling, and does not want a server UI. Official UI cookie auth cannot work reliably from a separate local origin through a stripped Caddy prefix. Canonical Caddy path is the sole client entry; Caddy's catch-all means `/cognee/*` must be blocked at Cloudflare edge. |
| 2026-12-28 | Use PostgreSQL for Cognee relational (`cognee` schema), pgvector + `postgres_demo` graph with `pgvector_shared`/`postgres_graph_shared` per-dataset `ds_*` schemas, and Postgres session cache; `ENABLE_BACKEND_ACCESS_CONTROL=true` with `REQUIRE_AUTHENTICATION=true` (one default user owns all datasets) | Validation showed Cognee 1.6.19 skips dataset context and leaks cross-dataset chunks in vector search when access control is off. Enabling it with shared handlers restores real project isolation without leaving `cognee_db`, adding Neo4j, or creating multiple users; `vector` in `public` (USAGE only) is required by the shared handlers. Postgres graph demo limitations (serialized writes, no Cypher/NL search) accepted. |
| 2026-12-28 | Add GoModel `cognee-llm` failover virtual model: `basalt/local-llm` first, `opencode-go/deepseek-v4.1-flash` second (300s per attempt); Cognee uses a `cognee-backend` managed key allowlisted to `cognee-llm` and `llama-cpp/qwen3-embedding-4b`, with local `openai_compatible` embeddings at 2560 dimensions | User initially chose local LLM first with DeepSeek fallback. Superseded same day below. |
| 2026-12-28 | Remove `cognee-llm`; point Cognee directly at `openai/local-llm` and allowlist `cognee-backend` only for `local-llm` and `llama-cpp/qwen3-embedding-4b` | User questioned maintaining an extra alias that was just a wrapper around `local-llm`. DeepSeek fallback returned `403 Workspace access denied` and risked sending memory content to a cloud provider, so the extra virtual model added complexity without working failover. This keeps one client-facing local chat alias. |
| 2026-12-28 | Convert the single `local-llm` virtual model itself to `strategy: failover` (`basalt/local-llm` → `opencode-go/hy4-flash`, 300s per attempt, `session_affinity: false`); manage `OC_API_KEY` in `~/.bashrc`, mapped by Compose to `OPENCODE_GO_API_KEY`, and remove the cloud key from `.env` | User provided a working OpenCode Go key in `~/.bashrc` (verified 200 on `hy4-flash`) and asked for failover on the one shared alias rather than adding another virtual model. All `local-llm` clients including Cognee can now fail over to Hy4.1 flash on local outage/timeout, so prompts and memory content may reach OpenCode Go and incur usage cost; `session_affinity: false` ensures traffic returns to Basalt as soon as it recovers. |
| 2026-12-28 | Replace the Markdown archive design with direct Cognee storage: no workspace `.md`, datasets `project-<slug>`/`general`, attribution prefix `Agent:`/`Source:`/`Source-SHA256:`, cross-dataset recall, NodeSets as tags, local `ingest.py` helper; backups are `pg_dump` + `cognee_data` | User changed the requirement to keep no intermediate files and store parsed documents directly; cross-agent recall now happens across all datasets before work. Dataset scoping replaces NodeSet filtering unavailable in current MCP `recall`. |
| 2026-12-28 | Add `cognee-ui` as an internal Docker service mapped to `http://<host>/cognee/ui`, rebuilding the pinned official 1.6.19 frontend with `basePath=/cognee/ui` and patched local-login redirects; rewrite Caddy `/api/` `Location` and `auth_token_refresh` `Set-Cookie` path under `/cognee`; restore `AUTH_TOKEN_COOKIE_SECURE=false` | User asked for a server-hosted UI on the canonical path with no published host port or extra hostname. An unpatched local `uvx` UI had `Session expired` because the refresh cookie `Path=/api/v1/auth` and hardcoded `/local-login` redirects were lost under the stripped Caddy prefix. Same-origin basePath + cookie rewrite keeps the UI, API, and MCP on one canonical `/cognee` path with no SSH tunnel. |
| 2026-12-28 | Upgrade the pinned stack: Basalt v0.10.0 → v0.11.0 (archive `bb0a8b88…`, commit `14a54d72`, no flags removed, `.basalt` v2 and config v2 unchanged), GoModel `0.2.11` → `0.2.15`, Cognee backend + `cognee-ui` `1.6.19` → `1.6.21`, Docling Serve cu13 `a6bf63fc…` (1.41.0) → `0955a016…` (1.43.0), and `cloudflared` `2026.12.0` → `2026.12.2`; keep Caddy `2.11.9`, pgvector `1.0.0-pg17` (PG 17.12), NIM `1.5.1`, `alpine 3.21.10`, `cognee-mcp 1.0.1`, `qwen-tts 0.1.1`, and `nvidia-riva-client 2.29.0` | Upstream audit found all of the above behind; Basalt 0.11.0 gives ~40% faster Mistral 5 Nano writes on one card and Cognee 1.6.20/1.6.21 are fix-only with no migrations. Cold-started Basalt alone at 117 GiB `MemAvailable`; verified `basalt doctor`, zero expert spill, `52,570 MiB` in `nvidia-smi`, 384K/2-slot/vision/prompt-cache (`cache_n=3220`), ~38 GiB `MemAvailable` with the full stack idle, GoModel failover both ways, Cognee UI login/refresh, and Docling conversion. Skipped PostgreSQL 19 major (dump/restore, no need) and blanket Python bridge upgrades (`qwen-tts==0.1.1` pins `transformers==4.57.3`, `accelerate==1.12.0`). |

| 2026-12-29 | Rebuild `qwen-embed` from llama.cpp v1.2.0 (`7b923e60af99239b876f33c192b736623ab573cf`), tag `localme/embed:1.2.0` | Optional final upgrade in the same audit; verified 2560 dimensions via both `local-embeddings` and `llama-cpp/qwen3-embedding-4b`, a 32,003-token request at 32K context, and ~8,028 MiB GPU beside Basalt 0.11.0 (~37 GiB `MemAvailable`). Kept `localme/embed:1579b025` as rollback. |

Keep this table updated when a behavior or boundary changes. Docs-only commits
do not need an entry unless they change an operating decision.

## 16. Repository map

| File | Purpose |
|---|---|
| `docker-compose.yml` | Basalt v0.11.0 (default, Mistral 5 Nano), `qwen-embed`, `nim-cache-init`, `nemotron-nim`, `asr-bridge`, `tts-bridge`, GoModel, `postgres`, `cognee-db-init`, `cognee` backend, `cognee-ui`, Docling Serve, Caddy, and `cloudflared`; named volumes, and private `tunnel` network |
| `config/caddy/Caddyfile` | Unified port-80 edge, LAN allowlist, path routing, `/v1/*` rewrite into GoModel, `/cognee/api/v1/*` + `/cognee/health` with Location and auth-cookie path rewrites, and `/cognee/ui` passthrough |
| `config/gomodel/config.yaml` | GoModel's Basalt, local-embedding, `nemotron-nim`, and `qwen3-tts` model lists, cloud allowlist/pricing, `local-llm`/`local-embeddings`/`local-asr`/`local-tts` redirects, and audio/embedding request-logging policies |
| `scripts/postgres/provision-app.sh` | Generic idempotent per-application PostgreSQL/role/schema/extension provisioner |
| `scripts/cognee/ingest.py` | Local Docling → attributed Markdown → Cognee `add` + `cognify` helper; keeps no workspace Markdown files |
| `scripts/cognee/backup.sh`, `scripts/cognee/restore.sh` | Cognee logical DB dump + `cognee_data` volume backup and destructive restore |
| `config/opencode/AGENTS.md`, `config/opencode/opencode.jsonc.example` | Global memory instructions (symlinked to `~/.config/opencode/AGENTS.md`) and local MCP client config template |
| `.env.postgres.example` | Template for the PostgreSQL cluster admin password (`.env.postgres`, mode 600) |
| `.env.cognee.example` | Template for Cognee's backend config and DB/login/JWT/GoModel-key secrets (`.env.cognee`, mode 600) |
| `docker/cognee-ui/Dockerfile`, `docker/cognee-ui/patch-base-path.js` | Pinned official Cognee UI 1.6.21 rebuild with `basePath=/cognee/ui` and patched local-login redirects; no DB secrets |
| `docker/basalt/Dockerfile` | Basalt v0.11.0 official release-archive wrapper on CUDA 13.0.2 runtime, pinned archive + uv, system-Python venv |
| `docker/basalt/entrypoint.sh` | Validates Mistral 5/v0.11.0 settings, rejects legacy fork vars, and builds the `basalt serve` command line |
| `docker/embed/Dockerfile` | Pinned Arm64/sm_121 llama.cpp build on CUDA 13.0.3, static llama/ggml libraries |
| `docker/embed/entrypoint.sh` | Validates embedding settings and builds the `llama-server` command line |
| `docker/asr-bridge/Dockerfile` | Python 3.12 slim + ffmpeg + pinned FastAPI/uvicorn/nvidia-riva-client for the NIM gRPC-to-OpenAI bridge |
| `docker/asr-bridge/requirements.txt` | Pinned Python dependencies for `asr-bridge` |
| `docker/asr-bridge/app.py` | OpenAI `/v1/audio/transcriptions` (json/text/verbose_json/SSE) and `/v1/realtime?intent=transcription` to NIM `StreamingRecognize` translation, 16 kHz mono PCM16 normalization, and internal bearer auth |
| `docker/tts-bridge/Dockerfile` | CUDA 13.0.3 runtime + pinned `torch==2.9.1+cu130` and `qwen-tts==0.1.1` venv, ffmpeg, uid/gid 1000, read-only `/models` |
| `docker/tts-bridge/requirements.txt` | Pinned Python dependencies for `tts-bridge` |
| `docker/tts-bridge/app.py` | Qwen3-TTS 0.6B CustomVoice OpenAI-compatible `/v1/audio/speech`, `/v1/audio/voices`, `/v1/models`, and `/health` with internal bearer auth |
| `.env.example` | Configuration template for GoModel, the providers, Basalt v0.11.0/Mistral 5, local embeddings, local ASR NIM, local TTS, Docling Serve, and Cloudflare Tunnel notes |
| `.env.cloudflare.example` | Template for `.env.cloudflare` (tunnel token only; never commit the real file) |
| `.dockerignore` | Keeps `.env`, `.env.*`, `.git`, models, and local artifacts out of the build context |
| `.gitignore` | Ignores `.env`, `.env.*` (except `.env.example`, `.env.cloudflare.example`, `.env.postgres.example`, and `.env.cognee.example`), Python bytecode, and local artifacts |
| `README.md` | User-facing setup and usage guide |
| `AGENTS.md` | This maintainer and agent reference |
| `MEMORY_MANAGEMENT.md` | Workload-group memory model, measured baseline, and the decision to keep all engines hot with current cache/reserve settings |

## 17. Cognee shared research memory

Cognee is the shared research and agent-memory store. The server runs the
Cognee backend, its same-origin UI at `/cognee/ui`, and PostgreSQL; Cognee MCP
runs on the developer machine. No SSH tunnel or extra host port is used. The
design invariants are 23-27 above.

### First-time setup

1. Create the two secret files from their templates and fill them (mode `600`):

   ```bash
   cp -n .env.postgres.example .env.postgres
   cp -n .env.cognee.example .env.cognee
   chmod 600 .env.postgres .env.cognee
   ```

   - `.env.postgres`: `POSTGRES_PASSWORD` (generate with `openssl rand -hex 32`).
   - `.env.cognee`: generate `DB_PASSWORD`, `DEFAULT_USER_PASSWORD`,
     `FASTAPI_USERS_JWT_SECRET`, `FASTAPI_USERS_RESET_PASSWORD_TOKEN_SECRET`,
     and `FASTAPI_USERS_VERIFICATION_TOKEN_SECRET`. Copy `DB_PASSWORD` into
     `VECTOR_DB_PASSWORD` and `GRAPH_DATABASE_PASSWORD` as well. Leave
     `LLM_API_KEY`/`EMBEDDING_API_KEY` for step 3. Do not put any of these in
     `.env`.

2. Recreate GoModel, then issue the dedicated managed key for `local-llm` plus
   the local embedding target:

   ```bash
   docker compose up -d --force-recreate gomodel
   curl -fsS http://127.0.0.1:8080/gomodel/v1/models \
     -H "Authorization: Bearer $GOMODEL_MASTER_KEY" | jq -r '.data[].id' | grep -x local-llm

   curl -fsS -X POST http://127.0.0.1:8080/gomodel/admin/auth-keys \
     -H "Authorization: Bearer $GOMODEL_MASTER_KEY" \
     -H 'Content-Type: application/json' \
     -d '{"name":"cognee-backend","description":"Cognee backend","allowed_models":["local-llm","llama-cpp/qwen3-embedding-4b"]}'
   ```

   Put the returned `value` into **both** `LLM_API_KEY` and `EMBEDDING_API_KEY`
   in `.env.cognee`. The key is a managed key, not the master key; it is denied
   `opencode-go/*` and every other model directly.

3. Start Postgres and run the idempotent provisioner before the backend:

   ```bash
   docker compose up -d postgres
   docker compose run --rm cognee-db-init   # provisioning app='cognee' ... ready
   docker compose up -d cognee
   docker compose build cognee-ui
   docker compose up -d cognee-ui
   ```

   `cognee-db-init` is one-shot and never mounted in
   `docker-entrypoint-initdb.d`; running it again is safe and reapplies the
   role password, connection limits, schema ownership, `search_path`, grants,
   and extension check.

4. Recreate Caddy for the new routes, then verify health/auth/redirect:

   ```bash
   docker compose up -d --force-recreate caddy
   curl -fsS http://127.0.0.1/cognee/health
   curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/cognee/api/v1/datasets  # 401
   ```

   `barsana` is the LAN hostname for this Caddy; `http://barsana/cognee` is the
   API base. The route is path-based only, so no DNS/hostname change is needed.
   Add a Cloudflare edge rule blocking `/cognee/*` on any public hostname routed
   to Caddy; do not rely on the API key as the only public protection.

5. Create the local Cognee API key used by MCP/ingestion. Authenticate once
   with `DEFAULT_USER_EMAIL` and `DEFAULT_USER_PASSWORD` via
   `POST /api/v1/auth/login` and call `POST /api/v1/auth/api-keys`; save the
   returned `key` to a mode `600` file outside the repo, e.g.
   `~/.config/opencode/secrets/cognee-memory-api-key`. The key is a Cognee
   credential, not the default password. MCP needs no database credentials.

```bash
TOKEN_URL="http://barsana/cognee/api/v1"
EMAIL='cognee@localme.example.com'  # or DEFAULT_USER_EMAIL from .env.cognee
# read DEFAULT_USER_PASSWORD from .env.cognee in your shell; do not commit it
curl -fsS -c /tmp/cognee-cookies.txt -X POST "$TOKEN_URL/auth/login" \
  -H 'Content-Type: application/x-www-form-urlencoded' \
  --data-urlencode "username=$EMAIL" --data-urlencode "password=$DEFAULT_USER_PASSWORD" >/dev/null
curl -fsS -b /tmp/cognee-cookies.txt -X POST "$TOKEN_URL/auth/api-keys" \
  -H 'Content-Type: application/json' -d '{"name":"dev-local-memory"}'
# store the returned "key" in ~/.config/opencode/secrets/cognee-memory-api-key (mode 600)
rm -f /tmp/cognee-cookies.txt
```

### Local MCP (developer machine)

MCP is a local stdio process launched by OpenCode from
`~/.config/opencode/opencode.jsonc` (template
`config/opencode/opencode.jsonc.example`):

```jsonc
"cognee-memory": {
  "type": "local",
  "protocol": "2026-07-28",
  "cwd": "/home/nilayparikh/.config/opencode",
  "command": ["/home/nilayparikh/.local/bin/uvx", "--from", "cognee-mcp==1.0.1", "cognee-mcp"],
  "environment": {
    "COGNEE_BASE_URL": "http://barsana/cognee",
    "COGNEE_API_KEY": "{file:~/.config/opencode/secrets/cognee-memory-api-key}",
    "COGNEE_API_AUTH_SCHEME": "x-api-key",
    "PYTHONUNBUFFERED": "1"
  }
}
```

- `protocol: "2026-07-28"` is required for OpenCode V2 to talk to FastMCP's
  current stdio transport; with `auto` or `legacy` it can report that the
  initialize handshake is not accepted and disconnect the MCP server.
- `uvx` resolves `cognee-mcp==1.0.1` (PyPI), which depends on Cognee 1.6.17 but
  talks to the 1.6.21 backend over REST in API mode. It supports `remember`,
  `recall`, `list_datasets`, `create_dataset`, `forget`, sessions, and
  `node_set`. Pre-warm with
  `uvx --from cognee-mcp==1.0.1 cognee-mcp --help`; the first run downloads
  the environment. Re-test when bumping either side.
- Set `cwd` to a fixed directory with no `.env` in its parent chain. The
  Cognee library loads the nearest `.env` it finds and lets those values
  override the process environment; a project `.env` could otherwise inject
  DB/provider settings or override the MCP API URL/key.
- `COGNEE_API_KEY` holds a Cognee API key (scheme `x-api-key`); the server calls
  `/api/v1/users/me` on every request. No `API_TOKEN` for HTTP is needed; this is
  stdio, not an HTTP MCP server listening on the server.
- The global instructions are `config/opencode/AGENTS.md`, symlinked to
  `~/.config/opencode/AGENTS.md`; OpenCode loads them automatically in every
  project. On this dev machine the config is already installed in
  `~/.config/opencode/opencode.jsonc`.

### Agent memory workflow

- **Recall first, across datasets:** call `recall` without `dataset_ids` before
  research/parsing. Then optionally look up `project-<repo-slug>` with
  `list_datasets` and recall again with its UUID in `dataset_ids`. There is no
  silent per-project-only search.
- **Dataset scope:** `project-<repo-slug>` (lowercase letters, digits, hyphens)
  for project work, `general` otherwise. Dataset is the access scope because
  current MCP `recall` does not accept `node_name`/NodeSet filters; HTTP search
  still supports them. NodeSets are tags on stored chunks: `project-<slug>`,
  `kind-document`, `kind-decision`, `kind-constraint`, `kind-finding`,
  `kind-dead-end`, etc.
- **Attribution:** every stored item starts with `Agent:`, `Source:`, and (when
  the original bytes are available) `Source-SHA256:`. The helper adds all three.
- **No Markdown files in the workspace:** convert PDFs/DOCX/complex files with
  Docling and store directly in Cognee. Never write parsed outputs or research
  notes as `.md` files or archives.
- **MCP notes:** for permanent memory, resolve/create the dataset, then call
  `remember` with `dataset_id`, `node_set`, no `session_id`, and
  `self_improvement: false` for routine notes. `remember` runs add + cognify.
  Use sessions/`remember_turn` only for temporary conversation state.
- **Documents and large extracts:** run the local helper:

  ```bash
  scripts/cognee/ingest.py <file-or-url> --project <repo-slug> --agent <agent-role>
  # env defaults: COGNEE_URL=http://barsana/cognee, DOCLING_URL=http://barsana/docling
  # API key: COGNEE_API_KEY env or ~/.config/opencode/secrets/cognee-memory-api-key
  # --dataset overrides project-<slug>; --dry-run converts without storing
  ```

  It fetches/reads the original bytes once, computes SHA-256, calls Docling
  `/v1/convert/file/async`, polls to success, prefixes attribution, posts
  Markdown directly to Cognee `/api/v1/add` with NodeSets (`project-<slug>`,
  `kind-document`, `source-docling`), then calls synchronous `/api/v1/cognify`
  and reports the pipeline run ID/status. The Markdown stays in memory; no
  intermediate file is written. MCP `remember` has a 10 MB upload limit; use the
  helper for larger documents.
- **Cloud failover notice:** Cognee uses `local-llm`, which fails over to
  `opencode-go/hy4-flash` when Basalt fails or exceeds 300 seconds. Stored
  content and extraction can therefore reach OpenCode Go and incur usage cost
  during a local outage; keep `OC_API_KEY` only in `~/.bashrc` and avoid
  storing secrets in memory. Traffic returns to Basalt once it is healthy.

### PostgreSQL for future applications

`postgres` is a shared utility server, not a Cognee-only database. Its only
pre-existing objects are the `postgres` admin role/database and template
databases. For another application, reuse the provisioner with its own values
and a distinct database, role, and schema:

```bash
docker compose run --rm --no-deps \
  -e APP_NAME=myapp -e APP_DB=myapp_db -e APP_ROLE=myapp_user \
  -e APP_SCHEMA=myapp -e APP_VECTOR=1 -e APP_PASSWORD='<generate>' \
  cognee-db-init
```

The provisioner is idempotent and enforces the same lockdown (admin-owned DB,
non-admin role, schema ownership, `search_path`, no `CREATE` on DB/public,
optional `vector` in the app schema, connection limits). Cognee is the one
exception: it gets `CREATE` on its own `cognee_db` for per-dataset `ds_*`
schemas, `APP_SEARCH_PATH="cognee, public"`, and `vector` in `public` with
`USAGE` only so `pgvector_shared` can resolve `halfvec`; it still has no
`CREATE` on `public`, cannot create databases/roles, and creates no tables in
`public`. Applications connect from the host through `127.0.0.1:5432`/SSH
tunnel; add a Compose service network and its own env file for containerized
apps. Do not reuse `cognee_user`, put objects in `public`, or mount ad-hoc init
scripts into Postgres.

Cognee's Postgres graph (`postgres_demo`) is a demo adapter: writes serialize
behind a transaction-scoped advisory lock, reads are concurrent, and there is no
raw Cypher or `NATURAL_LANGUAGE` search. Use `GRAPH_COMPLETION`,
`HYBRID_COMPLETION`, `RAG_COMPLETION`, `CHUNKS`, etc. With
`ENABLE_BACKEND_ACCESS_CONTROL=true` (required for dataset-scoped search),
`VECTOR_DATASET_DATABASE_HANDLER=pgvector_shared` and
`GRAPH_DATASET_DATABASE_HANDLER=postgres_graph_shared` put each dataset's
vector/graph tables in its own `ds_<dataset_id>` schema inside `cognee_db`.
Moving to Neo4j is a deliberate later decision, not part of the Postgres-only
design.

## Credits

- [GoModel](https://github.com/enterpilot/gomodel) - AI gateway and reverse proxy
- [Caddy](https://github.com/caddyserver/caddy) - unified port-80 edge, LAN allowlist, and path routing
- [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/) - outbound-only remote access to Caddy
- [Basalt](https://github.com/jesdga95/basalt) - local inference engine, official v0.11.0 release archive
- [uv](https://github.com/astral-sh/uv) - pinned Python environment builder used in the Basalt image
- [Mistral 5 Nano Basalt pack](https://huggingface.co/jesdga/Mistral-5-Nano-Basalt) - `.basalt` model file
- [llama.cpp](https://github.com/ggml-org/llama.cpp) - local embedding server
- [Qwen3-Embedding-4B-GGUF](https://huggingface.co/Qwen/Qwen3-Embedding-4B-GGUF) - local embedding weights
- [NVIDIA Speech NIM](https://docs.nvidia.com/nim/speech/latest/) and
  [Nemotron 3.5 ASR Streaming](https://huggingface.co/nvidia/nemotron-3.5-asr-streaming-0.6b) -
  local streaming ASR via Riva gRPC
- [NVIDIA Riva Python Client](https://pypi.org/project/nvidia-riva-client/) -
  gRPC client used by `asr-bridge`
- [Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS) and
  [Qwen3-TTS-12Hz-0.6B-CustomVoice](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice) -
  local text-to-speech via `tts-bridge`
- [Docling](https://github.com/docling-project/docling) and [Docling Serve](https://github.com/docling-project/docling-serve) - document conversion pipeline, models, and API server
