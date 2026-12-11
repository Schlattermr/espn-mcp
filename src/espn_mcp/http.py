"""The one place this server talks to the network.

Hard rules, enforced here rather than trusted to callers:

* GET only. Nothing in this package can modify anything on ESPN.
* https only, to an exact-hostname allowlist (no wildcards, no user-supplied hosts or
  URLs, no userinfo). Tool arguments only ever become validated path/query *values*.
* Cookies are attached only to the fantasy hosts, never to the public hosts, and cookies that
  ESPN sets in responses are never stored or replayed.
* Redirects are never followed (a redirect could carry cookies to another host).
* Responses are streamed with a hard size cap and a timeout.
* Public (credential-free) responses are cached briefly and all requests are
  rate-limited, so a chatty model can't hammer ESPN.
"""

from __future__ import annotations

import json
import threading
from http.cookiejar import CookieJar, DefaultCookiePolicy
import time
from collections import OrderedDict
from typing import Any
from urllib.parse import urlsplit

import httpx

PUBLIC_HOSTS = frozenset({"site.api.espn.com", "site.web.api.espn.com", "sports.core.api.espn.com"})
FANTASY_HOSTS = frozenset({"lm-api-reads.fantasy.espn.com"})
ALLOWED_HOSTS = PUBLIC_HOSTS | FANTASY_HOSTS

TIMEOUT_SECONDS = 15.0
MAX_RESPONSE_BYTES = 12 * 1024 * 1024
USER_AGENT = "espn-mcp (read-only MCP server)"

# Transient failures worth retrying (GET is idempotent). Total attempts = 1 + MAX_RETRIES.
RETRY_STATUSES = frozenset({429, 502, 503, 504})
MAX_RETRIES = 2
MAX_BACKOFF_SECONDS = 5.0
_sleep = time.sleep  # patched in tests


class HttpError(Exception):
    """Transport-level failure (blocked request, too large, unreachable)."""


class NotJsonError(HttpError):
    """The body wasn't JSON (for fantasy endpoints this usually means a login page)."""


class HttpStatusError(HttpError):
    def __init__(self, status: int, body: str):
        super().__init__(f"HTTP {status}")
        self.status = status
        self.body = body


class _RateLimiter:
    """Token bucket: ``rate`` requests/second with a burst allowance."""

    def __init__(self, rate: float = 5.0, burst: int = 10, max_wait: float = 5.0):
        self.rate, self.burst, self.max_wait = rate, burst, max_wait
        self._tokens = float(burst)
        self._stamp = time.monotonic()
        self._lock = threading.Lock()

    def acquire(self) -> None:
        with self._lock:
            now = time.monotonic()
            self._tokens = min(self.burst, self._tokens + (now - self._stamp) * self.rate)
            self._stamp = now
            if self._tokens >= 1:
                self._tokens -= 1
                return
            wait = (1 - self._tokens) / self.rate
            if wait > self.max_wait:
                raise HttpError("Too many requests to ESPN from this server; try again in a moment.")
            self._tokens = 0.0
            self._stamp = now + wait
        time.sleep(wait)


class _TtlCache:
    def __init__(self, max_items: int = 256):
        self.max_items = max_items
        self._data: OrderedDict[Any, tuple[float, Any]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: Any) -> Any | None:
        with self._lock:
            hit = self._data.get(key)
            if hit is None:
                return None
            if hit[0] < time.monotonic():
                del self._data[key]
                return None
            self._data.move_to_end(key)
            return hit[1]

    def put(self, key: Any, value: Any, ttl: float) -> None:
        with self._lock:
            self._data[key] = (time.monotonic() + ttl, value)
            self._data.move_to_end(key)
            while len(self._data) > self.max_items:
                self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


_limiter = _RateLimiter()
_cache = _TtlCache()

class _NoStorePolicy(DefaultCookiePolicy):
    """Refuse every Set-Cookie: the only cookies ever sent are the ones get_json attaches itself.

    httpx clients keep a cookie jar by default and replay stored cookies to any matching host, so a
    cookie set by the fantasy host for ``.espn.com`` would otherwise be sent to the public hosts.
    """

    def set_ok(self, cookie, request):  # type: ignore[no-untyped-def]
        return False


# One pooled client for the whole process: keep-alive connections are reused across requests.
# follow_redirects stays off (see module docstring); httpx.Client is safe to share between threads.
_http: httpx.Client | None = None
_http_lock = threading.Lock()


def _client() -> httpx.Client:
    global _http
    with _http_lock:
        if _http is None or _http.is_closed:
            _http = httpx.Client(
                follow_redirects=False,
                cookies=CookieJar(policy=_NoStorePolicy()),
                timeout=TIMEOUT_SECONDS,
                limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
            )
        return _http


def reset_for_tests() -> None:
    _cache.clear()
    global _limiter
    _limiter = _RateLimiter(rate=1000.0, burst=1000)


def check_url(url: str, *, with_cookies: bool) -> None:
    """Raise HttpError unless ``url`` is https to an allowed host (and cookies only go to fantasy hosts)."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme != "https" or host not in ALLOWED_HOSTS or parts.username or parts.password:
        raise HttpError("Blocked: this server only talks to ESPN's own https APIs.")
    if parts.port not in (None, 443):
        raise HttpError("Blocked: unexpected port.")
    if with_cookies and host not in FANTASY_HOSTS:
        raise HttpError("Blocked: credentials are only ever sent to ESPN's fantasy API.")


def get_json(
    url: str,
    params: list[tuple[str, str]] | None = None,
    headers: dict[str, str] | None = None,
    *,
    cookies: dict[str, str] | None = None,
    cache_ttl: float = 0.0,
) -> Any:
    """GET ``url`` and return parsed JSON.

    Authenticated requests (``cookies`` given) are never cached. Non-2xx responses raise
    :class:`HttpStatusError`; a body that isn't JSON raises :class:`HttpError`.
    """
    check_url(url, with_cookies=bool(cookies))
    key = None
    if cache_ttl > 0 and not cookies:
        key = (url, tuple(sorted(params or [])), tuple(sorted((headers or {}).items())))
        cached = _cache.get(key)
        if cached is not None:
            return cached

    req_headers = {"User-Agent": USER_AGENT, "Accept": "application/json", **(headers or {})}
    if cookies:
        req_headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())

    body = b""
    for attempt in range(MAX_RETRIES + 1):
        _limiter.acquire()
        try:
            with _client().stream("GET", url, params=params, headers=req_headers) as response:
                if 300 <= response.status_code < 400:
                    raise HttpStatusError(response.status_code, "")
                body = _read_capped(response)
                status = response.status_code
                retry_after = response.headers.get("retry-after", "")
        except httpx.TransportError as e:
            if attempt < MAX_RETRIES:
                _sleep(min(MAX_BACKOFF_SECONDS, 0.5 * 2**attempt))
                continue
            raise HttpError(f"Could not reach ESPN: {type(e).__name__}") from e
        except httpx.RequestError as e:
            raise HttpError(f"Could not reach ESPN: {type(e).__name__}") from e
        if status in RETRY_STATUSES and attempt < MAX_RETRIES:
            delay = float(retry_after) if retry_after.replace(".", "", 1).isdigit() else 0.5 * 2**attempt
            _sleep(min(MAX_BACKOFF_SECONDS, delay))
            continue
        if status >= 400:
            raise HttpStatusError(status, body.decode("utf-8", "replace")[:200])
        break

    try:
        data = json.loads(body)
    except ValueError as e:
        raise NotJsonError("ESPN returned a non-JSON response.") from e
    if key is not None:
        _cache.put(key, data, cache_ttl)
    return data


def _read_capped(response: httpx.Response) -> bytes:
    declared = response.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_RESPONSE_BYTES:
        raise HttpError("ESPN response is too large; refusing to read it.")
    chunks, total = [], 0
    for chunk in response.iter_bytes():
        total += len(chunk)
        if total > MAX_RESPONSE_BYTES:
            raise HttpError("ESPN response is too large; refusing to read it.")
        chunks.append(chunk)
    return b"".join(chunks)
