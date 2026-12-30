"""What each background queue reports, against the claim that takes the queue's work.

Every case puts one row in a state, reads the figures, and then asks the claim: the row is due
exactly when the claim takes it, and a row just claimed is in no figure. A row that waits for later
is then moved to that time, and the claim takes it. The last tests check how the rows are found.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio
from tests.support.admin_sandboxes import seed
from tests.support.agent_jobs import claim_job, create_job, give_back, reserve_shared_chat
from tests.support.environment_snapshots import (
    SOURCE,
    claim as claim_environment_run,
    enable_archives,
    environment_binding,
    host as environment_host,
)
from tests.support.environments import save as save_environment
from tests.support.goal_wakeups import arm_test_wakeup
from tests.support.plans import rows_handled
from tests.support.sandbox_deletions import request_delete
from tests.support.session_forks import forked, materialized

from cloud_agent.domain.metrics import BackgroundQueue, QueueFigures
from cloud_agent.domain.pending_messages import HAND_OVER_LEASE_S
from cloud_agent.storage.repositories.metrics import BACKGROUND_QUEUES_SQL

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import asyncpg

    from cloud_agent.storage.assembly import Storage

    Claim = Callable[[], Awaitable[Any]]

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_NOW = "NOW()"
_LATER = "NOW() + INTERVAL '1 hour'"


def _ago(minutes: float) -> str:
    return f"NOW() - INTERVAL '{minutes} minutes'"


@dataclass(frozen=True)
class _Row:
    """A row's state, and what the figures say of it.

    A ``due`` row has been due for a minute. A ``later`` one is after ``then``.
    """

    put: str
    counts: str
    then: str = ""


#: ``waiting`` and ``given_up``.
_COUNTS = {"due": (1, 0), "later": (1, 0), "given up": (0, 1), "not at all": (0, 0)}


async def _figures(store: Storage, queue: BackgroundQueue, *, queued_limit: int = 0) -> Any:
    every = await store.metrics.read_background_queues(max_queued_turns_per_user=queued_limit)
    (figures,) = [each for each in every if each.queue == queue]
    return figures


def _due_for_a_minute(figures: QueueFigures) -> bool:
    return 60 <= figures.oldest_due_age_s < 120


async def _counts_as(store: Storage, queue: BackgroundQueue, counts: str, claim: Claim) -> None:
    """The figures count the queue's one row so, and the claim takes it only if it is due."""
    figures = await _figures(store, queue)
    assert (figures.waiting, figures.given_up) == _COUNTS[counts]
    assert _due_for_a_minute(figures) if counts == "due" else figures.oldest_due_age_s == 0
    assert bool(await claim()) is (counts == "due")
    if counts == "due":
        assert await _figures(store, queue) == QueueFigures(queue, 0, 0.0, 0), "it is held now"


async def _row_counts(
    pool: asyncpg.Pool,
    store: Storage,
    queue: BackgroundQueue,
    table: str,
    row: _Row,
    claim: Claim,
) -> None:
    """The table's one row counts as ``row`` says, and a later one is claimed in its time."""
    await pool.execute(f"UPDATE {table} SET {row.put}")
    await _counts_as(store, queue, row.counts, claim)
    if row.counts == "later":
        await pool.execute(f"UPDATE {table} SET {row.then}")
        await _counts_as(store, queue, "due", claim)


async def test_every_queue_reports_also_when_it_is_empty(job_store) -> None:
    every = await job_store.metrics.read_background_queues()
    assert sorted(every, key=lambda figures: figures.queue) == [
        QueueFigures(queue, waiting=0, oldest_due_age_s=0.0, given_up=0)
        for queue in sorted(BackgroundQueue)
    ]


# ── compute operations ────────────────────────────────────────────────────


async def _operation(store: Storage) -> str:
    operation = await store.compute_resources.create_allocation_operation(
        request_id="request",
        fingerprint="request",
        kind="acquire",
        allocation={
            "name": "machine",
            "provider_id": "cloudlab",
            "mode": "provision",
            "management_mode": "manage",
            "lease_managed": True,
            "release_supported": True,
        },
        parameters={},
        requested_by="admin",
    )
    return str(operation["id"])


@pytest.mark.parametrize(
    "row",
    [
        _Row(f"next_attempt_at = {_ago(1)}", "due"),
        _Row(
            f"state = 'waiting', next_attempt_at = {_LATER}",
            "later",
            f"next_attempt_at = {_ago(1)}",
        ),
        _Row(f"state = 'running', worker_id = 'other', lease_expires_at = {_LATER}", "not at all"),
        _Row(f"state = 'running', worker_id = 'gone', lease_expires_at = {_ago(1)}", "due"),
        _Row("state = 'blocked'", "given up"),
        _Row("state = 'failed'", "given up"),
        _Row("state = 'unknown'", "given up"),
        _Row("state = 'succeeded'", "not at all"),
        _Row("state = 'cancelled'", "not at all"),
    ],
    ids=lambda row: row.put,
)
async def test_compute_operations(job_pool, job_store, row) -> None:
    await _operation(job_store)
    await _row_counts(
        job_pool,
        job_store,
        BackgroundQueue.COMPUTE_OPERATIONS,
        "agent_compute_operations",
        row,
        lambda: job_store.compute_resources.claim_operation(worker_id="worker"),
    )


@pytest.mark.parametrize(
    ("operation", "counts"),
    [
        ("kind = 'acquire'", "given up"),
        ("kind = 'retire'", "due"),
        ("kind = 'rotate'", "given up"),
        ("""kind = 'rotate', result = '{"verified": true}'""", "due"),
    ],
)
async def test_what_a_committed_release_leaves_of_a_servers_operations(
    job_pool, job_store, operation, counts
) -> None:
    await _operation(job_store)
    await job_pool.execute("UPDATE agent_compute_allocations SET release_committed_at = NOW()")
    await _row_counts(
        job_pool,
        job_store,
        BackgroundQueue.COMPUTE_OPERATIONS,
        "agent_compute_operations",
        _Row(f"{operation}, next_attempt_at = {_ago(1)}", counts),
        lambda: job_store.compute_resources.claim_operation(worker_id="worker"),
    )


@pytest.mark.parametrize(
    ("operation", "other", "waiting", "given_up", "due"),
    [
        # It holds the server.
        ("", f"state = 'running', lease_expires_at = {_LATER}", 1, 0, False),
        ("", "state = 'unknown'", 1, 1, False),
        ("", """state = 'waiting', result = '{"external_pending": true}'""", 2, 0, False),
        # It does not.
        ("", "state = 'waiting'", 2, 0, True),
        ("", "state = 'blocked'", 1, 1, True),
        ("", "state = 'succeeded'", 1, 0, True),
        (
            "kind = 'rotate'",
            """kind = 'extend', state = 'waiting', result = '{"external_pending": true}'""",
            2,
            0,
            True,
        ),
        ("""parameters = '{"looks_for_gone": true}'""", "state = 'unknown'", 1, 1, True),
        # Of two whose workers are gone, the older goes first.
        (
            f"state = 'running', lease_expires_at = {_ago(1)}",
            f"state = 'running', lease_expires_at = {_ago(1)}",
            2,
            0,
            True,
        ),
    ],
)
async def test_an_operation_behind_another_one_of_its_server(
    job_pool, job_store, operation, other, waiting, given_up, due
) -> None:
    """Behind one that holds the server it waits, and is not due."""
    first = await _operation(job_store)
    await job_pool.execute(
        "INSERT INTO agent_compute_operations "
        "(id, request_id, fingerprint, kind, allocation_id, next_attempt_at, created_at) "
        "SELECT 'other', 'other', 'other', 'inspect', allocation_id, NOW() + INTERVAL '1 hour', "
        "NOW() + INTERVAL '1 second' FROM agent_compute_operations"
    )
    await job_pool.execute(f"UPDATE agent_compute_operations SET {other} WHERE id = 'other'")
    await job_pool.execute(
        f"UPDATE agent_compute_operations SET next_attempt_at = {_ago(1)} "
        f"{', ' + operation if operation else ''} WHERE id = $1",
        first,
    )
    figures = await _figures(job_store, BackgroundQueue.COMPUTE_OPERATIONS)
    assert (figures.waiting, figures.given_up) == (waiting, given_up)
    assert _due_for_a_minute(figures) if due else figures.oldest_due_age_s == 0
    claimed = await job_store.compute_resources.claim_operation(worker_id="worker")
    assert (claimed and claimed["id"]) == (first if due else None)


# ── sandbox deletions ─────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "row",
    [
        _Row(f"deletion_retry_at = {_ago(1)}", "due"),
        _Row(f"deletion_retry_at = NULL, deletion_requested_at = {_ago(1)}", "due"),
        _Row(
            f"deletion_retry_count = 1, deletion_retry_started_at = {_NOW}, "
            f"deletion_retry_at = {_LATER}",
            "later",
            f"deletion_retry_at = {_ago(1)}",
        ),
        _Row(f"deletion_claim_token = 'other', deletion_claim_expires_at = {_LATER}", "not at all"),
        _Row(
            f"deletion_claim_token = 'gone', deletion_claim_expires_at = {_ago(1)}, "
            f"deletion_retry_at = {_ago(9)}",
            "due",
        ),
        _Row(
            f"deletion_retry_count = 8, deletion_retry_started_at = {_NOW}, "
            f"deletion_retry_at = {_NOW}",
            "given up",
        ),
        _Row(
            "deletion_retry_count = 1, deletion_retry_started_at = NOW() - INTERVAL '25 hours'",
            "given up",
        ),
        _Row("deletion_retry_exhausted_at = NOW()", "given up"),
        _Row("generation = generation + 1", "given up"),
        _Row("container_id = 'another'", "given up"),
        _Row(f"last_activity_at = {_NOW}", "given up"),
        _Row("deletion_state = 'failed'", "given up"),
        _Row("deletion_state = 'none'", "not at all"),
    ],
    ids=lambda row: row.put,
)
async def test_sandbox_deletions(job_pool, job_store, row) -> None:
    await seed(job_pool, job_store, "asbx_figures", state="stopped")
    assert await request_delete(job_store, "asbx_figures") == "accepted"
    await _row_counts(
        job_pool,
        job_store,
        BackgroundQueue.SANDBOX_DELETIONS,
        "agent_sandboxes",
        row,
        lambda: job_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=60),
    )


# ── goal wakeups ──────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "row",
    [
        _Row(f"not_before = {_ago(9)}, updated_at = {_ago(1)}", "due"),
        _Row(f"not_before = {_ago(1)}, updated_at = {_ago(9)}", "due"),
        _Row(
            f"not_before = {_LATER}",
            "later",
            f"not_before = {_ago(1)}, updated_at = {_ago(9)}",
        ),
        _Row(
            "waiting_job_id = 'a-turn'",
            "later",
            f"waiting_job_id = NULL, not_before = {_ago(9)}, updated_at = {_ago(1)}",
        ),
        _Row(f"lease_owner = 'other', lease_expires_at = {_LATER}", "not at all"),
        _Row(
            f"lease_owner = 'gone', lease_expires_at = {_ago(1)}, not_before = {_ago(9)}, "
            f"updated_at = {_ago(3)}",
            "due",
        ),
        _Row("state = 'processed'", "not at all"),
    ],
    ids=lambda row: row.put,
)
async def test_goal_wakeups(job_pool, job_store, row) -> None:
    await arm_test_wakeup(job_pool, job=await create_job(job_store))
    sweep, wakeups = job_store.conversation_queries, job_store.goal_wakeups

    async def claim() -> Any:
        """As the sweep does: it is told the chat, and claims the wakeup there."""
        chats = await sweep.chats_to_advance(limit=1)
        return [await wakeups.claim_wakeups(thread_id=chat) for chat in chats]

    await _row_counts(
        job_pool,
        job_store,
        BackgroundQueue.GOAL_WAKEUPS,
        "agent_goal_wakeups",
        row,
        claim,
    )


@pytest.mark.parametrize(("limit", "taken"), [(0, 2), (4, 2), (3, 1), (2, 0), (1, 0)])
async def test_the_limit_on_queued_turns_holds_wakeups_back(
    job_pool, job_store, limit, taken
) -> None:
    """The owner has two queued turns, and a goal's wakeup in each of their chats."""
    for _ in range(2):
        await arm_test_wakeup(job_pool, job=await create_job(job_store))
    await job_pool.execute(
        f"UPDATE agent_goal_wakeups SET not_before = {_ago(1)}, updated_at = {_ago(1)}"
    )
    figures = await _figures(job_store, BackgroundQueue.GOAL_WAKEUPS, queued_limit=limit)
    assert figures.waiting == 2
    assert _due_for_a_minute(figures) if taken else figures.oldest_due_age_s == 0
    chats = await job_store.conversation_queries.chats_to_advance(
        limit=50, max_queued_turns_per_user=limit
    )
    assert len(chats) == taken


async def test_the_wakeups_of_one_chat_take_one_place_of_the_limit(job_pool, job_store) -> None:
    """The sweep looks at the chat, and one round follows from all of them."""
    job = await create_job(job_store)
    for number in range(3):
        await arm_test_wakeup(job_pool, job=job, trigger_ref=f"event:{number}")
    await job_pool.execute(
        f"UPDATE agent_goal_wakeups SET not_before = {_ago(1)}, updated_at = {_ago(1)} "
        "WHERE trigger_ref = 'event:2'"
    )

    figures = await _figures(job_store, BackgroundQueue.GOAL_WAKEUPS, queued_limit=2)

    assert figures.waiting == 3 and _due_for_a_minute(figures)


@pytest.mark.parametrize(
    ("goal", "given_up"),
    [
        ("goal_state = 'paused', goal_pause_reason = 'scheduling_failed'", 1),
        ("goal_state = 'paused', goal_pause_reason = 'user'", 0),
        (
            "goal_state = 'paused', goal_pause_reason = 'scheduling_failed', deleted_at = NOW()",
            0,
        ),
    ],
)
async def test_a_goal_whose_rounds_could_not_be_scheduled_was_given_up(
    job_pool, job_store, goal, given_up
) -> None:
    await create_job(job_store)
    await job_pool.execute(
        "UPDATE agent_threads SET goal_objective = 'x', goal_id = 'goal-x', "
        f"goal_pause_detail = '', {goal}"
    )
    figures = await _figures(job_store, BackgroundQueue.GOAL_WAKEUPS)
    assert figures == QueueFigures(BackgroundQueue.GOAL_WAKEUPS, 0, 0.0, given_up)
    assert await job_store.conversation_queries.chats_to_advance(limit=1) == []


# ── announcements ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "row",
    [
        _Row(f"created_at = {_ago(1)}", "due"),
        _Row(f"scheduled_at = {_ago(1)}, created_at = {_ago(9)}", "due"),
        _Row(f"scheduled_at = {_LATER}", "later", f"scheduled_at = {_ago(1)}"),
        _Row(f"status = 'sending', claimed_at = {_ago(14)}", "not at all"),
        _Row(f"status = 'sending', claimed_at = {_ago(16)}", "due"),
        _Row("status = 'failed'", "given up"),
        _Row("status = 'sent'", "not at all"),
        _Row("status = 'cancelled'", "not at all"),
    ],
    ids=lambda row: row.put,
)
async def test_announcements(job_pool, job_store, row) -> None:
    await job_store.local_accounts.create_broadcast(
        broadcast_id="broadcast",
        subject="Hello",
        body_html="<p>Hi</p>",
        body_text="Hi",
        template_key=None,
        statuses=["active"],
        admissions=["approved"],
        scheduled_at=None,
        created_by="admin-token",
        admin_ip="t",
    )
    await _row_counts(
        job_pool,
        job_store,
        BackgroundQueue.ANNOUNCEMENTS,
        "agent_local_broadcasts",
        row,
        job_store.local_accounts.claim_due_broadcast,
    )


# ── environment runs ──────────────────────────────────────────────────────


@pytest_asyncio.fixture(name="prebuild")
async def _prebuild(job_pool, job_store, monkeypatch) -> None:
    """One queued run, which builds a snapshot, and a host that could take it."""
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "environment-test-key")
    await enable_archives(job_store)
    await environment_host(job_store)
    environment = await save_environment(job_store, script="npm ci")
    assert await job_store.environment_snapshots.queue_prebuild(
        user_id="alice",
        binding_id=await environment_binding(job_store, job_pool, environment),
        repo="org/repo",
        base_sha=SOURCE,
    )


@pytest.mark.usefixtures("prebuild")
@pytest.mark.parametrize(
    "row",
    [
        _Row(f"created_at = {_ago(1)}", "due"),
        _Row(f"lease_generation = 1, updated_at = {_NOW}", "later", f"updated_at = {_ago(1.5)}"),
        _Row("state = 'running', lease_generation = 1", "not at all"),
        _Row("state = 'succeeded', lease_generation = 1", "not at all"),
        _Row("state = 'failed', lease_generation = 1", "not at all"),
        _Row("state = 'failed', lease_generation = 10", "given up"),
    ],
    ids=lambda row: row.put,
)
async def test_environment_runs(job_pool, job_store, row) -> None:
    await _row_counts(
        job_pool,
        job_store,
        BackgroundQueue.ENVIRONMENT_RUNS,
        "agent_environment_runs",
        row,
        lambda: claim_environment_run(job_store),
    )


@pytest.mark.usefixtures("prebuild")
@pytest.mark.parametrize(("purpose", "counts"), [("prebuild", "not at all"), ("test", "due")])
async def test_a_run_for_a_snapshot_nobody_wants_any_more(
    job_pool, job_store, purpose, counts
) -> None:
    await job_pool.execute("UPDATE agent_environment_snapshots SET state = 'failed'")
    await _row_counts(
        job_pool,
        job_store,
        BackgroundQueue.ENVIRONMENT_RUNS,
        "agent_environment_runs",
        _Row(f"purpose = '{purpose}', created_at = {_ago(1)}", counts),
        lambda: claim_environment_run(job_store),
    )


# ── snapshot deletions ────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "row",
    [
        _Row(f"updated_at = {_ago(1)}", "due"),
        _Row(f"deletion_host = 'host-b', updated_at = {_ago(14)}", "not at all"),
        _Row(f"deletion_host = 'host-b', updated_at = {_ago(16)}", "due"),
        _Row(f"state = 'superseded', updated_at = {_ago(1)}", "not at all"),
        _Row(f"state = 'deleted', updated_at = {_ago(1)}", "not at all"),
    ],
    ids=lambda row: row.put,
)
async def test_snapshot_deletions(job_pool, job_store, row) -> None:
    await job_pool.execute(
        "INSERT INTO agent_environment_snapshots "
        "(id, user_id, environment_id, revision, setup_fingerprint, state, object_key) "
        "VALUES (repeat('a', 32), 'alice', 'env', 1, repeat('f', 64), 'deleting', 'key')"
    )
    await _row_counts(
        job_pool,
        job_store,
        BackgroundQueue.SNAPSHOT_DELETIONS,
        "agent_environment_snapshots",
        row,
        lambda: job_store.environment_snapshots.deletions("host-a"),
    )


# ── Forks ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "row",
    [
        _Row(f"updated_at = {_ago(1)}", "not at all"),
        _Row(f"coordinator_lease_expires_at = {_ago(1)}, updated_at = {_ago(9)}", "due"),
        _Row(
            "coordinator_token = NULL, coordinator_lease_expires_at = NULL, "
            f"updated_at = {_ago(1)}",
            "due",
        ),
        _Row(f"end_due_at = {_LATER}", "given up"),
        _Row(f"end_due_at = {_LATER}, coordinator_lease_expires_at = {_ago(1)}", "given up"),
        _Row(f"state = 'failed', end_due_at = {_ago(1)}", "not at all"),
        _Row("state = 'ready'", "not at all"),
    ],
    ids=lambda row: row.put,
)
async def test_forks(job_pool, job_store, monkeypatch, row) -> None:
    operation, _ = await forked(job_store, monkeypatch, target_sorts_first=True)
    await _row_counts(
        job_pool,
        job_store,
        BackgroundQueue.FORKS,
        "agent_session_forks",
        row,
        lambda: job_store.session_fork.claim_session_fork_materialization(
            operation_id=operation["id"], coordinator_token="next", lease_seconds=60
        ),
    )


async def test_a_fork_its_host_made_is_due_once_the_reaper_finalizes_it(
    job_pool, job_store, monkeypatch
) -> None:
    operation, _ = await forked(job_store, monkeypatch, target_sorts_first=True)
    await materialized(job_store, operation)
    for minutes, due in ((14, False), (16, True)):
        await job_pool.execute(f"UPDATE agent_session_forks SET updated_at = {_ago(minutes)}")
        figures = await _figures(job_store, BackgroundQueue.FORKS)
        assert (figures.waiting, figures.given_up) == (1, 0)
        assert _due_for_a_minute(figures) if due else figures.oldest_due_age_s == 0
        taken = await job_store.session_fork.reap_stalled_session_forks()
        assert [each["id"] for each in taken] == ([operation["id"]] if due else [])


# ── messages sent now ─────────────────────────────────────────────────────


async def _sent_now(pool: asyncpg.Pool, store: Storage, *messages: str) -> dict[str, Any]:
    """A turn that has run for an hour, and messages sent into it a minute ago, in order."""
    job, _, _ = await reserve_shared_chat(store)
    await pool.execute(f"UPDATE agent_attempts SET started_at = {_ago(60)}")
    await _send_into(pool, job, *messages)
    return job


async def _send_into(pool: asyncpg.Pool, job: dict[str, Any], *messages: str) -> None:
    for position, message_id in enumerate(messages, 1):
        await pool.execute(
            "INSERT INTO agent_pending_messages (id, thread_id, user_id, position, state, prompt, "
            "send_now_job_id, send_now_requested_at, updated_at) "
            f"VALUES ($1, $2, $3, $4, 'sending', 'and this', $5, {_ago(1)}, {_ago(1)})",
            message_id,
            job["thread_id"],
            job["user_id"],
            position,
            job["id"],
        )


async def _claim_messages(store: Storage) -> list[str]:
    """The messages a recovery pass hands over, claimed as it does."""
    messages = store.pending_messages
    found = await messages.recoverable_send_now_handoffs(lease_seconds=HAND_OVER_LEASE_S)
    return [
        each["message_id"]
        for each in found
        if await messages.claim_send_now_handoff(
            message_id=each["message_id"],
            revision=each["revision"],
            lease_seconds=HAND_OVER_LEASE_S,
        )
    ]


@pytest.mark.parametrize(
    "row",
    [
        _Row(f"send_now_requested_at = {_ago(1)}, updated_at = {_ago(1)}", "due"),
        _Row(f"send_now_requested_at = {_ago(9)}, updated_at = {_NOW}", "not at all"),
        _Row(f"send_now_requested_at = {_ago(9)}, updated_at = {_ago(2)}", "due"),
        _Row("send_now_handed_off = TRUE", "not at all"),
        _Row(
            "state = 'queued', send_now_job_id = NULL, send_now_requested_at = NULL",
            "not at all",
        ),
    ],
    ids=lambda row: row.put,
)
async def test_messages_sent_now(job_pool, job_store, row) -> None:
    await _sent_now(job_pool, job_store, "message")
    await _row_counts(
        job_pool,
        job_store,
        BackgroundQueue.MESSAGES_SENT_NOW,
        "agent_pending_messages",
        row,
        lambda: _claim_messages(job_store),
    )


async def test_a_message_waits_for_the_host_that_takes_its_turn(job_pool, job_store) -> None:
    job = await _sent_now(job_pool, job_store, "message")

    async def counts_as(counts: str, turn: str) -> None:
        await job_pool.execute(f"UPDATE agent_jobs SET {turn} WHERE id = $1", job["id"])
        await _counts_as(
            job_store,
            BackgroundQueue.MESSAGES_SENT_NOW,
            counts,
            lambda: _claim_messages(job_store),
        )

    attempt = await job_pool.fetchval("SELECT current_attempt_id FROM agent_jobs")
    await counts_as("later", "state = 'queued', current_attempt_id = NULL")
    await counts_as("not at all", "state = 'queued', cancel_requested = TRUE")
    await counts_as("not at all", "state = 'cancelled'")
    await counts_as(
        "due", f"state = 'running', cancel_requested = FALSE, current_attempt_id = {attempt}"
    )


@pytest.mark.parametrize("returned", ["handed back", "lease expired"])
async def test_a_message_waits_for_the_next_attempt_of_a_returned_turn(
    job_pool, job_store, returned
) -> None:
    """The ledger keeps the last attempt on a turn whose lease expired, which is not the next one."""
    job, queue = await create_job(job_store), BackgroundQueue.MESSAGES_SENT_NOW
    first = await claim_job(job_store, worker_id="worker", lease_ttl_seconds=60)
    assert first is not None
    await _send_into(job_pool, job, "message")
    if returned == "handed back":
        assert await give_back(job_store, first)
    else:
        await job_pool.execute(f"UPDATE agent_attempts SET lease_expires_at = {_ago(1)}")
        await job_store.attempt_commands.reap_expired()
    turn = await job_pool.fetchrow("SELECT state, current_attempt_id FROM agent_jobs")
    kept = None if returned == "handed back" else first["attempt_id"]
    assert tuple(turn) == ("queued", kept)
    assert await _figures(job_store, queue) == QueueFigures(queue, 1, 0.0, 0)
    assert await _claim_messages(job_store) == []

    second = await claim_job(job_store, worker_id="worker", lease_ttl_seconds=60)
    assert second is not None and second["attempt_id"] != first["attempt_id"]
    await job_pool.execute(
        f"UPDATE agent_pending_messages SET send_now_requested_at = {_ago(9)}, "
        f"updated_at = {_ago(9)}"
    )
    await job_pool.execute(
        f"UPDATE agent_attempts SET started_at = {_ago(1)} WHERE id = $1", second["attempt_id"]
    )
    figures = await _figures(job_store, queue)
    assert figures.waiting == 1 and _due_for_a_minute(figures)
    assert await _claim_messages(job_store) == ["message"]


async def test_the_second_message_of_a_turn_waits_for_the_first(job_pool, job_store) -> None:
    await _sent_now(job_pool, job_store, "first", "second")
    queue = BackgroundQueue.MESSAGES_SENT_NOW
    figures = await _figures(job_store, queue)
    assert figures.waiting == 2 and _due_for_a_minute(figures)
    assert await _claim_messages(job_store) == ["first"]
    assert await _figures(job_store, queue) == QueueFigures(queue, 1, 0.0, 0)
    assert await _claim_messages(job_store) == []
    await job_pool.execute(
        "UPDATE agent_pending_messages SET send_now_handed_off = TRUE WHERE id = 'first'"
    )
    figures = await _figures(job_store, queue)
    assert figures.waiting == 1 and _due_for_a_minute(figures)
    assert await _claim_messages(job_store) == ["second"]


# ── what the read costs ───────────────────────────────────────────────────

#: A finished row of each queue's table, and of the conversations, whose paused goals are counted.
_FINISHED = {
    "agent_compute_operations": {"state": "'succeeded'"},
    "agent_sandboxes": {"deletion_state": "'deleted'"},
    "agent_goal_wakeups": {"state": "'processed'"},
    "agent_threads": {"goal_state": "'complete'"},
    "agent_local_broadcasts": {"status": "'sent'"},
    "agent_environment_runs": {"state": "'failed'", "lease_generation": "1"},
    "agent_environment_snapshots": {"state": "'deleted'"},
    "agent_session_forks": {"state": "'ready'"},
    # Of these, the ones that wait their turn: a message that was taken is deleted.
    "agent_pending_messages": {"state": "'queued'"},
}
_ENDED_TURNS = {
    "agent_jobs": {"state": "'succeeded'"},
    "agent_attempts": {"id": "n", "status": "'finished'"},
}
#: Due rows, each in a chat, on a server and of an owner of its own.
_DUE = {
    # Half of them wait, and the others could each hold a server.
    "agent_compute_operations": {
        "state": "CASE n % 2 WHEN 0 THEN 'pending' ELSE 'unknown' END",
        "allocation_id": "'server-' || n",
    },
    "agent_sandboxes": {
        "deletion_state": "'pending'",
        "deletion_requested_at": "NOW()",
        "generation": "1",
        "deletion_generation": "1",
        "last_activity_at": "NOW()",
        "deletion_last_activity_at": "NOW()",
    },
    "agent_threads": {"user_id": "'owner-' || n"},
    "agent_goal_wakeups": {"state": "'pending'", "thread_id": "'row-' || n"},
    # Of every two owners, one has a queued turn and one a running turn, which takes a message.
    "agent_jobs": {
        "state": "CASE n % 2 WHEN 0 THEN 'queued' ELSE 'running' END",
        "user_id": "'owner-' || n",
        "current_attempt_id": "n",
    },
    "agent_attempts": {"id": "n", "status": "'running'", "lease_expires_at": _LATER},
    "agent_local_broadcasts": {"status": "'scheduled'"},
    # Half of them are to be deleted, and the others are wanted by a run.
    "agent_environment_snapshots": {
        "state": "CASE n % 2 WHEN 0 THEN 'deleting' ELSE 'queued' END",
    },
    "agent_environment_runs": {
        "state": "'queued'",
        "purpose": "'prebuild'",
        "snapshot_id": "'row-' || n",
    },
    "agent_session_forks": {"state": "'preparing'"},
    "agent_pending_messages": {
        "state": "'sending'",
        "thread_id": "'row-' || n",
        "send_now_job_id": "'row-' || n",
        "send_now_requested_at": "NOW()",
    },
}
_VALUES = {
    "text": "'row-' || n",
    "integer": "n",
    "bigint": "n",
    "boolean": "FALSE",
    "jsonb": "'{}'",
    "ARRAY": "'{}'",
    "timestamp with time zone": "NOW()",
}


async def _fill(conn: asyncpg.Connection, table: str, values: dict[str, str], after: int) -> None:
    """A thousand rows, with something in each column that must have a value."""
    for constraint in await conn.fetch(
        "SELECT conname FROM pg_constraint WHERE conrelid = $1::text::regclass AND contype = 'c'",
        table,
    ):
        await conn.execute(f"ALTER TABLE {table} DROP CONSTRAINT {constraint['conname']}")
    required = await conn.fetch(
        "SELECT column_name, data_type FROM information_schema.columns WHERE table_name = $1 "
        "AND is_nullable = 'NO' AND column_default IS NULL",
        table,
    )
    row = {f'"{each["column_name"]}"': _VALUES[each["data_type"]] for each in required}
    row |= {f'"{column}"': value for column, value in values.items()}
    await conn.execute(
        f"INSERT INTO {table} ({', '.join(row)}) "
        f"SELECT {', '.join(row.values())} FROM generate_series({after + 1}, {after + 1000}) n"
    )


def _rows_read(plan: dict[str, Any]) -> dict[str, int]:
    """The most rows that one scan in ``plan`` read of each table, those it dropped included."""
    read = {}
    if table := plan.get("Relation Name"):
        dropped = plan.get("Rows Removed by Filter", 0)
        read[table] = (plan["Actual Rows"] + dropped) * plan["Actual Loops"]
    for child in plan.get("Plans", []):
        for table, rows in _rows_read(child).items():
            read[table] = max(rows, read.get(table, 0))
    return read


@pytest.mark.usefixtures("new_table_files")
async def test_no_figure_reads_the_finished_rows(job_pool) -> None:
    """They are kept, so a figure that read them would cost more every day."""
    async with job_pool.acquire() as conn:
        filling = conn.transaction()
        await filling.start()
        await conn.execute("SET LOCAL session_replication_role = replica")
        for table, finished in _FINISHED.items():
            await _fill(conn, table, finished, after=0)
        await conn.execute("ANALYZE")
        explained = await conn.fetchval(
            f"EXPLAIN (ANALYZE, FORMAT JSON) {BACKGROUND_QUEUES_SQL}", 20
        )
        # The dropped constraints are back for the next test.
        await filling.rollback()
    read = _rows_read(json.loads(explained)[0]["Plan"])
    assert {table: read[table] for table in _FINISHED} == dict.fromkeys(_FINISHED, 0)


@pytest.mark.usefixtures("new_table_files")
@pytest.mark.parametrize("counted_since", [False, True])
async def test_a_backlog_costs_a_figure_each_of_its_rows_once(job_pool, counted_since) -> None:
    """Not once for each other row, also while the statistics are from before the backlog."""
    async with job_pool.acquire() as conn:
        filling = conn.transaction()
        await filling.start()
        await conn.execute("SET LOCAL session_replication_role = replica")
        for table, finished in (_FINISHED | _ENDED_TURNS).items():
            await _fill(conn, table, finished, after=0)
        await conn.execute("ANALYZE")
        for table, due in _DUE.items():
            await _fill(conn, table, due, after=1000)
        if counted_since:
            await conn.execute("ANALYZE")
        figures = await conn.fetch(BACKGROUND_QUEUES_SQL, 20)
        explained = await conn.fetchval(
            f"EXPLAIN (ANALYZE, FORMAT JSON) {BACKGROUND_QUEUES_SQL}", 20
        )
        await filling.rollback()
    halves = dict.fromkeys(("compute_operations", "environment_runs", "snapshot_deletions"), 500)
    halves["messages_sent_now"] = 1000
    assert {row["queue"]: row["waiting"] for row in figures} == {
        queue: halves.get(queue, 1000) for queue in BackgroundQueue
    }
    assert all(row["oldest_due_age_s"] > 0 for row in figures)
    assert rows_handled(json.loads(explained)[0]["Plan"]) < 10_000
