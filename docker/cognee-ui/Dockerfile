# syntax=docker/dockerfile:1
# Official Cognee UI 1.6.19 rebuilt with basePath=/cognee/ui so the Next.js
# app, its /_next/static assets, and its router links work under Caddy's
# canonical /cognee/ui/ path. The published cognee/cognee-ui image bakes a
# root basePath, so it cannot be mounted on a subpath without a rebuild.
# Source archive and Node base image are pinned by SHA-256.

ARG NODE_IMAGE=node:22-alpine@sha256:fe4f6d74e20370acb04ad889077d14d0f64a9c8ea6a42bc60cddf1e844699914
ARG COGNEE_VERSION=1.6.19
ARG COGNEE_ARCHIVE_SHA256=df7f745444bd07b79e4f735e6a10713e91c6537d41e8e673b2b08b386b1d24c0
ARG UI_BASE_PATH=/cognee/ui

FROM ${NODE_IMAGE} AS source
ARG COGNEE_VERSION
ARG COGNEE_ARCHIVE_SHA256
RUN apk add --no-cache libc6-compat curl
WORKDIR /src
RUN curl -fsSL "https://github.com/topoteretes/cognee/archive/refs/tags/v${COGNEE_VERSION}.tar.gz" -o cognee.tar.gz \
 && echo "${COGNEE_ARCHIVE_SHA256}  cognee.tar.gz" | sha256sum -c - \
 && tar xzf cognee.tar.gz \
 && rm cognee.tar.gz \
 && mv "cognee-${COGNEE_VERSION}/cognee-frontend" /app
WORKDIR /app

FROM ${NODE_IMAGE} AS deps
RUN apk add --no-cache libc6-compat
WORKDIR /app
COPY --from=source /app/package.json /app/package-lock.json ./
RUN npm ci

FROM ${NODE_IMAGE} AS builder
ARG UI_BASE_PATH
RUN apk add --no-cache libc6-compat
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY --from=source /app ./
COPY docker/cognee-ui/patch-base-path.js /tmp/patch-base-path.js
RUN node /tmp/patch-base-path.js
ENV NEXT_PUBLIC_IS_CLOUD_ENVIRONMENT=false
ENV NEXT_TELEMETRY_DISABLED=1
RUN npm run build

FROM ${NODE_IMAGE} AS runner
WORKDIR /app

ENV NODE_ENV=production
ENV NEXT_TELEMETRY_DISABLED=1
ENV PORT=3000
ENV HOSTNAME=0.0.0.0
# Empty means "ask the browser". Compose sets the canonical Caddy base URL,
# which the browser uses directly (never the internal service name).
ENV COGNEE_BACKEND_URL=""

RUN addgroup -g 1001 -S nodejs \
 && adduser -u 1001 -S nextjs -G nodejs \
 && mkdir .next \
 && chown nextjs:nodejs .next

COPY --from=source /app/public ./public
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static
COPY --chmod=755 --from=source /app/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

USER nextjs
EXPOSE 3000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD node -e "fetch('http://127.0.0.1:'+(process.env.PORT||3000)+'/cognee/ui/api/runtime-config').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"

ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["node", "server.js"]
