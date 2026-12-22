"""An environment run is announced to the idle hosts once what queued it has committed.

Two writers queue one: an owner's test (``create_environment_run``) and a
prebuild (``queue_prebuild``). Each tells its process's change wakes after its
transaction commits, and that wakes an idle host that claims environment runs
and names the run in every other host's next wait answer. Idle hosts no longer
ask every five seconds, so a run the writers do not announce waits for the
hosts' minute. What these pin is that each writer announces exactly the run it
queued, only once another connection can claim it, and nothing when it queued
none, and that the announcement reaches a waiting host through the listener.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import pytest
from tests.support.change_wakes import RecordedWakes
from tests.support.db import db_config
from tests.support.environment_snapshots import (
    SOURCE,
    enable_archives as _enable_archives,
    environment_binding as _binding,
    host as _host,
)
from tests.support.environments import save as _save

from cloud_agent.environments.environments import EnvironmentBusy
from cloud_agent.storage.assembly import Storage
from cloud_agent.workers.notifications import listen
from cloud_agent.workers.work_signal import WorkSignal

if TYPE_CHECKING:
    from collections.abc import Iterable

    import asyncpg

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


class _ClaimableWakes(RecordedWakes):
    """Records each run announced, and its state as another connection read it then."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        super().__init__()
        self._pool = pool
        self.states: list[str | None] = []

    async def committed(
        self,
        *,
        job_events: Iterable[str] = (),
        owner_changes: Iterable[Any] = (),
        environment_runs: Iterable[str] = (),
    ) -> None:
        runs = list(environment_runs)
        await super().committed(
            job_events=job_events, owner_changes=owner_changes, environment_runs=runs
        )
        async with self._pool.acquire() as conn:
            for run_id in runs:
                self.states.append(
                    await conn.fetchval(
                        "SELECT state FROM agent_environment_runs WHERE id = $1", run_id
                    )
                )


@pytest.fixture
def wakes(job_pool):
    return _ClaimableWakes(job_pool)


@pytest.fixture
def store(job_pool, wakes):
    return Storage(job_pool, wakes)


def _test_queuer(store: Storage, environment_id: str):
    async def queue(key: str) -> dict[str, Any]:
        return await store.environments.create_environment_run(
            "alice",
            repo="org/repo",
            base_sha="a" * 40,
            selection={"environment_id": environment_id, "environment_id_provided": True},
            key=key,
        )

    return queue


async def test_a_queued_test_is_announced_once_it_has_committed(store, wakes, monkeypatch):
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "environment-test-key")
    queue = _test_queuer(store, (await _save(store))["id"])

    run = await queue("request")

    assert wakes.environment_runs == [run["id"]]
    assert wakes.states == ["queued"], "announced only once another connection can claim it"
    wakes.clear()
    assert (await queue("request"))["id"] == run["id"]
    with pytest.raises(EnvironmentBusy):
        await queue("another")
    assert wakes.environment_runs == [], "a replay or a refusal queued nothing"


async def test_a_queued_prebuild_is_announced_once_it_has_committed(
    store, wakes, job_pool, monkeypatch
):
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "environment-test-key")
    await _enable_archives(store)
    await _host(store)
    binding = await _binding(store, job_pool, await _save(store, script="npm ci"))
    wakes.clear()

    async def queue() -> str | None:
        return await store.environment_snapshots.queue_prebuild(
            user_id="alice", binding_id=binding, repo="org/repo", base_sha=SOURCE
        )

    snapshot_id = await queue()

    assert snapshot_id is not None
    async with job_pool.acquire() as conn:
        run_id = await conn.fetchval(
            "SELECT run_id FROM agent_environment_snapshots WHERE id = $1", snapshot_id
        )
    assert wakes.environment_runs == [run_id]
    assert wakes.states == ["queued"]
    wakes.clear()
    assert await queue() is None, "one build of an installation at a time"
    assert wakes.environment_runs == []


async def test_a_queued_test_wakes_a_waiting_environment_host_through_the_listener(
    job_pool, monkeypatch
):
    """Without a process notifier the store notifies at once, as every other process hears it."""
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "environment-test-key")
    config = db_config()
    dsn = (
        f"postgresql://{quote(str(config['user']), safe='')}:"
        f"{quote(str(config['password']), safe='')}@{config['host']}:{config['port']}/"
        f"{config['database']}"
    )
    store = Storage(job_pool)
    queue = _test_queuer(store, (await _save(store))["id"])
    signal = WorkSignal()
    before_listening = signal.token_for("runner-a")
    listener = asyncio.create_task(listen(dsn, (signal,)))
    parked: asyncio.Task[str] | None = None
    try:
        # The listener announces itself once it is listening.
        await asyncio.wait_for(signal.wait(before_listening, 10, host="runner-a"), 10)
        signal.environment_claim_answered("runner-a", claimed=None)
        held, announced = signal.token_for("runner-a"), signal.environment_token()
        parked = asyncio.create_task(signal.wait(held, 30, host="runner-a"))
        await asyncio.sleep(0)

        run = await queue("request")

        assert await asyncio.wait_for(parked, 5) == held, "no turn changed"
        assert signal.environment_token() != announced
        signal.environment_claim_answered("runner-a", claimed=run["id"])
        assert signal.environment_token() == announced, "the run taken is named no more"
    finally:
        if parked is not None:
            parked.cancel()
        listener.cancel()
        with pytest.raises(asyncio.CancelledError):
            await listener
