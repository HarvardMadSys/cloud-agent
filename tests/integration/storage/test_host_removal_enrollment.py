"""What removing a host waits for, and that it ends its name's enrollment, against real Postgres."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest
from tests.support.db import settle_task, waiting_on
from tests.support.environments import save as _save_environment
from tests.support.host_pool import (
    claim_job as _claim,
    create_job as _create_job,
    shared_attestation as _attestation,
)

from cloud_agent.domain.compute import RECLAIMED_QUIET_SECONDS
from cloud_agent.domain.host_pool import (
    HOST_DISABLED,
    HOST_DRAINING,
    HOST_ENROLLING,
    HOST_ONLINE,
    hash_secret,
)
from cloud_agent.ports.errors import ConflictCode, StorageConflict

if TYPE_CHECKING:
    import asyncpg

    from cloud_agent.domain.host_pool import ForceReason
    from cloud_agent.storage.assembly import Storage
    from cloud_agent.storage.repositories.host_pool import PostgresHostPoolRepository

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_HOST = "runner-a"
#: The credential ``claim_job`` presents for ``_HOST`` unless told otherwise.
_CREDENTIAL = f"cred-{_HOST}"


async def _issue(hosts: PostgresHostPoolRepository, token: str, *, host: str = _HOST) -> str:
    """Issue a day-long token for ``host``, as an administrator may, and return its hash."""
    token_hash = hash_secret(token)
    await hosts.issue_enroll_token(token_hash=token_hash, host=host, ttl_seconds=86400)
    return token_hash


async def _register(
    hosts: PostgresHostPoolRepository, token_hash: str, *, credential: str = _CREDENTIAL
) -> dict | None:
    """What the registration route does: spend the token, then register under it.

    ``None`` when the token is refused, which the route answers with 401.
    """
    if not await hosts.consume_enroll_token(token_hash=token_hash, host=_HOST):
        return None
    return await hosts.register_host(
        host=_HOST,
        credential_hash=hash_secret(credential),
        enrollment_token_hash=token_hash,
        slots_total=2,
    )


async def _enrol(hosts: PostgresHostPoolRepository) -> None:
    """Enrol ``_HOST`` with a token of its own and bring it online."""
    assert await _register(hosts, await _issue(hosts, "first")) is not None
    online = await hosts.record_host_heartbeat(host=_HOST, credential_hash=hash_secret(_CREDENTIAL))
    assert online["status"] == HOST_ONLINE


async def _fall_silent(db: asyncpg.Pool, seconds: int = RECLAIMED_QUIET_SECONDS + 1) -> None:
    """Move the last report of ``_HOST`` back, as if its machine had stopped then."""
    await db.execute(
        "UPDATE agent_runner_hosts SET last_heartbeat_at=NOW() - make_interval(secs => $2) "
        "WHERE host=$1",
        _HOST,
        seconds,
    )


async def _start_turn(store: Storage) -> dict:
    """A turn running on ``_HOST``: what makes a removal wait."""
    await _create_job(store)
    claim = await _claim(store, worker_id="w1", lease_ttl_seconds=60, host=_HOST)
    assert claim is not None
    return claim


async def _end_turn(store: Storage, claim: dict) -> None:
    assert await store.attempt_commands.transition(
        job_id=claim["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        from_states=("running",),
        to_state="failed",
        detail="ended so the removal can finish",
    )


async def _queue_environment_test(store: Storage, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "environment-test-key")
    environment = await _save_environment(store)
    await store.environments.create_environment_run(
        "alice",
        repo="org/repo",
        base_sha="a" * 40,
        selection={"environment_id": environment["id"], "environment_id_provided": True},
        key=None,
    )


async def _claim_environment_run(store: Storage) -> dict | None:
    return await store.environments.claim_environment_run(
        _HOST, hash_secret(_CREDENTIAL), _attestation()
    )


async def _remove(
    db: asyncpg.Pool, store: Storage, hosts: PostgresHostPoolRepository, removal: str
) -> None:
    """Take ``_HOST`` out of the pool the way ``removal`` names; it ends revoked."""
    if removal == "forced":
        await _fall_silent(db)
        assert await hosts.remove_host(host=_HOST, force=True, reason="gone") == "ok"
    elif removal == "idle":
        assert await hosts.remove_host(host=_HOST) == "ok"
    else:
        claim = await _start_turn(store)
        assert await hosts.remove_host(host=_HOST) == "draining"
        await _end_turn(store, claim)
        assert await hosts.finish_host_removals() == [_HOST]
    removed = await hosts.get_host(host=_HOST)
    assert removed is not None
    assert removed["status"] == HOST_DISABLED and removed["enrolled"] is False


async def test_a_removal_waits_for_the_environment_run_the_host_holds(
    host_pool_store: Storage, hosts: PostgresHostPoolRepository, monkeypatch: pytest.MonkeyPatch
):
    """Revoked now, the host could not report the outcome, and the run would fail."""
    await _enrol(hosts)
    await _queue_environment_test(host_pool_store, monkeypatch)
    run = await _claim_environment_run(host_pool_store)
    assert run is not None

    assert await hosts.remove_host(host=_HOST) == "draining"
    assert await hosts.finish_host_removals() == []
    waiting = await hosts.get_host(host=_HOST)
    assert waiting is not None
    assert waiting["status"] == HOST_DRAINING and waiting["enrolled"] is True

    assert await host_pool_store.environments.update_environment_run(
        run["id"],
        _HOST,
        run["lease_generation"],
        {"state": "succeeded", "cleanup_complete": True},
    )
    assert await hosts.finish_host_removals() == [_HOST]


async def test_a_forced_removal_does_not_wait_for_an_environment_run(
    host_pool_db: asyncpg.Pool,
    host_pool_store: Storage,
    hosts: PostgresHostPoolRepository,
    monkeypatch: pytest.MonkeyPatch,
):
    await _enrol(hosts)
    await _queue_environment_test(host_pool_store, monkeypatch)
    assert await _claim_environment_run(host_pool_store) is not None

    await _remove(host_pool_db, host_pool_store, hosts, "forced")


async def test_a_removal_behind_a_claim_waits_for_the_environment_run_it_took(
    host_pool_db: asyncpg.Pool,
    host_pool_store: Storage,
    hosts: PostgresHostPoolRepository,
    monkeypatch: pytest.MonkeyPatch,
):
    await _enrol(hosts)
    await _queue_environment_test(host_pool_store, monkeypatch)

    claiming = removing = None
    try:
        async with host_pool_db.acquire() as blocker, blocker.transaction():
            # Holding the host's row stops the claim halfway, with its first locks taken.
            await blocker.execute(
                "SELECT 1 FROM agent_runner_hosts WHERE host = $1 FOR UPDATE", _HOST
            )
            claiming = asyncio.create_task(_claim_environment_run(host_pool_store))
            claim = await waiting_on(host_pool_db, blocker.get_server_pid())
            removing = asyncio.create_task(hosts.remove_host(host=_HOST))
            await waiting_on(host_pool_db, claim)
        assert await claiming is not None
        assert await removing == "draining"
    finally:
        await settle_task(claiming)
        await settle_task(removing)


@pytest.mark.parametrize("removal", ["forced", "idle", "deferred"])
async def test_a_token_issued_before_a_removal_cannot_enrol_the_host_again(
    host_pool_db: asyncpg.Pool,
    host_pool_store: Storage,
    hosts: PostgresHostPoolRepository,
    removal: str,
):
    await _enrol(hosts)
    left_over = await _issue(hosts, "left-over")
    other_host = await _issue(hosts, "other-host", host="runner-b")

    await _remove(host_pool_db, host_pool_store, hosts, removal)

    # The removed machine presents the token it kept: refused, and nothing changes.
    assert await _register(hosts, left_over, credential="cred-after-removal") is None
    removed = await hosts.get_host(host=_HOST)
    assert removed is not None
    assert removed["status"] == HOST_DISABLED and removed["enrolled"] is False
    assert (
        await hosts.authenticate_host(host=_HOST, credential_hash=hash_secret("cred-after-removal"))
        is None
    )
    # Another host's token belongs to that host's name, and survives.
    assert await hosts.consume_enroll_token(token_hash=other_host, host="runner-b")
    # A token issued after the removal is how a rebuilt machine returns.
    rebuilt = await _register(hosts, await _issue(hosts, "rebuilt"), credential="cred-rebuilt")
    assert rebuilt is not None and rebuilt["status"] == HOST_ENROLLING


async def test_a_token_issued_before_a_waiting_removal_cannot_cancel_it(
    host_pool_store: Storage, hosts: PostgresHostPoolRepository
):
    """Registering clears a pending removal, so a token from before it must not register."""
    await _enrol(hosts)
    left_over = await _issue(hosts, "left-over")
    await _start_turn(host_pool_store)

    assert await hosts.remove_host(host=_HOST) == "draining"

    assert await _register(hosts, left_over, credential="cred-after-removal") is None
    waiting = await hosts.get_host(host=_HOST)
    assert waiting is not None
    assert waiting["status"] == HOST_DRAINING
    assert waiting["removal_requested_at"] is not None
    # One issued after the request starts the machine afresh, as re-enrolling
    # a removing host always did.
    rebuilt = await _register(hosts, await _issue(hosts, "rebuilt"), credential="cred-rebuilt")
    assert rebuilt is not None
    assert rebuilt["status"] == HOST_ENROLLING
    assert rebuilt["removal_requested_at"] is None


async def test_a_completed_removal_ends_the_tokens_issued_while_it_waited(
    host_pool_store: Storage, hosts: PostgresHostPoolRepository
):
    """The revocation deletes the name's tokens again, so a removal that completes stays done."""
    await _enrol(hosts)
    claim = await _start_turn(host_pool_store)
    assert await hosts.remove_host(host=_HOST) == "draining"
    issued_while_waiting = await _issue(hosts, "while-waiting")
    await _end_turn(host_pool_store, claim)

    assert await hosts.finish_host_removals() == [_HOST]

    assert await _register(hosts, issued_while_waiting, credential="cred-after-removal") is None
    removed = await hosts.get_host(host=_HOST)
    assert removed is not None
    assert removed["status"] == HOST_DISABLED and removed["enrolled"] is False


@pytest.mark.parametrize("removal", ["forced", "requested"])
async def test_a_token_spent_just_before_a_removal_cannot_undo_it(
    host_pool_db: asyncpg.Pool,
    host_pool_store: Storage,
    hosts: PostgresHostPoolRepository,
    removal: str,
):
    """The route spends the token, then registers: a removal committed in between wins."""
    await _enrol(hosts)
    spent = await _issue(hosts, "spent")
    assert await hosts.consume_enroll_token(token_hash=spent, host=_HOST)
    if removal == "forced":
        await _fall_silent(host_pool_db)
        assert await hosts.remove_host(host=_HOST, force=True, reason="gone") == "ok"
    else:
        await _start_turn(host_pool_store)
        assert await hosts.remove_host(host=_HOST) == "draining"
    before = await hosts.get_host(host=_HOST)

    with pytest.raises(StorageConflict) as refused:
        await hosts.register_host(
            host=_HOST,
            credential_hash=hash_secret("cred-after-removal"),
            enrollment_token_hash=spent,
        )

    assert refused.value.code is ConflictCode.ENROLLMENT_TOKEN_REMOVED
    assert await hosts.get_host(host=_HOST) == before


async def test_a_registration_cannot_overtake_a_removal_that_is_completing(
    host_pool_db: asyncpg.Pool, host_pool_store: Storage, hosts: PostgresHostPoolRepository
):
    """The removal completes while a registration waits: the registration is refused."""
    await _enrol(hosts)
    claim = await _start_turn(host_pool_store)
    assert await hosts.remove_host(host=_HOST) == "draining"
    spent = await _issue(hosts, "while-waiting")
    assert await hosts.consume_enroll_token(token_hash=spent, host=_HOST)
    await _end_turn(host_pool_store, claim)

    finishing = registering = None
    try:
        async with host_pool_db.acquire() as blocker, blocker.transaction():
            # Holding the token stops the removal where it deletes the name's
            # tokens, after it has disabled the host.
            await blocker.execute(
                "SELECT 1 FROM agent_host_enroll_tokens WHERE token_hash = $1 FOR UPDATE", spent
            )
            finishing = asyncio.create_task(hosts.finish_host_removals())
            removal = await waiting_on(host_pool_db, blocker.get_server_pid())
            registering = asyncio.create_task(
                hosts.register_host(
                    host=_HOST,
                    credential_hash=hash_secret("cred-after-removal"),
                    enrollment_token_hash=spent,
                )
            )
            await waiting_on(host_pool_db, removal)
        assert await finishing == [_HOST]
        with pytest.raises(StorageConflict) as refused:
            await registering
    finally:
        await settle_task(finishing)
        await settle_task(registering)

    assert refused.value.code is ConflictCode.ENROLLMENT_TOKEN_REMOVED
    removed = await hosts.get_host(host=_HOST)
    assert removed is not None
    assert removed["status"] == HOST_DISABLED and removed["enrolled"] is False


@pytest.mark.parametrize("reason", ["gone", None])
async def test_a_host_that_reports_is_not_forced_out_as_gone(
    host_pool_db: asyncpg.Pool,
    host_pool_store: Storage,
    hosts: PostgresHostPoolRepository,
    reason: ForceReason | None,
):
    """It may have come back after the administrator looked, and its turns run on."""
    await _enrol(hosts)
    await _start_turn(host_pool_store)
    await _fall_silent(host_pool_db, RECLAIMED_QUIET_SECONDS - 30)
    before = await hosts.get_host(host=_HOST)

    refused = await hosts.remove_host(host=_HOST, force=True, reason=reason)

    assert refused == "still_reporting"
    assert await hosts.get_host(host=_HOST) == before
    await _fall_silent(host_pool_db)
    assert await hosts.remove_host(host=_HOST, force=True, reason=reason) == "ok"


async def test_a_host_registered_again_is_not_forced_out_before_its_first_report(
    host_pool_db: asyncpg.Pool, host_pool_store: Storage, hosts: PostgresHostPoolRepository
):
    """Its heartbeat starts over, and its turns run on."""
    await _enrol(hosts)
    await host_pool_db.execute(
        "UPDATE agent_runner_hosts SET last_seen_at=NOW() - INTERVAL '1 day' WHERE host=$1", _HOST
    )
    await _start_turn(host_pool_store)
    again = await _register(hosts, await _issue(hosts, "again"), credential="cred-again")
    assert again is not None and again["last_heartbeat_at"] is None
    assert again["slots_used"] == 1

    assert await hosts.remove_host(host=_HOST, force=True, reason="gone") == "still_reporting"

    await host_pool_db.execute(
        "UPDATE agent_runner_hosts SET last_seen_at=NOW() - make_interval(secs => $2) "
        "WHERE host=$1",
        _HOST,
        RECLAIMED_QUIET_SECONDS + 1,
    )
    assert await hosts.remove_host(host=_HOST, force=True, reason="gone") == "ok"


async def test_a_host_that_was_prepared_and_never_came_is_removed_at_once(
    host_pool_db: asyncpg.Pool, hosts: PostgresHostPoolRepository
):
    await host_pool_db.execute(
        f"INSERT INTO agent_runner_hosts(host,status) VALUES ($1,'{HOST_ENROLLING}')", _HOST
    )
    assert await hosts.remove_host(host=_HOST, force=True, reason="gone") == "ok"


async def test_a_heartbeat_just_before_a_forced_removal_wins(
    host_pool_db: asyncpg.Pool, host_pool_store: Storage, hosts: PostgresHostPoolRepository
):
    """The silence is read under the host's lock, after the report that held it."""
    await _enrol(hosts)
    await _start_turn(host_pool_store)
    await _fall_silent(host_pool_db)

    removing = None
    try:
        async with host_pool_db.acquire() as beat, beat.transaction():
            await beat.execute(
                "UPDATE agent_runner_hosts SET last_heartbeat_at=NOW() WHERE host=$1", _HOST
            )
            removing = asyncio.create_task(hosts.remove_host(host=_HOST, force=True, reason="gone"))
            await waiting_on(host_pool_db, beat.get_server_pid())
        assert await removing == "still_reporting"
    finally:
        await settle_task(removing)


async def test_removing_now_needs_a_removal_under_way(
    host_pool_store: Storage, hosts: PostgresHostPoolRepository
):
    """Keep server, pressed elsewhere, takes the removal back."""
    await _enrol(hosts)
    await _start_turn(host_pool_store)
    assert await hosts.remove_host(host=_HOST) == "draining"
    assert await hosts.set_host_status(host=_HOST, status=HOST_ONLINE) == "ok"

    assert await hosts.remove_host(host=_HOST, force=True, reason="now") == "not_removing"
    assert await hosts.remove_host(host=_HOST, force=True) == "still_reporting"
    kept = await hosts.get_host(host=_HOST)
    assert kept is not None and kept["status"] == HOST_ONLINE

    assert await hosts.remove_host(host=_HOST) == "draining"
    assert await hosts.remove_host(host=_HOST, force=True, reason="now") == "ok"
    # The answer was lost: asked again, it is still done.
    assert await hosts.remove_host(host=_HOST, force=True, reason="now") == "ok"


async def test_an_older_page_may_still_end_a_removal_under_way(
    host_pool_store: Storage, hosts: PostgresHostPoolRepository
):
    await _enrol(hosts)
    await _start_turn(host_pool_store)
    assert await hosts.remove_host(host=_HOST) == "draining"
    assert await hosts.remove_host(host=_HOST, force=True) == "ok"


async def test_a_host_is_taken_from_a_deployment_only_while_it_holds_it(
    host_pool_db: asyncpg.Pool, hosts: PostgresHostPoolRepository
):
    await _enrol(hosts)
    assert await hosts.remove_host(host=_HOST, force=True, reason="deployment") == "not_held"
    await host_pool_db.execute(
        "UPDATE agent_runner_hosts SET status=$2,drain_fence_active=TRUE,"
        "drain_fence_token=gen_random_uuid(),drain_fence_status_before=$3 WHERE host=$1",
        _HOST,
        HOST_DRAINING,
        HOST_ONLINE,
    )
    assert await hosts.remove_host(host=_HOST) == "fenced"
    assert await hosts.remove_host(host=_HOST, force=True) == "still_reporting"
    assert await hosts.remove_host(host=_HOST, force=True, reason="deployment") == "ok"


async def test_the_reaper_waits_for_the_first_heartbeat_after_registering_again(
    host_pool_db: asyncpg.Pool, hosts: PostgresHostPoolRepository
):
    await _enrol(hosts)
    await host_pool_db.execute(
        "UPDATE agent_runner_hosts SET first_seen_at=NOW() - INTERVAL '1 day' WHERE host=$1", _HOST
    )
    assert await _register(hosts, await _issue(hosts, "again"), credential="cred-again")

    assert await hosts.reap_offline_hosts(interval_seconds=30, missed_intervals=3) == []

    await host_pool_db.execute(
        "UPDATE agent_runner_hosts SET last_seen_at=NOW() - INTERVAL '2 minutes' WHERE host=$1",
        _HOST,
    )
    assert await hosts.reap_offline_hosts(interval_seconds=30, missed_intervals=3) == [_HOST]
