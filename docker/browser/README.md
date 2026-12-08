# Browser MCP sidecars

Source for the two optional browser MCP containers used by this stack.

The images are built locally from this directory and are not pulled from a
registry. License: Apache-2.0 (see `LICENSE` and `NOTICE`).

## Local modifications

### `web/`

- Stripped the MCP server to a single tool, `web_fetch`.
- `web_fetch` always loads pages through Camoufox unless the caller passes an
  explicit `use_browser: false`.
- Removed search engines, parser registries, search cooldown, and periodic
  search-driven browser restarts.
- Pinned all Python packages in `requirements.txt` to validated versions.
- Added `policies.default.json` as a fallback for Camoufox builds that no longer
  ship `distribution/policies.json`; the extension installer merges the
  extension settings into it.
- Clear a stale Xvfb lock and socket on startup so container restarts recover
  instead of crash-looping on `:99`.
- Removed the unused VNC port from the image documentation.

### `chrome/`

- Pinned `chrome-devtools-mcp@1.1.1` and `mcp-proxy@6.5.1`.
- The entrypoint launches the image-installed `chrome-devtools-mcp` binary
  instead of downloading it through `npx` at container start.
- Documented the actual port mapping: host CDP `9222` -> container socat
  `9220`; MCP `9223` -> `9223`.

## Build

Both images use this directory as the Docker build context so `LICENSE` and
`NOTICE` can be copied into the images.

```bash
cd docker/browser

docker build \
  -t spark-web-fetch:local \
  -f web/Dockerfile .

docker build \
  -t spark-chrome-devtools:local \
  -f chrome/Dockerfile .
```

The images can also be built through Compose:

```bash
docker compose --profile browser build web-fetch chrome-devtools
```

Both services set `pull_policy: never`. A first `up` builds the missing local
image from this directory; Compose never pulls these tags from a registry.

## Run through Compose

```bash
mkdir -p "$HOME/.local/share/spark-chrome"
docker compose --profile browser up -d web-fetch chrome-devtools
```

Endpoints:

- Web MCP: `http://127.0.0.1:8420/mcp`
- Chrome MCP: `http://127.0.0.1:9223/mcp`
- Chrome CDP: `http://127.0.0.1:9222`

Neither MCP endpoint has authentication. Keep both bound to loopback.

## License

The vendored source is Apache-2.0. `LICENSE` and `NOTICE` are copied into both
images under `/usr/share/doc/browser/`.
