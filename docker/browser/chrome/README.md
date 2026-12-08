# chrome-devtools image

Headless Google Chrome container for browser automation via the Chrome
DevTools Protocol (CDP), with a self-contained MCP endpoint.

## Overview

Runs plain headless Chrome in a minimal Ubuntu 24.04 container:

- **Headless mode** (`--headless=new`) — no Xvfb, no display server, no fonts
- **Architecture-aware** — Google Chrome Stable on amd64; Chromium snapshots
  from the Playwright CDN on arm64
- **`dumb-init` as PID 1** — clean signal handling
- **Healthcheck** — verifies the CDP `/json/version` endpoint
- **Minimal attack surface** — no DBus, no PulseAudio, no X11, no sudo
- **stderr filtering** — drops harmless warnings so logs stay clean
- **Stale lock cleanup** — removes `SingletonLock`/`SingletonCookie`/
  `SingletonSocket` from previous container runs

For stealth / anti-bot / headed browsing, use the
[web-fetch sidecar](../web/README.md) instead.

## Files

| File | Description |
| --- | --- |
| `Dockerfile` | Multi-arch Dockerfile (amd64 + arm64) |
| `entrypoint.sh` | Supervises Chrome, `mcp-proxy`, and the socat CDP forwarder |
| `README.md` | This document |

## Build

From `docker/browser`:

```bash
docker build --build-arg IMAGE_VERSION=1.0.0 \
  -t spark-chrome-devtools:local \
  -f chrome/Dockerfile .
```

`chrome-devtools-mcp@1.1.1` and `mcp-proxy@6.5.1` are installed at build time.
The entrypoint launches the installed `chrome-devtools-mcp` binary directly; it
does not run `npx` or download packages at container start.

## Run

```bash
docker run -d --name chrome-devtools \
  -p 127.0.0.1:9222:9220 \
  -p 127.0.0.1:9223:9223 \
  --shm-size=512m \
  -v "$HOME/.local/share/spark-chrome:/data/chrome" \
  spark-chrome-devtools:local
```

Port mapping:

| Host | Container | Purpose |
| --- | --- | --- |
| `9222` | `9220` | CDP through the socat forwarder |
| `9223` | `9223` | MCP Streamable HTTP at `/mcp` |

## Profile ownership

Chrome runs as UID `1000` (`browser`). The host profile directory must be
writable by UID 1000, or Chrome exits with:

```text
Failed to create a ProcessSingleton
```

Create and check it before first start:

```bash
mkdir -p "$HOME/.local/share/spark-chrome"
stat -c '%u:%g' "$HOME/.local/share/spark-chrome"
```

If the host user is not UID 1000, adjust ownership explicitly.

## Connecting from an agent

- MCP through Caddy: `http://<host>/chrome-devtools/mcp`
- MCP standalone: `http://127.0.0.1:9223/mcp`
- CDP: `http://127.0.0.1:9222` (loopback only)
- DevTools: `devtools://devtools/bundled/inspector.html?ws=127.0.0.1:9222`

## Environment variables

| Variable | Default | Description |
| --- | --- | --- |
| `CHROME_DEBUG_PORT` | `9222` | Chrome's internal CDP port |
| `CDP_PROXY_PORT` | `9220` | socat forwarder port published as host `9222` |
| `MCP_PORT` | `9223` | MCP HTTP port |
| `MCP_PATH` | `/mcp` | MCP HTTP path |
| `CHROME_DATA_DIR` | `/data/chrome` | Persistent profile directory |

## Data persistence

Browser profile data (cookies, localStorage, extensions) persists in the
mounted `CHROME_DATA_DIR` volume across container restarts.
