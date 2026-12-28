#!/usr/bin/env python3
"""Convert one document with Docling and store it directly in Cognee memory.

No Markdown or other intermediate file is written to the workspace. The
original bytes are read once, converted in memory through Docling Serve, and
the resulting Markdown is posted straight to Cognee's add + cognify API.

The stored text is prefixed with attribution:

    Agent: <role>
    Source: <original path or URL>
    Source-SHA256: <hash of the original bytes>

The dataset defaults to ``project-<project>`` (for example ``project-localme``).
MCP remains the normal path for short notes; use this helper for larger
documents that exceed MCP payload limits or for batch ingestion.

Examples:
    scripts/cognee/ingest.py ./report.pdf --project research --agent opencode/research
    scripts/cognee/ingest.py https://example.com/paper.pdf --project localme --agent opencode/explore
    COGNEE_URL=http://barsana/cognee DOCLING_URL=http://barsana/docling \\
        scripts/cognee/ingest.py file.docx --project alpha --agent opencode/build

Only the Python standard library is required.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import mimetypes
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_COGNEE_URL = os.environ.get("COGNEE_URL", "http://barsana/cognee")
DEFAULT_DOCLING_URL = os.environ.get("DOCLING_URL", "http://barsana/docling")
DEFAULT_API_KEY_FILE = Path.home() / ".config/opencode/secrets/cognee-memory-api-key"
MAX_BYTES_DEFAULT = 100 * 1024 * 1024
TERMINAL_DOCLING_STATUSES = {"success", "partial_success", "failure", "skipped"}
FAILED_RUN_STATUSES = {"PipelineRunErrored", "PipelineRunFailed", "FAILED", "ERRORED"}


class IngestError(RuntimeError):
    pass


def _log(message: str) -> None:
    print(f"ingest: {message}", file=sys.stderr, flush=True)


def _slug(value: str, *, what: str) -> str:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", value):
        raise IngestError(f"{what} must be lowercase letters, digits, and hyphens: {value!r}")
    return value


def _short_error(exc: urllib.error.HTTPError) -> str:
    try:
        body = exc.read().decode("utf-8", "replace")
    except Exception:
        body = ""
    detail = body.strip().replace("\n", " ")[:600]
    return f"HTTP {exc.code} {exc.reason}" + (f": {detail}" if detail else "")


def _request(
    method: str,
    url: str,
    *,
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float,
) -> tuple[int, bytes, dict[str, str]]:
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return response.status, response.read(), dict(response.headers.items())
    except urllib.error.HTTPError as exc:
        raise IngestError(f"{method} {url}: {_short_error(exc)}") from None
    except urllib.error.URLError as exc:
        raise IngestError(f"{method} {url}: {exc.reason}") from None
    except TimeoutError:
        raise IngestError(f"{method} {url}: timed out after {timeout}s") from None


def _json_request(
    method: str,
    url: str,
    *,
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float,
) -> Any:
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    merged = {"Accept": "application/json", **(headers or {})}
    if body is not None:
        merged["Content-Type"] = "application/json"
    _, raw, _ = _request(method, url, data=body, headers=merged, timeout=timeout)
    if not raw:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise IngestError(f"{method} {url}: invalid JSON response") from exc


def _multipart(
    fields: list[tuple[str, str]],
    files: list[tuple[str, str, str, bytes]],
) -> tuple[bytes, str]:
    boundary = f"----localme-{secrets.token_hex(12)}"
    chunks: list[bytes] = []
    for name, value in fields:
        chunks.extend(
            [
                f"--{boundary}\r\n".encode(),
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode(),
                value.encode("utf-8"),
                b"\r\n",
            ]
        )
    for name, filename, content_type, content in files:
        safe_name = filename.replace("\\", "_").replace('"', "_").replace("\r", "_").replace("\n", "_")
        chunks.extend(
            [
                f"--{boundary}\r\n".encode(),
                f'Content-Disposition: form-data; name="{name}"; filename="{safe_name}"\r\n'.encode(),
                f"Content-Type: {content_type}\r\n\r\n".encode(),
                content,
                b"\r\n",
            ]
        )
    chunks.append(f"--{boundary}--\r\n".encode())
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _read_limited(stream: Any, limit: int, what: str) -> bytes:
    data = stream.read(limit + 1)
    if len(data) > limit:
        raise IngestError(f"{what} exceeds the {limit}-byte limit; raise --max-bytes to allow it")
    return data


def load_source(source: str, max_bytes: int, timeout: float) -> tuple[bytes, str, str]:
    """Return (original bytes, source display string, filename hint)."""
    parsed = urllib.parse.urlparse(source)
    if parsed.scheme in {"http", "https"}:
        req = urllib.request.Request(source, headers={"User-Agent": "localme-cognee-ingest/1"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                declared = response.headers.get("Content-Length")
                if declared and declared.isdigit() and int(declared) > max_bytes:
                    raise IngestError(f"source exceeds the {max_bytes}-byte limit: {source}")
                content = _read_limited(response, max_bytes, source)
                content_type = response.headers.get_content_type()
                filename = Path(urllib.parse.unquote(parsed.path)).name or "download"
                if "." not in filename:
                    suffix = mimetypes.guess_extension(content_type or "") or ".bin"
                    filename += suffix
        except IngestError:
            raise
        except urllib.error.HTTPError as exc:
            raise IngestError(f"GET {source}: {_short_error(exc)}") from None
        except (urllib.error.URLError, TimeoutError) as exc:
            raise IngestError(f"GET {source}: {exc}") from None
        return content, source, filename

    if parsed.scheme:
        raise IngestError(f"unsupported source scheme {parsed.scheme!r}; use a local path or http(s) URL")

    path = Path(source).expanduser().resolve()
    if not path.is_file():
        raise IngestError(f"source file not found: {path}")
    size = path.stat().st_size
    if size > max_bytes:
        raise IngestError(f"source exceeds the {max_bytes}-byte limit: {path}")
    return path.read_bytes(), str(path), path.name


def convert_with_docling(
    docling_url: str,
    content: bytes,
    filename: str,
    *,
    api_key: str | None,
    timeout: float,
) -> str:
    """Convert bytes through Docling's asynchronous file endpoint and return Markdown."""
    base = docling_url.rstrip("/")
    headers = {"X-Api-Key": api_key} if api_key else {}
    content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    body, multipart_type = _multipart(
        [("to_formats", "md")],
        [("files", filename, content_type, content)],
    )
    headers["Content-Type"] = multipart_type
    _, raw, _ = _request(
        "POST", f"{base}/v1/convert/file/async", data=body, headers=headers, timeout=timeout
    )
    try:
        task = json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise IngestError("Docling returned an invalid task response") from exc
    task_id = task.get("task_id")
    if not task_id:
        raise IngestError(f"Docling did not return a task_id: {str(task)[:300]}")
    _log(f"Docling task {task_id} started for {filename}")

    deadline = time.monotonic() + timeout
    status = task.get("task_status")
    poll_url = f"{base}/v1/status/poll/{urllib.parse.quote(str(task_id))}?wait=5"
    while status not in TERMINAL_DOCLING_STATUSES:
        if time.monotonic() >= deadline:
            raise IngestError(f"Docling task {task_id} did not finish within {timeout}s")
        task = _json_request("GET", poll_url, headers=headers, timeout=min(60.0, timeout))
        status = (task or {}).get("task_status")
        if status in {"pending", "started"}:
            time.sleep(1)

    if status not in {"success", "partial_success"}:
        detail = (task or {}).get("error_message") or (task or {}).get("failure") or status
        raise IngestError(f"Docling task {task_id} failed ({status}): {str(detail)[:500]}")

    result = _json_request(
        "GET",
        f"{base}/v1/result/{urllib.parse.quote(str(task_id))}",
        headers=headers,
        timeout=min(120.0, timeout),
    )
    document = (result or {}).get("document") or {}
    markdown = document.get("md_content")
    if not isinstance(markdown, str) or not markdown.strip():
        status_result = (result or {}).get("status", "unknown")
        raise IngestError(f"Docling task {task_id} returned no Markdown (status={status_result})")
    _log(f"Docling task {task_id} finished: {len(markdown)} Markdown characters")
    return markdown


def build_attributed_content(agent: str, source: str, sha256: str, markdown: str) -> str:
    header = (
        f"Agent: {agent.strip()}\n"
        f"Source: {source.strip()}\n"
        f"Source-SHA256: {sha256}\n"
    )
    return header + "\n" + markdown.lstrip("\ufeff").strip() + "\n"


def store_in_cognee(
    cognee_url: str,
    api_key: str,
    *,
    dataset: str,
    project: str,
    agent: str,
    filename: str,
    content: str,
    timeout: float,
) -> dict[str, Any]:
    """POST add (multipart) then cognify (synchronous) and return a small summary."""
    base = cognee_url.rstrip("/")
    headers = {"X-Api-Key": api_key, "Accept": "application/json"}
    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(filename).stem).strip("-")[:80] or "document"
    body, multipart_type = _multipart(
        [
            ("datasetName", dataset),
            ("node_set", f"project-{project}"),
            ("node_set", "kind-document"),
            ("node_set", "source-docling"),
        ],
        [("data", f"{safe_stem}.md", "text/markdown", content.encode("utf-8"))],
    )
    add_headers = {**headers, "Content-Type": multipart_type}
    _, raw, _ = _request("POST", f"{base}/api/v1/add", data=body, headers=add_headers, timeout=timeout)
    try:
        added = json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise IngestError("Cognee add returned an invalid JSON response") from exc
    add_status = str(added.get("status", ""))
    if add_status in FAILED_RUN_STATUSES or str(add_status).lower().endswith("errored"):
        raise IngestError(f"Cognee add failed: {json.dumps(added)[:600]}")
    data_ids = added.get("data_ids") or []
    dataset_id = added.get("dataset_id")
    _log(f"Cognee add completed for dataset '{dataset}' (data_id={data_ids[0] if data_ids else 'unknown'})")

    _log(f"Cognee cognify started for dataset '{dataset}'")
    cognified = _json_request(
        "POST",
        f"{base}/api/v1/cognify",
        payload={"datasets": [dataset]},
        headers=headers,
        timeout=timeout,
    )
    runs: list[dict[str, Any]] = []
    if isinstance(cognified, dict):
        for value in cognified.values():
            if isinstance(value, dict):
                runs.append(value)
            elif isinstance(value, list):
                runs.extend(item for item in value if isinstance(item, dict))
    if not runs:
        raise IngestError(f"Cognee cognify returned no run status: {str(cognified)[:300]}")
    for run in runs:
        run_status = str(run.get("status", ""))
        if run_status in FAILED_RUN_STATUSES or run_status.lower().endswith("errored"):
            raise IngestError(
                f"Cognee cognify failed for dataset '{dataset}': {json.dumps(run)[:700]}"
            )
    run_ids = sorted({str(run.get("pipeline_run_id")) for run in runs if run.get("pipeline_run_id")})
    _log(f"Cognee cognify completed for dataset '{dataset}'")
    return {
        "status": "completed",
        "dataset": dataset,
        "dataset_id": str(dataset_id) if dataset_id else None,
        "data_ids": data_ids,
        "cognify_pipeline_run_ids": run_ids,
        "cognify_statuses": sorted({str(run.get("status", "")) for run in runs}),
    }


def _api_key(args: argparse.Namespace) -> str:
    if args.api_key:
        return args.api_key.strip()
    env_key = os.environ.get("COGNEE_API_KEY", "").strip()
    if env_key:
        return env_key
    path = Path(args.api_key_file).expanduser()
    try:
        key = path.read_text().strip()
    except OSError as exc:
        raise IngestError(f"cannot read Cognee API key file {path}: {exc.strerror}") from None
    if not key:
        raise IngestError(f"Cognee API key file is empty: {path}")
    return key


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Convert a document with Docling and store it directly in Cognee (no workspace files)."
    )
    parser.add_argument("source", help="local file path or http(s) URL of the original document")
    parser.add_argument("--project", required=True, help="project scope, e.g. localme; dataset defaults to project-<project>")
    parser.add_argument("--agent", required=True, help="agent role recorded in the Agent: attribution line")
    parser.add_argument("--dataset", help="Cognee dataset name (default: project-<project>)")
    parser.add_argument("--cognee-url", default=DEFAULT_COGNEE_URL, help=f"Cognee API base (default: {DEFAULT_COGNEE_URL})")
    parser.add_argument("--docling-url", default=DEFAULT_DOCLING_URL, help=f"Docling base URL (default: {DEFAULT_DOCLING_URL})")
    parser.add_argument("--api-key", help="Cognee API key (default: COGNEE_API_KEY or --api-key-file)")
    parser.add_argument("--api-key-file", default=str(DEFAULT_API_KEY_FILE), help="file holding the Cognee API key")
    parser.add_argument("--docling-api-key", default=os.environ.get("DOCLING_API_KEY", ""), help="Docling X-Api-Key (default: DOCLING_API_KEY)")
    parser.add_argument("--timeout", type=float, default=1800.0, help="overall conversion and cognify timeout in seconds (default: 1800)")
    parser.add_argument("--max-bytes", type=int, default=MAX_BYTES_DEFAULT, help="maximum source size in bytes (default: 100 MiB)")
    parser.add_argument("--dry-run", action="store_true", help="convert and print the attribution header and Markdown length without storing")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    project = _slug(args.project, what="--project")
    dataset = args.dataset or f"project-{project}"
    if not dataset.strip():
        raise IngestError("--dataset must not be empty")
    if not args.agent.strip():
        raise IngestError("--agent must not be empty")
    if args.timeout <= 0:
        raise IngestError("--timeout must be positive")

    _log(f"reading {args.source}")
    original, source_display, filename = load_source(args.source, args.max_bytes, args.timeout)
    digest = hashlib.sha256(original).hexdigest()
    _log(f"original: {len(original)} bytes, sha256={digest}")

    markdown = convert_with_docling(
        args.docling_url,
        original,
        filename,
        api_key=args.docling_api_key or None,
        timeout=args.timeout,
    )
    content = build_attributed_content(args.agent, source_display, digest, markdown)
    summary: dict[str, Any] = {
        "source": source_display,
        "source_sha256": digest,
        "agent": args.agent.strip(),
        "project": project,
        "dataset": dataset,
        "original_bytes": len(original),
        "markdown_chars": len(markdown),
        "attributed_chars": len(content),
    }
    if args.dry_run:
        summary["status"] = "dry-run"
        print(json.dumps(summary, indent=2))
        return 0

    key = _api_key(args)
    summary.update(
        store_in_cognee(
            args.cognee_url,
            key,
            dataset=dataset,
            project=project,
            agent=args.agent.strip(),
            filename=filename,
            content=content,
            timeout=args.timeout,
        )
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except IngestError as exc:
        print(f"ingest: error: {exc}", file=sys.stderr)
        raise SystemExit(1)
    except KeyboardInterrupt:
        print("ingest: interrupted", file=sys.stderr)
        raise SystemExit(130)
