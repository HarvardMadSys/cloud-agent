"""Real PostgreSQL behaviour of owners' model connections and the turns that name them."""

from __future__ import annotations

import asyncio

import asyncpg
import pytest
from tests.support.agent_jobs import (
    claim_job as _claim,
    create_job,
    reserve_shared_chat,
    shared_claim_attestation as _shared_claim_attestation,
)
from tests.support.follow_ups import append_follow_up
from tests.support.model_connections import OTHER_OWNER_ID, OWNER_ID, admit_owner

from cloud_agent.application.model_connections import (
    bind_residency_access,
    connection_access,
    model_connection_cipher,
    model_connection_scan_cipher,
    new_connection_id,
)
from cloud_agent.domain.model_connections import ModelConnectionConflict
from cloud_agent_shared.model_connections import ProtocolPlan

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


async def test_a_create_stores_each_models_verification_at_the_first_revision(job_store):
    row = await _connection(job_store, models=("gpt-4.1", "o4-mini"))
    assert "protocols" not in row, "there is no manual declaration of APIs"
    assert {m: r["revision"] for m, r in row["model_checks"].items()} == {
        "gpt-4.1": 1,
        "o4-mini": 1,
    }
    assert row["config_revision"] == 1 and row["credential_revision"] == 1


async def test_only_actual_changes_raise_revisions_and_an_unverified_edit_adds_nothing(job_store):
    row = await _connection(job_store, models=("gpt-4.1", "o4-mini"))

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
    second = await connections.claim_model_account(user_id="user-1", handle=_HANDLE_B, seconds=600)
    assert second is not None and second.until != first.until

    # The first setup outlived its claim: giving it back leaves the second's.
    await connections.release_model_account(user_id="user-1", until=first.until)
    assert (
        await connections.claim_model_account(user_id="user-1", handle=_HANDLE_B, seconds=600)
        is None
    )

    await connections.release_model_account(user_id="user-1", until=second.until)
    assert await connections.claim_model_account(user_id="user-1", handle=_HANDLE_B, seconds=600)


async def test_a_claim_left_by_a_stopped_setup_expires(job_pool, job_store):
    connections = job_store.model_connections
    assert await connections.claim_model_account(user_id="user-1", handle=_HANDLE_A, seconds=600)
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_model_account_handles SET claimed_until = NOW() - interval '1 second'"
        )

    taken = await connections.claim_model_account(user_id="user-1", handle=_HANDLE_B, seconds=600)
    assert taken is not None and taken.handle == _HANDLE_A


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
        "scan_key_ciphertext": "scan-1",
    }

    assert not await job_store.model_connections.bind_residency(
        user_id=OTHER_OWNER_ID, revision=1, **bind
    )
    assert not await job_store.model_connections.bind_residency(
        user_id=OWNER_ID, revision=2, **bind
    )
    assert await job_store.model_connections.bind_residency(user_id=OWNER_ID, revision=1, **bind)
    member = await _membership(job_pool, job["thread_id"])
    assert member["residency_model_connection_id"] == connection["id"]
    assert member["residency_model_connection_revision"] == 1

    # A current binding is not stale: nothing is released.
    assert (
        await job_store.model_connections.release_stale_residencies(
            user_id=OWNER_ID, connection_id=connection["id"]
        )
        == []
    )

    # A fresh generation starts unbound: the binding names one process.
    rotated = await job_store.residency.establish_residency(
        thread_id=job["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host="shared-runner",
        sandbox_id=sandbox["sandbox_id"],
        runtime_id="claude-code",
        runtime_version=sandbox["runtime_version"],
        ttl_seconds=1800,
    )
    member = await _membership(job_pool, job["thread_id"])
    assert member["residency_generation"] == rotated["generation"]
    assert member["residency_model_connection_id"] is None
    assert rotated["model_connection_id"] is None and rotated["runtime"] == "claude-code"

    # A key rotation must not stop a newer Gateway process merely because an
    # older generation of this member used the key.
    assert await _commit(job_store, connection, {"api_key_ciphertext": "ciphertext-2"})
    assert (
        await job_store.model_connections.release_stale_residencies(
            user_id=OWNER_ID, connection_id=connection["id"]
        )
        == []
    )
    assert (await _membership(job_pool, job["thread_id"]))["residency_status"] == "hot"


@pytest.mark.parametrize("change", ["rotate", "disable", "delete"])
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
        scan_key_ciphertext="scan-1",
    )
    if change == "rotate":
        assert await _commit(job_store, connection, {"api_key_ciphertext": "ciphertext-2"})
    elif change == "disable":
        await job_store.model_connections.update_model_connection(
            user_id=OWNER_ID, connection_id=connection["id"], changes={"enabled": False}
        )
    else:
        await job_store.model_connections.delete_model_connection(
            user_id=OWNER_ID, connection_id=connection["id"]
        )

    # Another owner cannot release it, even naming the same connection id.
    assert (
        await job_store.model_connections.release_stale_residencies(
            user_id=OTHER_OWNER_ID, connection_id=connection["id"]
        )
        == []
    )
    released = await job_store.model_connections.release_stale_residencies(
        user_id=OWNER_ID, connection_id=connection["id"]
    )

    assert released == [
        {
            "thread_id": job["thread_id"],
            "generation": sandbox["residency_generation"],
            "host": "shared-runner",
        }
    ]
    assert (await _membership(job_pool, job["thread_id"]))["residency_status"] == "none"
    assert not await job_store.model_connections.bind_residency(
        user_id=OWNER_ID,
        connection_id=connection["id"],
        revision=1,
        thread_id=job["thread_id"],
        generation=sandbox["residency_generation"],
        scan_key_ciphertext="scan-1",
    ), "a released residency cannot be bound again"


async def test_a_relayed_residency_is_bound_without_a_scan_copy_of_the_key(job_pool, job_store):
    """Its group is handed a placeholder: there is no key in it to scan for."""
    connection = await _connection(job_store)
    job, _claim, sandbox = await _reserve_shared_chat(job_store)
    bind = {
        "user_id": OWNER_ID,
        "connection_id": connection["id"],
        "revision": 1,
        "thread_id": job["thread_id"],
        "generation": sandbox["residency_generation"],
    }

    assert await job_store.model_connections.bind_residency(scan_key_ciphertext=None, **bind)
    member = await _membership(job_pool, job["thread_id"])
    assert member["residency_model_connection_id"] == connection["id"]
    assert member["residency_model_connection_revision"] == 1
    assert await _scan_ciphertexts(job_pool, sandbox["sandbox_id"]) == []

    # The same revision handed over as a key later (the deployment's secret
    # was cleared) keeps its copy then: nothing stood in its place.
    assert await job_store.model_connections.bind_residency(scan_key_ciphertext="scan-1", **bind)
    assert await _scan_ciphertexts(job_pool, sandbox["sandbox_id"]) == ["scan-1"]

    # Bound as the owner's own, so a change to the connection still finds it.
    await job_store.model_connections.update_model_connection(
        user_id=OWNER_ID, connection_id=connection["id"], changes={"enabled": False}
    )
    [released] = await job_store.model_connections.release_stale_residencies(
        user_id=OWNER_ID, connection_id=connection["id"]
    )
    assert released["thread_id"] == job["thread_id"]


_CIPHER_SECRET = "model-connection-store-test-key-0123456789abcdef"


async def _keyed_connection(store, *, name: str, key: str) -> dict:
    await admit_owner(store, OWNER_ID)
    row = await store.model_connections.create_model_connection(
        user_id=OWNER_ID,
        values={
            "id": new_connection_id(),
            "name": name,
            "base_url": "https://models.example/v1",
            "models": ["gpt-4.1"],
            "api_key_ciphertext": model_connection_cipher().encrypt(key),
            "model_checks": {"gpt-4.1": _facts()},
        },
    )
    return row


async def _second_shared_chat(store, sandbox_id: str) -> tuple[dict, dict, dict]:
    """Another of user-1's chats, in a sandbox group of its own on the same host."""
    job = await _create_job(store, repo=None, base_sha="b" * 40, task_prompt=sandbox_id)
    claim = await _claim(
        store,
        worker_id=f"worker-{sandbox_id}",
        lease_ttl_seconds=60,
        host="shared-runner",
        host_credential_hash="test-credential-hash",
        claim_attestation=_shared_claim_attestation(),
    )
    assert claim is not None and claim["id"] == job["id"]
    sandbox = await store.sandbox.reserve_thread_sandbox(
        thread_id=job["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host="shared-runner",
        sandbox_id=sandbox_id,
        container_name=f"freeinference-{sandbox_id}",
        runtime_id="claude-code",
        runtime_version=claim.get("runtime_version"),
        sandbox_image_digest=claim.get("sandbox_image_digest"),
        execution_profile=job["execution_profile"],
    )
    residency = await store.residency.establish_residency(
        thread_id=job["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host="shared-runner",
        sandbox_id=sandbox_id,
        runtime_id="claude-code",
        runtime_version=sandbox["runtime_version"],
        ttl_seconds=1800,
    )
    assert residency is not None
    return job, claim, {**sandbox, "residency_generation": residency["generation"]}


async def _bind(store, row: dict, job: dict, generation: int) -> bool:
    current = await store.model_connections.get_model_connection(
        user_id=OWNER_ID, connection_id=row["id"]
    )
    return await bind_residency_access(
        store.model_connections,
        user_id=OWNER_ID,
        access=connection_access(
            current,
            ProtocolPlan("chat_completions", "chat_completions"),
            model_connection_cipher(),
            user_id=OWNER_ID,
            thread_id=job["thread_id"],
            model=job["model"],
        ),
        thread_id=job["thread_id"],
        generation=generation,
    )


async def _scan_ciphertexts(pool, sandbox_id: str) -> list[str]:
    """The scan-only copies of the keys a group was handed, as stored, oldest first."""
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT key_ciphertext FROM agent_model_connection_scan_keys "
            "WHERE sandbox_id = $1 ORDER BY id",
            sandbox_id,
        )
    return [str(row["key_ciphertext"]) for row in rows]


async def _scan_copies(pool, sandbox_id: str) -> set[str]:
    """The scan-only copies of the keys a group was handed, decrypted."""
    cipher = model_connection_scan_cipher()
    return {cipher.decrypt(ciphertext) for ciphertext in await _scan_ciphertexts(pool, sandbox_id)}


async def test_a_groups_scan_holds_only_the_keys_its_own_members_were_handed(
    job_pool, job_store, monkeypatch
):
    """Two connections, two groups of one owner: neither scan sees the other's key."""
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", _CIPHER_SECRET)
    first = await _keyed_connection(job_store, name="A", key="key-for-group-a-1111")
    second = await _keyed_connection(job_store, name="B", key="key-for-group-b-2222")
    unused = await _keyed_connection(job_store, name="Unused", key="key-never-used-3333")
    job_a, _claim_a, group_a = await _reserve_shared_chat(job_store)
    job_b, _claim_b, group_b = await _second_shared_chat(job_store, "asbx_second_group")

    assert await _bind(job_store, first, job_a, group_a["residency_generation"])
    assert await _bind(job_store, second, job_b, group_b["residency_generation"])

    in_a = await _scan_copies(job_pool, group_a["sandbox_id"])
    in_b = await _scan_copies(job_pool, group_b["sandbox_id"])
    assert in_a == {"key-for-group-a-1111"}
    assert in_b == {"key-for-group-b-2222"}
    assert "key-never-used-3333" not in in_a | in_b
    assert unused["id"] not in {first["id"], second["id"]}


@pytest.mark.parametrize("then", ["rotate", "delete"])
async def test_a_key_a_group_used_stays_in_its_scan_after_rotation_or_deletion(
    job_pool, job_store, monkeypatch, then
):
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", _CIPHER_SECRET)
    row = await _keyed_connection(job_store, name="A", key="first-key-aaaa")
    job, claim, group = await _reserve_shared_chat(job_store)
    assert await _bind(job_store, row, job, group["residency_generation"])

    assert await _commit(
        job_store, row, {"api_key_ciphertext": model_connection_cipher().encrypt("second-key-bbbb")}
    )
    # The next process gets the new key, under a new residency generation.
    renewed = await job_store.residency.establish_residency(
        thread_id=job["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host="shared-runner",
        sandbox_id=group["sandbox_id"],
        runtime_id="claude-code",
        runtime_version=group["runtime_version"],
        ttl_seconds=1800,
    )
    assert await _bind(job_store, row, job, renewed["generation"])
    if then == "delete":
        await job_store.model_connections.delete_model_connection(
            user_id=OWNER_ID, connection_id=row["id"]
        )

    assert await _scan_copies(job_pool, group["sandbox_id"]) == {
        "first-key-aaaa",
        "second-key-bbbb",
    }
    if then == "delete":
        # The scan copies never stand in for the execution key.
        tombstone = await job_store.model_connections.get_model_connection(
            user_id=OWNER_ID, connection_id=row["id"]
        )
        assert tombstone["api_key_ciphertext"] is None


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
        scan_key_ciphertext="scan-1",
    )
    async with job_pool.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM agent_model_connection_scan_keys") == 0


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


@pytest.mark.parametrize("meanwhile", ["rotated", "moved", "disabled", "remodelled", "deleted"])
async def test_a_verified_edit_lands_only_on_the_row_its_verification_read(job_store, meanwhile):
    row = await _connection(job_store, models=("gpt-4.1", "o4-mini"))
    read = await _get(job_store, row)
    if meanwhile == "rotated":
        assert await _commit(job_store, read, {"api_key_ciphertext": "ciphertext-newer"})
    elif meanwhile == "moved":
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


async def test_a_rename_does_not_release_a_running_residency(job_pool, job_store):
    """F1: retained processes survive an edit that changes nothing they hold."""
    connection = await _connection(job_store)
    job, _claim, sandbox = await _reserve_shared_chat(job_store)
    assert await job_store.model_connections.bind_residency(
        user_id=OWNER_ID,
        connection_id=connection["id"],
        revision=1,
        thread_id=job["thread_id"],
        generation=sandbox["residency_generation"],
        scan_key_ciphertext="scan-1",
    )
    await job_store.model_connections.update_model_connection(
        user_id=OWNER_ID,
        connection_id=connection["id"],
        changes={"name": "Renamed", "models": connection["models"], "enabled": True},
    )
    assert (
        await job_store.model_connections.release_stale_residencies(
            user_id=OWNER_ID, connection_id=connection["id"]
        )
        == []
    )
    assert (await _membership(job_pool, job["thread_id"]))["residency_status"] == "hot"
