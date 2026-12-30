"""Host capacity against a real Postgres: the guard, the epoch, and the minute."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio

from cloud_agent.domain.host_pool import HOST_ONLINE, hash_secret
from cloud_agent.schemas.capacity_protocol import (
    CapacityHistoryPointWrite,
    HostCapacityReport,
    bucket_for,
)
from cloud_agent.storage.assembly import Storage
from cloud_agent.storage.repositories import host_pool as host_pool_repository
from cloud_agent.storage.repositories.host_capacity import (
    PostgresHostCapacityRepository,
    insert_capacity_history_point,
)

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


@pytest_asyncio.fixture
async def store(db):
    """Everything else this test needs, to enrol a host and beat for it."""
    return Storage(db)


@pytest_asyncio.fixture
async def capacity(db):
    """The capability under test, on the repository that now owns it."""
    return PostgresHostCapacityRepository(db)


def capacity_block(
    sample_id: str = "00000000-0000-4000-8000-000000000001",
    *,
    age_ms: int = 120,
    cpu_percent: float | None = 37.2,
    cpu_missing: str | None = None,
) -> dict:
    """A validated block, exactly the shape the API hands the store."""
    report = HostCapacityReport.model_validate(
        {
            "schema_version": 1,
            "sample_id": sample_id,
            "sample_age_ms": age_ms,
            "linux_boot_id": "00000000-0000-4000-8000-000000000002",
            "source": "linux_host_proc_and_docker_list",
            "cpu_percent": cpu_percent,
            "cpu_logical_count": 32,
            "cpu_window_seconds": None if cpu_percent is None else 30.0,
            "memory_total_bytes": 128 * 1024**3,
            "memory_available_bytes": 86 * 1024**3,
            "inventory": {
                "namespace": "staging-agent",
                "status": "available",
                "running": 3,
                "stopped": 7,
                "other_states": {
                    "created": 0,
                    "paused": 0,
                    "restarting": 0,
                    "removing": 0,
                    "dead": 0,
                },
                "reason": None,
            },
            "missing": {"cpu": cpu_missing, "memory": None},
        }
    )
    return report.model_dump(mode="json")


async def _enrol(store: Storage, host: str = "runner-a", *, credential: str | None = None) -> str:
    """Register a host and return the credential hash it now holds."""
    digest = hash_secret(credential or f"cred-{host}")
    await store.host_pool.register_host(
        host=host,
        credential_hash=digest,
        slots_total=3,
        sandbox_manager_url="http://sandbox_manager:8092",
    )
    return digest


#: A sample this old belongs to a minute that has ended, which is where the
#: history read stops: it leaves out the minute in progress. Still young enough
#: to be kept for the curve.
_ENDED_MINUTE_AGE_MS = 60_000


async def _beat(
    store: Storage,
    host: str,
    digest: str,
    *,
    block: dict | None = None,
    age_ms: int | None = None,
) -> None:
    """One heartbeat, with or without a capacity block."""
    await store.host_pool.record_host_heartbeat(
        host=host,
        credential_hash=digest,
        capacity=block,
        capacity_sample_age_ms=age_ms,
        slots_total=3,
    )


async def test_an_accepted_block_round_trips_into_the_row_and_the_history(
    store, capacity: PostgresHostCapacityRepository
):
    """The request that takes the sample is what puts it in the chart, too."""
    digest = await _enrol(store)
    await _beat(store, "runner-a", digest, block=capacity_block(), age_ms=_ENDED_MINUTE_AGE_MS)

    (host,) = await store.host_pool.list_runner_hosts()
    assert host["capacity_epoch"] is not None
    assert host["capacity_snapshot"]["cpu_percent"] == pytest.approx(37.2)
    # sampled_at is derived from the server's receipt time, not the runner's
    # clock: the two come from one clock that cannot jump.
    assert host["capacity_received_at"] is not None
    age = (host["capacity_received_at"] - host["capacity_sampled_at"]).total_seconds()
    assert age == pytest.approx(_ENDED_MINUTE_AGE_MS / 1000, abs=0.5)

    history = await capacity.host_capacity_history(host="runner-a", range_seconds=3600)
    assert history is not None
    (point,) = history["rows"]
    assert point["cpu_percent"] == pytest.approx(37.2)
    assert point["memory_total_bytes"] == 128 * 1024**3
    # The instant is the one the accepting write stamped the row with, not one
    # derived a second time from the same age: the point and the current
    # reading are the same observation, and they say so.
    assert point["sampled_at"] == host["capacity_sampled_at"]
    assert point["bucket_at"] == bucket_for(host["capacity_sampled_at"])

    # A heartbeat without a block leaves the last one alone.
    await _beat(store, "runner-a", digest)
    (listed,) = await store.host_pool.list_runner_hosts()
    assert listed["capacity_snapshot"] is not None


async def test_a_replayed_sample_is_not_a_new_observation_in_either_place(
    store, capacity: PostgresHostCapacityRepository
):
    """A retried heartbeat refreshes no timestamp and adds no second point."""
    digest = await _enrol(store)
    await _beat(store, "runner-a", digest, block=capacity_block(), age_ms=_ENDED_MINUTE_AGE_MS)
    (first,) = await store.host_pool.list_runner_hosts()

    await _beat(store, "runner-a", digest, block=capacity_block(), age_ms=100)
    (second,) = await store.host_pool.list_runner_hosts()

    assert second["capacity_sampled_at"] == first["capacity_sampled_at"]
    assert second["capacity_received_at"] == first["capacity_received_at"]
    history = await capacity.host_capacity_history(host="runner-a", range_seconds=3600)
    assert history is not None
    assert len(history["rows"]) == 1


async def test_an_older_observation_cannot_overwrite_a_younger_one(store):
    digest = await _enrol(store)
    await _beat(store, "runner-a", digest, block=capacity_block(age_ms=100), age_ms=100)
    (younger,) = await store.host_pool.list_runner_hosts()

    await _beat(
        store,
        "runner-a",
        digest,
        block=capacity_block(
            "00000000-0000-4000-8000-000000000009", age_ms=60_000, cpu_percent=9.9
        ),
        age_ms=60_000,
    )
    (after,) = await store.host_pool.list_runner_hosts()

    assert after["capacity_sampled_at"] == younger["capacity_sampled_at"]
    assert after["capacity_snapshot"]["cpu_percent"] == pytest.approx(37.2)


async def test_a_late_write_from_a_replaced_credential_is_refused(store):
    """The race the credential predicate exists for."""
    stale_digest = await _enrol(store, "runner-a")
    fresh_digest = await _enrol(store, "runner-a", credential="cred-runner-a-rebuilt")
    assert stale_digest != fresh_digest

    await _beat(store, "runner-a", stale_digest, block=capacity_block(), age_ms=120)

    row = await store.host_pool.get_host(host="runner-a")
    assert row is not None
    (listed,) = await store.host_pool.list_runner_hosts()
    assert listed["capacity_snapshot"] is None
    assert listed["capacity_sampled_at"] is None
    assert listed["last_heartbeat_at"] is None

    # And the credential that is actually held still works.
    await _beat(store, "runner-a", fresh_digest, block=capacity_block(), age_ms=120)
    (listed,) = await store.host_pool.list_runner_hosts()
    assert listed["capacity_snapshot"] is not None


async def test_re_enrollment_clears_the_observation_and_rotates_the_epoch(store):
    digest = await _enrol(store)
    await _beat(store, "runner-a", digest, block=capacity_block(), age_ms=120)
    (before,) = await store.host_pool.list_runner_hosts()

    await _enrol(store, "runner-a")

    (after,) = await store.host_pool.list_runner_hosts()
    assert after["capacity_snapshot"] is None
    assert after["capacity_sampled_at"] is None
    assert after["capacity_epoch"] != before["capacity_epoch"]


async def test_every_reported_sample_lands_even_across_a_minute(
    db, store, capacity: PostgresHostCapacityRepository
):
    """The regression this write path exists for."""
    digest = await _enrol(store)
    await _beat(
        store,
        "runner-a",
        digest,
        block=capacity_block("00000000-0000-4000-8000-00000000000a"),
        age_ms=80_000,
    )
    await _beat(
        store,
        "runner-a",
        digest,
        block=capacity_block("00000000-0000-4000-8000-00000000000b"),
        age_ms=20_000,
    )

    # The table rather than the history read: the newer sample can still be in
    # the minute in progress, which the read leaves out.
    async with db.acquire() as conn:
        rows = await conn.fetch(
            "SELECT bucket_at FROM agent_host_capacity_history WHERE host = $1 ORDER BY bucket_at",
            "runner-a",
        )
    buckets = [row["bucket_at"] for row in rows]
    # Two minutes, in order, neither of them the other: which two depends on
    # when the clock ran, and that is not what this is about.
    assert len(buckets) == 2
    assert buckets[0] < buckets[1]


async def test_an_observation_too_old_for_a_curve_is_still_the_current_reading(
    store, capacity: PostgresHostCapacityRepository
):
    """A stalled sampler reports a real measurement, just not this minute's."""
    digest = await _enrol(store)
    await _beat(store, "runner-a", digest, block=capacity_block(), age_ms=120_000)

    (host,) = await store.host_pool.list_runner_hosts()
    assert host["capacity_snapshot"]["cpu_percent"] == pytest.approx(37.2)
    history = await capacity.host_capacity_history(host="runner-a", range_seconds=3600)
    assert history is not None
    assert history["rows"] == []


async def test_a_history_row_the_database_refuses_cannot_cost_the_live_reading(
    store, capacity: PostgresHostCapacityRepository, monkeypatch
):
    """The same savepoint argument as the heartbeat's, one level further in."""

    async def refuse(conn, **_kwargs) -> bool:
        await conn.execute("SELECT 1 FROM a_table_that_does_not_exist")
        return False

    monkeypatch.setattr(host_pool_repository, "insert_capacity_history_point", refuse)
    digest = await _enrol(store)

    await _beat(store, "runner-a", digest, block=capacity_block(), age_ms=100)

    (host,) = await store.host_pool.list_runner_hosts()
    assert host["capacity_snapshot"]["cpu_percent"] == pytest.approx(37.2)
    assert host["last_heartbeat_at"] is not None
    history = await capacity.host_capacity_history(host="runner-a", range_seconds=3600)
    assert history is not None
    assert history["rows"] == []


async def _record_point(
    db,
    store: Storage,
    host: str,
    *,
    minutes_ago: int = 1,
    now: datetime | None = None,
    sample_id: str = "00000000-0000-4000-8000-0000000000aa",
    cpu_percent: float | None = 37.2,
    cpu_missing_reason: str | None = None,
) -> bool:
    """Record one history point for ``host``, at an offset from now.

    Directly, rather than through a heartbeat, wherever a test needs a point in
    a minute it chooses: a heartbeat's minute is whatever the clock says when
    it runs, and a test that asserted on two of them would fail whenever a
    minute happened to turn over between the two calls. For the same reason a
    test that needs several points passes the ``now`` they are all counted from.
    The default is the minute that just ended, because the history read leaves
    out the minute in progress.
    """
    # The epoch is read off the pool projection, which is the only read that
    # carries the capacity columns.
    host_row = next(row for row in await store.host_pool.list_runner_hosts() if row["host"] == host)
    sampled_at = (now or datetime.now(UTC)) - timedelta(minutes=minutes_ago)
    async with db.acquire() as conn:
        return await insert_capacity_history_point(
            conn,
            host=host,
            capacity_epoch=host_row["capacity_epoch"],
            point=CapacityHistoryPointWrite(
                bucket_at=bucket_for(sampled_at),
                sampled_at=sampled_at,
                sample_id=sample_id,
                linux_boot_id="00000000-0000-4000-8000-000000000002",
                cpu_percent=cpu_percent,
                cpu_logical_count=32 if cpu_percent is not None else None,
                cpu_window_seconds=30.0 if cpu_percent is not None else None,
                cpu_missing_reason=cpu_missing_reason,
                memory_total_bytes=128 * 1024**3,
                memory_available_bytes=86 * 1024**3,
                memory_missing_reason=None,
            ),
        )


async def test_one_minute_keeps_the_first_observation_selected(
    db, store, capacity: PostgresHostCapacityRepository
):
    """Three replicas report the same minute; the chart must not wobble."""
    await _enrol(store)
    now = datetime.now(UTC)
    assert await _record_point(db, store, "runner-a", now=now, cpu_percent=10.0) is True
    assert (
        await _record_point(
            db,
            store,
            "runner-a",
            now=now,
            sample_id="00000000-0000-4000-8000-0000000000bb",
            cpu_percent=90.0,
        )
        is False
    )

    history = await capacity.host_capacity_history(host="runner-a", range_seconds=3600)
    assert history is not None
    assert len(history["rows"]) == 1
    assert history["rows"][0]["cpu_percent"] == pytest.approx(10.0)


async def test_a_cpu_gap_still_stores_its_memory_half(
    store, capacity: PostgresHostCapacityRepository
):
    """A CPU that is warming up must not hide a perfectly good memory reading."""
    digest = await _enrol(store)
    await _beat(
        store,
        "runner-a",
        digest,
        block=capacity_block(cpu_percent=None, cpu_missing="warming_up"),
        age_ms=_ENDED_MINUTE_AGE_MS,
    )

    history = await capacity.host_capacity_history(host="runner-a", range_seconds=3600)
    assert history is not None
    (point,) = history["rows"]
    assert point["cpu_percent"] is None
    assert point["cpu_missing_reason"] == "warming_up"
    assert point["memory_total_bytes"] == 128 * 1024**3


async def test_history_is_scoped_to_the_current_epoch(
    db, store, capacity: PostgresHostCapacityRepository
):
    """A rebuilt machine keeps its name; the old curve is not its curve."""
    await _enrol(store)
    await _record_point(db, store, "runner-a", cpu_percent=11.0)

    await _enrol(store, "runner-a")
    await _record_point(
        db,
        store,
        "runner-a",
        sample_id="00000000-0000-4000-8000-0000000000dd",
        cpu_percent=88.0,
    )

    history = await capacity.host_capacity_history(host="runner-a", range_seconds=3600)
    assert history is not None
    assert [row["cpu_percent"] for row in history["rows"]] == [pytest.approx(88.0)]


async def test_history_can_leave_out_the_rows_a_reader_already_has(
    db, store, capacity: PostgresHostCapacityRepository
):
    await _enrol(store)
    now = datetime.now(UTC)
    for ago in (4, 3, 2):
        await _record_point(
            db,
            store,
            "runner-a",
            now=now,
            minutes_ago=ago,
            sample_id=f"00000000-0000-4000-8000-0000000000{ago:02d}",
        )
    second = bucket_for(now) - timedelta(minutes=3)

    history = await capacity.host_capacity_history(
        host="runner-a", range_seconds=3600, points_since=second + timedelta(seconds=20)
    )

    assert history is not None
    assert history["points_from"] == second
    assert [row["bucket_at"] for row in history["rows"]] == [
        second,
        second + timedelta(minutes=1),
    ]
    assert history["until"] - history["since"] == timedelta(hours=1)


async def test_a_host_with_no_history_is_an_empty_window_not_a_missing_host(
    store, capacity: PostgresHostCapacityRepository
):
    await _enrol(store)
    history = await capacity.host_capacity_history(host="runner-a", range_seconds=3600)
    assert history is not None
    assert history["rows"] == []
    assert history["capacity_epoch"] is not None
    assert await capacity.host_capacity_history(host="nobody", range_seconds=3600) is None


async def test_pruning_removes_only_expired_rows_and_is_bounded(
    db, store, capacity: PostgresHostCapacityRepository
):
    await _enrol(store)
    now = datetime.now(UTC)
    for index in range(4):
        await _record_point(
            db,
            store,
            "runner-a",
            now=now,
            minutes_ago=index + 1,
            sample_id=f"00000000-0000-4000-8000-0000000000{index:02d}",
        )

    assert await capacity.prune_capacity_history(older_than_seconds=3600, limit=2000) == 0
    assert await capacity.prune_capacity_history(older_than_seconds=0, limit=2) == 2
    history = await capacity.host_capacity_history(host="runner-a", range_seconds=86400)
    assert history is not None
    assert len(history["rows"]) == 2


async def test_removing_a_host_keeps_its_history(
    db, store, capacity: PostgresHostCapacityRepository
):
    """``Remove`` revokes a credential; it does not rewrite the record."""
    await _enrol(store)
    await _record_point(db, store, "runner-a")

    assert await store.host_pool.remove_host(host="runner-a") == "ok"

    history = await capacity.host_capacity_history(host="runner-a", range_seconds=3600)
    assert history is not None
    assert len(history["rows"]) == 1


async def test_forgetting_a_host_takes_its_history_with_it(
    db, store, capacity: PostgresHostCapacityRepository
):
    """The one hard delete in the lifecycle, and the graph goes with it."""
    await _enrol(store)
    await _record_point(db, store, "runner-a")
    (row,) = await store.host_pool.list_runner_hosts()
    epoch = row["capacity_epoch"]

    assert await store.host_pool.forget_runner_host(host="runner-a") == "deleted"

    assert await capacity.host_capacity_history(host="runner-a", range_seconds=3600) is None
    async with db.acquire() as conn:
        remaining = await conn.fetchval(
            "SELECT count(*) FROM agent_host_capacity_history WHERE capacity_epoch = $1", epoch
        )
    assert remaining == 0


async def test_a_block_the_database_refuses_cannot_roll_back_the_heartbeat(store):
    """The liveness half of a heartbeat is not hostage to the monitoring half."""
    digest = await _enrol(store)
    poisoned = {
        "sample_id": "00000000-0000-4000-8000-000000000001",
        "inventory": {"namespace": "staging-agent\u0000evil"},
    }

    await store.host_pool.record_host_heartbeat(
        host="runner-a",
        credential_hash=digest,
        capacity=poisoned,
        capacity_sample_age_ms=100,
        slots_total=9,
    )

    row = await store.host_pool.get_host(host="runner-a")
    assert row is not None
    assert row["slots_total"] == 9
    assert row["last_heartbeat_at"] is not None
    assert row["status"] == HOST_ONLINE
    (listed,) = await store.host_pool.list_runner_hosts()
    assert listed["capacity_snapshot"] is None


async def test_the_history_endpoint_maps_real_database_rows(db, store):
    """The route's own mapping, over the types a real database hands back."""
    from cloud_agent.api import admin_hosts

    await _enrol(store)
    assert await _record_point(db, store, "runner-a") is True

    response = await admin_hosts.get_agent_runner_host_capacity_history(
        host="runner-a", window="1h", store=store
    )

    assert response.host == "runner-a"
    assert response.capacity_epoch is not None
    observed = [point for point in response.points if point.sampled_at is not None]
    assert len(observed) == 1
    assert observed[0].linux_boot_id == "00000000-0000-4000-8000-000000000002"
    assert observed[0].cpu_percent == pytest.approx(37.2)
    assert observed[0].memory_used_bytes == 128 * 1024**3 - 86 * 1024**3
    # Every bucket nobody observed is still a hole, not a zero.
    assert all(point.cpu_percent is None for point in response.points if point.sampled_at is None)


async def test_an_authenticated_host_carries_the_cpus_it_last_reported(store):
    """What the control plane chooses the host to wake by, without the whole snapshot."""
    digest = await _enrol(store)
    row = await store.host_pool.authenticate_host(host="runner-a", credential_hash=digest)
    assert row is not None and row["cpu_logical_count"] is None

    await _beat(store, "runner-a", digest, block=capacity_block(), age_ms=120)
    row = await store.host_pool.authenticate_host(host="runner-a", credential_hash=digest)
    assert row is not None and row["cpu_logical_count"] == 32
    assert "capacity_snapshot" not in row

    unread = {**capacity_block("00000000-0000-4000-8000-000000000003"), "cpu_logical_count": None}
    await _beat(store, "runner-a", digest, block=unread, age_ms=1)
    row = await store.host_pool.authenticate_host(host="runner-a", credential_hash=digest)
    assert row is not None and row["cpu_logical_count"] is None
