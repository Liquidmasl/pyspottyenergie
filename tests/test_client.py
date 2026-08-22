"""Tests for the HTTP client, against a real local aiohttp server."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from typing import Any

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from yarl import URL

from pyspottyenergie import (
    PriceType,
    SpottyEnergieAuthenticationError,
    SpottyEnergieClient,
    SpottyEnergieConnectionError,
    SpottyEnergieInvalidContractIdError,
    SpottyEnergiePriceTypeUnavailableError,
    SpottyEnergieResponseError,
)
from pyspottyenergie import client as client_module

from .conftest import CONTRACT_ID

Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


class FakeApi:
    """A stand-in for the Spotty API, recording what the client asked for."""

    def __init__(self) -> None:
        """Start out serving an empty price list."""
        self.calls: list[web.Request] = []
        self.handler: Handler = self._empty

    async def _empty(self, _: web.Request) -> web.StreamResponse:
        return web.json_response([])

    def respond_json(self, payload: Any) -> None:
        """Serve ``payload`` as JSON."""

        async def handler(_: web.Request) -> web.StreamResponse:
            return web.json_response(payload)

        self.handler = handler

    def respond_status(self, status: int) -> None:
        """Serve a bare status code."""

        async def handler(_: web.Request) -> web.StreamResponse:
            return web.Response(status=status)

        self.handler = handler

    def respond_text(self, body: str, content_type: str) -> None:
        """Serve a non-JSON body, as a maintenance page would."""

        async def handler(_: web.Request) -> web.StreamResponse:
            return web.Response(text=body, content_type=content_type)

        self.handler = handler

    def hang(self) -> None:
        """Never answer."""

        async def handler(_: web.Request) -> web.StreamResponse:
            await asyncio.sleep(30)
            raise AssertionError  # pragma: no cover

        self.handler = handler

    async def handle(self, request: web.Request) -> web.StreamResponse:
        """Record the request and delegate to the configured handler."""
        self.calls.append(request)
        return await self.handler(request)


@pytest.fixture
async def api(monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[FakeApi]:
    """Run a fake API and point the client's base URL at it."""
    fake = FakeApi()
    app = web.Application()
    app.router.add_get("/api/prices/{price_type}/{contract_id}", fake.handle)
    server = TestServer(app)
    await server.start_server()
    monkeypatch.setattr(client_module, "API_BASE_URL", URL(str(server.make_url("/"))))
    try:
        yield fake
    finally:
        await server.close()


async def test_get_prices(
    api: FakeApi,
    session: aiohttp.ClientSession,
    consumption_payload: list[dict[str, Any]],
) -> None:
    """A successful call yields a parsed series."""
    api.respond_json(consumption_payload)
    client = SpottyEnergieClient(CONTRACT_ID, session=session)

    series = await client.get_prices()

    assert len(series) == 192


@pytest.mark.parametrize("price_type", list(PriceType))
async def test_request_shape(
    api: FakeApi, session: aiohttp.ClientSession, price_type: PriceType
) -> None:
    """Price type and contract are path segments; the timezone is a parameter."""
    client = SpottyEnergieClient(CONTRACT_ID, session=session)

    await client.get_prices(price_type)

    request = api.calls[0]
    assert request.match_info["price_type"] == price_type.value
    assert request.match_info["contract_id"] == CONTRACT_ID
    assert request.query["timezone"] == "at"
    assert request.query["format"] == "json"


async def test_api_timezone_is_configurable(
    api: FakeApi, session: aiohttp.ClientSession
) -> None:
    """Callers can ask for UTC timestamps instead of Austrian local time."""
    client = SpottyEnergieClient(CONTRACT_ID, session=session, api_timezone="utc")

    await client.get_prices()

    assert api.calls[0].query["timezone"] == "utc"


async def test_unknown_contract_id(
    api: FakeApi, session: aiohttp.ClientSession
) -> None:
    """An unknown contract is answered with 200 and plain text, not a 4xx."""
    api.respond_text(f"Kein Abonnement gefunden für {CONTRACT_ID}", "text/plain")
    client = SpottyEnergieClient(CONTRACT_ID, session=session)

    with pytest.raises(SpottyEnergieAuthenticationError) as err:
        await client.get_prices()

    assert CONTRACT_ID not in str(err.value)


@pytest.mark.parametrize("status", [401, 403])
async def test_rejected_contract_id(
    api: FakeApi, session: aiohttp.ClientSession, status: int
) -> None:
    """Conventional rejections are handled even though this API does not use them."""
    api.respond_status(status)
    client = SpottyEnergieClient(CONTRACT_ID, session=session)

    with pytest.raises(SpottyEnergieAuthenticationError):
        await client.get_prices()


async def test_price_type_not_carried_by_contract(
    api: FakeApi, session: aiohttp.ClientSession
) -> None:
    """GENERATION 404s on a contract without a feed-in agreement."""
    api.respond_status(404)
    client = SpottyEnergieClient(CONTRACT_ID, session=session)

    with pytest.raises(SpottyEnergiePriceTypeUnavailableError):
        await client.get_prices(PriceType.GENERATION)


@pytest.mark.parametrize("status", [500, 502, 503])
async def test_server_errors_are_connection_errors(
    api: FakeApi, session: aiohttp.ClientSession, status: int
) -> None:
    """A struggling API is a transient condition, not a misconfiguration."""
    api.respond_status(status)
    client = SpottyEnergieClient(CONTRACT_ID, session=session)

    with pytest.raises(SpottyEnergieConnectionError):
        await client.get_prices()


async def test_other_client_errors(
    api: FakeApi, session: aiohttp.ClientSession
) -> None:
    """Any other 4xx is a response we do not understand."""
    api.respond_status(418)
    client = SpottyEnergieClient(CONTRACT_ID, session=session)

    with pytest.raises(SpottyEnergieResponseError):
        await client.get_prices()


async def test_non_json_response(api: FakeApi, session: aiohttp.ClientSession) -> None:
    """A maintenance page must not be parsed as prices."""
    api.respond_text("<html>wartung</html>", "text/html")
    client = SpottyEnergieClient(CONTRACT_ID, session=session)

    with pytest.raises(SpottyEnergieResponseError, match="expected a JSON"):
        await client.get_prices()


async def test_timeout(api: FakeApi, session: aiohttp.ClientSession) -> None:
    """A slow API is bounded by the request timeout."""
    api.hang()
    client = SpottyEnergieClient(CONTRACT_ID, session=session, request_timeout=0.05)

    with pytest.raises(SpottyEnergieConnectionError, match="timeout"):
        await client.get_prices()


async def test_connection_failure(
    session: aiohttp.ClientSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unreachable API surfaces as a connection error."""
    monkeypatch.setattr(client_module, "API_BASE_URL", URL("http://127.0.0.1:1/"))
    client = SpottyEnergieClient(CONTRACT_ID, session=session)

    with pytest.raises(SpottyEnergieConnectionError):
        await client.get_prices()


@pytest.mark.parametrize("contract_id", ["", "not-a-uuid", "1234"])
def test_invalid_contract_id(contract_id: str) -> None:
    """A malformed contract ID fails before any request is made."""
    with pytest.raises(SpottyEnergieInvalidContractIdError):
        SpottyEnergieClient(contract_id)


async def test_injected_session_is_not_closed(session: aiohttp.ClientSession) -> None:
    """Home Assistant owns the session it passes in."""
    async with SpottyEnergieClient(CONTRACT_ID, session=session) as client:
        assert client.session is session

    assert not session.closed


async def test_own_session_is_created_and_closed(api: FakeApi) -> None:
    """Standalone use still works, and cleans up after itself."""
    async with SpottyEnergieClient(CONTRACT_ID) as client:
        await client.get_prices()
        created = client.session
        assert created is not None

    assert created.closed
    assert client.session is None
