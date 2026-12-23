"""Real Postgres checks that one account's work stays off another account's machine (#476).

A host an account owns is a personal machine. It claims only that account's chats that name
it, and only while the setting is on; a managed host never claims a chat that names one. The
same holds for a group's restore and for a silent Host's stopped group.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest
from tests.support.agent_jobs import (
    create_job,
    reserve_shared_chat,
    shared_claim_attestation,
)
from tests.support.environments import save as save_environment
from tests.support.follow_ups import append_follow_up
from tests.support.sandbox_restores import (
    ARCHIVE_HOST,
    BASE,
    covered,
    enrol_host,
    state,
)
from tests.support.session_forks import run_turn

from cloud_agent.domain.conversation_refusals import PersonalMachineUnavailable
from cloud_agent.domain.host_pool import hash_secret
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.storage._sql.move_out import move_out_blocker

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _enrol(store: Storage, host: str, owner: str | None, *, token: str = "") -> dict:
    """Enroll ``host`` with a token ``owner`` holds, and bring it online."""
    token_hash = hash_secret(token or f"{host}-token")
    await store.host_pool.issue_enroll_token(
        token_hash=token_hash, host=host, ttl_seconds=900, owner_user_id=owner
    )
    assert await store.host_pool.consume_enroll_token(token_hash=token_hash, host=host)
    registered = await store.host_pool.register_host(
        host=host,
        credential_hash=f"{host}-hash",
        enrollment_token_hash=token_hash,
        capabilities=ARCHIVE_HOST,
        slots_total=8,
    )
    await store.host_pool.record_host_heartbeat(
        host=host,
        credential_hash=f"{host}-hash",
        capabilities=ARCHIVE_HOST,
        sandbox_image_digest=BASE,
        sandbox_archive_settings_applied_revision=1,
    )
    return registered


async def _claim(store: Storage, host: str, *, personal_machines: bool = True) -> dict | None:
    return await store.attempt_commands.claim_job(
        worker_id=f"{host}-worker",
        lease_ttl_seconds=60,
        host=host,
        host_credential_hash=f"{host}-hash",
        claim_attestation={
            **shared_claim_attestation(),
            "sandbox_image_digest": BASE,
            "runner_capabilities": ARCHIVE_HOST,
            "sandbox_archive_settings_applied_revision": 1,
        },
        personal_machines=personal_machines,
    )


async def _make_personal(pool, host: str, owner: str, *, thread_id: str | None) -> None:
    """Turn a managed host into ``owner``'s machine, and name it in ``thread_id``.

    What enrollment and admission would have written, for a group the shared helpers build on
    a managed host.
    """
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_runner_hosts SET owner_user_id = $2 WHERE host = $1", host, owner
        )
        if thread_id is not None:
            await conn.execute(
                "UPDATE agent_threads SET personal_host = $2 WHERE id = $1", thread_id, host
            )


async def _silent_for(pool, host: str, seconds: int) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_runner_hosts SET last_heartbeat_at = NOW() - make_interval(secs => $2) "
            "WHERE host = $1",
            host,
            seconds,
        )


async def test_a_machine_is_its_tokens_owners_and_no_one_enrolls_over_it(job_store: Storage):
    laptop = await _enrol(job_store, "laptop-1", "user-1")
    managed = await _enrol(job_store, "runner-m", None)

    assert laptop["owner_user_id"] == "user-1"
    assert managed["owner_user_id"] is None

    # Another account's token, the managed pool's, or none at all: refused, and the
    # machine keeps its credential.
    for owner, token in (("user-2", "other"), (None, "managed")):
        with pytest.raises(StorageConflict) as refused:
            await _enrol(job_store, "laptop-1", owner, token=token)
        assert refused.value.code is ConflictCode.HOST_IDENTITY_CONFLICT
    with pytest.raises(StorageConflict) as refused:
        await job_store.host_pool.register_host(host="laptop-1", credential_hash="stolen-hash")
    assert refused.value.code is ConflictCode.HOST_IDENTITY_CONFLICT
    kept = await job_store.host_pool.authenticate_host(
        host="laptop-1", credential_hash="laptop-1-hash"
    )
    assert kept is not None and kept["owner_user_id"] == "user-1"

    # Nor does an account take over a managed host.
    with pytest.raises(StorageConflict) as refused:
        await _enrol(job_store, "runner-m", "user-1", token="mine")
    assert refused.value.code is ConflictCode.HOST_IDENTITY_CONFLICT

    # Its owner may enroll it again, rebuilt.
    again = await _enrol(job_store, "laptop-1", "user-1", token="rebuilt")
    assert again["owner_user_id"] == "user-1"


async def test_a_chat_names_only_its_owners_enrolled_machine(job_store: Storage):
    await _enrol(job_store, "laptop-1", "user-1")
    await _enrol(job_store, "runner-m", None)

    for user_id, host in (("user-2", "laptop-1"), ("user-1", "runner-m"), ("user-1", "gone")):
        with pytest.raises(PersonalMachineUnavailable):
            await create_job(job_store, user_id=user_id, personal_host=host)

    assert await job_store.host_pool.set_host_status(host="laptop-1", status="disabled") == "ok"
    with pytest.raises(PersonalMachineUnavailable):
        await create_job(job_store, user_id="user-1", personal_host="laptop-1")


async def test_managed_and_personal_hosts_each_take_only_their_own_chats(job_store: Storage):
    await _enrol(job_store, "laptop-1", "user-1")
    await _enrol(job_store, "runner-m", None)
    personal = await create_job(job_store, user_id="user-1", personal_host="laptop-1")

    # No fallback: the pool never takes a chat that names a machine.
    assert await _claim(job_store, "runner-m") is None
    # Off by default: the machine takes nothing.
    assert await _claim(job_store, "laptop-1", personal_machines=False) is None

    claimed = await _claim(job_store, "laptop-1")
    assert claimed is not None and claimed["id"] == personal["id"]

    managed = await create_job(job_store, user_id="user-1")
    assert await _claim(job_store, "laptop-1") is None
    claimed = await _claim(job_store, "runner-m")
    assert claimed is not None and claimed["id"] == managed["id"]


async def test_a_machine_takes_no_other_accounts_chat_even_one_that_names_it(
    job_pool, job_store: Storage
):
    await _enrol(job_store, "laptop-1", "user-1")
    other = await create_job(job_store, user_id="user-2")
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_threads SET personal_host = 'laptop-1' WHERE id = $1",
            other["thread_id"],
        )

    assert await _claim(job_store, "laptop-1") is None


async def test_the_pool_pin_does_not_hold_back_a_personal_machine(job_store: Storage):
    await _enrol(job_store, "laptop-1", "user-1")
    await _enrol(job_store, "runner-m", None)
    assert await job_store.host_pool.set_active_runner_host(host="runner-m")
    personal = await create_job(job_store, user_id="user-1", personal_host="laptop-1")

    claimed = await _claim(job_store, "laptop-1")
    assert claimed is not None and claimed["id"] == personal["id"]


async def test_a_silent_machines_group_waits_for_it(job_pool, job_store: Storage):
    """No other host takes it over, the owner's other machines and the pool included."""
    job, group = await covered(job_pool, job_store)
    await _make_personal(job_pool, "runner-a", "user-1", thread_id=job["thread_id"])
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    await enrol_host(job_store, "runner-m", ARCHIVE_HOST)
    await _enrol(job_store, "laptop-2", "user-1")
    await _enrol(job_store, "laptop-3", "user-2")
    await _silent_for(job_pool, "runner-a", 7200)

    for host in ("runner-m", "laptop-2", "laptop-3"):
        assert await _claim(job_store, host) is None, host
    assert (await state(job_pool))["host"] == "runner-a"

    await _silent_for(job_pool, "runner-a", 0)
    claimed = await _claim(job_store, "runner-a")
    assert claimed is not None and claimed["id"] == follow_up["id"]
    assert (await state(job_pool))["container_id"] == group["container_id"]


async def test_a_group_a_machine_holds_moves_to_no_managed_host(job_pool, job_store: Storage):
    """Whatever its chat names: the group itself is the machine's."""
    job, _ = await covered(job_pool, job_store)
    await _make_personal(job_pool, "runner-a", "user-1", thread_id=None)
    assert await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    await enrol_host(job_store, "runner-m", ARCHIVE_HOST)
    await _silent_for(job_pool, "runner-a", 7200)

    assert await _claim(job_store, "runner-m") is None
    assert (await state(job_pool))["state"] == "stopped"


async def test_a_removed_machines_group_stays_with_it_and_continues_when_it_returns(
    job_pool, job_store: Storage
):
    """Its checkpoint moves it nowhere: no other host may run its chats, so it stays bound."""
    job, group = await covered(job_pool, job_store)
    await _make_personal(job_pool, "runner-a", "user-1", thread_id=job["thread_id"])
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    await enrol_host(job_store, "runner-m", ARCHIVE_HOST)
    await _enrol(job_store, "laptop-2", "user-1")

    assert await job_store.host_pool.remove_host(host="runner-a") == "cannot_move"
    assert (await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True)) == "ok"
    assert (await state(job_pool))["state"] == "stopped"
    assert await _claim(job_store, "runner-m") is None
    assert await _claim(job_store, "laptop-2") is None

    # Its owner enrolls it again, and it continues the group it still holds.
    await _enrol(job_store, "runner-a", "user-1", token="returned")
    claimed = await _claim(job_store, "runner-a")
    assert claimed is not None and claimed["id"] == follow_up["id"]
    assert (await state(job_pool))["container_id"] == group["container_id"]


async def test_two_owners_registering_one_new_name_at_once_get_it_once(job_store: Storage):
    async def register(owner: str) -> str | None:
        token_hash = hash_secret(f"race-{owner}")
        await job_store.host_pool.issue_enroll_token(
            token_hash=token_hash, host="laptop-new", ttl_seconds=900, owner_user_id=owner
        )
        assert await job_store.host_pool.consume_enroll_token(
            token_hash=token_hash, host="laptop-new"
        )
        try:
            await job_store.host_pool.register_host(
                host="laptop-new",
                credential_hash=f"{owner}-hash",
                enrollment_token_hash=token_hash,
            )
        except StorageConflict as refused:
            assert refused.code is ConflictCode.HOST_IDENTITY_CONFLICT
            return None
        return owner

    winners = await asyncio.gather(register("user-1"), register("user-2"))
    registered = [owner for owner in winners if owner is not None]
    assert len(registered) == 1
    kept = await job_store.host_pool.authenticate_host(
        host="laptop-new", credential_hash=f"{registered[0]}-hash"
    )
    assert kept is not None and kept["owner_user_id"] == registered[0]


async def test_a_fork_runs_on_its_sources_machine(job_pool, job_store: Storage):
    job, claim, sandbox = await reserve_shared_chat(job_store)
    await run_turn(job_store, job, claim, sandbox)
    await _make_personal(job_pool, "shared-runner", "user-1", thread_id=job["thread_id"])

    operation = await job_store.session_fork.prepare_session_fork(
        source_job_id=job["id"], user_id="user-1", idempotency_key="personal-fork"
    )

    async with job_pool.acquire() as conn:
        named = await conn.fetchval(
            "SELECT personal_host FROM agent_threads WHERE id = $1",
            operation["target_thread_id"],
        )
    assert named == "shared-runner"


async def test_a_machine_takes_no_environment_run(job_store: Storage, monkeypatch):
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "environment-test-key")
    environment = await save_environment(job_store)
    run = await job_store.environments.create_environment_run(
        "alice",
        repo="org/repo",
        base_sha="a" * 40,
        selection={"environment_id": environment["id"], "environment_id_provided": True},
        key="first",
    )
    await _enrol(job_store, "laptop-1", "alice")
    await _enrol(job_store, "runner-m", None)

    claim = job_store.environments.claim_environment_run
    assert await claim("laptop-1", "laptop-1-hash", shared_claim_attestation()) is None
    claimed = await claim("runner-m", "runner-m-hash", shared_claim_attestation())
    assert claimed is not None and claimed["id"] == run["id"]


async def test_a_personal_machine_is_no_move_out_target_for_a_managed_host(
    job_pool, job_store: Storage
):
    await covered(job_pool, job_store)
    await _enrol(job_store, "laptop-2", "user-1")

    async with job_pool.acquire() as conn:
        assert await move_out_blocker(conn, ["runner-a"], need_target=True) == "no_restore_target"
    await enrol_host(job_store, "runner-m", ARCHIVE_HOST)
    async with job_pool.acquire() as conn:
        assert await move_out_blocker(conn, ["runner-a"], need_target=True) is None
