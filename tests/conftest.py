"""Shared test fixtures."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

import aiohttp
import pytest

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

FIXTURE_DIR = Path(__file__).parent / "fixtures"

CONTRACT_ID = "ffffffff-4444-6666-2222-aaaaaabbbbbb"


def load_fixture(name: str) -> Any:
    """Return a decoded JSON fixture."""
    return json.loads((FIXTURE_DIR / name).read_text())


@pytest.fixture
def consumption_payload() -> Any:
    """Return a real CONSUMPTION response: two days of quarter-hourly prices."""
    return load_fixture("consumption.json")


@pytest.fixture
async def session() -> AsyncGenerator[aiohttp.ClientSession]:
    """Yield an injected session, as Home Assistant would provide."""
    async with aiohttp.ClientSession() as client_session:
        yield client_session
