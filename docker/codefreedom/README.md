# CodeFreedom browser sidecars

Vendored source for the two optional browser MCP containers used by this
stack. This directory is a focused subset of the upstream CodeFreedom
repository; it is not the full CodeFreedom application.

## Provenance

- Upstream: <https://github.com/nilayparikh/codefreedom>
- Commit: `b67fadbb7198b9e361cc8f2875ac829dcbb884a9`
- Upstream images tested: `docker.io/nilayparikh/codefreedom:web-v1.0.0`,
  `docker.io/nilayparikh/codefreedom:chrome-v1.0.0`
- License: Apache-2.0 (see `LICENSE` and `NOTICE`)

## Local modifications

### `web/`

- Stripped the MCP server to a single tool, `web_fetch`.
- `web_fetch` always loads pages through Camoufox unless the caller passes an
  explicit `use_browser: false`.
- Removed search engines, parser registries, search cooldown, and periodic
  search-driven browser restarts.
- Pinned all Python packages in `requirements.txt` to the versions validated in
  the upstream `web-v1.0.0` image.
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
cd docker/codefreedom

docker build \
  -t spark-codefreedom-web:local \
  -f web/Dockerfile.Web .

docker build \
  -t spark-codefreedom-chrome:local \
  -f chrome/Dockerfile.Chrome .
```

The images can also be built through Compose:

```bash
docker compose --profile browser build codefreedom-web codefreedom-chrome
```

## Run through Compose

```bash
mkdir -p "$HOME/.codefreedom/spark-chrome"
docker compose --profile browser up -d codefreedom-web codefreedom-chrome
```

Endpoints:

- Web MCP: `http://127.0.0.1:8420/mcp`
- Chrome MCP: `http://127.0.0.1:9223/mcp`
- Chrome CDP: `http://127.0.0.1:9222`

Neither MCP endpoint has authentication. Keep both bound to loopback.

## License

The vendored source is Apache-2.0. `LICENSE` and `NOTICE` are copied into both
images under `/usr/share/doc/codefreedom/`.
