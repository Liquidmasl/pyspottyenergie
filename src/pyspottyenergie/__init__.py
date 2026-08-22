"""Async client for the Spotty Energie exchange price API."""

from __future__ import annotations

from .client import (
    API_BASE_URL,
    DEFAULT_API_TIMEZONE,
    DEFAULT_REQUEST_TIMEOUT,
    SpottyEnergieClient,
)
from .exceptions import (
    SpottyEnergieAuthenticationError,
    SpottyEnergieConnectionError,
    SpottyEnergieError,
    SpottyEnergieInvalidContractIdError,
    SpottyEnergiePriceTypeUnavailableError,
    SpottyEnergieResponseError,
)
from .models import (
    DEFAULT_SLOT_DURATION,
    PricePoint,
    PriceSeries,
    PriceType,
    PriceWindow,
    WindowMode,
    parse_price_series,
)

__all__ = [
    "API_BASE_URL",
    "DEFAULT_API_TIMEZONE",
    "DEFAULT_REQUEST_TIMEOUT",
    "DEFAULT_SLOT_DURATION",
    "PricePoint",
    "PriceSeries",
    "PriceType",
    "PriceWindow",
    "SpottyEnergieAuthenticationError",
    "SpottyEnergieClient",
    "SpottyEnergieConnectionError",
    "SpottyEnergieError",
    "SpottyEnergieInvalidContractIdError",
    "SpottyEnergiePriceTypeUnavailableError",
    "SpottyEnergieResponseError",
    "WindowMode",
    "parse_price_series",
]
