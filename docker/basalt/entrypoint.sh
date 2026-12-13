#!/usr/bin/env bash
# Basalt container entrypoint.
#
# It turns the small, validated set of Compose environment variables into the
# `basalt serve` command line, then execs the launcher so the engine stays PID 1
# and Compose owns signals, restart, logs, and health.
#
# Deliberately not configurable here:
#   * BASALT_UMA_CF must stay 1. The fork sizes the expert cache from the Linux
#     MemAvailable reading; BASALT_UMA_CF=0 restores the broken cudaMemGetInfo
#     sizing on the GB10 and leaves the experts on the SSD.
#   * No lossy speculative flags. The pack's MTP drafter is lossless and the
#     engine's default 1-8 token verification stays on.
#   * No k8v4 / nvfp4 KV. int8 is the default and q4_0 is the only fallback for
#     this pinned fork and Qwen3.8-Flash-Next.

set -euo pipefail

die() {
    printf 'basalt-entrypoint: %s\n' "$*" >&2
    exit 2
}

[ "${BASALT_UMA_CF:-1}" = "1" ] || die "BASALT_UMA_CF must be 1; the Linux UMA MemAvailable patch is required on the GB10"

model_file="${BASALT_MODEL_FILE:-Qwen3.8-FN-NVFP4-DQ6_K.basalt}"
case "$model_file" in
    */*|..|.) die "BASALT_MODEL_FILE must be a file name, not a path: ${model_file}" ;;
esac
model_path="/models/${model_file}"
[ -r "$model_path" ] || die "model is not readable: ${model_path} (mount the .basalt pack read-only at /models)"

alias_name="${BASALT_MODEL_ALIAS:-Qwen3.8-Flash-Next}"
[ -n "$alias_name" ] || die "BASALT_MODEL_ALIAS must not be empty"

max_context="${BASALT_MAX_CONTEXT:-262144}"
case "$max_context" in
    ''|*[!0-9]*) die "BASALT_MAX_CONTEXT must be a whole number, not '${max_context}'" ;;
esac
[ "$max_context" -ge 256 ] || die "BASALT_MAX_CONTEXT must be at least 256"

parallel="${BASALT_PARALLEL:-2}"
case "$parallel" in
    ''|*[!0-9]*) die "BASALT_PARALLEL must be a whole number, not '${parallel}'" ;;
esac
if [ "$parallel" -lt 2 ] || [ "$parallel" -gt 8 ]; then
    die "BASALT_PARALLEL must be between 2 and 8 (the default and minimum are 2)"
fi

kv="${BASALT_KV:-int8}"
case "$kv" in
    int8|q4_0) ;;
    *) die "BASALT_KV must be int8 or q4_0; k8v4 and nvfp4 are not supported by this pin" ;;
esac

args=(
    serve "$model_path"
    --host 0.0.0.0
    --port 8080
    --alias "$alias_name"
    --max-context "$max_context"
    --slot-full-context
    --parallel "$parallel"
    --kv "$kv"
    --python /opt/basalt/.venv/bin/python
)

# A blank key means no auth on /v1/*. The service has no host port and is
# reachable only from the Compose network, but leaving the key set is the
# intended internal layer between GoModel and Basalt.
if [ -n "${BASALT_API_KEY:-}" ]; then
    args+=(--api-key "$BASALT_API_KEY")
fi

exec basalt "${args[@]}"
