#!/usr/bin/env bash
# Basalt v0.10.0 container entrypoint for Mistral 5 Nano on the DGX Spark GB10.
#
# It turns the small, validated set of Compose environment variables into the
# `basalt serve` command line, then execs the launcher so the engine stays PID 1
# and Compose owns signals, restart, logs, and health.
#
# Deliberately not configurable here:
#   * --spec is omitted, keeping Mistral 5's pack default MTP drafter (--spec 4).
#   * --kv-pool must stay `on`: v0.10.0 refuses N|full for Mistral 5 because
#     the pool holds one conversation of the full context plus slot states.
#   * --vision must be `dynamic`: Mistral 5 refuses `cpu` and the GPU sidecar.
#   * Legacy fork options (--parallel, --slot-full-context, UMA flags, lossy
#     routing flags, q4_0 KV) are rejected rather than silently ignored.

set -euo pipefail

die() {
    printf 'basalt-entrypoint: %s\n' "$*" >&2
    exit 2
}

# Reject variables from the old arm64 fork so a stale .env or compose override
# fails loudly instead of being ignored.
for legacy in \
    BASALT_PARALLEL \
    BASALT_SLOT_FULL_CONTEXT \
    BASALT_UMA_CF \
    BASALT_UMA_CAP_GIB \
    BASALT_KV_RESIDENT \
    BASALT_BUILD_REPO \
    BASALT_BUILD_COMMIT \
    BASALT_BUILD_JOBS
do
    if printenv "$legacy" >/dev/null 2>&1; then
        die "${legacy} belongs to the legacy Basalt fork and is not supported by Basalt v0.10.0; remove it"
    fi
done

require_uint() {
    local name="$1" value="$2" min="$3" max="$4"
    case "$value" in
        ''|*[!0-9]*) die "${name} must be a whole number, not '${value}'" ;;
    esac
    if [ "$value" -lt "$min" ] || [ "$value" -gt "$max" ]; then
        die "${name} must be between ${min} and ${max}, not '${value}'"
    fi
}

parse_bool() {
    local name="$1" value="$2"
    case "${value,,}" in
        true|1|yes|on) printf 'true' ;;
        false|0|no|off) printf 'false' ;;
        *) die "${name} must be true or false, not '${value}'" ;;
    esac
}

model_file="${BASALT_MODEL_FILE:-Mistral-5-Nano-Preview-MXFP4.basalt}"
case "$model_file" in
    */*|..|.) die "BASALT_MODEL_FILE must be a file name, not a path: ${model_file}" ;;
esac
model_path="/models/${model_file}"
[ -r "$model_path" ] || die "model is not readable: ${model_path} (mount the .basalt pack read-only at /models)"

alias_name="${BASALT_MODEL_ALIAS:-${LOCAL_MODEL_ALIAS:-local-llm}}"
[ -n "$alias_name" ] || die "BASALT_MODEL_ALIAS must not be empty"

max_context="${BASALT_MAX_CONTEXT:-393216}"
require_uint BASALT_MAX_CONTEXT "$max_context" 1024 1048576

max_running="${BASALT_MAX_RUNNING:-2}"
require_uint BASALT_MAX_RUNNING "$max_running" 1 64

kv="${BASALT_KV:-fp8}"
case "$kv" in
    fp8|int8) ;;
    *) die "BASALT_KV must be fp8 or int8 for Mistral 5 Nano; got '${kv}'" ;;
esac

kv_pool="${BASALT_KV_POOL:-on}"
case "$kv_pool" in
    on) ;;
    full|*[0-9]*)
        die "BASALT_KV_POOL must be on: Basalt v0.10.0 refuses N|full for Mistral 5 (the pool holds one full-context conversation plus slot states)" ;;
    *) die "BASALT_KV_POOL must be on, not '${kv_pool}'" ;;
esac

vision="${BASALT_VISION:-dynamic}"
case "$vision" in
    dynamic) ;;
    *) die "BASALT_VISION must be dynamic for Mistral 5 Nano; cpu and GPU sidecar modes are refused" ;;
esac

media_cache="$(parse_bool BASALT_MEDIA_CACHE "${BASALT_MEDIA_CACHE:-true}")"

prompt_cache="${BASALT_PROMPT_CACHE:-6}"
require_uint BASALT_PROMPT_CACHE "$prompt_cache" 0 1000000

checkpoint_pool_mib="${BASALT_CHECKPOINT_POOL_MIB:-4096}"
require_uint BASALT_CHECKPOINT_POOL_MIB "$checkpoint_pool_mib" 0 1048576

conversation_cache_mib="${BASALT_CONVERSATION_CACHE_MIB:-0}"
require_uint BASALT_CONVERSATION_CACHE_MIB "$conversation_cache_mib" 0 1048576

conversation_cache_disk_mib="${BASALT_CONVERSATION_CACHE_DISK_MIB:-0}"
require_uint BASALT_CONVERSATION_CACHE_DISK_MIB "$conversation_cache_disk_mib" 0 1048576

vram_reserve_mib="${BASALT_VRAM_RESERVE_MIB:-12288}"
require_uint BASALT_VRAM_RESERVE_MIB "$vram_reserve_mib" 0 1048576

ram_reserve_mib="${BASALT_RAM_RESERVE_MIB:-4096}"
require_uint BASALT_RAM_RESERVE_MIB "$ram_reserve_mib" 0 1048576

args=(
    serve "$model_path"
    --host 0.0.0.0
    --port 8080
    --alias "$alias_name"
    --max-context "$max_context"
    --max-running "$max_running"
    --kv "$kv"
    --kv-pool on
    --vision dynamic
    --prompt-cache "$prompt_cache"
    --checkpoint-pool-mib "$checkpoint_pool_mib"
    --conversation-cache-mib "$conversation_cache_mib"
    --conversation-cache-disk-mib "$conversation_cache_disk_mib"
    --vram-reserve-mib "$vram_reserve_mib"
    --ram-reserve-mib "$ram_reserve_mib"
    --health-loading 503
)

if [ "$media_cache" = "true" ]; then
    args+=(--media-cache)
fi

# A blank key means no auth on /v1/*. The service has no host port and is
# reachable only from the Compose network, but leaving the key set is the
# intended internal layer between GoModel and Basalt.
if [ -n "${BASALT_API_KEY:-}" ]; then
    args+=(--api-key "$BASALT_API_KEY")
fi

exec basalt "${args[@]}"
