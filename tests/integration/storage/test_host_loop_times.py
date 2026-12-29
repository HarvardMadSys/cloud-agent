"""When each loop of a host last succeeded: kept by its heartbeats, and read for the metrics."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING

import pytest

from cloud_agent.domain.host_pool import (
    HOST_DISABLED,
    HOST_DRAINING,
    HOST_ENROLLING,
    HOST_OFFLINE,
    HOST_ONLINE,
)
from cloud_agent_shared.host_loops import MAX_LOOP_AGE_S

if TYPE_CHECKING:
    from collections.abc import Mapping

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _register(store, host: str = "runner-a") -> None:
    await store.host_pool.register_host(host=host, credential_hash=host)


async def _beat(store, loops: Mapping[str, int | None] | None, host: str = "runner-a") -> None:
    assert await store.host_pool.record_host_heartbeat(host=host, host_loops=loops) is not None


async def _ages(pool, host: str = "runner-a") -> dict[str, int]:
    """How long ago each stored success was."""
    row = await pool.fetchrow(
        "SELECT host_loops, EXTRACT(EPOCH FROM NOW())::float8 AS now "
        "FROM agent_runner_hosts WHERE host = $1",
        host,
    )
    return {name: round(row["now"] - at) for name, at in json.loads(row["host_loops"]).items()}


async def _pass_time(pool, seconds: int) -> None:
    """As if every stored time had been stored ``seconds`` ago."""
    await pool.execute(
        "UPDATE agent_runner_hosts SET host_loops = COALESCE((SELECT jsonb_object_agg("
        "key, value::text::bigint - $1::bigint) FROM jsonb_each(host_loops)), '{}')",
        seconds,
    )


def _about(age: int) -> object:
    # The tests' reads come up to some seconds after the heartbeat.
    return pytest.approx(age + 10, abs=11)


async def test_a_heartbeat_stores_this_clocks_time_less_the_age(job_pool, job_store) -> None:
    await _register(job_store)
    assert await _ages(job_pool) == {}
    await _beat(job_store, {"claims": 0, "idle_sweep": 5000, "lost_turns": MAX_LOOP_AGE_S})
    assert await _ages(job_pool) == {
        "claims": _about(0),
        "idle_sweep": _about(5000),
        "lost_turns": _about(MAX_LOOP_AGE_S),
    }


async def test_only_a_success_moves_a_loops_time(job_pool, job_store) -> None:
    await _register(job_store)
    await _beat(job_store, {"claims": 0, "idle_sweep": 0, "lost_turns": None})
    await _pass_time(job_pool, 1000)
    # Nothing is said of ``idle_sweep``; ``claims`` had no success since a restart.
    await _beat(job_store, {"claims": None, "lost_turns": 3, "run_recorder": None})
    assert await _ages(job_pool) == {
        "claims": _about(1000),
        "idle_sweep": _about(1000),
        "lost_turns": _about(3),
        "run_recorder": _about(0),
    }
    await _pass_time(job_pool, 1000)
    await _beat(job_store, {"run_recorder": None})
    assert (await _ages(job_pool))["run_recorder"] == _about(1000), "it still had no success"


@pytest.mark.parametrize("loops", [None, {}])
async def test_a_heartbeat_without_a_report_leaves_the_times(job_pool, job_store, loops) -> None:
    await _register(job_store)
    await _beat(job_store, {"claims": 0})
    await _pass_time(job_pool, 1000)
    await _beat(job_store, loops)
    assert await _ages(job_pool) == {"claims": _about(1000)}


async def test_reports_that_come_together_keep_each_others_loops(job_pool, job_store) -> None:
    """The later one waits for the row and adds to what the first has written."""
    await _register(job_store)
    async with job_pool.acquire() as first, first.transaction():
        await first.execute(
            "UPDATE agent_runner_hosts SET host_loops = "
            "jsonb_build_object('claims', EXTRACT(EPOCH FROM NOW())::bigint)"
        )
        second = asyncio.create_task(_beat(job_store, {"idle_sweep": 7, "claims": None}))
        async with asyncio.timeout(30):
            while not await job_pool.fetchval(
                "SELECT EXISTS (SELECT 1 FROM pg_stat_activity WHERE wait_event_type = 'Lock' "
                "AND datname = current_database() AND query LIKE '%UPDATE agent_runner_hosts%')"
            ):
                await asyncio.sleep(0.02)
    await second
    assert await _ages(job_pool) == {"claims": _about(0), "idle_sweep": _about(7)}


async def test_enrolling_again_forgets_the_replaced_machines_loops(job_pool, job_store) -> None:
    await _register(job_store)
    await _beat(job_store, {"claims": 0})
    await _register(job_store)
    assert await _ages(job_pool) == {}


async def test_the_metrics_read_every_host_that_was_heard_from(job_pool, job_store) -> None:
    """Whatever its state but disabled, and only the loops that this release knows."""
    statuses = [HOST_ONLINE, HOST_DRAINING, HOST_OFFLINE, HOST_ENROLLING, HOST_DISABLED]
    for status in statuses:
        await _register(job_store, status)
        await _beat(job_store, {"claims": 60}, host=status)
        await job_pool.execute(
            "UPDATE agent_runner_hosts SET status = $1, host_loops = host_loops || "
            "'{\"a_dropped_loop\": 1}' WHERE host = $1",
            status,
        )
    await _register(job_store, "never-heard-from")
    await _register(job_store, "without-a-report")
    await _beat(job_store, None, host="without-a-report")

    reading = await job_store.metrics.read_deployment(since=None, followed=())

    now = reading.read_at.timestamp()
    seen = {
        read.host: {
            "heartbeat": round(now - read.heartbeat_at),
            **{loop: round(now - at) for loop, at in read.loops.items()},
        }
        for read in reading.successes
    }
    assert seen == {
        **{status: {"heartbeat": _about(0), "claims": _about(60)} for status in statuses[:-1]},
        "without-a-report": {"heartbeat": _about(0)},
    }
