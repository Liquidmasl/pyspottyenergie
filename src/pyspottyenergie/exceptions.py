"""Exceptions raised by pyspottyenergie."""

from __future__ import annotations


class SpottyEnergieError(Exception):
    """Base error for all failures raised by this library."""


class SpottyEnergieConnectionError(SpottyEnergieError):
    """The API could not be reached, timed out, or returned a server error."""


class SpottyEnergieAuthenticationError(SpottyEnergieError):
    """The contract ID was rejected by the API."""


class SpottyEnergiePriceTypeUnavailableError(SpottyEnergieError):
    """The contract exists but does not carry this price series.

    Returned for ``GENERATION`` on a contract without a feed-in agreement.
    """


class SpottyEnergieResponseError(SpottyEnergieError):
    """The API returned a response this library cannot make sense of."""


class SpottyEnergieInvalidContractIdError(SpottyEnergieError, ValueError):
    """The given contract ID is not a UUID."""
