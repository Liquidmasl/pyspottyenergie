"""Tests for parsing and querying price series."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from pyspottyenergie import (
    PricePoint,
    PriceSeries,
    SpottyEnergieResponseError,
    WindowMode,
    parse_price_series,
)

QUARTER = timedelta(minutes=15)


def build_series(*prices: float, start: datetime | None = None) -> PriceSeries:
    """Build a contiguous quarter-hourly series from ``prices``."""
    first = start or datetime(2026, 8, 22, 0, 0, tzinfo=UTC)
    return PriceSeries(
        tuple(
            PricePoint(first + QUARTER * i, first + QUARTER * (i + 1), price)
            for i, price in enumerate(prices)
        )
    )


def test_parses_real_response(consumption_payload: list[dict[str, object]]) -> None:
    """Two days of quarter-hourly prices survive parsing intact."""
    series = parse_price_series(consumption_payload)

    assert len(series) == 192
    assert series.start == datetime(2026, 8, 21, 22, 0, tzinfo=UTC)
    assert series.end == datetime(2026, 8, 23, 22, 0, tzinfo=UTC)
    assert all(point.duration == QUARTER for point in series)


def test_parses_integer_price(consumption_payload: list[dict[str, object]]) -> None:
    """The API sends whole numbers unquoted and without a decimal point."""
    series = parse_price_series(consumption_payload)
    point = series.at(datetime(2026, 8, 23, 1, 0, tzinfo=UTC))  # 03:00 local

    assert point is not None
    assert isinstance(point.price_ct_per_kwh, float)
    assert point.price_ct_per_kwh == 15.0
    assert point.price_eur_per_kwh == 0.15


def test_final_slot_borrows_its_predecessor() -> None:
    """The API delimits no slot end, so the last one copies the one before it."""
    series = parse_price_series(
        [
            {"from": "2026-08-22T00:00:00+02:00", "price": 1.0},
            {"from": "2026-08-22T01:00:00+02:00", "price": 2.0},
        ]
    )

    assert series.end == datetime(2026, 8, 22, 0, 0, tzinfo=UTC)


def test_single_slot_falls_back_to_quarter_hour() -> None:
    """With nothing to copy, the default slot length applies."""
    series = parse_price_series([{"from": "2026-08-22T00:00:00+02:00", "price": 1.0}])

    assert series.points[0].duration == QUARTER


def test_entries_are_sorted_and_deduplicated() -> None:
    """Order is not trusted, and a repeated slot keeps the last price."""
    series = parse_price_series(
        [
            {"from": "2026-08-22T01:00:00+02:00", "price": 2.0},
            {"from": "2026-08-22T00:00:00+02:00", "price": 1.0},
            {"from": "2026-08-22T00:00:00+02:00", "price": 9.0},
        ]
    )

    assert [point.price_ct_per_kwh for point in series] == [9.0, 2.0]


def test_dst_transition_keeps_real_slot_count() -> None:
    """A spring-forward day is 92 slots, not 96 — offsets carry that."""
    payload = [
        {"from": "2026-03-29T01:45:00+01:00", "price": 1.0},
        {"from": "2026-03-29T03:00:00+02:00", "price": 2.0},
        {"from": "2026-03-29T03:15:00+02:00", "price": 3.0},
    ]
    series = parse_price_series(payload)

    assert [point.duration for point in series] == [QUARTER, QUARTER, QUARTER]


def test_empty_response_is_an_empty_series() -> None:
    """An empty list is well-formed; the caller decides what it means."""
    series = parse_price_series([])

    assert not series
    assert series.start is None
    assert series.end is None


@pytest.mark.parametrize(
    "payload",
    [
        {"prices": []},
        [{"price": 1.0}],
        [{"from": "2026-08-22T00:00:00+02:00"}],
        [{"from": "2026-08-22T00:00:00+02:00", "price": "cheap"}],
        [{"from": "2026-08-22T00:00:00+02:00", "price": True}],
        [{"from": "not a timestamp", "price": 1.0}],
        [{"from": "2026-08-22T00:00:00", "price": 1.0}],
    ],
)
def test_malformed_payloads_are_rejected(payload: object) -> None:
    """Anything the model cannot trust raises rather than guessing."""
    with pytest.raises(SpottyEnergieResponseError):
        parse_price_series(payload)


def test_at_returns_the_covering_slot() -> None:
    """Slots are half-open: the end belongs to the next slot."""
    series = build_series(1.0, 2.0)
    boundary = datetime(2026, 8, 22, 0, 15, tzinfo=UTC)

    assert series.at(boundary - timedelta(seconds=1)).price_ct_per_kwh == 1.0
    assert series.at(boundary).price_ct_per_kwh == 2.0
    assert series.at(datetime(2030, 1, 1, tzinfo=UTC)) is None


def test_at_rejects_naive_datetimes() -> None:
    """A naive datetime would silently compare against UTC."""
    with pytest.raises(ValueError, match="timezone-aware"):
        build_series(1.0).at(datetime(2026, 8, 22, 0, 0))  # noqa: DTZ001


def test_covers_through() -> None:
    """Used to decide whether tomorrow's prices are already in hand."""
    series = build_series(1.0, 2.0)

    assert series.covers_through(datetime(2026, 8, 22, 0, 30, tzinfo=UTC))
    assert not series.covers_through(datetime(2026, 8, 22, 0, 31, tzinfo=UTC))


def test_best_window_finds_the_cheapest_stretch() -> None:
    """A half-hour window is time-weighted over the slots it spans."""
    series = build_series(10.0, 2.0, 1.0, 9.0)

    window = series.best_window(timedelta(minutes=30))

    assert window is not None
    assert window.start == datetime(2026, 8, 22, 0, 15, tzinfo=UTC)
    assert window.end == datetime(2026, 8, 22, 0, 45, tzinfo=UTC)
    assert window.average_ct_per_kwh == 1.5
    assert window.average_eur_per_kwh == 0.015
    assert window.duration == timedelta(minutes=30)


def test_best_window_handles_partial_slots() -> None:
    """A duration that is not a multiple of the slot length still averages right."""
    series = build_series(10.0, 2.0, 1.0, 9.0)

    window = series.best_window(timedelta(minutes=20))

    assert window is not None
    assert window.start == datetime(2026, 8, 22, 0, 15, tzinfo=UTC)
    assert window.end == datetime(2026, 8, 22, 0, 35, tzinfo=UTC)
    assert window.average_ct_per_kwh == pytest.approx((2.0 * 15 + 1.0 * 5) / 20)


def test_best_window_most_expensive() -> None:
    """The same search, inverted."""
    series = build_series(10.0, 2.0, 1.0, 9.0)

    window = series.best_window(timedelta(minutes=30), mode=WindowMode.MOST_EXPENSIVE)

    assert window is not None
    assert window.start == datetime(2026, 8, 22, 0, 0, tzinfo=UTC)
    assert window.average_ct_per_kwh == 6.0


def test_best_window_respects_bounds() -> None:
    """``earliest`` bounds the start, ``latest`` bounds the end."""
    series = build_series(1.0, 1.0, 5.0, 5.0)

    late = series.best_window(
        timedelta(minutes=30), earliest=datetime(2026, 8, 22, 0, 15, tzinfo=UTC)
    )
    assert late is not None
    assert late.start == datetime(2026, 8, 22, 0, 15, tzinfo=UTC)

    early = series.best_window(
        timedelta(minutes=30),
        mode=WindowMode.MOST_EXPENSIVE,
        latest=datetime(2026, 8, 22, 0, 45, tzinfo=UTC),
    )
    assert early is not None
    assert early.end <= datetime(2026, 8, 22, 0, 45, tzinfo=UTC)


def test_best_window_ties_go_to_the_earliest() -> None:
    """Predictable output beats an arbitrary pick."""
    series = build_series(1.0, 1.0, 1.0)

    window = series.best_window(timedelta(minutes=15))

    assert window is not None
    assert window.start == datetime(2026, 8, 22, 0, 0, tzinfo=UTC)


def test_best_window_needs_enough_data() -> None:
    """A window that runs past the published prices is not a candidate."""
    series = build_series(1.0, 2.0)

    assert series.best_window(timedelta(hours=1)) is None
    assert build_series().best_window(timedelta(minutes=15)) is None


def test_best_window_skips_gaps() -> None:
    """A missing slot breaks contiguity rather than being averaged over."""
    first = datetime(2026, 8, 22, 0, 0, tzinfo=UTC)
    series = PriceSeries(
        (
            PricePoint(first, first + QUARTER, 1.0),
            PricePoint(first + QUARTER * 2, first + QUARTER * 3, 1.0),
            PricePoint(first + QUARTER * 3, first + QUARTER * 4, 8.0),
        )
    )

    window = series.best_window(timedelta(minutes=30))

    assert window is not None
    assert window.start == first + QUARTER * 2
    assert window.average_ct_per_kwh == 4.5


def test_best_window_rejects_a_nonpositive_duration() -> None:
    """A zero-length window has no meaning."""
    with pytest.raises(ValueError, match="positive"):
        build_series(1.0).best_window(timedelta(0))
