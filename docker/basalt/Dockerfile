# syntax=docker/dockerfile:1
#
# Basalt for the DGX Spark GB10 (Arm64, compute capability 12.1).
#
# This is the fork pinned by full commit SHA, not upstream `latest`. The fork
# adds the Arm64/sm_121 port and the Linux UMA MemAvailable expert-cache
# sizing fix; upstream v0.7.3 is intentionally not used yet (see README).
#
# Build from the repository root:
#   docker build -f docker/basalt/Dockerfile \
#     --build-arg BASALT_COMMIT=3bb4f956ae0752f4d0c460d922ce24baa9fc018e \
#     -t localme/basalt:3bb4f956 .
#
# Building needs no GPU. The host needs an NVIDIA driver >= R580 and the
# NVIDIA container runtime; the GPU is reached at run time.

ARG CUDA_TAG=13.0.3

# ------------------------------------------------------------------ build stage
FROM nvidia/cuda:${CUDA_TAG}-devel-ubuntu24.04 AS builder

ARG BASALT_REPO=https://github.com/dingzhao100/basalt-arm-sm121-dgxspark.git
ARG BASALT_COMMIT=3bb4f956ae0752f4d0c460d922ce24baa9fc018e
ARG BASALT_MODELS=qwen4exp
ARG BASALT_CUDA_ARCH=121
# Compile jobs. 4 is safe beside vLLM on the 128 GiB host; each nvcc process is
# memory-hungry. Raise it only after stopping vLLM, or set it to empty to use
# every core.
ARG BASALT_BUILD_JOBS=4

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        cmake \
        git \
        python3 \
        python3-venv \
    && rm -rf /var/lib/apt/lists/*

# Fetch exactly the pinned commit. GitHub accepts a fetch by SHA; the test
# makes a moved branch or a typo fail the build instead of silently building
# another revision.
RUN git init /src \
    && cd /src \
    && git remote add origin "${BASALT_REPO}" \
    && git fetch --depth 1 origin "${BASALT_COMMIT}" \
    && git checkout --detach FETCH_HEAD \
    && test "$(git rev-parse HEAD)" = "${BASALT_COMMIT}"

WORKDIR /src

# One model and one compute capability keep the image small and the build
# reproducible. qwen4exp is the Qwen3.8-Flash-Next MoE implementation.
RUN cmake -S . -B build \
        -DCMAKE_BUILD_TYPE=Release \
        -DBUILD_TESTING=OFF \
        -DBASALT_MODELS="${BASALT_MODELS}" \
        -DCMAKE_CUDA_ARCHITECTURES="${BASALT_CUDA_ARCH}" \
    && cmake --build build -j"${BASALT_BUILD_JOBS:-$(nproc)}" \
    && python3 -m venv /opt/basalt/.venv \
    && /opt/basalt/.venv/bin/pip install --no-cache-dir -r requirements.txt

# ----------------------------------------------------------------- final stage
FROM nvidia/cuda:${CUDA_TAG}-runtime-ubuntu24.04 AS runtime

LABEL org.opencontainers.image.title="Basalt DGX Spark GB10" \
      org.opencontainers.image.description="Basalt Qwen3.8-Flash-Next engine for Arm64 / sm_121" \
      org.opencontainers.image.source="https://github.com/dingzhao100/basalt-arm-sm121-dgxspark" \
      org.opencontainers.image.revision="3bb4f956ae0752f4d0c460d922ce24baa9fc018e" \
      org.opencontainers.image.licenses="MIT"

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        python3 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/basalt

# The runtime tree is a release archive's layout: the binary finds its install
# root above itself, the server, its venv, the expert profiles under data/ and
# the vision sidecar beside the binary. The venv is created at its final path
# in the builder so its console-script shebangs stay valid after the copy.
COPY --from=builder /opt/basalt/.venv      /opt/basalt/.venv
COPY --from=builder /src/bin               /opt/basalt/bin
COPY --from=builder /src/serve             /opt/basalt/serve
COPY --from=builder /src/tools             /opt/basalt/tools
COPY --from=builder /src/data              /opt/basalt/data
COPY --from=builder /src/requirements.txt  /opt/basalt/requirements.txt
COPY --from=builder /src/LICENSE \
                    /src/THIRD_PARTY_LICENSES \
                    /opt/basalt/

COPY docker/basalt/entrypoint.sh /usr/local/bin/basalt-entrypoint
RUN chmod 0755 /usr/local/bin/basalt-entrypoint

# HOME is on the /data volume: the engine writes its log, conversation cache,
# and learned expert placement below ~/.cache/basalt. The model itself is a
# read-only mount at /models.
ENV HOME=/data \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/basalt/bin:${PATH} \
    LD_LIBRARY_PATH=/usr/local/cuda/lib64 \
    BASALT_UMA_CF=1

EXPOSE 8080
ENTRYPOINT ["/usr/local/bin/basalt-entrypoint"]
