"""Data model for Spotty Energie price series."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING

from .exceptions import SpottyEnergieResponseError

if TYPE_CHECKING:
    from collections.abc import Iterator

#: Fallback length of the final slot, which the API does not delimit.
DEFAULT_SLOT_DURATION = timedelta(minutes=15)


class PriceType(StrEnum):
    """Price series offered by the API."""

    MARKET = "MARKET"
    """Raw exchange price, excluding the Spotty service fee."""

    CONSUMPTION = "CONSUMPTION"
    """Price paid per kWh consumed, including the service fee."""

    GENERATION = "GENERATION"
    """Price paid per kWh fed into the grid, including the service fee."""


class WindowMode(StrEnum):
    """Which extreme :meth:`PriceSeries.best_window` searches for."""

    CHEAPEST = "cheapest"
    MOST_EXPENSIVE = "most_expensive"


@dataclass(frozen=True, slots=True)
class PricePoint:
    """A single settlement slot and its price.

    ``start`` and ``end`` are timezone-aware and normalised to UTC.
    """

    start: datetime
    end: datetime
    price_ct_per_kwh: float

    @property
    def price_eur_per_kwh(self) -> float:
        """Price in EUR/kWh, the unit Home Assistant's energy dashboard expects."""
        return self.price_ct_per_kwh / 100

    @property
    def duration(self) -> timedelta:
        """Length of the slot."""
        return self.end - self.start

    def covers(self, moment: datetime) -> bool:
        """Return whether ``moment`` falls inside this slot."""
        return self.start <= moment < self.end


@dataclass(frozen=True, slots=True)
class PriceWindow:
    """A contiguous stretch of slots, as returned by :meth:`PriceSeries.best_window`."""

    start: datetime
    end: datetime
    average_ct_per_kwh: float

    @property
    def average_eur_per_kwh(self) -> float:
        """Time-weighted average price in EUR/kWh."""
        return self.average_ct_per_kwh / 100

    @property
    def duration(self) -> timedelta:
        """Length of the window."""
        return self.end - self.start


@dataclass(frozen=True, slots=True)
class PriceSeries:
    """An ordered, gap-tolerant sequence of :class:`PricePoint`."""

    points: tuple[PricePoint, ...]

    def __iter__(self) -> Iterator[PricePoint]:
        """Iterate over the slots, oldest first."""
        return iter(self.points)

    def __len__(self) -> int:
        """Return the number of slots."""
        return len(self.points)

    def __bool__(self) -> bool:
        """Return whether the series holds any slot at all."""
        return bool(self.points)

    @property
    def start(self) -> datetime | None:
        """Beginning of the first slot, or ``None`` for an empty series."""
        return self.points[0].start if self.points else None

    @property
    def end(self) -> datetime | None:
        """End of the last slot, or ``None`` for an empty series."""
        return self.points[-1].end if self.points else None

    def at(self, moment: datetime) -> PricePoint | None:
        """Return the slot covering ``moment``, or ``None`` if not covered."""
        if moment.tzinfo is None:
            msg = "moment must be timezone-aware"
            raise ValueError(msg)
        moment = moment.astimezone(UTC)
        for point in self.points:
            if point.covers(moment):
                return point
        return None

    def covers_through(self, moment: datetime) -> bool:
        """Return whether the series holds prices up to and including ``moment``."""
        end = self.end
        return end is not None and end >= moment.astimezone(UTC)

    def best_window(
        self,
        duration: timedelta,
        *,
        mode: WindowMode = WindowMode.CHEAPEST,
        earliest: datetime | None = None,
        latest: datetime | None = None,
    ) -> PriceWindow | None:
        """Find the cheapest or most expensive contiguous window of ``duration``.

        Windows start on slot boundaries. ``earliest`` and ``latest`` bound the
        window's start and end respectively. Returns ``None`` when the series does
        not hold enough contiguous data to fit a single candidate window.

        On ties the earliest window wins.
        """
        if duration <= timedelta(0):
            msg = "duration must be positive"
            raise ValueError(msg)

        earliest_utc = earliest.astimezone(UTC) if earliest else None
        latest_utc = latest.astimezone(UTC) if latest else None

        best: PriceWindow | None = None
        for index, first in enumerate(self.points):
            if earliest_utc is not None and first.start < earliest_utc:
                continue
            window_end = first.start + duration
            if latest_utc is not None and window_end > latest_utc:
                break

            cost = 0.0
            cursor = first.start
            for point in self.points[index:]:
                if point.start != cursor:  # gap in the series
                    break
                overlap = min(point.end, window_end) - cursor
                cost += point.price_ct_per_kwh * overlap.total_seconds()
                cursor = point.end
                if cursor >= window_end:
                    break

            if cursor < window_end:
                continue  # a gap, or the series ends inside the window

            average = cost / duration.total_seconds()
            if best is None or (
                average < best.average_ct_per_kwh
                if mode is WindowMode.CHEAPEST
                else average > best.average_ct_per_kwh
            ):
                best = PriceWindow(first.start, window_end, average)

        return best


def parse_price_series(payload: object) -> PriceSeries:
    """Build a :class:`PriceSeries` from a decoded API response.

    The API delivers ``[{"from": "<iso8601>", "price": <ct/kWh>}, ...]`` with no
    slot end, so each slot is delimited by the next one. The final slot borrows
    the length of its predecessor, falling back to
    :data:`DEFAULT_SLOT_DURATION` for a single-slot response.
    """
    if not isinstance(payload, list):
        msg = f"expected a list of price entries, got {type(payload).__name__}"
        raise SpottyEnergieResponseError(msg)

    starts: dict[datetime, float] = {}
    for entry in payload:
        if not isinstance(entry, dict) or "from" not in entry or "price" not in entry:
            msg = f"malformed price entry: {entry!r}"
            raise SpottyEnergieResponseError(msg)

        raw_start = entry["from"]
        raw_price = entry["price"]
        if not isinstance(raw_start, str) or isinstance(raw_price, bool):
            msg = f"malformed price entry: {entry!r}"
            raise SpottyEnergieResponseError(msg)
        if not isinstance(raw_price, int | float):
            msg = f"price is not a number: {entry!r}"
            raise SpottyEnergieResponseError(msg)

        try:
            start = datetime.fromisoformat(raw_start)
        except ValueError as err:
            msg = f"unparsable timestamp: {raw_start!r}"
            raise SpottyEnergieResponseError(msg) from err
        if start.tzinfo is None:
            msg = f"timestamp without UTC offset: {raw_start!r}"
            raise SpottyEnergieResponseError(msg)

        starts[start.astimezone(UTC)] = float(raw_price)

    ordered = sorted(starts.items())
    if not ordered:
        return PriceSeries(())

    points = [
        PricePoint(start, ordered[index + 1][0], price)
        for index, (start, price) in enumerate(ordered[:-1])
    ]
    last_start, last_price = ordered[-1]
    tail = points[-1].duration if points else DEFAULT_SLOT_DURATION
    points.append(PricePoint(last_start, last_start + tail, last_price))

    return PriceSeries(tuple(points))
