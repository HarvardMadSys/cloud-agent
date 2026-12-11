"""A failing MCP directory sync waits longer each time it fails again.

A scan that has to start over downloads the whole Registry again, tens of
megabytes, so a sync that keeps failing must not retry at the same pace. The
first retry waits ``mcp_catalog_retry_seconds``; each further failure in a row
doubles the wait, up to the refresh interval; a sync that succeeds starts the
count again.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest

from cloud_agent import settings
from cloud_agent.domain.backoff import doubling_backoff
from cloud_agent.mcp.catalog import McpCatalog, _ScanUnfinished

FAILED = RuntimeError("registry unavailable")


@pytest.fixture(autouse=True)
def _default_settings():
    settings.reset_settings()
    yield
    settings.reset_settings()


async def _waits(monkeypatch, outcomes: list[Exception | None]) -> list[float]:
    """The waits the sync loop takes after syncs that end as ``outcomes`` say."""
    catalog = McpCatalog(AsyncMock(), AsyncMock())
    catalog.refresh = AsyncMock(side_effect=outcomes)
    waits: list[float] = []

    async def sleep(delay: float) -> None:
        waits.append(delay)
        if len(waits) == len(outcomes):
            raise asyncio.CancelledError

    monkeypatch.setattr("cloud_agent.mcp.catalog.asyncio.sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await catalog.run()
    return waits


async def test_each_failure_in_a_row_doubles_the_wait_up_to_the_refresh_interval(monkeypatch):
    waits = await _waits(monkeypatch, [FAILED] * 7)

    assert waits == [300, 600, 1200, 2400, 3600, 3600, 3600]


async def test_a_sync_that_succeeds_starts_the_count_again(monkeypatch):
    waits = await _waits(monkeypatch, [FAILED, FAILED, FAILED, None, FAILED, FAILED])

    # A success waits the refresh interval, as it always has.
    assert waits == [300, 600, 1200, 3600, 300, 600]


async def test_a_scan_that_ran_out_of_time_after_reading_further_goes_on_at_once(monkeypatch):
    """A directory too long to read in one attempt is read in several, without waiting."""
    unfinished = _ScanUnfinished()
    waits = await _waits(monkeypatch, [FAILED, unfinished, unfinished, FAILED, None])

    # Neither a failure nor a success: the failure after them is the second in a row.
    assert waits == [300, 0, 0, 600, 3600]


async def test_the_waits_follow_the_settings(monkeypatch):
    settings.apply_settings(
        1, {"mcp_catalog_retry_seconds": 60.0, "mcp_catalog_sync_seconds": 200.0}
    )
    assert await _waits(monkeypatch, [FAILED] * 4) == [60, 120, 200, 200]

    # A refresh interval shorter than the first retry never shortens that.
    settings.apply_settings(
        2, {"mcp_catalog_retry_seconds": 600.0, "mcp_catalog_sync_seconds": 60.0}
    )
    assert await _waits(monkeypatch, [FAILED] * 3) == [600, 600, 600]


def test_the_wait_doubles_from_the_first_to_the_longest():
    assert [doubling_backoff(5, 30, failures) for failures in (0, 1, 2, 3, 4, 10**6)] == [
        5,
        5,
        10,
        20,
        30,
        30,
    ]
