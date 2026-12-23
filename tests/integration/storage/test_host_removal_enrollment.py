"""Removing a host ends its name's enrollment, against real Postgres."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest
from tests.support.db import settle_task, waiting_on
from tests.support.host_pool import claim_job as _claim, create_job as _create_job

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


async def _remove(store: Storage, hosts: PostgresHostPoolRepository, removal: str) -> None:
    """Take ``_HOST`` out of the pool the way ``removal`` names; it ends revoked."""
    if removal == "forced":
        assert await hosts.remove_host(host=_HOST, force=True) == "ok"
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


@pytest.mark.parametrize("removal", ["forced", "idle", "deferred"])
async def test_a_token_issued_before_a_removal_cannot_enrol_the_host_again(
    host_pool_store: Storage, hosts: PostgresHostPoolRepository, removal: str
):
    await _enrol(hosts)
    left_over = await _issue(hosts, "left-over")
    other_host = await _issue(hosts, "other-host", host="runner-b")

    await _remove(host_pool_store, hosts, removal)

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
    host_pool_store: Storage, hosts: PostgresHostPoolRepository, removal: str
):
    """The route spends the token, then registers: a removal committed in between wins."""
    await _enrol(hosts)
    spent = await _issue(hosts, "spent")
    assert await hosts.consume_enroll_token(token_hash=spent, host=_HOST)
    if removal == "forced":
        assert await hosts.remove_host(host=_HOST, force=True) == "ok"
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
