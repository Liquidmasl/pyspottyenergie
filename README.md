# pyspottyenergie

Async client for the [Spotty Energie](https://www.spottyenergie.at) exchange price
API, written for the Home Assistant `spottyenergie` integration.

Unofficial. Not affiliated with Spotty Energie.

## Install

```bash
pip install pyspottyenergie
```

## Use

```python
import asyncio
from datetime import UTC, datetime, timedelta

import aiohttp
from pyspottyenergie import PriceType, SpottyEnergieClient, WindowMode


async def main() -> None:
    async with aiohttp.ClientSession() as session:
        client = SpottyEnergieClient("<contract-uuid>", session=session)
        prices = await client.get_prices(PriceType.CONSUMPTION)

        now = prices.at(datetime.now(UTC))
        print(f"now: {now.price_eur_per_kwh:.4f} EUR/kWh")

        window = prices.best_window(timedelta(hours=2), mode=WindowMode.CHEAPEST)
        print(
            f"cheapest 2h: {window.start} at {window.average_eur_per_kwh:.4f} EUR/kWh"
        )


asyncio.run(main())
```

Pass a `session` to share a connection pool; without one the client creates and
owns a session, closed by `close()` or on exiting the async context manager.

## Contract ID

Customer portal → *Vertrag* → *Einstellen* next to the market price API. It is a
UUID, and it is the only credential the API takes — treat it as a secret.

## API notes

The upstream API returns `[{"from": "<iso8601>", "price": <ct/kWh>}, ...]`:

- **No slot end.** Each slot is delimited by the next one; the last borrows the
  length of its predecessor.
- **Quarter-hourly** since the AT/DE market moved to 15-minute settlement. Do not
  assume 96 slots per day — DST days have 92 or 100.
- **ct/kWh.** `PricePoint.price_eur_per_kwh` converts, which is the unit Home
  Assistant's energy dashboard expects.
- **Published once daily, around 14:00 local**, with the following day's prices.
  Before then you may only hold the rest of today. Poll accordingly; the vendor
  asks for no more than one request per hour.
- **Three series:** `MARKET` (no service fee), `CONSUMPTION` and `GENERATION`
  (both including it). `CONSUMPTION` runs about 1.5 ct/kWh above `MARKET`.
- **Error reporting is unconventional.** An unknown contract ID comes back as
  HTTP 200 with the plain-text body `Kein Abonnement gefunden für <uuid>`,
  labelled `Content-Type: application/json`. Responses are therefore classified
  by parsing them, not by their content type.
- **404 means the contract does not carry that series**, not that the contract is
  unknown — `GENERATION` 404s without a feed-in agreement.
- **A malformed contract ID or price type yields HTTP 500.** This client
  validates the UUID up front and takes the price type from an enum, so neither
  reaches the wire.

## Exceptions

All inherit `SpottyEnergieError`.

| Exception | Meaning |
| --- | --- |
| `SpottyEnergieConnectionError` | Unreachable, timed out, or 5xx |
| `SpottyEnergieAuthenticationError` | Contract ID unknown to the API |
| `SpottyEnergiePriceTypeUnavailableError` | Valid contract, but it does not carry this series |
| `SpottyEnergieResponseError` | Unparsable or unexpected response |
| `SpottyEnergieInvalidContractIdError` | Contract ID is not a UUID (also a `ValueError`) |

## Development

```bash
uv sync
uv run pytest
uv run ruff check .
uv run mypy src
```

## License

MIT
