"""MCP server for CodeFreedom Camoufox — lightweight web_fetch.

One MCP tool:
  • web_fetch(url) — page fetch through Camoufox by default

web_fetch uses the Camoufox browser by default so JavaScript-rendered pages and
anti-bot sites load normally. Pass use_browser=False for a fast plain-HTTP
fetch when the caller explicitly wants it.
"""

# pylint: disable=broad-exception-caught

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any, Callable, Coroutine
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from fastmcp import FastMCP
from logger import get_logger

log = get_logger(__name__)

_INSTRUCTIONS = (
    "CodeFreedom Camoufox — stealth browser for page fetches. "
    "ONE TOOL: web_fetch(url) — loads pages through Camoufox by default. "
    "Pass use_browser=False only when a fast plain-HTTP fetch is wanted. "
    "Passes Cloudflare, CreepJS, BrowserScan, Pixelscan via Camoufox."
)

mcp = FastMCP("codefreedom-camoufox", instructions=_INSTRUCTIONS)

_dispatch: Callable[[dict], Coroutine[Any, Any, dict]] | None = None
_lock: asyncio.Lock | None = None


def set_dispatcher(
    fn: Callable[[dict], Coroutine[Any, Any, dict]], lock: asyncio.Lock | None = None
) -> None:
    global _dispatch, _lock
    _dispatch = fn
    _lock = lock


async def _call(action: str, **params: Any) -> dict:
    if not _dispatch:
        return {"success": False, "error": "Browser not ready"}
    filtered = {k: v for k, v in params.items() if v is not None}
    cmd: dict[str, Any] = {"action": action}
    cmd.update(filtered)
    if _lock:
        async with _lock:
            return await _dispatch(cmd)
    return await _dispatch(cmd)


def _text_result(result: dict) -> str:
    return json.dumps({k: v for k, v in result.items() if k != "_binary"}, default=str)


# =============================================================================
# MCP Tools — web_fetch (lightweight, no cooldown)
# =============================================================================


# Status codes that mean "the site rejected our plain request — use the browser"
_BLOCK_STATUS_CODES = {403, 429, 503}

# Status codes that mean "fetch failed at the transport level" — also browser
_TRANSPORT_FAILURE_STATUSES = {0}

_DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Gecko/20100101 Firefox/130.0"
)

# Tags we keep when extracting clean visible text from a page
_DROP_TAGS = {"script", "style", "noscript", "iframe", "svg", "canvas", "video"}


def _is_probably_blocked(html: str, status: int) -> bool:
    """Heuristic check for anti-bot challenges in plain HTTP responses.

    Returns True if the response looks like a Cloudflare / Akamai / DataDome
    challenge page (empty body, "checking your browser", etc.) — even when the
    HTTP status code is 200.
    """
    if status in _BLOCK_STATUS_CODES:
        return True
    if not html:
        return True
    head = html[:4096].lower()
    markers = (
        "checking your browser before accessing",
        "attention required! | cloudflare",
        "please complete the security check",
        "access denied",
        "verify you are human",
    )
    return any(m in head for m in markers)


def _extract_text_from_html(html: str, max_chars: int = 50000) -> str:
    """Strip scripts/styles and return clean visible text from HTML.

    Lightweight — no browser, no JS. Just BeautifulSoup get_text + collapse
    whitespace. Returns up to max_chars characters.
    """
    soup = BeautifulSoup(html, "html.parser")
    for tag in _DROP_TAGS:
        for el in soup.find_all(tag):
            el.decompose()
    text = soup.get_text(separator="\n", strip=True)
    # Collapse runs of 3+ blank lines into a single blank line
    text = re.sub(r"\n{3,}", "\n\n", text)
    if len(text) > max_chars:
        text = text[:max_chars]
    return text


def _extract_title(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    if soup.title and soup.title.string:
        return soup.title.string.strip()
    return ""


async def _http_fetch(url: str, timeout: float) -> dict | None:
    """Plain HTTP fetch via requests. Returns a dict or None on transport failure.

    The caller decides whether the response was actually usable (e.g. looks like
    an anti-bot challenge), and reports an error asking for browser mode rather
    than silently switching methods.
    """
    try:
        resp = await asyncio.to_thread(
            requests.get,
            url,
            headers={"User-Agent": _DEFAULT_USER_AGENT, "Accept": "*/*"},
            timeout=timeout,
            allow_redirects=True,
        )
    except requests.RequestException as exc:
        log.warning("HTTP fetch failed for %s: %s", url, exc)
        return None

    return {
        "url": resp.url,
        "status": resp.status_code,
        "html": resp.text,
    }


async def _browser_fetch(url: str, timeout: float) -> dict:
    """Browser-based fetch via the existing dispatcher.

    This is the default web_fetch path. Uses the same persistent browser
    context (no extra launches) but throws away the page state after the
    fetch to keep memory pressure low.
    """
    steps: list[dict] = [
        {"action": "goto", "url": url, "wait_until": "domcontentloaded"},
        {"action": "wait_for_network_idle", "timeout": int(timeout * 1000)},
        {"action": "get_text", "output_id": "text"},
        {"action": "get_html", "output_id": "html"},
        {"action": "eval", "expression": "document.title", "output_id": "title"},
    ]

    resp = await _call("run_script", steps=steps, name="web_fetch_browser")
    if not resp.get("success"):
        return {
            "url": url,
            "method": "browser",
            "error": resp.get("error", "browser fetch failed"),
        }

    outputs = resp.get("data", {}).get("outputs", {})
    text = outputs.get("text", {}).get("text", "")
    html = outputs.get("html", {}).get("html", "")
    title = outputs.get("title", {}).get("result", "")

    # Free the page memory — go to about:blank so Camoufox releases rendered state
    try:
        await _call(
            "run_script",
            steps=[{"action": "goto", "url": "about:blank", "wait_until": "load"}],
            name="web_fetch_cleanup",
        )
    except Exception:
        pass

    return {
        "url": url,
        "method": "browser",
        "title": title,
        "text": text[:50000],
        "text_truncated": len(text) > 50000,
        "html_length": len(html),
    }


@mcp.tool
async def web_fetch(
    url: str,
    timeout: float = 15.0,
    use_browser: bool = True,
) -> str:
    """Fetch a web page and return its text content.

    Loads the page through Camoufox by default, including JavaScript-rendered
    content and anti-bot pages. The browser page is released back to
    about:blank after the fetch to keep memory usage low.

    Set use_browser=False only when you explicitly want a fast plain-HTTP
    fetch. HTTP mode does not execute JavaScript and may be blocked.

    Args:
        url: The URL to fetch
        timeout: Per-attempt timeout in seconds (default 15)
        use_browser: Browser mode unless explicitly False (plain HTTP).
    """
    if not url or not urlparse(url).scheme.startswith("http"):
        return json.dumps({"url": url, "error": "Invalid URL — must be http(s)"})

    log.info("web_fetch: %s (timeout=%.0fs, use_browser=%s)", url, timeout, use_browser)

    # Browser is the default for every value except an explicit false, so a
    # missing or null argument can never silently downgrade to plain HTTP.
    if use_browser is not False:
        result = await _browser_fetch(url, timeout)
        return json.dumps(result, default=str)

    # Explicit opt-in only: plain HTTP, no JavaScript, no browser.
    http_resp = await _http_fetch(url, timeout)
    if http_resp is None:
        return json.dumps(
            {
                "url": url,
                "method": "http",
                "error": "HTTP fetch failed; retry with use_browser=True",
            }
        )

    if _is_probably_blocked(http_resp["html"], http_resp["status"]):
        return json.dumps(
            {
                "url": url,
                "method": "http",
                "status": http_resp["status"],
                "error": "HTTP fetch blocked or empty; retry with use_browser=True",
            }
        )

    html = http_resp["html"]
    text = _extract_text_from_html(html)
    return json.dumps(
        {
            "url": http_resp["url"],
            "method": "http",
            "status": http_resp["status"],
            "title": _extract_title(html),
            "text": text,
            "text_truncated": len(text) >= 50000,
        },
        default=str,
    )
