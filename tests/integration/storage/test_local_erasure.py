"""Erasing an account whose turns ran, and the rows no foreign key leads to."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.agent_jobs import (
    claim_job as _claim_job,
    create_job as _create_job,
    settled as _settled,
)
from tests.support.follow_ups import append_follow_up
from tests.support.local_accounts import (
    LOCAL_SECRET,
    act,
    finish_termination as _stopped,
    make_account,
)

from cloud_agent.accounts import config
from cloud_agent.storage._sql.local_erasure import (
    UNLINKED_ROWS,
    _references,
    erase_owner_rows,
    owner_tables,
)

if TYPE_CHECKING:
    import asyncpg

    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

#: The columns that name whose row it is: an owner, or a conversation or turn of one.
_NAMING = ("owner_id", "user_id", "thread_id", "job_id")

#: Tables with such a column that erasing an account may leave alone, each with
#: why (docs/developer/local-accounts.md, "Deleting and erasing"). None today:
#: what stays of an erased account is in the audit log and in columns that name
#: a person without owning a row, and none of those has one of these names.
_KEPT: dict[str, str] = {}


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    config._derived.cache_clear()


async def _run_the_queued_turn(
    pool: asyncpg.Pool, store: Storage, job_id: str, *, ends: str = "succeeded"
) -> None:
    """Claim the one queued turn and report how it ended, as a host does."""
    claim = await _claim_job(store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None and claim["id"] == job_id
    if ends == "succeeded":
        await _settled(pool, store, job_id)
    assert await store.attempt_commands.transition(
        job_id=job_id,
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        from_states=("running",),
        to_state=ends,
    )
    # What the erasure has to get past: a finished turn still names its attempt.
    assert await pool.fetchval(
        "SELECT current_attempt_id FROM agent_jobs WHERE id = $1", job_id
    ) == int(claim["attempt_id"])


async def _owner_with_a_finished_turn(
    pool: asyncpg.Pool, store: Storage, email: str, *, ends: str = "succeeded"
) -> tuple[str, dict[str, Any]]:
    owner = await make_account(store, email, admission="approved")
    job = await _create_job(store, user_id=owner)
    await _run_the_queued_turn(pool, store, job["id"], ends=ends)
    return owner, job


async def _erase(store: Storage, account_id: str) -> dict[str, int]:
    await act(store, account_id, "delete")
    await _stopped(store, account_id)
    result = await store.local_accounts.erase_account(
        account_id=account_id, actor_id="admin-token", actor_account_id=None, admin_ip="t"
    )
    assert result.account.erased_at is not None
    return result.deleted


async def test_an_account_whose_turns_ran_is_erased(pool, storage) -> None:
    """A finished turn names its attempt and the attempt its turn, and a later turn its parent."""
    owner, job = await _owner_with_a_finished_turn(pool, storage, "ran@example.edu", ends="failed")
    follow_up = await append_follow_up(
        pool, parent_job_id=job["id"], user_id=owner, prompt="and the docs"
    )
    assert follow_up is not None
    await _run_the_queued_turn(pool, storage, follow_up["id"])
    other, kept = await _owner_with_a_finished_turn(pool, storage, "stays@example.edu")

    deleted = await _erase(storage, owner)

    assert deleted["agent_threads"] == 1
    assert deleted["agent_jobs"] == 2
    assert deleted["agent_attempts"] == 2
    # The other owner's turn is whole, its attempt still named.
    left = await pool.fetch("SELECT id, user_id, current_attempt_id FROM agent_jobs")
    assert [(row["id"], row["user_id"]) for row in left] == [(kept["id"], other)]
    assert left[0]["current_attempt_id"] is not None


async def test_a_side_chat_is_let_go_of_when_its_conversation_goes_first(pool, storage) -> None:
    """The walk reaches a conversation through its environment before the side chat of it."""
    owner, job = await _owner_with_a_finished_turn(pool, storage, "side@example.edu")
    side = await _create_job(storage, user_id=owner)
    await _run_the_queued_turn(pool, storage, side["id"])
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute(
            "INSERT INTO agent_environment_bindings (id, user_id) VALUES ('ebind_main', $1)", owner
        )
        await conn.execute(
            "UPDATE agent_threads SET environment_binding_id = CASE WHEN id = $1 "
            "THEN 'ebind_main' END, side_chat_of = CASE WHEN id = $2 THEN $1 END "
            "WHERE user_id = $3",
            job["thread_id"],
            side["thread_id"],
            owner,
        )

    assert (await _erase(storage, owner))["agent_threads"] == 2


def _measurement(measurement_id: str, **subject: Any) -> dict[str, Any]:
    return {
        "measurement_id": measurement_id,
        "interaction_id": measurement_id,
        "profiling_run_id": "run-1",
        "schema_version": 3,
        "operation": "files.list",
        "boundary_version": 1,
        "producer": "control-plane",
        "duration_us": 1,
        "outcome": "completed",
        "collection_complete": True,
        "observed_at": datetime.now(UTC),
        "record": {},
        "payload_hash": "hash",
        **subject,
    }


async def test_rows_that_name_the_account_without_a_foreign_key_are_erased_too(
    pool, storage
) -> None:
    owner, job = await _owner_with_a_finished_turn(pool, storage, "goal@example.edu")
    other, kept = await _owner_with_a_finished_turn(pool, storage, "keeps@example.edu")
    for turn in (job, kept):
        await pool.execute(
            "INSERT INTO agent_goal_wakeups (id, thread_id, revision, trigger, trigger_ref) "
            "VALUES ('wake_' || $1, $1, 1, 'owner', 'ref')",
            turn["thread_id"],
        )
    subjects = {
        "by-owner": {"owner_id": owner},
        "by-thread": {"thread_id": job["thread_id"]},
        "by-job": {"job_id": job["id"]},
        "other": {"owner_id": other, "thread_id": kept["thread_id"], "job_id": kept["id"]},
        "nobody": {},
    }
    for name, subject in subjects.items():
        assert (
            await storage.operation_measurements.record_operation_measurement(
                measurement=_measurement(name, **subject)
            )
            == "stored"
        )

    deleted = await _erase(storage, owner)

    assert deleted["agent_goal_wakeups"] == 1
    assert deleted["agent_operation_measurements"] == 3
    wakeups = await pool.fetch("SELECT thread_id FROM agent_goal_wakeups")
    assert [row["thread_id"] for row in wakeups] == [kept["thread_id"]]
    measured = await pool.fetch(
        "SELECT measurement_id FROM agent_operation_measurements ORDER BY measurement_id"
    )
    assert [row["measurement_id"] for row in measured] == ["nobody", "other"]


async def _unreached(conn: Any) -> set[str]:
    """The tables with a naming column whose rows an erasure would leave behind.

    A reference reaches every row of its table only when none of its columns
    may be NULL.
    """
    references = await _references(conn)
    reached: set[str] = set()
    waiting = sorted(await owner_tables(conn))
    while waiting:
        table = waiting.pop()
        if table not in reached:
            reached.add(table)
            waiting += [r.child for r in references.get(table, []) if not r.nullable_cols]
    rows = await conn.fetch(
        "SELECT DISTINCT table_name FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND column_name = ANY($1::text[])",
        list(_NAMING),
    )
    return {row["table_name"] for row in rows} - reached - set(UNLINKED_ROWS)


async def test_the_erasure_reaches_every_table_that_names_an_owner_or_their_work(pool) -> None:
    """A new table needs a foreign key to the owner's rows, or a place in ``UNLINKED_ROWS``."""
    async with pool.acquire() as conn:
        unreached = await _unreached(conn)
        assert unreached == set(_KEPT), (
            "Erasing an account leaves the rows of these tables behind. Give each a NOT NULL "
            "foreign key to the conversation or turn it names, or add it to UNLINKED_ROWS "
            f"(_sql/local_erasure.py): {sorted(unreached ^ set(_KEPT))}"
        )
        transaction = conn.transaction()
        await transaction.start()
        try:
            # The check itself: a table that only names a turn, and one whose key may be NULL.
            await conn.execute("CREATE TABLE agent_tmp_named (job_id TEXT NOT NULL)")
            await conn.execute(
                "CREATE TABLE agent_tmp_loose (thread_id TEXT REFERENCES agent_threads (id))"
            )
            await conn.execute(
                "CREATE TABLE agent_tmp_linked "
                "(thread_id TEXT NOT NULL REFERENCES agent_threads (id))"
            )
            assert await _unreached(conn) - unreached == {"agent_tmp_named", "agent_tmp_loose"}
        finally:
            await transaction.rollback()


async def test_only_the_nullable_columns_of_a_reference_are_cleared(pool, storage) -> None:
    """A cycle is broken by the column that may be NULL; the row's own columns stay."""
    owner, job = await _owner_with_a_finished_turn(pool, storage, "cycle@example.edu")
    async with pool.acquire() as conn:
        for table in ("agent_jobs", "agent_attempts"):
            assert await conn.fetchval(f"SELECT count(*) FROM {table}") == 1
        cleared = {
            (reference.child, reference.nullable_cols)
            for reference in (await _references(conn))["agent_attempts"]
            if reference.child == "agent_jobs"
        }
        assert cleared == {("agent_jobs", ("current_attempt_id",))}
        assert (await erase_owner_rows(conn, owner))["agent_jobs"] == 1
        assert not await conn.fetchval("SELECT count(*) FROM agent_jobs WHERE id = $1", job["id"])
