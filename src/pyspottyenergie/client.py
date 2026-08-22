"""Async client for the Spotty Energie exchange price API."""

from __future__ import annotations

import asyncio
import json
import socket
from dataclasses import dataclass, field
from http import HTTPStatus
from importlib.metadata import PackageNotFoundError, version
from typing import TYPE_CHECKING, NoReturn, Self
from uuid import UUID

import aiohttp
from yarl import URL

from .exceptions import (
    SpottyEnergieAuthenticationError,
    SpottyEnergieConnectionError,
    SpottyEnergieInvalidContractIdError,
    SpottyEnergiePriceTypeUnavailableError,
    SpottyEnergieResponseError,
)
from .models import PriceSeries, PriceType, parse_price_series

if TYPE_CHECKING:
    from types import TracebackType

API_BASE_URL = URL("https://i.spottyenergie.at/")
DEFAULT_REQUEST_TIMEOUT = 10.0

#: Timestamps are returned in Austrian local time, matching the exchange's day
#: boundaries. The API also accepts being called without this, returning UTC.
DEFAULT_API_TIMEZONE = "at"

#: Statuses that would mean a rejected contract on a conventional API. This one
#: instead answers an unknown contract with 200 and a plain-text body, so these
#: are handled defensively rather than observed.
_REJECTED_CONTRACT_STATUSES = frozenset({HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN})

#: An unknown contract yields ``200`` with this German phrase as the body rather
#: than an error status — labelled ``application/json`` despite not being JSON,
#: so it is only detectable by trying to parse it. Matched case-insensitively.
_UNKNOWN_CONTRACT_MARKER = "kein abonnement gefunden"

try:
    _VERSION = version("pyspottyenergie")
except PackageNotFoundError:  # pragma: no cover - running from a source tree
    _VERSION = "0.0.0"


@dataclass
class SpottyEnergieClient:
    """Fetches price series for a single Spotty Energie contract.

    Pass a ``session`` to share the caller's connection pool; without one the
    client owns a session and closes it in :meth:`close`.
    """

    contract_id: str
    session: aiohttp.ClientSession | None = None
    request_timeout: float = DEFAULT_REQUEST_TIMEOUT
    api_timezone: str = DEFAULT_API_TIMEZONE

    _close_session: bool = field(default=False, init=False)

    def __post_init__(self) -> None:
        """Reject a contract ID the API would only reject later."""
        try:
            UUID(self.contract_id)
        except (ValueError, AttributeError, TypeError) as err:
            msg = f"contract ID is not a UUID: {self.contract_id!r}"
            raise SpottyEnergieInvalidContractIdError(msg) from err

    async def get_prices(
        self, price_type: PriceType = PriceType.CONSUMPTION
    ) -> PriceSeries:
        """Return the published price series for ``price_type``.

        The API publishes the remainder of today plus, from roughly 14:00 local
        time onwards, all of tomorrow.
        """
        payload = await self._get(f"api/prices/{price_type.value}/{self.contract_id}")
        return parse_price_series(payload)

    async def _get(self, path: str) -> object:
        """Perform a GET request and return the decoded JSON body."""
        if self.session is None:
            self.session = aiohttp.ClientSession()
            self._close_session = True

        try:
            async with asyncio.timeout(self.request_timeout):
                response = await self.session.get(
                    API_BASE_URL.join(URL(path)),
                    params={"timezone": self.api_timezone, "format": "json"},
                    headers={
                        "Accept": "application/json",
                        "User-Agent": f"PySpottyEnergie/{_VERSION}",
                    },
                )
                self._raise_for_status(response.status)
                body = await response.text()
                try:
                    return json.loads(body)
                except ValueError:
                    self._raise_for_body(body)
        except TimeoutError as err:
            msg = f"timeout after {self.request_timeout}s talking to the Spotty API"
            raise SpottyEnergieConnectionError(msg) from err
        except (aiohttp.ClientError, socket.gaierror) as err:
            msg = f"error talking to the Spotty API: {err}"
            raise SpottyEnergieConnectionError(msg) from err

    @staticmethod
    def _raise_for_status(status: int) -> None:
        """Translate an HTTP status into a library exception."""
        if status == HTTPStatus.NOT_FOUND:
            msg = "this contract does not carry the requested price series"
            raise SpottyEnergiePriceTypeUnavailableError(msg)
        if status in _REJECTED_CONTRACT_STATUSES:
            msg = f"the Spotty API rejected the contract ID (HTTP {status})"
            raise SpottyEnergieAuthenticationError(msg)
        if status >= HTTPStatus.INTERNAL_SERVER_ERROR:
            msg = f"the Spotty API is unavailable (HTTP {status})"
            raise SpottyEnergieConnectionError(msg)
        if status >= HTTPStatus.BAD_REQUEST:
            msg = f"the Spotty API returned HTTP {status}"
            raise SpottyEnergieResponseError(msg)

    def _raise_for_body(self, body: str) -> NoReturn:
        """Classify a 2xx response that did not parse as JSON.

        An unknown contract is reported this way, so this is the only place the
        API tells us the contract ID is wrong. The body echoes the contract ID,
        so it is redacted before it can reach a log.
        """
        if _UNKNOWN_CONTRACT_MARKER in body.casefold():
            msg = "the Spotty API does not know this contract ID"
            raise SpottyEnergieAuthenticationError(msg)

        excerpt = body[:200].replace(self.contract_id, "<contract-id>")
        msg = f"expected a JSON price list, got {excerpt!r}"
        raise SpottyEnergieResponseError(msg)

    async def close(self) -> None:
        """Close the session if this client created it."""
        if self.session and self._close_session:
            await self.session.close()
            self.session = None
            self._close_session = False

    async def __aenter__(self) -> Self:
        """Enter the async context manager."""
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close an owned session on exit."""
        await self.close()
