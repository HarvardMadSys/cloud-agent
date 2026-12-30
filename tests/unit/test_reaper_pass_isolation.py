"""One recovery pass of the reaper failing does not skip the others."""

from __future__ import annotations

import asyncio
import contextlib
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from tests.support.storage import OneFake, partial_storage

from cloud_agent.workers.attempts import reap_expired_attempts
from cloud_agent.workers.environment_maintenance import run_environment_maintenance

pytestmark = pytest.mark.asyncio


async def test_each_stalled_work_reaper_runs_when_the_ones_before_it_fail() -> None:
    """Every reaper is asked once per pass, whichever of the others raised."""
    inner = SimpleNamespace(
        reap_expired=AsyncMock(side_effect=RuntimeError("attempt pass failed")),
        reap_stalled_session_forks=AsyncMock(return_value=[]),
    )
    task = asyncio.create_task(reap_expired_attempts(OneFake(inner), interval_seconds=0.001))
    try:
        async with asyncio.timeout(10):
            while not inner.reap_stalled_session_forks.await_count:
                await asyncio.sleep(0.005)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    assert inner.reap_expired.await_count


async def test_stalled_environment_maintenance_does_not_delay_attempt_reaping() -> None:
    """Environment database work is owned by a worker outside the reaper."""
    maintenance_started = asyncio.Event()

    async def stalled_maintenance() -> None:
        maintenance_started.set()
        await asyncio.Event().wait()

    inner = SimpleNamespace(
        environments=SimpleNamespace(maintain_environments=stalled_maintenance),
        environment_snapshots=SimpleNamespace(maintain=AsyncMock(return_value=None)),
        reap_expired=AsyncMock(return_value=[]),
        reap_stalled_session_forks=AsyncMock(return_value=[]),
    )
    store = OneFake(inner)
    maintenance = asyncio.create_task(
        run_environment_maintenance(
            partial_storage(
                environments=inner.environments,
                environment_snapshots=inner.environment_snapshots,
            ),
            interval_seconds=0.001,
            deadline_seconds=1,
        ),
        name="stalled-environment-maintenance",
    )
    reaper = asyncio.create_task(reap_expired_attempts(store, interval_seconds=0.001))
    try:
        async with asyncio.timeout(0.5):
            await maintenance_started.wait()
            while not inner.reap_expired.await_count:
                await asyncio.sleep(0.001)
    finally:
        reaper.cancel()
        maintenance.cancel()
        await asyncio.gather(reaper, maintenance, return_exceptions=True)

    assert inner.reap_expired.await_count


async def test_given_up_forks_are_looked_for_beside_the_reaper() -> None:
    """At once after a start, and again after a pass that failed."""
    asked_again = asyncio.Event()

    async def given_up_session_forks() -> list[dict[str, Any]]:
        if inner.given_up_session_forks.await_count < 2:
            raise RuntimeError("the database went away")
        asked_again.set()
        return []

    inner = SimpleNamespace(
        reap_expired=AsyncMock(return_value=[]),
        reap_stalled_session_forks=AsyncMock(return_value=[]),
        given_up_session_forks=AsyncMock(side_effect=given_up_session_forks),
    )
    task = asyncio.create_task(reap_expired_attempts(OneFake(inner), interval_seconds=0.001))
    try:
        await asyncio.wait_for(asked_again.wait(), 10)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
