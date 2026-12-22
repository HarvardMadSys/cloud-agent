"""The cap on one owner's running turns, against real claims.

A turn whose owner is at the cap stays queued: no claim takes it, on any host,
until one of the owner's running turns ends. The races are made, not hoped for:
a claim is held on the wire just before or just after one of its statements
while another host's claim runs.
"""

from __future__ import annotations

import asyncio
import gc
import json
import time
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

import asyncpg
import pytest
from tests.support.agent_jobs import (
    claim_job as _claim_job,
    create_job as _create_job,
    settled as _settled,
    shared_claim_attestation as _shared_claim_attestation,
)
from tests.support.db import db_config
from tests.support.follow_ups import append_follow_up
from tests.support.migrations import apply_migrations, downgrade_to
from tests.support.queue_health import enrol_host as _enrol_host
from tests.support.sandbox_restores import settled_stopped_group as _settled_stopped_group

from cloud_agent.deployment.operational_health import queue_alarm
from cloud_agent.storage._sql.advisory import LOCK_KEY_SQL
from cloud_agent.storage.assembly import Storage
from cloud_agent.storage.repositories.attempt_commands import claims as attempt_claims
from cloud_agent.storage.repositories.attempt_commands.claims import CLAIM_CANDIDATES

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_SELECTION = "FOR UPDATE OF j SKIP LOCKED"
_NEW_ATTEMPT = "INSERT INTO agent_attempts"


async def _claim(store: Storage, *, host: str = "runner-a", cap: int) -> dict[str, Any] | None:
    return await _claim_job(
        store,
        worker_id=f"{host}-worker",
        lease_ttl_seconds=60,
        host=host,
        max_running_turns_per_user=cap,
    )


async def _end(pool: Any, store: Storage, claim: dict[str, Any]) -> None:
    """End a claimed turn as its runner reports it."""
    await _settled(pool, store, claim["id"])
    assert await store.attempt_commands.transition(
        job_id=claim["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        from_states=("running",),
        to_state="succeeded",
    )


async def _states(pool: Any, owner: str) -> list[str]:
    rows = await pool.fetch(
        "SELECT state FROM agent_jobs WHERE user_id = $1 ORDER BY created_at, id", owner
    )
    return [row["state"] for row in rows]


class _HeldConnection:
    """A connection that stops around its first statement containing ``marker``."""

    def __init__(self, conn: Any, held: _HeldPool) -> None:
        self._conn = conn
        self._held = held

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)

    async def fetchrow(self, query: str, *args: Any) -> Any:
        if self._held.marker not in query or self._held.reached.is_set():
            return await self._conn.fetchrow(query, *args)
        if not self._held.after:
            await self._held.stop()
        row = await self._conn.fetchrow(query, *args)
        if self._held.after:
            await self._held.stop()
        return row


class _HeldPool:
    """The real pool, its connections held before, or ``after``, one statement."""

    def __init__(self, pool: Any, marker: str, *, after: bool = False) -> None:
        self._pool = pool
        self.marker = marker
        self.after = after
        self.reached = asyncio.Event()
        self.go_on = asyncio.Event()

    async def stop(self) -> None:
        self.reached.set()
        await asyncio.wait_for(self.go_on.wait(), timeout=10)

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[Any]:
        async with self._pool.acquire() as conn:
            yield _HeldConnection(conn, self)


@asynccontextmanager
async def _held_claim(
    held: _HeldPool, store: Storage, *, host: str, cap: int
) -> AsyncIterator[asyncio.Task]:
    """A claim stopped where ``held`` says, let go when the block sets ``go_on`` or ends."""
    task = asyncio.create_task(
        Storage(held).attempt_commands.claim_job(
            worker_id=f"{host}-worker",
            lease_ttl_seconds=60,
            host=host,
            host_credential_hash=f"{host}-credential-hash",
            claim_attestation=_shared_claim_attestation(),
            max_running_turns_per_user=cap,
        )
    )
    try:
        await asyncio.wait_for(held.reached.wait(), timeout=10)
        yield task
    finally:
        held.go_on.set()
        await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), timeout=10)


async def _two_hosts(store: Storage) -> None:
    """Enrol both hosts: a claim on an empty queue registers its host."""
    for host in ("runner-a", "runner-b"):
        assert await _claim(store, host=host, cap=0) is None


async def test_a_turn_over_the_cap_waits_until_a_running_one_ends(job_pool, job_store):
    first = await _create_job(job_store)
    second = await _create_job(job_store)
    third = await _create_job(job_store)

    one = await _claim(job_store, cap=2)
    two = await _claim(job_store, host="runner-b", cap=2)
    assert one is not None and one["id"] == first["id"]
    assert two is not None and two["id"] == second["id"]
    for host in ("runner-a", "runner-b"):
        assert await _claim(job_store, host=host, cap=2) is None
    assert await _states(job_pool, "user-1") == ["running", "running", "queued"]

    await _end(job_pool, job_store, one)
    freed = await _claim(job_store, host="runner-b", cap=2)
    assert freed is not None and freed["id"] == third["id"]


async def test_a_claim_handed_back_frees_the_owners_place(job_pool, job_store):
    first = await _create_job(job_store)
    await _create_job(job_store)
    claim = await _claim(job_store, cap=1)
    assert claim is not None
    assert await _claim(job_store, cap=1) is None

    assert await job_store.attempt_commands.release_claim(
        job_id=claim["id"], attempt_id=claim["attempt_id"]
    )
    again = await _claim(job_store, cap=1)
    assert again is not None and again["id"] == first["id"]


async def test_a_turn_asked_to_stop_counts_until_it_ends(job_pool, job_store):
    """It still holds its host's slot."""
    await _create_job(job_store)
    await _create_job(job_store)
    claim = await _claim(job_store, cap=1)
    assert claim is not None
    await job_pool.execute(
        "UPDATE agent_jobs SET cancel_requested = TRUE WHERE id = $1", claim["id"]
    )
    assert await _claim(job_store, cap=1) is None


async def test_a_claim_leaves_an_owner_another_claim_is_starting_a_turn_for(
    job_pool, job_store, monkeypatch
):
    """Two hosts at once: neither count sees the other's turn, so the lock decides."""
    monkeypatch.setattr(attempt_claims, "CLAIM_OWNER_WAIT_MS", 1_000)
    await _two_hosts(job_store)
    first = await _create_job(job_store)
    await _create_job(job_store)
    other = await _create_job(job_store, user_id="user-2")

    held = _HeldPool(job_pool, _NEW_ATTEMPT)
    async with _held_claim(held, job_store, host="runner-a", cap=1) as claiming:
        # The first claim holds the owner's last place and has not committed.
        meanwhile = await _claim(job_store, host="runner-b", cap=1)
        assert meanwhile is not None and meanwhile["id"] == other["id"]
        assert await asyncio.wait_for(_claim(job_store, host="runner-b", cap=1), 5) is None
        held.go_on.set()
        claimed = await asyncio.wait_for(claiming, timeout=10)
    assert claimed is not None and claimed["id"] == first["id"]
    assert await _states(job_pool, "user-1") == ["running", "queued"]


async def test_a_claim_counts_again_after_it_has_the_owners_lock(job_pool, job_store):
    """The owner reached the cap between the selection and the lock."""
    await _two_hosts(job_store)
    first = await _create_job(job_store)
    second = await _create_job(job_store)
    other = await _create_job(job_store, user_id="user-2")

    held = _HeldPool(job_pool, _SELECTION, after=True)
    async with _held_claim(held, job_store, host="runner-a", cap=1) as claiming:
        # It has selected the owner's first turn, so this one takes the second.
        meanwhile = await _claim(job_store, host="runner-b", cap=1)
        assert meanwhile is not None and meanwhile["id"] == second["id"]
        held.go_on.set()
        claimed = await asyncio.wait_for(claiming, timeout=10)
    assert claimed is not None and claimed["id"] == other["id"]
    assert await _states(job_pool, "user-1") == ["queued", "running"]

    # The turn passed over was let go with its lock: it starts once a place is free.
    await _end(job_pool, job_store, meanwhile)
    freed = await _claim(job_store, host="runner-b", cap=1)
    assert freed is not None and freed["id"] == first["id"]


async def test_many_claims_at_once_never_exceed_the_cap(job_pool, job_store):
    hosts = [f"runner-{n}" for n in range(8)]
    for host in hosts:
        assert await _claim(job_store, host=host, cap=0) is None
    for _ in range(12):
        await _create_job(job_store)

    for _ in range(5):
        await asyncio.gather(*(_claim(job_store, host=host, cap=3) for host in hosts))
        assert (await _states(job_pool, "user-1")).count("running") <= 3
    assert (await _states(job_pool, "user-1")).count("running") == 3


async def test_capped_owners_backlogs_do_not_hide_another_owners_turn(job_pool, job_store):
    """More capped owners, and more queued turns, than one claim tries, all older."""
    capped = [f"user-capped-{n}" for n in range(CLAIM_CANDIDATES + 1)]
    for owner in capped:
        for _ in range(CLAIM_CANDIDATES + 2):
            await _create_job(job_store, user_id=owner)
    for _ in capped:
        assert await _claim(job_store, cap=1) is not None
    other = await _create_job(job_store, user_id="user-2")

    claim = await _claim(job_store, cap=1)
    assert claim is not None and claim["id"] == other["id"]
    assert await _claim(job_store, cap=1) is None


async def test_a_follow_up_in_an_existing_chat_obeys_the_cap(job_pool, job_store):
    job, _ = await _settled_stopped_group(job_pool, job_store)
    running = await _create_job(job_store)

    async def claim(cap: int) -> dict[str, Any] | None:
        return await job_store.attempt_commands.claim_job(
            worker_id="w1",
            lease_ttl_seconds=60,
            host="runner-a",
            host_credential_hash="runner-a-hash",
            claim_attestation={
                **_shared_claim_attestation(),
                "sandbox_archive_settings_applied_revision": 1,
            },
            max_running_turns_per_user=cap,
        )

    first = await claim(1)
    assert first is not None and first["id"] == running["id"]
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None and "error" not in follow_up
    assert await claim(1) is None

    second = await claim(2)
    assert second is not None and second["id"] == follow_up["id"]
    assert second["thread_sandbox"] is not None


async def test_lowering_the_cap_leaves_running_turns_alone(job_pool, job_store):
    for _ in range(4):
        await _create_job(job_store)
    claims = [await _claim(job_store, cap=3) for _ in range(3)]
    assert all(claims)

    assert await _claim(job_store, cap=1) is None
    assert await _states(job_pool, "user-1") == ["running"] * 3 + ["queued"]
    for claim in claims:
        assert claim is not None
        assert await job_store.attempt_commands.heartbeat(
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            lease_ttl_seconds=60,
        )
    # Two end and one still runs, which is the lowered cap.
    for claim in claims[:2]:
        await _end(job_pool, job_store, claim)
    assert await _claim(job_store, cap=1) is None
    await _end(job_pool, job_store, claims[2])
    assert await _claim(job_store, cap=1) is not None


@asynccontextmanager
async def _recorded(captured: list[Any]) -> AsyncIterator[Storage]:
    """A store whose statements are kept in ``captured`` as they were sent."""

    async def capture(conn: asyncpg.Connection) -> None:
        conn.add_query_logger(captured.append)

    pool = await asyncpg.create_pool(**db_config(), min_size=1, max_size=1, init=capture)
    try:
        yield Storage(pool)
    finally:
        await pool.close()


async def test_no_cap_starts_every_turn_and_adds_no_statement(job_store):
    """``0``, the default: no lock, no count and no owner condition."""
    await _two_hosts(job_store)
    for _ in range(5):
        await _create_job(job_store)
    captured: list[Any] = []
    async with _recorded(captured) as store:
        for _ in range(3):
            assert await _claim(store, cap=0) is not None
        uncapped = len(captured)
        assert await _claim(store, cap=100) is not None

    statements = [item.query for item in captured]
    capped = statements[uncapped:]
    assert not any("pg_try_advisory_xact_lock" in query for query in statements[:uncapped])
    selections = [query for query in statements[:uncapped] if _SELECTION in query]
    assert len(selections) == 3
    assert not any("$8" in query or "COUNT(*)" in query for query in selections)
    # The cap costs one claim exactly its lock and its count.
    assert uncapped % 3 == 0
    assert len(capped) == uncapped // 3 + 2


async def test_the_selection_counts_the_running_turns_once(job_pool, job_store):
    """However many turns one capped owner has queued."""
    await job_pool.execute(
        """
        INSERT INTO agent_threads
            (id, user_id, repo, title, title_source, setup_script, execution_profile)
        SELECT 'athr_many_' || g, 'user-many', 'example-org/example-repo',
               'many', 'fallback', NULL, 'trusted-v1'
        FROM generate_series(1, 300) g
        """
    )
    await job_pool.execute(
        """
        INSERT INTO agent_jobs
            (id, thread_id, user_id, turn_no, task_prompt, runtime, model, state)
        SELECT 'ajob_many_' || g, 'athr_many_' || g, 'user-many', 1, 'p', 'claude-code',
               'glm-5.1', CASE WHEN g = 1 THEN 'running' ELSE 'queued' END
        FROM generate_series(1, 300) g
        """
    )
    await job_pool.execute("ANALYZE agent_threads")
    await job_pool.execute("ANALYZE agent_jobs")
    captured: list[Any] = []
    async with _recorded(captured) as store:
        assert await _claim(store, cap=1) is None

    (selection,) = [item for item in captured if _SELECTION in item.query]
    async with job_pool.acquire() as conn:
        transaction = conn.transaction()
        await transaction.start()
        try:
            plan = await conn.fetchval(
                f"EXPLAIN (ANALYZE, FORMAT JSON) {selection.query}", *selection.args
            )
        finally:
            await transaction.rollback()

    def nodes(node: dict[str, Any]) -> list[dict[str, Any]]:
        return [node, *(item for child in node.get("Plans", []) for item in nodes(child))]

    counts = [
        node["Actual Loops"]
        for node in nodes(json.loads(plan)[0]["Plan"])
        if node["Node Type"] == "Aggregate"
    ]
    # The sandbox of the turn handed out holds the others, and there is none.
    assert max(counts) == 1
    assert "idx_agent_jobs_running" in plan

    recount = await job_pool.fetch(
        f"EXPLAIN {attempt_claims._COUNT_RUNNING_TURNS_SQL}", "user-many"
    )
    # Under the owner's lock: it must not read the turns they have queued.
    assert "idx_agent_jobs_running" in "\n".join(row[0] for row in recount)


async def test_an_interrupted_index_build_is_finished_by_running_it_again(job_pool):
    """And the downgrade drops the index."""
    config = db_config()
    find = (
        "SELECT i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
        "WHERE c.relname = 'idx_agent_jobs_running'"
    )
    downgrade_to(config, "0163_admin_tokens")
    try:
        assert await job_pool.fetchval(find) is None
        # What an interrupted build leaves: the name taken, and not by this index.
        await job_pool.execute("CREATE INDEX idx_agent_jobs_running ON agent_jobs (model)")
    finally:
        apply_migrations(config)
    assert await job_pool.fetchval(find) is True
    assert "(user_id) WHERE (state = 'running'" in await job_pool.fetchval(
        "SELECT indexdef FROM pg_indexes WHERE indexname = 'idx_agent_jobs_running'"
    )


async def test_autoscaling_counts_only_the_turns_the_cap_allows(job_pool, job_store):
    async def observed(cap: int) -> tuple[int, int, int]:
        seen = await job_store.host_pool.autoscaling_observation(
            expected_deployment_sha="test-deployment", max_running_turns_per_user=cap
        )
        return (
            seen["runnable_new_group_jobs"],
            seen["unmatched_new_group_jobs"],
            seen["backoff_new_group_jobs"],
        )

    for _ in range(5):
        await _create_job(job_store)
    await _create_job(job_store, user_id="user-2")
    assert await observed(0) == (6, 6, 0)
    assert await observed(2) == (3, 3, 0)

    # A running turn takes one of the owner's places.
    assert await _claim(job_store, cap=2) is not None
    await job_pool.execute("UPDATE agent_runner_hosts SET slots_total = 1")
    assert await observed(0) == (5, 5, 0)
    assert await observed(2) == (2, 2, 0)
    # At the cap, or over a lowered one, none of the owner's turns is demand.
    assert await observed(1) == (1, 1, 0)
    assert await _claim(job_store, host="runner-b", cap=2) is not None
    await job_pool.execute("UPDATE agent_runner_hosts SET slots_total = 1")
    assert await observed(1) == (1, 1, 0)

    # A turn in claim backoff counts apart, and only while its owner has a place.
    await job_pool.execute(
        "UPDATE agent_jobs SET claim_retry_at = clock_timestamp() + INTERVAL '1 hour' "
        "WHERE state = 'queued'"
    )
    assert await observed(0) == (0, 0, 4)
    assert await observed(3) == (0, 0, 2)
    assert await observed(2) == (0, 0, 1)


async def test_a_capped_turn_raises_no_queue_alarm(job_pool, job_store):
    """Its owner has a turn running, however long the capped one has waited."""
    await _create_job(job_store)
    await _create_job(job_store)
    await _enrol_host(job_store)
    claim = await _claim(job_store, host="runner-b", cap=1)
    assert claim is not None
    assert await _claim(job_store, host="runner-b", cap=1) is None
    await job_pool.execute("UPDATE agent_jobs SET updated_at = NOW() - INTERVAL '1 day'")

    health = await job_store.host_pool.queue_health(
        expected_deployment_sha="test-deployment", queue_alert_after_s=600
    )
    assert health == {"queued": 1, "unavailable": 0, "running": 1}
    assert queue_alarm(health) == ""


@pytest.mark.parametrize(("cap", "started"), [(0, 8), (100, 8), (3, 3)])
async def test_claims_at_once_for_one_owner_start_every_turn_the_cap_allows(
    job_pool, job_store, monkeypatch, cap, started
):
    """A claim that met another of the same owner's does not leave its turn to a later poll."""
    # Room for a loaded machine: how long the wait is bounded is another test's.
    monkeypatch.setattr(attempt_claims, "CLAIM_OWNER_WAIT_MS", 20_000)
    monkeypatch.setattr(attempt_claims, "CLAIM_OWNER_LOCK_WAIT_MS", 20_000)
    hosts = [f"runner-{n}" for n in range(8)]
    for host in hosts:
        assert await _claim(job_store, host=host, cap=0) is None
    async with asyncpg.create_pool(**db_config(), min_size=8, max_size=8) as pool:
        store = Storage(pool)
        for round_no in range(5):
            owner = f"user-round-{round_no}"
            for _ in hosts:
                await _create_job(job_store, user_id=owner)
            claims = await asyncio.gather(*(_claim(store, host=host, cap=cap) for host in hosts))
            assert sum(claim is not None for claim in claims) == started
            assert (await _states(job_pool, owner)).count("running") == started
            await job_pool.execute(
                "UPDATE agent_jobs SET state = 'cancelled' WHERE state = 'queued'"
            )


async def test_a_claim_with_nothing_else_waits_for_the_owner_and_takes_the_next_place(
    job_pool, job_store, monkeypatch
):
    monkeypatch.setattr(attempt_claims, "CLAIM_OWNER_WAIT_MS", 20_000)
    monkeypatch.setattr(attempt_claims, "CLAIM_OWNER_LOCK_WAIT_MS", 20_000)
    await _two_hosts(job_store)
    first = await _create_job(job_store)
    second = await _create_job(job_store)
    held = _HeldPool(job_pool, _NEW_ATTEMPT)
    async with _held_claim(held, job_store, host="runner-a", cap=2) as claiming:
        waiting = asyncio.create_task(_claim(job_store, host="runner-b", cap=2))
        async with asyncio.timeout(10):
            while not await job_pool.fetchval(
                "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND NOT granted "
                "AND database = (SELECT oid FROM pg_database WHERE datname = current_database()))"
            ):
                await asyncio.sleep(0.01)
        # It waits holding no turn: the owner can still take the one it passed over.
        assert await job_pool.fetchval(
            "SELECT id FROM agent_jobs WHERE id = $1 FOR UPDATE NOWAIT", second["id"]
        )
        held.go_on.set()
        claimed = await asyncio.wait_for(claiming, timeout=10)
        followed = await asyncio.wait_for(waiting, timeout=10)
    assert claimed is not None and claimed["id"] == first["id"]
    assert followed is not None and followed["id"] == second["id"]


async def test_the_wait_for_an_owner_is_bounded(job_pool, job_store, monkeypatch):
    """A claim held for long does not keep the others, nor their connection."""
    monkeypatch.setattr(attempt_claims, "CLAIM_OWNER_WAIT_MS", 1_500)
    monkeypatch.setattr(attempt_claims, "CLAIM_OWNER_LOCK_WAIT_MS", 200)
    await _two_hosts(job_store)
    await _create_job(job_store)
    await _create_job(job_store)
    held = _HeldPool(job_pool, _NEW_ATTEMPT)
    async with _held_claim(held, job_store, host="runner-a", cap=2):
        started = time.monotonic()
        assert await asyncio.wait_for(_claim(job_store, host="runner-b", cap=2), timeout=5) is None
        # It asks for the lock again until its time is up.
        assert time.monotonic() - started >= attempt_claims.CLAIM_OWNER_WAIT_MS / 1000 * 0.9
    gc.collect()
    assert not attempt_claims._OWNER_QUEUES


async def test_claims_keep_trying_every_busy_owner(job_pool, job_store, monkeypatch):
    """Locks held for longer than one ask end no claim, and one stuck owner hides no other."""
    monkeypatch.setattr(attempt_claims, "CLAIM_OWNER_WAIT_MS", 20_000)
    monkeypatch.setattr(attempt_claims, "CLAIM_OWNER_LOCK_WAIT_MS", 100)
    await _two_hosts(job_store)
    await _create_job(job_store, user_id="user-1")
    wanted = {(await _create_job(job_store, user_id="user-2"))["id"] for _ in range(2)}
    async with job_pool.acquire() as stuck, job_pool.acquire() as slow:
        holders = [stuck.transaction(), slow.transaction()]
        for conn, holder, owner in zip((stuck, slow), holders, ("user-1", "user-2"), strict=True):
            await holder.start()
            await conn.execute(
                f"SELECT pg_advisory_xact_lock({LOCK_KEY_SQL})",
                attempt_claims._OWNER_CLAIM_LOCK_KEY.format(owner=owner),
            )
        claiming = asyncio.gather(
            *(_claim(job_store, host=host, cap=5) for host in ("runner-a", "runner-b"))
        )
        try:
            # Several asks for each owner.
            await asyncio.sleep(1.5)
            assert not claiming.done()
            await holders[1].rollback()
            claims = await asyncio.wait_for(claiming, timeout=10)
        finally:
            claiming.cancel()
            await holders[0].rollback()
    assert {claim and claim["id"] for claim in claims} == wanted
    gc.collect()
    assert not attempt_claims._OWNER_QUEUES


async def test_autoscaling_gives_places_to_older_retained_turns_first(job_pool, job_store):
    """An older follow-up takes the owner's place, unless no host can start it now."""

    async def demand(cap: int) -> int:
        seen = await job_store.host_pool.autoscaling_observation(
            expected_deployment_sha="test-deployment", max_running_turns_per_user=cap
        )
        return seen["runnable_new_group_jobs"]

    job, _ = await _settled_stopped_group(job_pool, job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None and "error" not in follow_up
    await _create_job(job_store)
    assert (await demand(0), await demand(1), await demand(2)) == (1, 0, 1)

    # No claim can start the follow-up now, so the new chat has the place.
    for change in (
        "slots_used = slots_total",
        "last_heartbeat_at = NOW() - INTERVAL '10 minutes'",
        "status = 'draining'",
        "sandbox_archive_settings_applied_revision = NULL",
    ):
        async with job_pool.acquire() as conn:
            before = await conn.fetchrow(
                "SELECT status, slots_used, last_heartbeat_at, "
                "sandbox_archive_settings_applied_revision FROM agent_runner_hosts"
            )
            await conn.execute(f"UPDATE agent_runner_hosts SET {change}")
            assert await demand(1) == 1, change
            await conn.execute(
                "UPDATE agent_runner_hosts SET status = $1, slots_used = $2, "
                "last_heartbeat_at = $3, sandbox_archive_settings_applied_revision = $4",
                *before,
            )
    assert await demand(1) == 0
    # The newer of the two waits.
    await job_pool.execute(
        "UPDATE agent_jobs SET created_at = NOW() + INTERVAL '1 hour' WHERE id = $1",
        follow_up["id"],
    )
    assert await demand(1) == 1


@pytest.mark.parametrize("why", ["archives off", "held for new groups", "held", "stale run"])
async def test_autoscaling_keeps_a_new_chat_whose_older_follow_up_no_host_can_start(
    job_pool, job_store, why
):
    """The new chat takes the owner's place: it alone can use another server."""
    job, group = await _settled_stopped_group(job_pool, job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None and "error" not in follow_up
    await _create_job(job_store)
    if why in ("archives off", "held for new groups"):
        await _without_foreign_keys(
            job_pool,
            "UPDATE agent_sandboxes SET state = 'cold', container_id = NULL, "
            "restore_checkpoint_id = repeat('c', 32) WHERE id = $1",
            group["sandbox_id"],
        )
    if why == "archives off":
        # The host has applied that, too: only the policy keeps the group from it.
        await job_pool.execute(
            "UPDATE agent_runner_policy SET sandbox_archive_settings = "
            "jsonb_set(sandbox_archive_settings, '{enabled}', 'false')"
        )
    elif why == "stale run":
        await _without_foreign_keys(
            job_pool,
            "INSERT INTO agent_environment_runs "
            "(id, user_id, repo, base_sha, binding_id, state, host, lease_expires_at) "
            "VALUES ('stale', 'user-2', 'a/b', 'sha', 'binding', 'failed', 'runner-a', "
            "NOW() - INTERVAL '1 day')",
        )
    if why.startswith("held"):
        await _without_foreign_keys(
            job_pool,
            "INSERT INTO agent_host_admission_holds (host, allocation_id, purpose, source_id, scope) "
            "VALUES ('runner-a', 'a', 'retirement', 'a', $1)",
            "all_claims" if why == "held" else "new_groups",
        )
    seen = await job_store.host_pool.autoscaling_observation(
        expected_deployment_sha="test-deployment", max_running_turns_per_user=1
    )
    assert seen["runnable_new_group_jobs"] == 1


async def _without_foreign_keys(pool: Any, statement: str, *args: Any) -> None:
    """Write a row whose parents (a checkpoint, an allocation, a binding) no reader here needs."""
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("SET LOCAL session_replication_role = replica")
        await conn.execute(statement, *args)


async def test_follow_ups_take_places_only_for_their_hosts_free_slots(job_pool, job_store):
    """The owner's second follow-up cannot start on a full host, so the new chat may."""
    job, group = await _settled_stopped_group(job_pool, job_store)
    assert await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    # A second chat of the group, with a follow-up of its own.
    sibling = await _create_job(job_store)
    await _settled(job_pool, job_store, sibling["id"])
    await job_pool.execute("UPDATE agent_jobs SET state = 'succeeded' WHERE id = $1", sibling["id"])
    await job_pool.execute(
        "INSERT INTO agent_thread_sandbox_memberships (thread_id, user_id, sandbox_id, "
        "native_session_id, native_state, context_status, last_settled_job_id) "
        "VALUES ($1, 'user-1', $2, 'native-sibling', 'ready', 'live', $3)",
        sibling["thread_id"],
        group["sandbox_id"],
        sibling["id"],
    )
    assert await append_follow_up(
        job_pool, parent_job_id=sibling["id"], user_id="user-1", prompt="continue"
    )
    await _create_job(job_store)
    seen = []
    for slots in (8, 1):
        await job_pool.execute("UPDATE agent_runner_hosts SET slots_total = $1", slots)
        observation = await job_store.host_pool.autoscaling_observation(
            expected_deployment_sha="test-deployment", max_running_turns_per_user=2
        )
        seen.append(observation["runnable_new_group_jobs"])
    assert seen == [0, 1]


async def _waits_for_an_owner(pool: Any) -> int:
    """How many claims wait for an owner's lock in this test's database."""
    return await pool.fetchval(
        "SELECT COUNT(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted "
        "AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
    )


async def test_a_claim_waits_for_an_owner_holding_nothing(job_pool, job_store, monkeypatch):
    """Not even a turn whose group it could not take, which its owner may want."""
    monkeypatch.setattr(attempt_claims, "CLAIM_OWNER_WAIT_MS", 20_000)
    monkeypatch.setattr(attempt_claims, "CLAIM_OWNER_LOCK_WAIT_MS", 20_000)
    job, group = await _settled_stopped_group(job_pool, job_store)

    async def claim(host: str) -> dict[str, Any] | None:
        return await job_store.attempt_commands.claim_job(
            worker_id="w",
            lease_ttl_seconds=60,
            host=host,
            host_credential_hash=f"{host}-hash",
            claim_attestation={
                **_shared_claim_attestation(),
                "sandbox_archive_settings_applied_revision": 1,
            },
            max_running_turns_per_user=5,
        )

    busy = await _create_job(job_store, user_id="user-2")
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None and "error" not in follow_up
    await job_pool.execute(
        "UPDATE agent_sandboxes SET stop_requested_at = NOW() WHERE id = $1", group["sandbox_id"]
    )
    async with job_pool.acquire() as holder:
        ahead = holder.transaction()
        await ahead.start()
        await holder.execute(
            f"SELECT pg_advisory_xact_lock({LOCK_KEY_SQL})",
            attempt_claims._OWNER_CLAIM_LOCK_KEY.format(owner="user-2"),
        )
        claiming = asyncio.create_task(claim("runner-a"))
        try:
            async with asyncio.timeout(10):
                while not await _waits_for_an_owner(job_pool):
                    await asyncio.sleep(0.01)
            async with job_pool.acquire() as conn, conn.transaction():
                for table, row in (
                    ("agent_jobs", follow_up["id"]),
                    ("agent_threads", follow_up["thread_id"]),
                    ("agent_sandboxes", group["sandbox_id"]),
                    ("agent_jobs", busy["id"]),
                ):
                    await conn.execute(
                        f"SELECT 1 FROM {table} WHERE id = $1 FOR UPDATE NOWAIT", row
                    )
        finally:
            await ahead.rollback()
            await asyncio.wait_for(asyncio.gather(claiming, return_exceptions=True), 10)


async def test_many_claims_waiting_for_one_owner_leave_the_pool_free(
    job_pool, job_store, monkeypatch
):
    """One of them waits on a connection; the rest wait without one, and all then claim."""
    monkeypatch.setattr(attempt_claims, "CLAIM_OWNER_WAIT_MS", 20_000)
    monkeypatch.setattr(attempt_claims, "CLAIM_OWNER_LOCK_WAIT_MS", 20_000)
    hosts = [f"runner-{n}" for n in range(12)]
    for host in hosts:
        assert await _claim(job_store, host=host, cap=0) is None
    for _ in hosts:
        await _create_job(job_store)
    async with asyncpg.create_pool(**db_config(), min_size=4, max_size=4) as pool:
        store = Storage(pool)
        async with job_pool.acquire() as holder:
            ahead = holder.transaction()
            await ahead.start()
            await holder.execute(
                f"SELECT pg_advisory_xact_lock({LOCK_KEY_SQL})",
                attempt_claims._OWNER_CLAIM_LOCK_KEY.format(owner="user-1"),
            )
            claiming = asyncio.gather(*(_claim(store, host=host, cap=100) for host in hosts))
            try:
                async with asyncio.timeout(10):
                    while pool.get_idle_size() != 3 or await _waits_for_an_owner(job_pool) != 1:
                        await asyncio.sleep(0.01)
            finally:
                await ahead.rollback()
                claims = await asyncio.wait_for(claiming, timeout=20)
    assert all(claims)
