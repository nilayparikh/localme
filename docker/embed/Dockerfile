# syntax=docker/dockerfile:1
#
# llama.cpp embedding server for the DGX Spark GB10 (Arm64, sm_121).
#
# This is the upstream llama.cpp project pinned by full commit SHA, not
# `master`. The image builds only `llama-server` with CUDA for compute
# capability 12.1 and links the llama/ggml libraries statically, so the runtime
# image carries one binary instead of a shared-library tree.
#
# Build from the repository root:
#   docker compose build qwen-embed
#
# or directly:
#   docker build -f docker/embed/Dockerfile \
#     --build-arg LLAMA_COMMIT=1579b02545274244eb159d204218d8dfab37baf0 \
#     -t localme/embed:1579b025 .
#
# Building needs no GPU and no model file. The host needs an NVIDIA driver
# >= R580 and the NVIDIA container runtime; the GPU is reached at run time.

ARG CUDA_TAG=13.0.3

# ------------------------------------------------------------------ build stage
FROM nvidia/cuda:${CUDA_TAG}-devel-ubuntu24.04 AS builder

ARG LLAMA_REPO=https://github.com/ggml-org/llama.cpp.git
ARG LLAMA_COMMIT=1579b02545274244eb159d204218d8dfab37baf0
ARG LLAMA_CUDA_ARCH=121
# nvcc is memory-hungry. Keep the default modest while Basalt is resident;
# raise it only after stopping the active local engine.
ARG LLAMA_BUILD_JOBS=4

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential \
        ca-certificates \
        cmake \
        git \
    && rm -rf /var/lib/apt/lists/*

# Fetch exactly the pinned commit. GitHub accepts a fetch by SHA; the test
# makes a moved tag or a typo fail the build instead of silently building
# another revision.
RUN git init /src \
    && cd /src \
    && git remote add origin "${LLAMA_REPO}" \
    && git fetch --depth 1 origin "${LLAMA_COMMIT}" \
    && git checkout --detach FETCH_HEAD \
    && test "$(git rev-parse HEAD)" = "${LLAMA_COMMIT}"

WORKDIR /src

# One compute capability and one target keep the build reproducible and the
# image small. Static ggml/llama libraries avoid shipping a wall of .so files;
# only the CUDA runtime and OpenMP remain dynamic dependencies.
RUN cmake -S . -B build \
        -DCMAKE_BUILD_TYPE=Release \
        -DBUILD_SHARED_LIBS=OFF \
        -DGGML_NATIVE=OFF \
        -DGGML_CUDA=ON \
        -DCMAKE_CUDA_ARCHITECTURES="${LLAMA_CUDA_ARCH}" \
        -DLLAMA_CURL=OFF \
        -DLLAMA_BUILD_TESTS=OFF \
        -DLLAMA_BUILD_EXAMPLES=OFF \
        -DLLAMA_BUILD_TOOLS=ON \
        -DLLAMA_BUILD_SERVER=ON \
    && cmake --build build -j"${LLAMA_BUILD_JOBS:-$(nproc)}" --target llama-server

# ----------------------------------------------------------------- final stage
FROM nvidia/cuda:${CUDA_TAG}-runtime-ubuntu24.04 AS runtime

ARG LLAMA_COMMIT=1579b02545274244eb159d204218d8dfab37baf0

LABEL org.opencontainers.image.title="llama.cpp embedding server" \
      org.opencontainers.image.description="Qwen3-Embedding-4B server for Arm64 / sm_121" \
      org.opencontainers.image.source="https://github.com/ggml-org/llama.cpp" \
      org.opencontainers.image.revision="${LLAMA_COMMIT}" \
      org.opencontainers.image.licenses="MIT"

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/llama

COPY --from=builder /src/build/bin/llama-server /opt/llama/bin/llama-server
COPY docker/embed/entrypoint.sh /usr/local/bin/embed-entrypoint
RUN chmod 0755 /usr/local/bin/embed-entrypoint

ENV LD_LIBRARY_PATH=/usr/local/cuda/lib64

EXPOSE 8080
ENTRYPOINT ["/usr/local/bin/embed-entrypoint"]
