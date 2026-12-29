"""Notification retention runs outside the owner read path."""

from __future__ import annotations

import asyncio

import pytest
from tests.support.storage import partial_storage

from cloud_agent.domain.loop_passes import PassRecord
from cloud_agent.workers import notification_maintenance


class _Maintenance:
    def __init__(self, results: list[int | Exception]) -> None:
        self.results = iter(results)
        self.limits: list[int] = []
        self.adoptions: list[bool | Exception] = [True]
        self.adopted = 0

    async def adopt_restored_markers(self) -> bool:
        self.adopted += 1
        result = self.adoptions.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    async def prune_notification_changes(self, *, limit: int = 500) -> int:
        self.limits.append(limit)
        result = next(self.results)
        if isinstance(result, Exception):
            raise result
        return result


@pytest.mark.asyncio
async def test_failure_is_contained_and_the_next_pass_still_runs(monkeypatch, caplog):
    maintenance = _Maintenance([RuntimeError("database unavailable"), 0])

    async def run_twice(_interval, *passes):
        await passes[0]()
        await passes[0]()

    monkeypatch.setattr(notification_maintenance, "run_every", run_twice)

    await notification_maintenance.run_notification_maintenance(
        partial_storage(notification_maintenance=maintenance)
    )

    assert maintenance.limits == [500, 500]
    assert "Notification marker maintenance sweep failed" in caplog.text


@pytest.mark.asyncio
async def test_each_pass_drains_full_batches(monkeypatch):
    maintenance = _Maintenance([500, 500, 123])

    async def run_once(_interval, *passes):
        await passes[0]()

    monkeypatch.setattr(notification_maintenance, "run_every", run_once)

    await notification_maintenance.run_notification_maintenance(
        partial_storage(notification_maintenance=maintenance)
    )

    assert maintenance.limits == [500, 500, 500]


@pytest.mark.asyncio
async def test_restored_markers_are_adopted_at_the_start_until_none_is_left(monkeypatch, caplog):
    """After a failure and after a row that another transaction held; the pruning goes on."""
    monkeypatch.setattr(notification_maintenance, "INTERVAL_S", 0)
    maintenance = _Maintenance([])
    maintenance.adoptions = [RuntimeError("database unavailable"), False, True]
    waited: list[float] = []

    async def first_round_waits(interval, _prune):
        waited.append(interval)
        await asyncio.sleep(0.05)

    monkeypatch.setattr(notification_maintenance, "run_every", first_round_waits)

    await notification_maintenance.run_notification_maintenance(
        partial_storage(notification_maintenance=maintenance)
    )

    assert (maintenance.adopted, len(waited)) == (3, 1)
    assert "Restored marker adoption failed" in caplog.text


@pytest.mark.asyncio
async def test_a_failing_adoption_leaves_the_prunings_health_alone(monkeypatch):
    monkeypatch.setattr(notification_maintenance, "INTERVAL_S", 0.001)
    now = 0.0
    record = PassRecord(lambda: now)
    now = 100.0

    class Failing(_Maintenance):
        async def adopt_restored_markers(self) -> bool:
            self.adopted += 1
            raise RuntimeError("table is locked")

        async def prune_notification_changes(self, *, limit: int = 500) -> int:
            return 0

    maintenance = Failing([])
    loop = record.run(
        lambda: asyncio.create_task(
            notification_maintenance.run_notification_maintenance(
                partial_storage(notification_maintenance=maintenance)
            )
        )
    )
    async with asyncio.timeout(5):
        while record.age() or maintenance.adopted < 2:
            await asyncio.sleep(0.001)
    loop.cancel()
    with pytest.raises(asyncio.CancelledError):
        await loop
