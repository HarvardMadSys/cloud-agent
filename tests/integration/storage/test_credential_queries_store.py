"""Model-credential resolution, against a real database.

The unit tier drives this through fakes, so it pins what the *code* does with
rows it is handed. What only Postgres can settle is that the whole decision is
one fenced read rather than several checks in Python:

- **Five predicates have to hold at once** -- the attempt id, its generation,
  its `running` status, its unexpired lease, and the job's own
  `current_attempt_id` and state. Any one of them missing is an inference
  credential handed to a superseded turn, which is the failure this read
  exists to prevent.
- **The answer is the owner, the model and the MCP scope together.** Resolving
  a credential without the scope it was admitted under is how a relay forwards
  a tool call the job was never granted.

Setup goes through the store: a live claim is AttemptCommands' to create and
that capability has not moved yet. Every assertion goes through this
repository.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.integration.storage.test_agent_job_store import (
    _claim,
    _create_job,
    _expire_attempt,
    _reserve_shared_chat,
    _settled,
    _shared_claim_attestation,
)
from tests.support.follow_ups import append_follow_up

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage
    from cloud_agent.storage.repositories.credential_queries import PostgresCredentialQueries

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_OWNER = "user-1"


async def _live(store: Storage, **overrides):
    """A job with one live claim on it, and the claim."""
    job = await _create_job(store, user_id=_OWNER, **overrides)
    claim = await _claim(store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None
    return job, claim


async def test_a_live_attempt_resolves_its_owner_model_and_scope(
    credential_store: Storage, credentials: PostgresCredentialQueries
) -> None:
    """All three travel together, which is the point of one fenced read."""
    job, claim = await _live(credential_store)

    resolved = await credentials.resolve_model_credential(
        job_id=job["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
    )

    assert resolved is not None
    assert resolved["user_id"] == _OWNER
    assert resolved["job_id"] == job["id"]
    assert resolved["model"] == job["model"]
    assert isinstance(resolved["mcp_bindings"], list)
    assert resolved["thread_id"] == job["thread_id"]


async def test_a_superseded_generation_resolves_nothing(
    credential_store: Storage, credentials: PostgresCredentialQueries
) -> None:
    """A generation that is not the attempt's is a stale worker asking."""
    job, claim = await _live(credential_store)

    assert (
        await credentials.resolve_model_credential(
            job_id=job["id"],
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"] + 1,
        )
        is None
    )


async def test_an_attempt_the_job_no_longer_points_at_resolves_nothing(
    credential_db, credential_store: Storage, credentials: PostgresCredentialQueries
) -> None:
    """The job's own fence: a superseded attempt is not the current one.

    Only this predicate moves. The attempt still exists, still carries its
    generation, is still ``running`` and still holds a live lease, so a
    ``None`` here can only come from the job's own pointer -- which is what
    makes this a test of that predicate rather than of the read as a whole.
    """
    job, claim = await _live(credential_store)

    assert (
        await credentials.resolve_model_credential(
            job_id=job["id"],
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
        )
        is not None
    )

    async with credential_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET current_attempt_id = NULL WHERE id = $1", job["id"]
        )

    assert (
        await credentials.resolve_model_credential(
            job_id=job["id"],
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
        )
        is None
    )


async def test_an_expired_lease_resolves_nothing(
    credential_db, credential_store: Storage, credentials: PostgresCredentialQueries
) -> None:
    """The lease is the clock, and the query reads it."""
    job, claim = await _live(credential_store)
    await _expire_attempt(credential_db, credential_store, claim["attempt_id"])

    assert (
        await credentials.resolve_model_credential(
            job_id=job["id"],
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
        )
        is None
    )


async def test_a_settled_job_resolves_nothing(
    credential_db, credential_store: Storage, credentials: PostgresCredentialQueries
) -> None:
    """Once the turn is over there is nothing left to authorize.

    A success carries its native ordinal, so the row is prepared before the
    transition -- the schema refuses a succeeded job without one -- and then
    the transition itself moves the state the read checks.
    """
    job, claim = await _live(credential_store)
    fence = {
        "job_id": job["id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
    }
    await _settled(credential_db, credential_store, job["id"])
    await credential_store.attempt_commands.transition(
        **fence, from_states=("running",), to_state="succeeded"
    )

    assert await credentials.resolve_model_credential(**fence) is None


async def test_a_stopped_turn_resolves_nothing(
    credential_store: Storage, credentials: PostgresCredentialQueries
) -> None:
    """Stop takes effect on the next tool call, not when the lease runs out.

    Cancelling a running turn only raises a flag: the job stays ``running``
    and the attempt keeps its lease so the worker can settle. The relay's
    fence reads that flag, so a stopped turn calls no more of the owner's
    tools — including one parked waiting for an approval.
    """
    job, claim = await _live(credential_store)
    fence = {
        "job_id": job["id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
    }
    assert await credentials.resolve_model_credential(**fence) is not None

    assert await credential_store.attempt_commands.request_cancel(job_id=job["id"]) == "running"

    assert await credentials.resolve_model_credential(**fence) is None


async def test_a_removed_hosts_attempt_resolves_nothing(
    credential_store: Storage, credentials: PostgresCredentialQueries
) -> None:
    """The MCP token names an attempt, never a host; the fence asks about both.

    Disabling the machine changes neither the attempt nor the job, so only
    the host predicate can be what refuses here.
    """
    job, claim = await _live(credential_store)
    fence = {
        "job_id": job["id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
    }
    assert await credentials.resolve_model_credential(**fence) is not None

    assert (
        await credential_store.host_pool.set_host_status(host="runner-a", status="disabled") == "ok"
    )

    assert await credentials.resolve_model_credential(**fence) is None


async def _first_turn_settles(store: Storage, job: dict, claim: dict, sandbox: dict) -> None:
    """Run the first turn of a shared chat to settlement, keeping its residency."""
    fence = {
        "thread_id": job["thread_id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
        "sandbox_generation": sandbox["generation"],
        "activation_generation": sandbox["activation_generation"],
    }
    residency = sandbox["residency_generation"]
    assert await store.sandbox.mark_thread_sandbox_running(
        **fence, container_id="container-residency-mcp", context_status="new"
    )
    assert await store.sandbox.admit_thread_sandbox_turn(
        **fence, residency_generation=residency, job_id=job["id"]
    )
    assert await store.sandbox.settle_thread_sandbox(
        **fence,
        residency_generation=residency,
        job_id=job["id"],
        context_status="live",
        native_session_id="native-residency-mcp",
        idle_timeout_seconds=1800,
        base_sha=job["base_sha"],
    )
    assert await store.attempt_commands.transition(
        job_id=job["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        from_states=("running",),
        to_state="succeeded",
    )


async def test_a_residency_resolves_to_each_turn_it_serves_and_none_between(
    credential_db, credential_store: Storage, credentials: PostgresCredentialQueries
) -> None:
    """One process credential follows the chat from turn to turn, and idles with it."""
    first, first_claim, sandbox = await _reserve_shared_chat(credential_store)
    residency = sandbox["residency_generation"]
    thread_id = first["thread_id"]

    assert await credentials.resolve_residency_attempt(
        thread_id=thread_id, residency_generation=residency
    ) == {
        "job_id": first["id"],
        "attempt_id": first_claim["attempt_id"],
        "lease_generation": first_claim["lease_generation"],
    }
    # Another residency of the chat, or another chat, names nothing.
    for other_thread, other_generation in ((thread_id, residency + 1), ("athr_other", residency)):
        assert (
            await credentials.resolve_residency_attempt(
                thread_id=other_thread, residency_generation=other_generation
            )
            is None
        )

    await _first_turn_settles(credential_store, first, first_claim, sandbox)
    # Between turns the process is idle: no turn, so no tools.
    assert (
        await credentials.resolve_residency_attempt(
            thread_id=thread_id, residency_generation=residency
        )
        is None
    )

    second = await append_follow_up(
        credential_db, parent_job_id=first["id"], user_id=first["user_id"], prompt="and the docs"
    )
    second_claim = await _claim(
        credential_store,
        worker_id="shared-worker-second",
        lease_ttl_seconds=60,
        host="shared-runner",
        host_credential_hash="test-credential-hash",
        claim_attestation=_shared_claim_attestation(),
    )
    assert second_claim is not None and second_claim["id"] == second["id"]
    assert await credential_store.sandbox.reserve_thread_sandbox(
        thread_id=thread_id,
        attempt_id=second_claim["attempt_id"],
        lease_generation=second_claim["lease_generation"],
        host="shared-runner",
        sandbox_id=sandbox["sandbox_id"],
        container_name=sandbox["container_name"],
        runtime_id=sandbox["runtime_id"],
        runtime_version=sandbox["runtime_version"],
        sandbox_image_digest=sandbox["sandbox_image_digest"],
        execution_profile=sandbox["execution_profile"],
    )
    # The same residency, so the same credential, now speaks for the next turn.
    resolved = await credentials.resolve_residency_attempt(
        thread_id=thread_id, residency_generation=residency
    )
    assert resolved == {
        "job_id": second["id"],
        "attempt_id": second_claim["attempt_id"],
        "lease_generation": second_claim["lease_generation"],
    }

    # Stop is the attempt fence's to enforce, applied by the relay on top.
    async with credential_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET cancel_requested = TRUE WHERE id = $1", second["id"]
        )
    assert await credentials.resolve_model_credential(**resolved) is None


async def test_an_expired_or_deleted_residency_resolves_nothing(
    credential_db, credential_store: Storage, credentials: PostgresCredentialQueries
) -> None:
    job, _claim_row, sandbox = await _reserve_shared_chat(credential_store)
    lookup = {
        "thread_id": job["thread_id"],
        "residency_generation": sandbox["residency_generation"],
    }
    assert await credentials.resolve_residency_attempt(**lookup) is not None

    async with credential_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_thread_sandbox_memberships "
            "SET residency_lease_expires_at = NOW() - INTERVAL '1 second' WHERE thread_id = $1",
            job["thread_id"],
        )
    assert await credentials.resolve_residency_attempt(**lookup) is None

    async with credential_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_thread_sandbox_memberships "
            "SET residency_lease_expires_at = NOW() + INTERVAL '1 hour' WHERE thread_id = $1",
            job["thread_id"],
        )
        assert await credentials.resolve_residency_attempt(**lookup) is not None
        await conn.execute(
            "UPDATE agent_threads SET deleted_at = NOW() WHERE id = $1", job["thread_id"]
        )
    assert await credentials.resolve_residency_attempt(**lookup) is None


_SANDBOX_LAUNCH = {
    "command": "npx",
    "args": ["-y", "@playwright/mcp@0.0.83"],
    "env": {},
    "cwd": None,
    "mounts": [],
}


async def _mcp_connection(store: Storage, label: str, *, location: str = "remote") -> dict:
    remote = location == "remote"
    return await store.mcp.create_mcp_connection(
        user_id=_OWNER,
        label=label,
        transport="streamable-http" if remote else "stdio",
        location=location,
        url=f"https://{label}.example.com/mcp" if remote else None,
        launch_spec=None if remote else dict(_SANDBOX_LAUNCH),
        auth_kind="none",
        auth_config={},
    )


async def _kept_by_its_own_read(
    credentials: PostgresCredentialQueries, attempt: tuple[str, int, int]
) -> set[int]:
    """What the session reaper kept for one attempt, from that attempt's own read."""
    job_id, attempt_id, lease_generation = attempt
    identity = await credentials.resolve_model_credential(
        job_id=job_id, attempt_id=attempt_id, lease_generation=lease_generation
    )
    if identity is None:
        return set()
    return {
        row["connection_id"]
        for row in identity["mcp_bindings"]
        if row.get("enabled", True)
        and row.get("deleted_at") is None
        and row.get("owner_id") == identity["user_id"]
        and row.get("connection_status") != "disabled"
    }


async def test_one_read_names_each_attempts_live_connections_as_its_own_read_did(
    credential_db, credential_store: Storage, credentials: PostgresCredentialQueries
) -> None:
    """The session reaper's one read agrees, attempt by attempt, with the reads it replaced.

    Each predicate of the fence refuses one attempt, and each binding check
    drops one connection, while two attempts stay live with bindings of their
    own: one read for all of them still answers each for itself.
    """
    turns = {}
    for name in ("live", "narrowed", "stale", "superseded", "expired", "stopped", "settled"):
        turns[name] = await _live(credential_store)
    removed = await _create_job(credential_store, user_id=_OWNER)
    turns["removed"] = (
        removed,
        await _claim(credential_store, worker_id="w2", lease_ttl_seconds=60, host="runner-b"),
    )
    assert turns["removed"][1] is not None
    docs, wiki, gone, down, theirs, browser = [
        await _mcp_connection(credential_store, label)
        for label in ("docs", "wiki", "gone", "down", "theirs")
    ] + [await _mcp_connection(credential_store, "browser", location="sandbox")]
    for job, _claimed in turns.values():
        # Binds each of the owner's connections to the conversation, as a turn does.
        await credential_store.mcp.list_mcp_bindings(thread_id=job["thread_id"])
    async with credential_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_mcp_thread_bindings SET enabled = FALSE "
            "WHERE thread_id = $1 AND connection_id = $2",
            turns["narrowed"][0]["thread_id"],
            wiki["id"],
        )
        await conn.execute(
            "UPDATE agent_mcp_connections SET deleted_at = NOW() WHERE id = $1", gone["id"]
        )
        await conn.execute(
            "UPDATE agent_mcp_connections SET status = 'disabled' WHERE id = $1", down["id"]
        )
        await conn.execute(
            "UPDATE agent_mcp_connections SET user_id = 'user-2' WHERE id = $1", theirs["id"]
        )
        await conn.execute(
            "UPDATE agent_jobs SET current_attempt_id = NULL WHERE id = $1",
            turns["superseded"][0]["id"],
        )
    await _expire_attempt(credential_db, credential_store, turns["expired"][1]["attempt_id"])
    assert await credential_store.attempt_commands.request_cancel(
        job_id=turns["stopped"][0]["id"]
    ) == ("running")
    settled, settled_claim = turns["settled"]
    await _settled(credential_db, credential_store, settled["id"])
    await credential_store.attempt_commands.transition(
        job_id=settled["id"],
        attempt_id=settled_claim["attempt_id"],
        lease_generation=settled_claim["lease_generation"],
        from_states=("running",),
        to_state="succeeded",
    )
    assert (
        await credential_store.host_pool.set_host_status(host="runner-b", status="disabled") == "ok"
    )
    attempts = {
        name: (
            job["id"],
            claimed["attempt_id"],
            claimed["lease_generation"] + (1 if name == "stale" else 0),
        )
        for name, (job, claimed) in turns.items()
    }

    kept = {
        attempt: await _kept_by_its_own_read(credentials, attempt) for attempt in attempts.values()
    }
    assert kept[attempts["live"]] == {docs["id"], wiki["id"]}
    assert kept[attempts["narrowed"]] == {docs["id"]}
    assert not any(kept[attempts[name]] for name in attempts if name not in {"live", "narrowed"})
    assert browser["id"] not in kept[attempts["live"]]

    answered = await credentials.live_mcp_connections(set(attempts.values()))
    assert answered == {attempt: ids for attempt, ids in kept.items() if ids}
    assert await credentials.live_mcp_connections(set()) == {}
