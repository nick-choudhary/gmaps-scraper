"""Tests for transport anti-detection features."""

from __future__ import annotations

import re

import httpx
import pytest

from gmaps.exceptions import AuthError, NetworkError, ParseError, RateLimitError, TimeoutError
from gmaps.transport import (
    _USER_AGENTS,
    BASE_HEADERS,
    HTTPTransport,
    _fresh_apify_session,
    _jitter,
    _pick_ua,
)


class TestUserAgentPool:
    def test_pool_has_multiple_uas(self):
        assert len(_USER_AGENTS) >= 5

    def test_uas_are_real_browsers(self):
        for ua in _USER_AGENTS:
            assert "Mozilla/5.0" in ua
            assert any(b in ua for b in ["Chrome", "Firefox", "Edg"])

    def test_pick_ua_returns_string(self):
        ua = _pick_ua()
        assert isinstance(ua, str)
        assert len(ua) > 50

    def test_pick_ua_varies(self):
        picks = [_pick_ua() for _ in range(20)]
        assert len(set(picks)) >= 2  # At least some variety


class TestJitter:
    def test_jitter_within_range(self):
        for _ in range(100):
            val = _jitter(1.0, 0.3)
            assert 0.7 <= val <= 1.3

    def test_jitter_zero_pct(self):
        val = _jitter(2.0, 0.0)
        assert val == 2.0

    def test_jitter_full_pct(self):
        for _ in range(100):
            val = _jitter(1.0, 1.0)
            assert 0.0 <= val <= 2.0


class TestBaseHeaders:
    def test_no_brotli(self):
        assert "br" not in BASE_HEADERS.get("Accept-Encoding", "")

    def test_cors_headers(self):
        assert BASE_HEADERS["Sec-Fetch-Dest"] == "empty"
        assert BASE_HEADERS["Sec-Fetch-Mode"] == "cors"

    def test_no_user_agent_in_base(self):
        assert "User-Agent" not in BASE_HEADERS


class TestTransportInit:
    def test_defaults(self):
        t = HTTPTransport()
        assert t.min_delay > 0
        assert t.jitter_pct > 0
        assert t.max_retries >= 1

    def test_custom_values(self):
        t = HTTPTransport(min_delay=3.0, jitter_pct=0.5, max_retries=5)
        assert t.min_delay == 3.0
        assert t.jitter_pct == 0.5
        assert t.max_retries == 5

    def test_stats_keys(self):
        t = HTTPTransport()
        stats = t.get_stats()
        assert "request_count" in stats
        assert "min_delay" in stats
        assert "jitter_pct" in stats
        assert "session_age_seconds" in stats
        assert "ua_pool_size" in stats

    def test_session_not_stale_initially(self):
        t = HTTPTransport()
        assert t.is_session_stale is False

    def test_shuffle_grid_order(self):
        cells = list(range(100))
        shuffled = HTTPTransport.shuffle_grid_order(cells)
        assert set(shuffled) == set(cells)
        assert shuffled != cells  # Very unlikely to be same order


class TestErrorClassification:
    """Google's own answers (a sign-in wall, an unreadable body) are raised as such, at once."""

    def _transport(self, handler):
        transport = HTTPTransport(
            base_url="https://www.google.com", max_retries=3, retry_delay=0.0, min_delay=0.0
        )
        # A client that only ever talks to the mock: no request leaves the test.
        transport._client = httpx.AsyncClient(
            base_url="https://www.google.com", transport=httpx.MockTransport(handler)
        )
        return transport

    async def test_sign_in_wall_is_auth_error_without_retries(self):
        page = (
            "<html><body>Sign in to continue "
            "<a href='https://accounts.google.com/ServiceLogin'>Log in</a></body></html>"
        )
        seen = []

        def handler(request):
            seen.append(request)
            return httpx.Response(200, text=page)

        transport = self._transport(handler)
        try:
            with pytest.raises(AuthError):
                await transport.get("/maps/x", response_type="json")
        finally:
            await transport.close()
        assert len(seen) == 1

    async def test_unreadable_body_is_parse_error_without_retries(self):
        seen = []

        def handler(request):
            seen.append(request)
            return httpx.Response(200, text=")]}'\n[not json")

        transport = self._transport(handler)
        try:
            with pytest.raises(ParseError):
                await transport.get("/maps/x", response_type="json")
        finally:
            await transport.close()
        assert len(seen) == 1

    async def test_server_errors_are_still_retried(self):
        seen = []

        def handler(request):
            seen.append(request)
            return httpx.Response(503, text="busy")

        transport = self._transport(handler)
        try:
            with pytest.raises(NetworkError):
                await transport.get("/maps/x", response_type="json")
        finally:
            await transport.close()
        assert len(seen) == 3


def _transport(handler, proxy: str | None = None) -> HTTPTransport:
    """Transport whose clients, including those reopened by a rotation, use ``handler``."""

    class MockedTransport(HTTPTransport):
        async def open(self) -> None:
            if self._client is None:
                self._client = httpx.AsyncClient(
                    transport=httpx.MockTransport(handler), base_url="https://maps.test"
                )

    return MockedTransport(max_retries=3, min_delay=0, proxy=proxy)


@pytest.fixture
def no_sleep(monkeypatch):
    async def instant(_seconds: float) -> None:
        return None

    monkeypatch.setattr("gmaps.transport.asyncio.sleep", instant)


APIFY_PROXY = "http://groups-RESIDENTIAL,session-old,country-US:pw@proxy.apify.com:8000"


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["get", "post"])
@pytest.mark.parametrize("proxy", [None, APIFY_PROXY])
@pytest.mark.parametrize("failure", ["timeout", "connect", "500"])
async def test_failures_stop_at_max_retries(no_sleep, method, proxy, failure):
    requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        if failure == "timeout":
            raise httpx.ReadTimeout("slow")
        if failure == "connect":
            raise httpx.ConnectError("refused")
        return httpx.Response(500)

    async with _transport(handler, proxy) as transport:
        with pytest.raises((NetworkError, TimeoutError)):
            await getattr(transport, method)("/x")
    assert requests == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["get", "post"])
@pytest.mark.parametrize("proxy", [None, "http://customer-me-country-us:pw@pr.example.com:7777"])
async def test_429_is_not_retried_without_an_apify_proxy(no_sleep, method, proxy):
    requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        return httpx.Response(429)

    async with _transport(handler, proxy) as transport:
        with pytest.raises(RateLimitError):
            await getattr(transport, method)("/x")
        assert transport.proxy == proxy
    assert requests == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["get", "post"])
async def test_429_rotates_the_apify_session_until_it_clears(no_sleep, method):
    responses = [429, 429, 200]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(responses.pop(0), text=")]}'\n[1]")

    async with _transport(handler, APIFY_PROXY) as transport:
        assert await getattr(transport, method)("/x", response_type="json") == [1]
        assert transport.proxy != APIFY_PROXY
    assert responses == []


@pytest.mark.asyncio
async def test_429_rotation_gives_up(no_sleep):
    requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        return httpx.Response(429)

    async with _transport(handler, APIFY_PROXY) as transport:
        with pytest.raises(RateLimitError):
            await transport.get("/x")
    assert requests == 9


def test_fresh_apify_session_keeps_the_other_proxy_settings():
    rotated = _fresh_apify_session(APIFY_PROXY)
    assert rotated is not None
    assert re.fullmatch(
        r"http://groups-RESIDENTIAL,country-US,session-r\d+:pw@proxy\.apify\.com:8000", rotated
    )
    auto = _fresh_apify_session("http://auto:pw@proxy.apify.com:8000")
    assert auto is not None
    assert re.fullmatch(r"http://session-r\d+:pw@proxy\.apify\.com:8000", auto)
