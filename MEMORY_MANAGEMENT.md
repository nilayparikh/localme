# Memory management

This document describes the memory model for the LocalmE stack on the DGX Spark
GB10 (121 GiB unified memory), how the workload's request groups shape peak
memory, and why the current configuration is intentionally left unchanged.

## Vision and decision

**Keep every local engine hot and ready. Do not stop, profile-switch, or shrink
engines to chase a lower idle number, as long as headroom remains.**

All four local engines (`basalt`, `qwen-embed`, `nemotron-nim`/`asr-bridge`,
`tts-bridge`), the shared PostgreSQL server with the Cognee backend, and Docling
Serve stay running. Clients never wait for a model to
load, and GoModel remains the only client-facing inference gateway with its full
catalog available at all times. Cognee UI and MCP are local developer-machine
processes, not server workloads. The reason this is affordable is the workload's
grouping: no single request uses all engines at once, so the *concurrent*
working set is much smaller than the sum of everything resident.

The current serving settings — 384K Basalt context, 2 slots, `fp8` KV with
`--kv-pool on`, 4 GiB checkpoint pool, 0 MiB conversation cache, 12288 MiB VRAM
and 4096 MiB RAM reserves, 32K embedding context with `EMBED_UBATCH=8192`, NIM
`type=multi,batch_size=32`, and 2 Docling workers — are kept as-is. They are the
approved, validated shape in `AGENTS.md` (invariants 9-11, 16-17, 21-22). Any
tuning to convert spare headroom into more cache or concurrency would be a
deliberate change to those invariants, not an automatic optimization.

## Workload groups

Requests fall into five groups. A request belongs to one group, never all five:

| Group | Services used together | Typical path |
|---|---|---|
| Group 1 | Embeddings + Docling | Document conversion and indexing (`/docling/*`, `/v1/embeddings`) |
| Group 2 | LLM + embeddings | Chat with retrieval / RAG (`local-llm`, `local-embeddings`) |
| Group 3 | ASR + LLM | Live or batch transcription plus chat (`local-asr`, `local-llm`) |
| Group 4 | TTS | Speech synthesis alone (`local-tts`) |
| Group 5 | Cognee + PostgreSQL + embeddings/LLM | Shared-memory ingestion or recall; Docling may convert first, then Cognee stores and extracts with `local-llm` (Basalt first, Hy4.1 flash failover) and local embeddings |

Consequences for memory:

- Basalt (LLM) never overlaps Docling or TTS. Its only concurrent companions are
  `qwen-embed` (~8 GiB GPU) in Group 2 or the ASR NIM (~3.3 GiB GPU, ~5.8 GiB
  RSS) in Group 3.
- Docling's model-loading spike happens only in Group 1, beside `qwen-embed`,
  with no Basalt resident.
- TTS runs alone in Group 4.
- Group 5 is CPU-only on the server except for the LLM and embedding calls it
  makes; PostgreSQL and Cognee are hard-capped at 1 GiB and 4 GiB. A Cognee
  extraction on `local-llm` uses Basalt's two slots when local, so a large
  ingestion can contend with chat but does not add a second generation engine.
- Cloud models (`opencode-go/*` and `opencode-embed/*`) run remotely and consume no
  local memory in any group.
- Group 5 adds PostgreSQL and the Cognee backend, both CPU-only and memory
  capped (1 GiB and 4 GiB respectively). Idle measured usage after setup was
  ~73 MiB for PostgreSQL and ~712 MiB for Cognee; an extraction job's LLM calls
  use `local-llm` (Basalt first, `opencode-go/hy4-flash` on failure or 300s
  timeout). The same-origin `cognee-ui` container adds ~111 MiB; MCP runs on
  the developer machine and adds nothing to the server.

This is why the conservative "whole stack + Docling under load + all engines
active at once" worst case is not the operating case.

## Measured baseline (2026-12-27)

Observed with the full default stack up, all services healthy, Docling idle, and
no active inference load (`nvidia-smi`, `docker stats`, `free -h`):

| Process / service | GPU (UMA) | Container RSS | Loaded model |
|---|---:|---:|---|
| `basalt` | 53,109 MiB (~51.9 GiB) | 6.22 GiB | Mistral 5 Nano, 384K, 2 slots, `fp8` KV |
| `llama-server` (`qwen-embed`) | 7,986 MiB (~7.8 GiB) | 0.84 GiB | Qwen3-Embedding-4B Q5_K_M, 32K context |
| `tritonserver` (`nemotron-nim`) | 3,339 MiB (~3.3 GiB) | 5.84 GiB | Nemotron 3.5 ASR Streaming 0.6B, INT8 `batch_size=32` |
| `python3` (`tts-bridge`) | 2,417 MiB (~2.4 GiB) | 1.83 GiB | Qwen3-TTS 12Hz 0.6B CustomVoice bf16 |
| `docling-serve` | none while idle | 0.82 GiB | models load on first conversion |
| `postgres` (shared) | none | 0.07 GiB (73 MiB) | 1 GiB cap; Cognee uses `cognee_db` |
| `cognee` (backend only) | none | 0.70 GiB (712 MiB) | 4 GiB cap; no server UI/MCP |
| GoModel, Caddy, `asr-bridge`, `cloudflared` | none | ~0.13 GiB combined | no local model |
| Xorg + GNOME Shell (host desktop) | 24 MiB | host | — |

Total GPU compute allocation is about **65.3 GiB of 121 GiB** (66,875 MiB).

`free -h` reports **87 GiB used, ~34 GiB available**, with only 6.0 GiB strictly
free, ~32.5 GiB in page cache, and 15 GiB of swap unused. The page cache is not
wasted memory: it holds the 55.15 GiB `.basalt` pack and model files, which is
why Basalt loads 52.0 GiB in **10-12 seconds** (`[server] loaded 52.0GiB 11.6s
cuda0=50.5GiB ram=1.5GiB`). Freeing it by stopping services would only make the
next cold start slower.

### Per-group working set

Estimated concurrent demand, using the measured figures above:

| Group | Active GPU | Notable host RSS | Estimated `MemAvailable` |
|---|---:|---:|---:|
| Group 1 (embeddings + Docling) | ~8 GiB + Docling on demand | ~1.7 GiB idle, more during conversion | ~100+ GiB (~90 under load) |
| Group 2 (LLM + embeddings) | ~59.7 GiB | ~7.1 GiB | ~48-50 GiB |
| Group 3 (ASR + LLM) | ~55.2 GiB | ~12.1 GiB | ~48-50 GiB |
| Group 4 (TTS) | ~2.4 GiB | ~1.8 GiB | ~110 GiB |

The worst group peaks around **67 GiB of combined GPU + process RSS** against
121 GiB of unified memory — roughly **50 GiB of headroom** — and never combines
Basalt with Docling or TTS.

## How Basalt uses memory

Basalt is the dominant consumer, so its behavior drives the policy:

- **Weights:** all 512 routed experts per layer are GPU-resident (`46.22 GiB`
  MXFP4 experts, `0.00 GiB` spill; `/slots` reports `hit.vram: 1.0`). No expert
  spills to host RAM or file.
- **KV pool:** `--kv-pool on` grows on demand rather than pre-allocating a fixed
  pool. At 393,216 positions the KV cells are about `2.36 GiB`; the observed
  pool is `2,863 MiB` (one full-context conversation plus the two slots' state).
  Both slots share this pool; they do not each hold a separate 384K context.
  Dropping to 256K would save only ~0.8 GiB, which is irrelevant given the
  headroom.
- **Prefix caching:** `--prompt-cache 6` and `--checkpoint-pool-mib 4096` are
  already effective. The last long request recorded `cache_n: 23295` against
  `prompt_n: 4461` (about 84% prefix reuse). Conversation parking in RAM and on
  disk is deliberately off (`0` / `0` MiB).
- **Reserves:** `--vram-reserve-mib 12288` and `--ram-reserve-mib 4096` are
  ceilings on *growth*, not pre-allocated blocks. They cap how far Basalt's KV
  pool, checkpoint pool, media cache, and slots may expand while leaving room for
  the OS and companion engines. Idle usage stays ~52 GiB regardless. Keeping
  them conservative is what makes the hot-all-services model safe.
- **Cold-boot sizing:** Basalt sizes its expert cache and unified-memory plan
  from `MemAvailable` at startup, so on a cold boot start Basalt first and
  confirm roughly **85 GiB `MemAvailable`** before starting it.

`qwen-embed` is similarly predictable: the Q5_K_M GGUF is 2.69 GiB on disk and
llama.cpp maps it with `-c 32768 -ub 8192 -np 1 -ngl 99 --load-mode mmap`,
using ~8 GiB GPU. `EMBED_UBATCH` bounds compute buffers; raising it does not
increase the usable 32K sequence length. The ASR NIM uses the cached
`type=multi,batch_size=32` INT8 TensorRT profile (~9 GiB total: ~3.3 GiB GPU +
~5.8 GiB container RSS). `tts-bridge` holds a ~2.4 GiB bfloat16 checkpoint.
Docling loads layout/table/OCR models only on the first conversion.
See `AGENTS.md` sections 5, 7, 7.1, 7.2, and 10 for full engine references.

## Why nothing needs to be cut

- No expert spill, no OOM, no restarts, and no swap use in the measured baseline.
- Every group leaves tens of GiB of headroom; even the tightest group (Groups 2
  and 3) has ~50 GiB free of 121 GiB.
- Trimming context, KV, embedding batch, or ASR batch size would reduce
  capability or throughput without fixing a memory problem.
- Stopping services would break the "hot and available" goal and, for Basalt,
  forfeit the page-cache-backed 11.6 s load advantage.
- The conservative planning headroom remains roughly **28-32 GiB** on the 121 GiB
  GB10 for the OS, Docling under load, and cache growth. Current availability
  (~34 GiB, mostly reclaimable cache) satisfies it.

## Headroom-to-performance options (deferred)

If a future workload needs more throughput rather than just headroom, the spare
memory could be spent on Basalt instead of cutting anything:

| Setting | Current | Possible value | Effect |
|---|---:|---:|---|
| `BASALT_MAX_RUNNING` | 2 | 3 | More concurrent agent/tool requests (shared KV pool) |
| `BASALT_CHECKPOINT_POOL_MIB` | 4096 | 8192 | More prefix checkpoints across sessions |
| `BASALT_CONVERSATION_CACHE_MIB` | 0 | 4096 | Park idle conversations in RAM to avoid re-prefill |
| `BASALT_VRAM_RESERVE_MIB` | 12288 | 10240 | ~2 GiB higher KV/media-cache growth ceiling |
| `BASALT_RAM_RESERVE_MIB` | 4096 | 6144 | Protects OS/ASR RAM if caches grow |

These are **not applied**. They would require updating `AGENTS.md` invariants
16-17, `.env`, `.env.example`, and recreating `basalt`. Revisit only if load
testing shows cache eviction, slot queuing, or memory pressure within the group
boundaries.

## Guardrails and when to revisit

Check memory health with:

```bash
nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv,noheader
docker stats --no-stream --format 'table {{.Name}}\t{{.MemUsage}}'
free -h

# Basalt expert residency, KV pool, slots, and cache behavior:
docker compose exec -T basalt python3 -c \
  "import json, os, urllib.request; k=os.environ['BASALT_API_KEY']; r=urllib.request.Request('http://127.0.0.1:8080/v1/status', headers={'Authorization': 'Bearer '+k}); print(json.load(urllib.request.urlopen(r))['vram'])"
docker compose exec -T basalt python3 -c \
  "import json, os, urllib.request; k=os.environ['BASALT_API_KEY']; r=urllib.request.Request('http://127.0.0.1:8080/slots', headers={'Authorization': 'Bearer '+k}); print(json.load(urllib.request.urlopen(r)))"
```

Revisit the settings if any of these appear:

1. `MemAvailable` drops below the ~28-32 GiB planning floor while Docling is
   converting or long Basalt conversations are active.
2. Basalt `/slots` shows `hit.vram` below `1.0`, or `/v1/status` reports a
   `vram.error`, indicating expert or KV spill.
3. A new service or workload breaks the group contract (for example, Docling
   conversion running concurrently with 384K Basalt chat).
4. A second chat generation engine is started beside Basalt — never do this
   (invariant 16).

Disk usage is a separate concern from memory: model packs are read-only host
bind mounts under `~/models`, and stale Docker build-cache volumes do not affect
runtime memory. See `AGENTS.md` sections 11-13 for backup, cold-boot, and
troubleshooting procedures.
