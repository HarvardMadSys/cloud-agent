"""A loop that runs at once, hands each failure to its caller, and keeps going."""

from __future__ import annotations

import asyncio
import sys

import pytest

from cloud_agent.workers.periodic import run_now_and_every


async def test_runs_at_once_reports_failures_and_keeps_running():
    calls = 0
    done = asyncio.Event()
    failures: list[tuple[Exception, bool]] = []

    async def operation() -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("temporary")
        if calls == 3:
            done.set()

    def on_failure(exc: Exception) -> None:
        # Called inside the ``except``, so the failure's traceback can be logged.
        failures.append((exc, sys.exc_info()[1] is exc))

    # The interval is far longer than the test: the first run must not wait for it.
    first = asyncio.create_task(run_now_and_every(3600.0, operation, on_failure))
    try:
        await asyncio.sleep(0)
        assert calls == 1
    finally:
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first

    calls = 0
    failures.clear()
    task = asyncio.create_task(run_now_and_every(0.001, operation, on_failure))
    try:
        await asyncio.wait_for(done.wait(), timeout=30)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert calls == 3
    assert len(failures) == 1
    exc, active = failures[0]
    assert isinstance(exc, RuntimeError)
    assert active
