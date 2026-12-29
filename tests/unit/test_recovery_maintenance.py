"""Queue and goal recovery cannot hold up attempt lease recovery."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from cloud_agent.settings import integer_setting
from cloud_agent.workers import attempts, recovery_maintenance
from cloud_agent.workers.periodic import run_every


def _reaper_store(attempt_reaped: asyncio.Event) -> SimpleNamespace:
    async def reap_expired(*, max_attempts: int) -> list[object]:
        assert max_attempts == integer_setting("max_attempts")
        attempt_reaped.set()
        return []

    return SimpleNamespace(
        host_pool=object(),
        residency=object(),
        attachments=SimpleNamespace(purge_stale_staged=_noop),
        attempt_commands=SimpleNamespace(reap_expired=reap_expired),
        session_fork=SimpleNamespace(reap_stalled_session_forks=_empty),
    )


async def _noop(*_args: object, **_kwargs: object) -> None:
    return None


async def _empty() -> list[object]:
    return []


async def _no_goals(**_kwargs: object) -> dict[str, list[str]]:
    return {"rearmed": [], "stalled": []}


@pytest.mark.parametrize("blocked_pass", ["repair of goals", "sweep over the chats"])
async def test_blocked_recovery_does_not_delay_attempt_reaping(
    monkeypatch: pytest.MonkeyPatch, blocked_pass: str
) -> None:
    operation_started = asyncio.Event()
    operation_cancelled = asyncio.Event()
    attempt_reaped = asyncio.Event()
    monkeypatch.setattr(attempts, "_reap_offline_hosts", _noop)
    monkeypatch.setattr(attempts, "_reap_lapsed_residencies", _noop)
    monkeypatch.setattr(attempts, "_cleanup_reaped_shared_residencies", _noop)
    monkeypatch.setattr(recovery_maintenance, "REAP_INTERVAL_S", 0.001)

    async def block(*_args: object, **_kwargs: object) -> None:
        operation_started.set()
        try:
            await asyncio.Event().wait()
        finally:
            operation_cancelled.set()

    store = _reaper_store(attempt_reaped)
    repair = block if blocked_pass == "repair of goals" else _no_goals
    store.goals = SimpleNamespace(sweep_goal_scheduling=repair)
    store.conversation_queries = SimpleNamespace(chats_to_advance=block)
    maintenance = recovery_maintenance.run_conversation_advance(store, github_app=None, owners=None)

    maintenance_task = asyncio.create_task(maintenance)
    reaper_task = asyncio.create_task(attempts._run_attempt_reaper(store, interval_seconds=0.001))
    try:
        await asyncio.wait_for(operation_started.wait(), timeout=1)
        await asyncio.wait_for(attempt_reaped.wait(), timeout=1)
    finally:
        maintenance_task.cancel()
        reaper_task.cancel()
        await asyncio.gather(maintenance_task, reaper_task, return_exceptions=True)

    assert operation_cancelled.is_set()


async def test_a_hanging_sweep_over_the_chats_does_not_hold_up_the_reaper(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The next lease pass never waits on a chat with something to do."""
    monkeypatch.setattr(attempts, "_reap_offline_hosts", _noop)
    monkeypatch.setattr(attempts, "_reap_lapsed_residencies", _noop)
    monkeypatch.setattr(attempts, "_cleanup_reaped_shared_residencies", _noop)
    passes = 0
    second_pass = asyncio.Event()

    async def reap_expired(*, max_attempts: int) -> list[object]:
        nonlocal passes
        passes += 1
        if passes == 2:
            second_pass.set()
        return []

    async def hang(**_kwargs: object) -> list[str]:
        await asyncio.Event().wait()
        return []

    store = _reaper_store(asyncio.Event())
    store.attempt_commands = SimpleNamespace(reap_expired=reap_expired)
    store.conversation_queries = SimpleNamespace(chats_to_advance=hang)

    reaper_task = asyncio.create_task(attempts._run_attempt_reaper(store, interval_seconds=0.001))
    try:
        await asyncio.wait_for(second_pass.wait(), timeout=1)
    finally:
        reaper_task.cancel()
        await asyncio.gather(reaper_task, return_exceptions=True)


async def test_timed_out_maintenance_retries_on_the_next_pass(
    caplog: pytest.LogCaptureFixture,
) -> None:
    timed_out = asyncio.Event()
    retried = asyncio.Event()
    calls = 0

    async def operation() -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            try:
                await asyncio.Event().wait()
            finally:
                timed_out.set()
        retried.set()

    caplog.set_level("WARNING", logger="cloud_agent.app")
    task = asyncio.create_task(
        run_every(0.001, recovery_maintenance._recovery("maintenance_probe", operation, 0.01))
    )
    try:
        await asyncio.wait_for(retried.wait(), timeout=1)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    assert timed_out.is_set()
    assert any(
        getattr(record, "event", None) == "agent_maintenance_probe_timeout"
        for record in caplog.records
    )
