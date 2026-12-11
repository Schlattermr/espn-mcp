import httpx
import pytest
import respx

from espn_mcp import http

PUBLIC = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"
FANTASY = "https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/2026"


@pytest.mark.parametrize(
    "url",
    [
        "http://site.api.espn.com/x",  # not https
        "https://evil.example.com/x",
        "https://site.api.espn.com.evil.example.com/x",
        "https://user:pw@site.api.espn.com/x",
        "https://site.api.espn.com:8443/x",
        "https://169.254.169.254/latest/meta-data",
        "file:///etc/passwd",
    ],
)
def test_blocks_non_espn_urls(url):
    with pytest.raises(http.HttpError, match="Blocked"):
        http.get_json(url)


def test_cookies_never_go_to_public_hosts():
    with pytest.raises(http.HttpError, match="credentials"):
        http.get_json(PUBLIC, cookies={"espn_s2": "x"})


@respx.mock
def test_public_requests_carry_no_cookie_header():
    route = respx.get(PUBLIC).mock(return_value=httpx.Response(200, json={"ok": 1}))
    assert http.get_json(PUBLIC) == {"ok": 1}
    assert "cookie" not in route.calls.last.request.headers


@respx.mock
def test_redirects_are_not_followed_so_cookies_cannot_leak():
    respx.get(FANTASY).mock(return_value=httpx.Response(302, headers={"location": "https://evil.example.com/"}))
    other = respx.get("https://evil.example.com/").mock(return_value=httpx.Response(200, json={}))
    with pytest.raises(http.HttpStatusError) as exc:
        http.get_json(FANTASY, cookies={"espn_s2": "secret"})
    assert exc.value.status == 302
    assert not other.called


@respx.mock
def test_oversized_response_is_refused(monkeypatch):
    monkeypatch.setattr(http, "MAX_RESPONSE_BYTES", 100)
    respx.get(PUBLIC).mock(return_value=httpx.Response(200, content=b"[" + b"1," * 200 + b"1]"))
    with pytest.raises(http.HttpError, match="too large"):
        http.get_json(PUBLIC)


@respx.mock
def test_non_json_raises_not_json_error():
    respx.get(PUBLIC).mock(return_value=httpx.Response(200, text="<html>"))
    with pytest.raises(http.NotJsonError):
        http.get_json(PUBLIC)


@respx.mock
def test_public_responses_cached_but_authenticated_ones_are_not():
    pub = respx.get(PUBLIC).mock(return_value=httpx.Response(200, json={"n": 1}))
    http.get_json(PUBLIC, cache_ttl=60)
    http.get_json(PUBLIC, cache_ttl=60)
    assert pub.call_count == 1
    priv = respx.get(FANTASY).mock(return_value=httpx.Response(200, json={"n": 1}))
    http.get_json(FANTASY, cookies={"espn_s2": "x"}, cache_ttl=60)
    http.get_json(FANTASY, cookies={"espn_s2": "x"}, cache_ttl=60)
    assert priv.call_count == 2


def test_rate_limiter_refuses_instead_of_waiting_forever():
    limiter = http._RateLimiter(rate=0.001, burst=1, max_wait=0.01)
    limiter.acquire()
    with pytest.raises(http.HttpError, match="Too many"):
        limiter.acquire()


@respx.mock
def test_transient_errors_are_retried_then_succeed(monkeypatch):
    sleeps = []
    monkeypatch.setattr(http, "_sleep", sleeps.append)
    route = respx.get(PUBLIC).mock(
        side_effect=[httpx.Response(429, headers={"retry-after": "2"}), httpx.Response(503), httpx.Response(200, json={"ok": 1})]
    )
    assert http.get_json(PUBLIC) == {"ok": 1}
    assert route.call_count == 3 and sleeps[0] == 2.0


@respx.mock
def test_retries_are_bounded_and_final_status_is_reported():
    route = respx.get(PUBLIC).mock(return_value=httpx.Response(503, text="down"))
    with pytest.raises(http.HttpStatusError) as exc:
        http.get_json(PUBLIC)
    assert exc.value.status == 503 and route.call_count == http.MAX_RETRIES + 1


@respx.mock
def test_client_errors_are_not_retried():
    route = respx.get(PUBLIC).mock(return_value=httpx.Response(404, text="nope"))
    with pytest.raises(http.HttpStatusError):
        http.get_json(PUBLIC)
    assert route.call_count == 1


@respx.mock
def test_connection_errors_retry_then_fail_cleanly():
    route = respx.get(PUBLIC).mock(side_effect=httpx.ConnectError("boom"))
    with pytest.raises(http.HttpError, match="Could not reach ESPN: ConnectError"):
        http.get_json(PUBLIC)
    assert route.call_count == http.MAX_RETRIES + 1


@respx.mock
def test_cookies_set_by_espn_are_never_stored_or_replayed():
    """A Set-Cookie from the fantasy host must not ride along on later requests to public hosts."""
    http.reset_for_tests()
    respx.get("https://lm-api-reads.fantasy.espn.com/x").mock(return_value=httpx.Response(
        200, json={}, headers={"set-cookie": "espn_s2=FROMRESPONSE; Domain=.espn.com; Path=/; Secure"}))
    public = respx.get("https://site.api.espn.com/y").mock(return_value=httpx.Response(200, json={}))
    http.get_json("https://lm-api-reads.fantasy.espn.com/x", cookies={"espn_s2": "abcdef", "SWID": "{x}"})
    http.get_json("https://site.api.espn.com/y")
    assert "cookie" not in public.calls.last.request.headers
