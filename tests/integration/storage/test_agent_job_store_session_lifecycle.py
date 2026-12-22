"""PostgreSQL session deletion, titles, and queued-turn lifecycle behavior."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import pytest
from tests.support.agent_jobs import (
    claim_job as _claim,
    create_job as _create_job,
    reserve_shared_chat as _reserve_shared_chat,
    settled as _settled,
)
from tests.support.db import due_stop, heartbeat_one
from tests.support.follow_ups import append_follow_up
from tests.support.session_forks import run_turn as _run_turn

from cloud_agent.domain.conversation_refusals import SandboxContextLost

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def test_a_starting_turn_cannot_revive_a_deleted_chats_residency(
    job_pool, job_store: Storage
):
    """Deletion that lands while a worker starts leaves it nothing to run under."""
    job, claim, sandbox = await _reserve_shared_chat(job_store)
    fence = {
        "thread_id": job["thread_id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
        "sandbox_generation": sandbox["generation"],
        "activation_generation": sandbox["activation_generation"],
    }
    assert await job_store.sandbox.mark_thread_sandbox_running(
        **fence, container_id="container-deleted-while-starting", context_status="new"
    )
    first = sandbox["residency_generation"]

    deleted = await job_store.conversation_commands.delete_sessions(
        thread_ids=[job["thread_id"]], user_id=job["user_id"]
    )
    assert [row["generation"] for row in deleted["released_residencies"]] == [first]

    # The same, still-live attempt asks for a fresh residency to run the turn.
    # A new generation would be one the delete never released or closed.
    assert (
        await job_store.residency.establish_residency(
            thread_id=job["thread_id"],
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            host="shared-runner",
            sandbox_id=sandbox["sandbox_id"],
            runtime_id="claude-code",
            runtime_version=sandbox["runtime_version"],
            ttl_seconds=1800,
        )
        is None
    )
    # Nor can it deliver the prompt under the generation the delete released.
    assert not await job_store.sandbox.admit_thread_sandbox_turn(
        **fence, residency_generation=first, job_id=job["id"]
    )
    assert (
        await heartbeat_one(
            job_store.residency,
            thread_id=job["thread_id"],
            generation=first,
            host="shared-runner",
        )
        is False
    )
    async with job_pool.acquire() as conn:
        member = await conn.fetchrow(
            "SELECT residency_generation, residency_status, admitted_job_id "
            "FROM agent_thread_sandbox_memberships WHERE thread_id = $1",
            job["thread_id"],
        )
    assert dict(member) == {
        "residency_generation": first,
        "residency_status": "none",
        "admitted_job_id": None,
    }


@pytest.mark.parametrize("archive_available", [False, True])
async def test_sandbox_of_deleted_sessions_is_stopped_then_deleted(
    job_pool, job_store: Storage, archive_available: bool, monkeypatch: pytest.MonkeyPatch
):
    """The last deleted chat takes its sandbox with it; the records stay."""
    from cloud_agent.workers import sandbox_deletion

    monkeypatch.setattr(
        sandbox_deletion.SandboxArchiveConfiguration,
        "from_policy",
        lambda _policy: SimpleNamespace(bucket="archives" if archive_available else ""),
    )

    source, claim, sandbox = await _reserve_shared_chat(job_store)
    fence = {
        "thread_id": source["thread_id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
        "sandbox_generation": sandbox["generation"],
        "activation_generation": sandbox["activation_generation"],
    }
    assert await job_store.sandbox.mark_thread_sandbox_running(
        **fence, container_id="container-deleted-chats", context_status="new"
    )
    assert await job_store.sandbox.admit_thread_sandbox_turn(
        **fence, residency_generation=sandbox["residency_generation"], job_id=source["id"]
    )
    assert await job_store.sandbox.settle_thread_sandbox(
        **fence,
        residency_generation=sandbox["residency_generation"],
        job_id=source["id"],
        context_status="live",
        native_session_id="native-source",
        idle_timeout_seconds=1800,
        base_sha=source["base_sha"],
    )
    assert await job_store.attempt_commands.transition(
        job_id=source["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        from_states=("running",),
        to_state="succeeded",
    )
    sibling = await _create_job(job_store, task_prompt="forked sibling")
    async with job_pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_thread_sandbox_memberships (
                thread_id, user_id, sandbox_id, native_session_id, native_state,
                context_status, resident_state
            ) VALUES ($1, 'user-1', $2, 'native-sibling', 'ready', 'live', 'stopped')
            """,
            sibling["thread_id"],
            sandbox["sandbox_id"],
        )

    async def sweep() -> int:
        return await sandbox_deletion.retire_deleted_session_sandboxes(job_store)

    async def group() -> dict:
        async with job_pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT state, stop_requested_at, deletion_state, deletion_discard "
                "FROM agent_sandboxes WHERE id = $1",
                sandbox["sandbox_id"],
            )
        assert row is not None
        return dict(row)

    # One of its two chats remains: the sandbox is still in use.
    await job_store.conversation_commands.delete_sessions(
        thread_ids=[source["thread_id"]], user_id="user-1"
    )
    assert await sweep() == 0
    assert (await group())["state"] == "running"

    # The last chat goes. The running sandbox is asked to stop, and the host's
    # next heartbeat receives that stop; nothing is deleted yet.
    await job_store.conversation_commands.delete_sessions(
        thread_ids=[sibling["thread_id"]], user_id="user-1"
    )
    assert await sweep() == 1
    stopping = await group()
    assert stopping["state"] == "stopping" and stopping["stop_requested_at"] is not None
    assert stopping["deletion_state"] == "none"
    due = await due_stop(job_store.sandbox)(
        thread_id=source["thread_id"],
        host="shared-runner",
        sandbox_id=sandbox["sandbox_id"],
        container_id="container-deleted-chats",
        sandbox_generation=sandbox["generation"],
    )
    assert due is not None and due["reason"] == "idle"

    # Once Docker reports it stopped, deletion is queued through the
    # administrator's path: archived first when a bucket exists.
    assert (
        await job_store.sandbox.reconcile_thread_sandbox_observation(
            thread_id=source["thread_id"],
            host="shared-runner",
            sandbox_id=sandbox["sandbox_id"],
            container_id="container-deleted-chats",
            sandbox_generation=sandbox["generation"],
            running=False,
            activity_active=False,
            idle_remaining_seconds=None,
            members=[],
        )
        == "stopped"
    )
    assert await sweep() == 1
    deleting = await group()
    assert deleting["deletion_state"] == "pending"
    assert deleting["deletion_discard"] is (not archive_available)
    assert await sweep() == 0

    async with job_pool.acquire() as conn:
        events = await conn.fetch(
            "SELECT event_type, source, actor_id FROM agent_sandbox_events "
            "WHERE sandbox_id = $1 AND event_type IN "
            "('deleted_sessions_stop_requested', 'admin_delete_requested') ORDER BY id",
            sandbox["sandbox_id"],
        )
    assert [tuple(row) for row in events] == [
        ("deleted_sessions_stop_requested", "system", "user-deletion-sweeper"),
        ("admin_delete_requested", "system", "user-deletion-sweeper"),
    ]
    # Hidden from the owner, kept in the database.
    retained = await job_store.conversation_queries.get_job(source["id"])
    assert retained is not None and retained["task_prompt"] == source["task_prompt"]


async def test_manual_same_title_sets_provenance(job_store: Storage):
    """Saving the visible fallback without edits still records the owner's choice."""
    job = await _create_job(job_store)
    assert await job_store.conversation_commands.set_thread_title(
        job_id=job["id"], user_id=job["user_id"], title=job["title"]
    )
    saved = await job_store.conversation_queries.get_job(job["id"])
    assert saved is not None and saved["title_source"] == "manual"
    assert saved["title"] == job["title"]


async def test_a_cancelled_parent_released_by_the_platform_unblocks_its_queued_child(
    job_pool,
    job_store: Storage,
):
    """A platform-side release that lands as ``cancelled`` is a turn boundary too.

    The child is already queued and becomes eligible as soon as the parent's
    terminal write commits, without waiting for a periodic sweep.
    """
    parent = await _create_job(job_store)
    claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None and claim["id"] == parent["id"]
    child = await append_follow_up(
        job_pool, parent_job_id=parent["id"], user_id="user-1", prompt="and then this"
    )
    assert child is not None and child["state"] == "queued"

    assert (
        await job_store.attempt_commands.request_cancel(job_id=parent["id"], user_id="user-1")
        == "running"
    )
    assert await job_store.attempt_commands.release_claim(
        job_id=parent["id"], attempt_id=claim["attempt_id"]
    )

    assert (await job_store.conversation_queries.get_job(parent["id"]))["state"] == "cancelled"
    assert (await job_store.conversation_queries.get_job(child["id"]))["state"] == "queued"
    # And it is the next thing a runner is handed.
    next_claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert next_claim is not None and next_claim["id"] == child["id"]


async def test_a_follow_up_without_retained_context_never_starts_a_fresh_sandbox(
    job_pool,
    job_store: Storage,
):
    """A succeeded parent with no membership cannot hand its follow-up a new sandbox."""
    parent = await _create_job(job_store)
    child = await append_follow_up(
        job_pool, parent_job_id=parent["id"], user_id="user-1", prompt="second turn"
    )
    assert child is not None
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET state = 'succeeded', native_turn_no = 1 WHERE id = $1",
            parent["id"],
        )
    other = await _create_job(job_store, task_prompt="independent runnable turn")
    claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None and claim["id"] == other["id"]
    assert await _claim(job_store, worker_id="w2", lease_ttl_seconds=60) is None


@pytest.mark.parametrize("has_group", [False, True])
async def test_a_follow_up_to_a_finished_turn_without_its_sandbox_is_refused(
    job_pool, job_store: Storage, has_group: bool
):
    """A success settles inside its group, so one without a group has no context to continue.

    The follow-up is refused before anything is written, rather than given a
    fabricated continuity; the same finished turn in its group takes it.
    """
    if has_group:
        parent, claim, sandbox = await _reserve_shared_chat(job_store)
        await _run_turn(job_store, parent, claim, sandbox)
    else:
        parent = await _create_job(job_store)
        claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
        assert claim is not None and claim["id"] == parent["id"]
        await _settled(job_pool, job_store, parent["id"])
        assert await job_store.attempt_commands.transition(
            job_id=parent["id"],
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            from_states=("running",),
            to_state="succeeded",
        )
    # In its group the turn holds one membership. Without a group it holds none
    # at all, so its refusal is for a missing sandbox, not a lost one.
    async with job_pool.acquire() as conn:
        members = await conn.fetchval(
            "SELECT count(*) FROM agent_thread_sandbox_memberships WHERE thread_id = $1",
            parent["thread_id"],
        )
    assert members == (1 if has_group else 0)

    follow_up = None
    with nullcontext() if has_group else pytest.raises(SandboxContextLost):
        follow_up = await append_follow_up(
            job_pool, parent_job_id=parent["id"], user_id="user-1", prompt="and then this"
        )

    latest = await job_store.conversation_queries.latest_turn(thread_id=parent["thread_id"])
    assert latest is not None
    if has_group:
        assert follow_up is not None and follow_up.get("id") == latest["id"], follow_up
        assert (latest["parent_job_id"], latest["state"]) == (parent["id"], "queued")
    else:
        assert (latest["id"], latest["state"]) == (parent["id"], "succeeded")


@pytest.mark.parametrize("lost_field", ["context_status", "native_state"])
async def test_queued_child_with_lost_membership_is_not_claimed_before_cleanup(
    job_pool,
    job_store: Storage,
    lost_field: str,
):
    """A running group does not prove its member's native context is usable."""
    parent, claim, sandbox = await _reserve_shared_chat(job_store)
    fence = {
        "thread_id": parent["thread_id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
        "sandbox_generation": sandbox["generation"],
        "activation_generation": sandbox["activation_generation"],
    }
    assert await job_store.sandbox.mark_thread_sandbox_running(
        **fence,
        container_id="container-lost-member",
        context_status="new",
    )
    assert await job_store.sandbox.admit_thread_sandbox_turn(
        **fence, residency_generation=sandbox["residency_generation"], job_id=parent["id"]
    )
    child = await append_follow_up(
        job_pool, parent_job_id=parent["id"], user_id="user-1", prompt="second turn"
    )
    assert child is not None and child["state"] == "queued"
    assert await job_store.sandbox.settle_thread_sandbox(
        **fence,
        residency_generation=sandbox["residency_generation"],
        job_id=parent["id"],
        context_status="live",
        native_session_id="native-lost-member",
        idle_timeout_seconds=1800,
        base_sha=parent["base_sha"],
    )
    assert await job_store.attempt_commands.transition(
        job_id=parent["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        from_states=("running",),
        to_state="succeeded",
    )
    # Model legacy membership loss without the same-transaction tail cleanup.
    async with job_pool.acquire() as conn:
        await conn.execute(
            f"UPDATE agent_thread_sandbox_memberships SET {lost_field} = 'lost' "
            "WHERE thread_id = $1",
            parent["thread_id"],
        )
    assert (
        await _claim(
            job_store,
            worker_id="w2",
            lease_ttl_seconds=60,
            host="shared-runner",
            host_credential_hash="test-credential-hash",
        )
        is None
    )
    assert (await job_store.conversation_queries.get_job(child["id"]))["state"] == "queued"
    await job_store.attempt_commands.sweep_queued_follow_ups()
    assert (await job_store.conversation_queries.get_job(child["id"]))["state"] == "failed"


async def test_a_success_that_skipped_settlement_is_refused_loudly(job_pool, job_store: Storage):
    """The store does not guess a native ordinal; a protocol slip fails, visibly."""
    job = await _create_job(job_store)
    claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    fence = {
        "job_id": job["id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
    }
    with pytest.raises(ValueError, match="settle"):
        await job_store.attempt_commands.transition(
            **fence, from_states=("running",), to_state="succeeded"
        )
    assert (await job_store.conversation_queries.get_job(job["id"]))["state"] == "running"
    await _settled(job_pool, job_store, job["id"])
    assert await job_store.attempt_commands.transition(
        **fence, from_states=("running",), to_state="succeeded"
    )


async def test_conversations_activity_counts_an_earlier_turn_finishing_last(
    job_pool,
    job_store: Storage,
):
    """A cancelled follow-up does not hide the parent's later completion.

    The newest *turn* is the cancelled child; the newest *activity* is the
    parent succeeding after it. The list must order by the latter.
    """
    parent = await _create_job(job_store, task_prompt="first conversation")
    claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None and claim["id"] == parent["id"]
    child = await append_follow_up(
        job_pool, parent_job_id=parent["id"], user_id="user-1", prompt="never mind"
    )
    assert child is not None and child["state"] == "queued"
    assert (
        await job_store.attempt_commands.request_cancel(job_id=child["id"], user_id="user-1")
        == "cancelled"
    )
    other = await _create_job(job_store, task_prompt="second conversation")
    before = await job_store.conversation_queries.list_conversations(user_id="user-1")
    assert [item["job"]["id"] for item in before["conversations"]] == [other["id"], child["id"]]

    await _settled(job_pool, job_store, parent["id"])
    assert await job_store.attempt_commands.transition(
        job_id=parent["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        from_states=("running",),
        to_state="succeeded",
    )

    after = await job_store.conversation_queries.list_conversations(user_id="user-1")
    assert [item["job"]["id"] for item in after["conversations"]] == [child["id"], other["id"]]
    finished = await job_store.conversation_queries.get_job(parent["id"])
    assert after["conversations"][0]["last_activity_at"] == finished["updated_at"]


async def test_conversations_activity_counts_a_publication_of_an_earlier_turn(
    job_pool,
    job_store: Storage,
):
    """Publication stamps the turns it included, and that is activity too."""
    parent = await _create_job(job_store, task_prompt="first conversation")
    child = await append_follow_up(
        job_pool, parent_job_id=parent["id"], user_id="user-1", prompt="never mind"
    )
    assert child is not None
    assert (
        await job_store.attempt_commands.request_cancel(job_id=child["id"], user_id="user-1")
        == "cancelled"
    )
    other = await _create_job(job_store, task_prompt="second conversation")
    before = await job_store.conversation_queries.list_conversations(user_id="user-1")
    assert [item["job"]["id"] for item in before["conversations"]] == [other["id"], child["id"]]
    # What ``record_snapshot_publish`` writes on every included, succeeded
    # turn: the pull request, the commit, and a fresh ``updated_at``.
    published_at = datetime(2030, 1, 1, tzinfo=UTC)
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET state = 'succeeded', native_turn_no = 1, "
            "published_pr_url = 'https://example.test/pr/1', updated_at = $2 WHERE id = $1",
            parent["id"],
            published_at,
        )

    after = await job_store.conversation_queries.list_conversations(user_id="user-1")
    assert [item["job"]["id"] for item in after["conversations"]] == [child["id"], other["id"]]
    assert after["conversations"][0]["last_activity_at"] == published_at


async def test_side_chat_follow_up_http_receipt_matches_retained_owner_read(
    job_pool, job_store, monkeypatch
):
    """Pin the browser's receipt contract through the real SQL command and HTTP route.

    The turn a message becomes is written by SQL that returns JOB_SELECT
    without membership columns. Serializing that row directly used to commit a
    turn but leave every side-chat send looking like a rejected workspace
    identity on the client; the receipt has to be the owner read.
    """
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from tests.support.model_connections import OWNER_ID, use_test_cipher, verified_connection

    from cloud_agent.api import routes
    from cloud_agent.api._owner_auth import require_agent_owner
    from cloud_agent.api.deps import get_agent_app_credentials, get_owner_directory, get_storage
    from cloud_agent.api.errors import install_domain_errors
    from cloud_agent.application import follow_ups

    job, claim, sandbox = await _reserve_shared_chat(job_store, user_id=OWNER_ID)
    origin = await _create_job(job_store, user_id=OWNER_ID)
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_thread_sandbox_memberships SET fork_anchor_job_id = $1, forked_from_thread_id = $3 WHERE thread_id = $2",
            origin["id"],
            job["thread_id"],
            origin["thread_id"],
        )
    # The side chat's turn has ended, so a message becomes its next turn in the
    # same request rather than waiting in the queue.
    fence = {
        "thread_id": job["thread_id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
        "sandbox_generation": sandbox["generation"],
        "activation_generation": sandbox["activation_generation"],
    }
    assert await job_store.sandbox.mark_thread_sandbox_running(
        **fence, container_id="container-side-receipt", context_status="new"
    )
    assert await job_store.sandbox.admit_thread_sandbox_turn(
        **fence, residency_generation=sandbox["residency_generation"], job_id=job["id"]
    )
    assert await job_store.sandbox.settle_thread_sandbox(
        **fence,
        residency_generation=sandbox["residency_generation"],
        job_id=job["id"],
        context_status="live",
        native_session_id="native-side-receipt",
        idle_timeout_seconds=1800,
        base_sha=job["base_sha"],
    )
    assert await job_store.attempt_commands.transition(
        job_id=job["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        from_states=("running",),
        to_state="succeeded",
    )
    command_rows = []
    settle_queue = job_store.pending_messages.settle_queue

    async def capture_command_row(**kwargs):
        outcome = await settle_queue(**kwargs)
        if outcome.job is not None:
            command_rows.append(outcome.job)
        return outcome

    monkeypatch.setattr(job_store.pending_messages, "settle_queue", capture_command_row)
    # Every turn runs on one of its owner's connections; the message names it.
    use_test_cipher(monkeypatch)
    monkeypatch.setenv("AGENT_MODEL_CONNECTIONS_ENABLED", "true")
    connection = await verified_connection(job_store, job["user_id"], models=(job["model"],))
    app = FastAPI()
    app.include_router(routes.router)
    install_domain_errors(app)
    app.dependency_overrides[require_agent_owner] = lambda: {"user_id": job["user_id"]}
    app.dependency_overrides[get_storage] = lambda: job_store
    app.dependency_overrides[get_agent_app_credentials] = lambda: None
    app.dependency_overrides[get_owner_directory] = lambda: None
    monkeypatch.setattr(follow_ups, "require_entitled_repo", AsyncMock())
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        path = f"/v1/agent/threads/{job['thread_id']}/messages"
        headers = {"Idempotency-Key": "side-receipt-contract"}
        body = {
            "prompt": "side question",
            "model": job["model"],
            "model_connection_id": connection["id"],
        }
        response = await client.post(path, json=body, headers=headers)
        assert response.status_code == 201, response.text
        assert response.json()["pending"] is None
        receipt = response.json()["job"]
        assert len(command_rows) == 1
        assert command_rows[0]["thread_sandbox"] is None
        replay = await client.post(path, json=body, headers=headers)
        assert replay.status_code == 201, replay.text
        assert replay.json()["job"]["id"] == receipt["id"]
        for body in (receipt, replay.json()["job"]):
            assert body["sandbox_id"] == sandbox["sandbox_id"]
            assert body["fork_anchor_job_id"] == origin["id"]
            assert body["thread_id"] == job["thread_id"]
            assert body["workspace_shared"] is True
        # This fixture is consumed by SideChat.test.tsx as well. Normalize only
        # generated IDs, preserving the real HTTP membership projection.
        import json
        from pathlib import Path

        contract = json.loads(
            (Path(__file__).parents[2] / "fixtures/side_chat_job_receipt.json").read_text()
        )
        normalized_ids = {
            sandbox["sandbox_id"]: "shared",
            job["thread_id"]: "side",
            origin["id"]: "main-2",
        }
        assert {key: normalized_ids.get(receipt[key], receipt[key]) for key in contract} == contract
        async with job_pool.acquire() as conn:
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM agent_jobs WHERE thread_id = $1", job["thread_id"]
                )
                == 2
            )

    await job_store.conversation_commands.set_thread_archived(
        job_id=job["id"], user_id=job["user_id"], archived=True
    )
    refused = await job_store.session_fork.prepare_session_fork(
        source_job_id=job["id"],
        user_id=job["user_id"],
        idempotency_key="archived-side",
    )
    assert refused == {"error": "session_archived"}
