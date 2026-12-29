"""Notification retention runs outside the owner read path."""

from __future__ import annotations

import pytest

from cloud_agent.workers import notification_maintenance


class _Maintenance:
    def __init__(self, results: list[int | Exception]) -> None:
        self.results = iter(results)
        self.limits: list[int] = []
        self.adoptions: list[int | Exception] = [0]
        self.adopted = 0

    async def adopt_restored_markers(self) -> int:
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

    await notification_maintenance.run_notification_maintenance(maintenance)

    assert maintenance.limits == [500, 500]
    assert "Notification marker maintenance sweep failed" in caplog.text


@pytest.mark.asyncio
async def test_each_pass_drains_full_batches(monkeypatch):
    maintenance = _Maintenance([500, 500, 123])

    async def run_once(_interval, *passes):
        await passes[0]()

    monkeypatch.setattr(notification_maintenance, "run_every", run_once)

    await notification_maintenance.run_notification_maintenance(maintenance)

    assert maintenance.limits == [500, 500, 500]


@pytest.mark.asyncio
async def test_restored_markers_are_adopted_once_at_the_start(monkeypatch):
    """Without waiting for the first round; one that fails is made again in the next."""
    maintenance = _Maintenance([])
    maintenance.adoptions = [RuntimeError("database unavailable"), 3]
    adopted_before_the_first_round = []

    async def run_twice(_interval, _prune, adopt):
        adopted_before_the_first_round.append(maintenance.adopted)
        assert await adopt()
        assert await adopt()

    monkeypatch.setattr(notification_maintenance, "run_every", run_twice)

    await notification_maintenance.run_notification_maintenance(maintenance)

    assert adopted_before_the_first_round == [1]
    assert maintenance.adopted == 2
