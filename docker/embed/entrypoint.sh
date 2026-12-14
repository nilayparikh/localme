#!/usr/bin/env bash
# llama.cpp embedding container entrypoint.
#
# It validates the small set of Compose environment variables, then execs
# llama-server so the engine stays PID 1 and Compose owns signals, restart,
# logs, and health.
#
# Deliberately fixed here:
#   * --embedding restricts the server to the embedding API.
#   * --pooling last is required by Qwen3-Embedding.
#   * --load-mode mmap maps the GGUF read-only; nothing is copied into RAM up
#     front beyond the pages the engine touches.
#   * --no-warmup avoids an extra startup allocation, and --no-webui removes
#     the browser UI from the internal-only service.
#   * One slot (-np 1) and the full context as the physical batch keep KV and
#     compute buffers at their smallest useful size.
#
# No host port and no Caddy route: GoModel reaches this service at
# qwen-embed:8080 on the Compose network.

set -euo pipefail

die() {
    printf 'embed-entrypoint: %s\n' "$*" >&2
    exit 2
}

require_uint() {
    local name="$1" value="$2" min="$3" max="$4"
    case "$value" in
        ''|*[!0-9]*) die "${name} must be an integer, got: ${value}" ;;
    esac
    if [ "$value" -lt "$min" ] || [ "$value" -gt "$max" ]; then
        die "${name} must be between ${min} and ${max}, got: ${value}"
    fi
}

model_file="${EMBED_MODEL_FILE:-Qwen3-Embedding-4B-Q5_K_M.gguf}"
case "$model_file" in
    */*|..|.) die "EMBED_MODEL_FILE must be a file name, not a path: ${model_file}" ;;
esac
model_path="/models/${model_file}"
[ -r "$model_path" ] || die "model file is not readable: ${model_path}"

model_alias="${EMBED_MODEL_ALIAS:-qwen3-embedding-4b}"
[ -n "$model_alias" ] || die "EMBED_MODEL_ALIAS must not be empty"

api_key="${EMBED_API_KEY:-}"
[ -n "$api_key" ] || die "EMBED_API_KEY must be set; it is the internal credential GoModel uses"

# Qwen3-Embedding-4B's published maximum context is 32K.
context="${EMBED_CONTEXT:-32768}"
ubatch="${EMBED_UBATCH:-8192}"
parallel="${EMBED_PARALLEL:-1}"
gpu_layers="${EMBED_GPU_LAYERS:-99}"
pooling="${EMBED_POOLING:-last}"

require_uint EMBED_CONTEXT "$context" 512 32768
require_uint EMBED_UBATCH "$ubatch" 1 "$context"
require_uint EMBED_PARALLEL "$parallel" 1 1
require_uint EMBED_GPU_LAYERS "$gpu_layers" 0 999

case "$pooling" in
    none|mean|cls|last|rank) ;;
    *) die "EMBED_POOLING must be one of none, mean, cls, last, rank; got: ${pooling}" ;;
esac

exec /opt/llama/bin/llama-server \
    -m "$model_path" \
    --host 0.0.0.0 \
    --port 8080 \
    --alias "$model_alias" \
    --embedding \
    --pooling "$pooling" \
    -c "$context" \
    -ub "$ubatch" \
    -np "$parallel" \
    -ngl "$gpu_layers" \
    --load-mode mmap \
    --no-warmup \
    --no-webui \
    --api-key "$api_key"
