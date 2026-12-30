"""Real PostgreSQL behaviour of owners' model connections and the turns that name them."""

from __future__ import annotations

import asyncio

import asyncpg
import pytest
from tests.support.agent_jobs import create_job, reserve_shared_chat
from tests.support.follow_ups import append_follow_up
from tests.support.model_connections import (
    OTHER_OWNER_ID,
    OWNER_ID,
    TEST_API_KEY,
    admit_owner,
    use_test_cipher,
)

from cloud_agent.application.models.model_connections import (
    bind_residency_access,
    new_connection_id,
)
from cloud_agent.domain.model_connections import ModelConnectionConflict
from cloud_agent.domain.residency import EndedResidencies
from cloud_agent_shared.model_connections import ModelConnectionAccess

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _create_job(store, **overrides) -> dict:
    """A turn of the first owner unless the test names another: owners are accounts."""
    return await create_job(store, **{"user_id": OWNER_ID, **overrides})


async def _reserve_shared_chat(store, **kwargs) -> tuple[dict, dict, dict]:
    """A reserved shared chat of the first owner."""
    return await reserve_shared_chat(store, **{"user_id": OWNER_ID, **kwargs})


def _facts(tag: str = "") -> dict:
    """One model's verification as a save stores it: Chat Completions worked."""
    return {
        "checked_at": tag or "2026-10-28T00:00:00+00:00",
        "protocols": {"chat_completions": {"status": "supported", "category": "supported"}},
    }


async def _connection(store, *, owner=OWNER_ID, name="Mine", models=("gpt-4.1",)) -> dict:
    await admit_owner(store, owner)
    return await store.model_connections.create_model_connection(
        user_id=owner,
        values={
            "id": new_connection_id(),
            "name": name,
            "base_url": "https://models.example/v1",
            "models": list(models),
            "api_key_ciphertext": "ciphertext-1",
            "model_checks": {model: _facts() for model in models},
        },
    )


async def _commit(store, read: dict, changes: dict, models: list[str] | None = None) -> dict | None:
    """Commit a verified edit onto ``read``, the row its verification started from."""
    listed = changes.get("models", read["models"])
    return await store.model_connections.commit_verified_update(
        user_id=read["user_id"],
        connection_id=read["id"],
        expected=read,
        changes=changes,
        model_checks={model: _facts() for model in (models or listed)},
    )


async def test_connections_are_private_to_their_owner_and_names_are_unique_per_owner(job_store):
    mine = await _connection(job_store)
    with pytest.raises(ModelConnectionConflict):
        await _connection(job_store, name="mine")
    theirs = await _connection(job_store, owner=OTHER_OWNER_ID)

    assert [
        row["id"]
        for row in await job_store.model_connections.list_model_connections(user_id=OWNER_ID)
    ] == [mine["id"]]
    assert (
        await job_store.model_connections.get_model_connection(
            user_id=OTHER_OWNER_ID, connection_id=mine["id"]
        )
        is None
    )
    assert (
        await job_store.model_connections.update_model_connection(
            user_id=OTHER_OWNER_ID, connection_id=mine["id"], changes={"enabled": False}
        )
        is None
    )
    assert (
        await job_store.model_connections.delete_model_connection(
            user_id=OTHER_OWNER_ID, connection_id=mine["id"]
        )
        is None
    )
    assert theirs["user_id"] == OTHER_OWNER_ID
    assert mine["credential_revision"] == 1 and mine["enabled"] is True


async def _get(store, row: dict) -> dict:
    return await store.model_connections.get_model_connection(
        user_id=row["user_id"], connection_id=row["id"]
    )


async def test_only_actual_changes_raise_revisions_and_an_unverified_edit_adds_nothing(job_store):
    row = await _connection(job_store, models=("gpt-4.1", "o4-mini"))
    # A create stores each model's verification at the first revision.
    assert "protocols" not in row, "there is no manual declaration of APIs"
    assert {m: r["revision"] for m, r in row["model_checks"].items()} == {
        "gpt-4.1": 1,
        "o4-mini": 1,
    }
    assert row["config_revision"] == 1 and row["credential_revision"] == 1

    # F1: unchanged values change nothing.
    renamed = await job_store.model_connections.update_model_connection(
        user_id=OWNER_ID,
        connection_id=row["id"],
        changes={"name": "Renamed", "models": row["models"], "enabled": True},
    )
    assert renamed["credential_revision"] == 1 and renamed["config_revision"] == 1
    assert set(renamed["model_checks"]) == {"gpt-4.1", "o4-mini"}

    # Removing a model drops only its verification.
    removed = await job_store.model_connections.update_model_connection(
        user_id=OWNER_ID, connection_id=row["id"], changes={"models": ["gpt-4.1"]}
    )
    assert removed["credential_revision"] == 1 and set(removed["model_checks"]) == {"gpt-4.1"}

    # Nothing unverified reaches a new model, key or Base URL.
    assert (
        await job_store.model_connections.update_model_connection(
            user_id=OWNER_ID, connection_id=row["id"], changes={"models": ["gpt-4.1", "gpt-5"]}
        )
        is None
    )
    for field, value in (("base_url", "https://other.example"), ("api_key_ciphertext", "c-2")):
        with pytest.raises(ValueError):
            await job_store.model_connections.update_model_connection(
                user_id=OWNER_ID, connection_id=row["id"], changes={field: value}
            )
    assert (await _get(job_store, row))["models"] == ["gpt-4.1"]

    # A verified new key raises both revisions and stamps the new facts with them.
    rotated = await _commit(job_store, removed, {"api_key_ciphertext": "ciphertext-2"})
    assert rotated["credential_revision"] == 2 and rotated["config_revision"] == 2
    assert {r["revision"] for r in rotated["model_checks"].values()} == {2}
    # A verified added model keeps the endpoint: no revision moves.
    added = await _commit(
        job_store, rotated, {"models": ["gpt-4.1", "gpt-5"]}, models=["gpt-4.1", "gpt-5"]
    )
    assert (added["credential_revision"], added["config_revision"]) == (2, 2)
    assert set(added["model_checks"]) == {"gpt-4.1", "gpt-5"}

    disabled = await job_store.model_connections.update_model_connection(
        user_id=OWNER_ID, connection_id=row["id"], changes={"enabled": False}
    )
    again = await job_store.model_connections.update_model_connection(
        user_id=OWNER_ID, connection_id=row["id"], changes={"enabled": False}
    )
    enabled = await job_store.model_connections.update_model_connection(
        user_id=OWNER_ID, connection_id=row["id"], changes={"enabled": True}
    )
    assert disabled["credential_revision"] == 3
    assert again["credential_revision"] == 3, "disabling a disabled connection changes nothing"
    assert enabled["credential_revision"] == 3 and enabled["enabled"] is True
    assert set(enabled["model_checks"]) == {"gpt-4.1", "gpt-5"}


async def test_a_deleted_connection_keeps_a_keyless_tombstone_and_frees_its_name(job_store):
    row = await _connection(job_store)
    deleted = await job_store.model_connections.delete_model_connection(
        user_id=OWNER_ID, connection_id=row["id"]
    )

    assert deleted["api_key_ciphertext"] is None
    assert deleted["enabled"] is False and deleted["deleted_at"] is not None
    assert deleted["credential_revision"] == 2
    assert await job_store.model_connections.list_model_connections(user_id=OWNER_ID) == []
    tombstone = await job_store.model_connections.get_model_connection(
        user_id=OWNER_ID, connection_id=row["id"]
    )
    assert tombstone["deleted_at"] is not None, "a turn naming it reads as deleted"
    assert (
        await job_store.model_connections.update_model_connection(
            user_id=OWNER_ID, connection_id=row["id"], changes={"enabled": True}
        )
        is None
    ), "a tombstone is never resurrected"
    assert (await _connection(job_store))["id"] != row["id"]


_HANDLE_A = "a" * 43
_HANDLE_B = "b" * 43


async def test_an_owners_handle_is_stored_once_and_one_setup_holds_the_claim(job_store):
    connections = job_store.model_connections
    first = await connections.claim_model_account(user_id="user-1", handle=_HANDLE_A, seconds=600)
    held = await connections.claim_model_account(user_id="user-1", handle=_HANDLE_B, seconds=600)
    other = await connections.claim_model_account(user_id="user-2", handle=_HANDLE_B, seconds=600)

    assert first is not None and first.handle == _HANDLE_A
    assert held is None, "a second setup waits for the first"
    assert other is not None and other.handle == _HANDLE_B, "owners' claims are their own"

    await connections.release_model_account(user_id="user-1", until=first.until)
    again = await connections.claim_model_account(user_id="user-1", handle="c" * 43, seconds=600)
    assert again is not None
    assert again.handle == _HANDLE_A, "the handle made first is the owner's for good"


async def test_a_setup_gives_back_only_its_own_claim(job_pool, job_store):
    connections = job_store.model_connections
    first = await connections.claim_model_account(user_id="user-1", handle=_HANDLE_A, seconds=600)
    assert first is not None
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_model_account_handles SET claimed_until = NOW() - interval '1 second'"
        )
    # A claim left by a stopped setup expires; the next one keeps the stored handle.
    second = await connections.claim_model_account(user_id="user-1", handle=_HANDLE_B, seconds=600)
    assert second is not None and second.until != first.until
    assert second.handle == _HANDLE_A

    # The first setup outlived its claim: giving it back leaves the second's.
    await connections.release_model_account(user_id="user-1", until=first.until)
    assert (
        await connections.claim_model_account(user_id="user-1", handle=_HANDLE_B, seconds=600)
        is None
    )

    await connections.release_model_account(user_id="user-1", until=second.until)
    assert await connections.claim_model_account(user_id="user-1", handle=_HANDLE_B, seconds=600)


async def test_only_a_handle_that_says_nothing_but_random_characters_is_stored(job_pool):
    async with job_pool.acquire() as conn:
        for handle in ("short", "owner@example.org" * 3, "a" * 129):
            with pytest.raises(asyncpg.CheckViolationError):
                await conn.execute(
                    "INSERT INTO agent_model_account_handles (user_id, handle) VALUES ($1, $2)",
                    "user-1",
                    handle,
                )


async def test_two_owners_never_share_a_handle(job_store):
    connections = job_store.model_connections
    await connections.claim_model_account(user_id="user-1", handle=_HANDLE_A, seconds=600)
    with pytest.raises(asyncpg.UniqueViolationError):
        await connections.claim_model_account(user_id="user-2", handle=_HANDLE_A, seconds=600)


async def test_turns_carry_their_source_through_follow_ups(job_pool, job_store):
    connection = await _connection(job_store)
    first = await _create_job(
        job_store,
        runtime="opencode",
        model="gpt-4.1",
        model_connection_id=connection["id"],
    )
    assert first["model_connection_id"] == connection["id"]
    async with job_pool.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET state = 'cancelled' WHERE id = $1", first["id"])

    inherited = await append_follow_up(
        job_pool, parent_job_id=first["id"], user_id=OWNER_ID, prompt="go on"
    )
    assert inherited["model"] == "gpt-4.1"
    assert inherited["model_connection_id"] == connection["id"]

    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET state = 'cancelled' WHERE id = $1", inherited["id"]
        )
    # The same model id named without a source is the Gateway's, not a reuse.
    gateway = await append_follow_up(
        job_pool,
        parent_job_id=inherited["id"],
        user_id=OWNER_ID,
        prompt="on the gateway",
        model="gpt-4.1",
        reasoning_effort="high",
    )
    assert gateway["model_connection_id"] is None
    assert gateway["reasoning_effort"] == "high"

    async with job_pool.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET state = 'cancelled' WHERE id = $1", gateway["id"])
    # Back onto the connection: the level is inherited like the model. Whether
    # the connection's model offers it is ``require_usable``'s to refuse,
    # before this insert; the store neither drops nor replaces it.
    back = await append_follow_up(
        job_pool,
        parent_job_id=gateway["id"],
        user_id=OWNER_ID,
        prompt="back",
        model="gpt-4.1",
        model_connection_id=connection["id"],
    )
    assert back["model_connection_id"] == connection["id"]
    assert back["reasoning_effort"] == "high"
    async with job_pool.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET state = 'cancelled' WHERE id = $1", back["id"])
    # ``"auto"`` on a follow-up clears it.
    auto = await append_follow_up(
        job_pool,
        parent_job_id=back["id"],
        user_id=OWNER_ID,
        prompt="at the default",
        reset_reasoning_effort=True,
    )
    assert auto["model_connection_id"] == connection["id"]
    assert auto["reasoning_effort"] is None

    preference = await job_store.model_preferences.get_model_preference(OWNER_ID)
    assert preference.last_model == "gpt-4.1"
    assert preference.last_model_connection_id == connection["id"]


async def test_a_waiting_message_keeps_the_source_sent_with_its_model(job_store):
    connection = await _connection(job_store)
    job, _claim, _sandbox = await _reserve_shared_chat(job_store)
    submitted = await job_store.pending_messages.submit_message(
        thread_id=job["thread_id"],
        user_id=OWNER_ID,
        prompt="later",
        skill_ids=None,
        attachment_ids=None,
        model="gpt-4.1",
        reasoning_effort=None,
        model_connection_id=connection["id"],
    )
    message = submitted["message"]
    assert message["model_connection_id"] == connection["id"]

    edited = await job_store.pending_messages.edit_message(
        thread_id=job["thread_id"],
        user_id=OWNER_ID,
        message_id=message["id"],
        revision=message["revision"],
        changes={"model": "gpt-4.1", "model_connection_id": None},
    )
    assert edited["message"]["model_connection_id"] is None

    unsourced = await job_store.pending_messages.submit_message(
        thread_id=job["thread_id"],
        user_id=OWNER_ID,
        prompt="inherit",
        skill_ids=None,
        attachment_ids=None,
        model=None,
        reasoning_effort=None,
        model_connection_id=connection["id"],
    )
    assert unsourced["message"]["model_connection_id"] is None, "no model, no source"


async def _membership(pool, thread_id: str) -> dict:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT m.residency_status, m.residency_generation, "
            "b.connection_id AS residency_model_connection_id, "
            "b.credential_revision AS residency_model_connection_revision "
            "FROM agent_thread_sandbox_memberships m "
            "LEFT JOIN agent_model_connection_residencies b "
            "ON b.thread_id = m.thread_id AND b.residency_generation = m.residency_generation "
            "WHERE m.thread_id = $1",
            thread_id,
        )
    return dict(row)


async def test_a_residency_binds_only_to_its_owners_current_connection(job_pool, job_store):
    connection = await _connection(job_store)
    job, claim, sandbox = await _reserve_shared_chat(job_store)
    bind = {
        "connection_id": connection["id"],
        "thread_id": job["thread_id"],
        "generation": sandbox["residency_generation"],
    }

    assert not await job_store.model_connections.bind_residency(
        user_id=OTHER_OWNER_ID, revision=1, **bind
    )
    assert not await job_store.model_connections.bind_residency(
        user_id=OWNER_ID, revision=2, **bind
    )
    assert await job_store.model_connections.bind_residency(user_id=OWNER_ID, revision=1, **bind)

    # A current binding is not stale, and (F1) an edit that changes nothing a
    # retained process holds keeps it current: nothing is released.
    await job_store.model_connections.update_model_connection(
        user_id=OWNER_ID,
        connection_id=connection["id"],
        changes={"name": "Renamed", "models": connection["models"], "enabled": True},
    )
    assert await _ended(job_store, connection) == EndedResidencies()
    member = await _membership(job_pool, job["thread_id"])
    assert member["residency_model_connection_id"] == connection["id"]
    assert member["residency_model_connection_revision"] == 1
    assert member["residency_status"] == "hot"

    # A fresh generation starts unbound: the binding names one process.
    rotated = await job_store.residency.establish_residency(
        thread_id=job["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host="shared-runner",
        sandbox_id=sandbox["sandbox_id"],
        ttl_seconds=1800,
    )
    member = await _membership(job_pool, job["thread_id"])
    assert member["residency_generation"] == rotated["generation"]
    assert member["residency_model_connection_id"] is None
    assert rotated["model_connection_id"] is None and rotated["runtime"] == "claude-code"

    # A key rotation must not stop a newer Gateway process merely because an
    # older generation of this member used the key.
    assert await _commit(job_store, connection, {"api_key_ciphertext": "ciphertext-2"})
    assert await _ended(job_store, connection) == EndedResidencies()
    assert (await _membership(job_pool, job["thread_id"]))["residency_status"] == "hot"


async def _ended(job_store, connection) -> EndedResidencies:
    return await job_store.residency.end_stale_residencies(connection_id=connection["id"])


@pytest.mark.parametrize("change", ["rotate", "delete"])
async def test_a_change_to_the_connection_releases_the_residencies_started_before_it(
    job_pool, job_store, change
):
    connection = await _connection(job_store)
    job, _claim, sandbox = await _reserve_shared_chat(job_store)
    assert await job_store.model_connections.bind_residency(
        user_id=OWNER_ID,
        connection_id=connection["id"],
        revision=1,
        thread_id=job["thread_id"],
        generation=sandbox["residency_generation"],
    )
    if change == "rotate":
        assert await _commit(job_store, connection, {"api_key_ciphertext": "ciphertext-2"})
    else:
        await job_store.model_connections.delete_model_connection(
            user_id=OWNER_ID, connection_id=connection["id"]
        )

    # Another connection's change does not reach it.
    assert await _ended(job_store, {"id": "mconn_" + "f" * 32}) == EndedResidencies()
    # The turn is only starting: there is no turn to stop, and its process goes at once.
    assert await _ended(job_store, connection) == EndedResidencies(
        released=[
            {
                "thread_id": job["thread_id"],
                "generation": sandbox["residency_generation"],
                "host": "shared-runner",
            }
        ]
    )
    assert (await _membership(job_pool, job["thread_id"]))["residency_status"] == "none"
    assert not await job_store.model_connections.bind_residency(
        user_id=OWNER_ID,
        connection_id=connection["id"],
        revision=1,
        thread_id=job["thread_id"],
        generation=sandbox["residency_generation"],
    ), "a released residency cannot be bound again"


async def _ciphertexts(pool) -> dict[tuple[str, str], list[str]]:
    """What each column named for ciphertext holds."""
    columns = await pool.fetch(
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_schema = 'public' AND column_name LIKE '%ciphertext%'"
    )
    return {
        (table, column): [
            value
            for (value,) in await pool.fetch(
                f"SELECT {column}::text FROM {table} WHERE {column} IS NOT NULL ORDER BY 1"
            )
        ]
        for table, column in columns
    }


async def test_a_key_handed_to_a_sandbox_leaves_no_copy(job_pool, job_store, monkeypatch):
    """The connection's own row holds the only one, so deleting it erases the key."""
    use_test_cipher(monkeypatch)
    connection = await _connection(job_store)
    job, _claim, sandbox = await _reserve_shared_chat(job_store)
    before = await _ciphertexts(job_pool)

    assert await bind_residency_access(
        job_store,
        user_id=OWNER_ID,
        access=ModelConnectionAccess(
            connection_id=connection["id"],
            revision=1,
            base_url=connection["base_url"],
            protocol="chat_completions",
            api_key=TEST_API_KEY,
        ),
        thread_id=job["thread_id"],
        generation=sandbox["residency_generation"],
    )

    member = await _membership(job_pool, job["thread_id"])
    assert member["residency_model_connection_id"] == connection["id"]
    own = ("agent_model_connections", "api_key_ciphertext")
    [key] = before[own]
    after = await _ciphertexts(job_pool)
    assert [place for place, held in after.items() if key in held] == [own]
    # A copy encrypted again would not read the same.
    assert after == before


async def test_an_expired_residency_cannot_be_bound(job_pool, job_store):
    connection = await _connection(job_store)
    job, _attempt, sandbox = await _reserve_shared_chat(job_store)
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_thread_sandbox_memberships "
            "SET residency_lease_expires_at = clock_timestamp() - INTERVAL '1 second' "
            "WHERE thread_id = $1",
            job["thread_id"],
        )
    assert not await job_store.model_connections.bind_residency(
        user_id=OWNER_ID,
        connection_id=connection["id"],
        revision=1,
        thread_id=job["thread_id"],
        generation=sandbox["residency_generation"],
    )


async def test_reservations_are_atomic_all_or_nothing_and_need_no_connection(job_pool, job_store):
    """The budget covers verifying a connection that does not exist yet."""
    reserve = job_store.model_connections.reserve_model_connection_checks
    assert await reserve(user_id=OWNER_ID, count=2, limit=3, seconds=3600)
    results = await asyncio.gather(
        *(reserve(user_id=OWNER_ID, count=1, limit=3, seconds=3600) for _ in range(2))
    )
    assert sorted(results) == [False, True], "two replicas cannot both take the last check"
    other = await reserve(user_id=OTHER_OWNER_ID, count=3, limit=3, seconds=3600)
    assert other, "each owner's limit is their own"
    # A save that needs more than is left takes nothing at all.
    assert await reserve(user_id=OTHER_OWNER_ID, count=1, limit=4, seconds=3600)
    assert not await reserve(user_id=OTHER_OWNER_ID, count=2, limit=4, seconds=3600)
    async with job_pool.acquire() as conn:
        counts = dict(
            await conn.fetch(
                "SELECT user_id, count(*) FROM agent_model_connection_checks GROUP BY user_id"
            )
        )
    assert counts == {OWNER_ID: 3, OTHER_OWNER_ID: 4}


async def test_a_reservation_drops_the_owners_checks_that_left_the_window(job_pool, job_store):
    """Nothing counts them again, so a reservation, granted or refused, leaves none behind."""
    await job_pool.executemany(
        "INSERT INTO agent_model_connection_checks (user_id, created_at) "
        "VALUES ($1, NOW() - make_interval(secs => $2))",
        [(OWNER_ID, 7200), (OWNER_ID, 3601), (OWNER_ID, 1800), (OTHER_OWNER_ID, 7200)],
    )

    async def kept(owner: str) -> int:
        return await job_pool.fetchval(
            "SELECT count(*) FROM agent_model_connection_checks WHERE user_id = $1", owner
        )

    reserve = job_store.model_connections.reserve_model_connection_checks
    assert not await reserve(user_id=OWNER_ID, count=3, limit=3, seconds=3600)
    assert (await kept(OWNER_ID), await kept(OTHER_OWNER_ID)) == (1, 1)
    assert await reserve(user_id=OWNER_ID, count=2, limit=3, seconds=3600)
    assert await kept(OWNER_ID) == 3


@pytest.mark.parametrize("meanwhile", ["moved", "disabled", "remodelled", "deleted"])
async def test_a_verified_edit_lands_only_on_the_row_its_verification_read(job_store, meanwhile):
    row = await _connection(job_store, models=("gpt-4.1", "o4-mini"))
    read = await _get(job_store, row)
    if meanwhile == "moved":
        assert await _commit(job_store, read, {"base_url": "https://newer.example"})
    elif meanwhile == "disabled":
        await job_store.model_connections.update_model_connection(
            user_id=OWNER_ID, connection_id=row["id"], changes={"enabled": False}
        )
        # Even enabled again: the credential revision moved.
        await job_store.model_connections.update_model_connection(
            user_id=OWNER_ID, connection_id=row["id"], changes={"enabled": True}
        )
    elif meanwhile == "remodelled":
        await job_store.model_connections.update_model_connection(
            user_id=OWNER_ID, connection_id=row["id"], changes={"models": ["gpt-4.1"]}
        )
    else:
        await job_store.model_connections.delete_model_connection(
            user_id=OWNER_ID, connection_id=row["id"]
        )
    before = await _get(job_store, row)

    late = await _commit(job_store, read, {"api_key_ciphertext": "ciphertext-late"})

    assert late is None
    assert await _get(job_store, row) == before, "the change made meanwhile stands"


async def test_a_model_removed_and_re_added_meanwhile_is_not_overwritten(job_store):
    """Review 3: the model list returns, the facts do not; a late save must lose."""
    row = await _connection(job_store, models=("gpt-4.1", "o4-mini"))
    read = await _get(job_store, row)
    removed = await job_store.model_connections.update_model_connection(
        user_id=OWNER_ID, connection_id=row["id"], changes={"models": ["gpt-4.1"]}
    )
    readded = await job_store.model_connections.commit_verified_update(
        user_id=OWNER_ID,
        connection_id=row["id"],
        expected=removed,
        changes={"models": ["gpt-4.1", "o4-mini"]},
        model_checks={"gpt-4.1": _facts(), "o4-mini": _facts("newer")},
    )
    assert readded["models"] == read["models"], "the list is back where the late save read it"

    late = await _commit(job_store, read, {"name": "Late"}, models=["gpt-4.1", "o4-mini"])

    assert late is None
    stored = await _get(job_store, row)
    assert stored["model_checks"]["o4-mini"]["checked_at"] == "newer"
    assert stored["name"] == "Mine"


async def test_a_rename_made_meanwhile_does_not_block_a_verified_edit(job_store):
    row = await _connection(job_store)
    read = await _get(job_store, row)
    await job_store.model_connections.update_model_connection(
        user_id=OWNER_ID, connection_id=row["id"], changes={"name": "Renamed meanwhile"}
    )
    committed = await _commit(job_store, read, {"api_key_ciphertext": "ciphertext-2"})
    assert committed["name"] == "Renamed meanwhile"
    assert committed["api_key_ciphertext"] == "ciphertext-2" and committed["enabled"] is True


async def test_two_verified_edits_from_one_read_never_both_land(job_store):
    row = await _connection(job_store)
    read = await _get(job_store, row)
    results = await asyncio.gather(
        _commit(job_store, read, {"models": ["gpt-4.1", "a"]}, models=["gpt-4.1", "a"]),
        _commit(job_store, read, {"models": ["gpt-4.1", "b"]}, models=["gpt-4.1", "b"]),
    )
    winners = [result for result in results if result is not None]
    assert len(winners) == 1, "the loser is refused, never merged half-way"
    stored = await _get(job_store, row)
    assert stored["models"] == winners[0]["models"]
    assert set(stored["model_checks"]) == set(winners[0]["models"])
