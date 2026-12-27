# syntax=docker/dockerfile:1
#
# Basalt v0.10.0 for the DGX Spark GB10 (Arm64, compute capability 12.1).
#
# Upstream publishes a prebuilt arm64 archive for sm_121, but no container
# image. This image wraps that release archive without compiling Basalt:
#   - nvidia/cuda:13.0.2-runtime-ubuntu24.04 supplies cuBLAS 13 and glibc 2.38
#   - the archive is pinned by SHA-256 and extracted under /opt/basalt
#   - uv 0.12.19 builds the server's Python environment from uv.lock
#
# The runtime image omits FFmpeg: Mistral 5 Nano supports images only, not
# video. Build from the repository root:
#   docker compose build basalt

ARG CUDA_TAG=13.0.2
ARG BASALT_VERSION=0.10.0
ARG BASALT_COMMIT=a4cfc94f798402d9895a55a68fdd3fafcc6ec429
ARG BASALT_ARCHIVE_SHA256=990e5b1fca0d971cc3c59ab9aca50104a191e9641bcc100cc43fb10123e541f7
ARG UV_VERSION=0.12.19
ARG UV_SHA256=0804e9b164c64b6914182d5920c08551958a095986f10a3731056df701126436

# ------------------------------------------------------------------ build stage
FROM nvidia/cuda:${CUDA_TAG}-runtime-ubuntu24.04 AS builder

ARG BASALT_VERSION
ARG BASALT_ARCHIVE_SHA256
ARG UV_VERSION
ARG UV_SHA256

# ADD --checksum verifies the pinned artifacts before extraction. BuildKit is
# required by the syntax line above; the surrounding RUN checks re-verify the
# bytes in case a builder frontend ignores the flag.
ADD --checksum=sha256:${BASALT_ARCHIVE_SHA256} \
    https://github.com/jesdga95/basalt/releases/download/v${BASALT_VERSION}/basalt-v${BASALT_VERSION}-linux-arm64.tar.gz \
    /tmp/basalt.tar.gz
ADD --checksum=sha256:${UV_SHA256} \
    https://github.com/astral-sh/uv/releases/download/${UV_VERSION}/uv-aarch64-unknown-linux-gnu.tar.gz \
    /tmp/uv.tar.gz

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        python3 \
    && rm -rf /var/lib/apt/lists/*

RUN set -e \
    && printf '%s  /tmp/basalt.tar.gz\n' "${BASALT_ARCHIVE_SHA256}" | sha256sum --check --status \
    && printf '%s  /tmp/uv.tar.gz\n' "${UV_SHA256}" | sha256sum --check --status \
    && mkdir -p /opt/basalt \
    && tar -xzf /tmp/basalt.tar.gz -C /opt/basalt --strip-components=1 \
    && tar -xzf /tmp/uv.tar.gz -C /tmp \
    && install -m 0755 /tmp/uv-aarch64-unknown-linux-gnu/uv /usr/local/bin/uv \
    && rm -rf /tmp/basalt.tar.gz /tmp/uv.tar.gz /tmp/uv-aarch64-unknown-linux-gnu

WORKDIR /opt/basalt

# Build the venv at its final absolute path so console-script shebangs stay
# valid after the runtime copy. Ubuntu 24.04's system Python 3.12 satisfies the
# archive's >=3.12,<3.15 requirement; uv must not download another Python.
RUN UV_PYTHON=/usr/bin/python3 \
    UV_PYTHON_PREFERENCE=only-system \
    UV_PYTHON_DOWNLOADS=never \
    uv sync --locked --inexact --project /opt/basalt

# The runtime tree is root-owned while /data is the only writable mount. Keep
# the bytecode precompiled so the image can also run with a read-only root.
RUN python3 -m compileall -q -j 0 --invalidation-mode unchecked-hash \
        /opt/basalt/serve /opt/basalt/tools /opt/basalt/.venv/lib

# ----------------------------------------------------------------- final stage
FROM nvidia/cuda:${CUDA_TAG}-runtime-ubuntu24.04 AS runtime

ARG BASALT_VERSION
ARG BASALT_COMMIT

LABEL org.opencontainers.image.title="Basalt v${BASALT_VERSION} DGX Spark GB10" \
      org.opencontainers.image.description="Basalt v${BASALT_VERSION} release-archive runtime for Arm64 / sm_121 (Mistral 5 Nano and other packs)" \
      org.opencontainers.image.source="https://github.com/jesdga95/basalt" \
      org.opencontainers.image.url="https://github.com/jesdga95/basalt/releases/tag/v${BASALT_VERSION}" \
      org.opencontainers.image.version="${BASALT_VERSION}" \
      org.opencontainers.image.revision="${BASALT_COMMIT}" \
      org.opencontainers.image.licenses="MIT"

# The CUDA runtime base already carries cuBLAS 13, the only CUDA library the
# archive loads dynamically. python3 matches the path the venv was built
# against. FFmpeg is intentionally absent: Mistral 5 Nano is image-only.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        python3 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/basalt

COPY --from=builder /opt/basalt /opt/basalt

COPY docker/basalt/entrypoint.sh /usr/local/bin/basalt-entrypoint
RUN chmod 0755 /usr/local/bin/basalt-entrypoint

# The ubuntu base image's uid 1000 gives way to basalt, which owns /data and
# nothing else. The install tree stays root-owned and read-only.
RUN if getent passwd ubuntu >/dev/null; then userdel ubuntu && rm -rf /home/ubuntu; fi \
    && if getent group ubuntu >/dev/null; then groupdel ubuntu; fi \
    && groupadd --gid 1000 basalt \
    && useradd --uid 1000 --gid basalt --home-dir /data --no-create-home --shell /usr/sbin/nologin basalt \
    && mkdir -p /data /models \
    && chown basalt:basalt /data

# HOME is on the /data volume: the engine writes its log and any future
# conversation cache below ~/.cache/basalt. The model pack is read-only under
# /models. The server picks /opt/basalt/.venv/bin/python automatically.
# Leave the base image's LD_LIBRARY_PATH intact: it includes both
# /usr/local/nvidia/lib* (driver libraries mounted by the container runtime)
# and /usr/local/cuda/lib64 (cuBLAS 13).
ENV HOME=/data \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/basalt/bin:${PATH}

USER 1000:1000

EXPOSE 8080
ENTRYPOINT ["/usr/local/bin/basalt-entrypoint"]
