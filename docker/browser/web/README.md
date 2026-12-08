# web-fetch image

Camoufox (Firefox fork) container with an MCP server for stealth page fetching.

## Overview

Runs Camoufox inside a Docker container with an MCP (Model Context Protocol)
server on port `8420`.

- **Camoufox** — Firefox fork without Chrome DevTools Protocol, avoiding
  detection
- **Xvfb at 1920x1080x24** — headed mode with a real display buffer
- **PyAutoGUI** — OS-level input emulation for interactive workflows
- **browserforge** — generates consistent browser profiles
- **MCP Streamable HTTP server** on port `8420`
- **One tool: `web_fetch`** — browser by default, plain HTTP on request
- **Persistent profile** in `/userdata` for session continuity
- **MCP-only mode** — no VNC viewer or other HTTP endpoints exposed

Web search, search engines, parser registries, and search cooldowns are
intentionally removed from this variant.

## Files

| File | Description |
| --- | --- |
| `Dockerfile` | Multi-arch Dockerfile (amd64 + arm64) |
| `entrypoint.sh` | Starts Xvfb, Openbox, and the Python MCP server; supports `--script` mode |
| `requirements.txt` | Pinned Python dependencies |
| `app/` | Python application (browser, MCP server, extensions) |

## Build

From `docker/browser`:

```bash
docker build \
  -t spark-web-fetch:local \
  -f web/Dockerfile .
```

## Run

```bash
docker run -d --name web-fetch \
  -p 127.0.0.1:8420:8420 \
  -v web_fetch_data:/userdata \
  spark-web-fetch:local
```

## MCP server

The MCP server exposes one tool over Streamable HTTP at `/mcp`:

- **`web_fetch`** — fetch a page and return its text content.

Parameters:

| Parameter | Default | Description |
| --- | --- | --- |
| `url` | required | HTTP(S) URL to fetch |
| `timeout` | `15.0` | Per-attempt timeout in seconds |
| `use_browser` | `true` | Load through Camoufox. Set `false` to force a plain HTTP fetch. |

Browser mode executes JavaScript, handles anti-bot pages, and releases the page
back to `about:blank` after the fetch to keep memory pressure low. HTTP mode is
faster but does not execute JavaScript and may be blocked.

## Environment variables

| Variable | Default | Description |
| --- | --- | --- |
| `PUID` | `1000` | Target UID for privilege dropping |
| `PGID` | `$PUID` | Target GID for privilege dropping |
| `XVFB_RESOLUTION` | `1920x1080` | Xvfb display resolution |
| `XVFB_DEPTH` | `24` | Color depth |
| `DISPLAY` | `:99` | X11 display |

## Script mode

Pass `--script` with YAML on stdin for one-shot automated tasks (returns JSON
on stdout, exits):

```bash
docker run --rm spark-web-fetch:local --script < task.yaml
```

## Images

Build the image locally from this directory. The Compose service uses
`pull_policy: never` and the local `spark-web-fetch:local` tag.
