"""The admin audit trail, against a real database."""

from __future__ import annotations

import pytest
import pytest_asyncio

from cloud_agent.storage._sql.admin_audit import insert_audit_row
from cloud_agent.storage.repositories.audit import PostgresAuditRepository
from cloud_agent.storage.repositories.audit_log import PostgresAuditLogRepository

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_ACTOR = "admin-1"
_TARGET = "user-7"


@pytest_asyncio.fixture
async def store(pool):
    """The capability under test, on the repository that owns it."""
    return PostgresAuditRepository(pool)


@pytest_asyncio.fixture
async def log(pool):
    """The trail read back, on the repository the Audit log page uses."""
    return PostgresAuditLogRepository(pool)


async def _record(store: PostgresAuditRepository, **overrides) -> int:
    """Append one row the way an admin route will."""
    payload = {
        "action": "agent.runner_host.drain",
        "actor_id": _ACTOR,
        "admin_ip": "203.0.113.9",
        "target_user_id": _TARGET,
        "details": {"host": "runner-a"},
        "success": True,
    }
    payload.update(overrides)
    return await store.record_admin_action(**payload)


async def test_no_detail_is_stored_as_absent_rather_than_as_null(
    store: PostgresAuditRepository, pool
) -> None:
    """``None`` must not become the JSON literal ``null`` in a JSONB column."""
    row_id = await _record(store, details=None)

    async with pool.acquire() as conn:
        stored = await conn.fetchval(
            "SELECT details FROM agent_admin_audit_log WHERE id = $1", row_id
        )
        is_null = await conn.fetchval(
            "SELECT details IS NULL FROM agent_admin_audit_log WHERE id = $1", row_id
        )
    assert stored is None
    assert is_null is True


async def _actions(log: PostgresAuditLogRepository, **query) -> list[str]:
    rows = await log.list_admin_actions(limit=query.pop("limit", 50), **query)
    return [row["action"] for row in rows]


async def test_a_row_says_what_changed_whichever_release_recorded_it(
    store: PostgresAuditRepository, log: PostgresAuditLogRepository
) -> None:
    """By the present names of the settings, and with a secret that was replaced."""
    archive = {"s3_uri": "s3://first-archives/cloud-agent/sandbox", "region": "us-east-1"}
    moved = {**archive, "s3_uri": "s3://second-archives/cloud-agent/sandbox"}
    revisions = {"old_revision": 2, "new_revision": 3}
    set_settings, set_archive = (
        "agent.runner_host.set_settings",
        "agent.sandbox_archive_settings.set",
    )
    for action, details in (
        (set_settings, {"changes": {"slots": {"previous": None, "value": 8}}}),
        (set_settings, {"changes": {"slots": 8}, "old_values": {"slots": 4}}),
        (set_archive, {**revisions, "old_settings": archive, "new_settings": moved}),
        (set_archive, {**revisions, "old_settings": moved, "new_settings": moved}),
        ("agent.runner_host.drain", {"host": "runner-a"}),
        ("agent.runner_host.drain", None),
    ):
        await _record(store, action=action, details=details)

    rows = await log.list_admin_actions(limit=10)

    assert [
        [(one.key, one.previous, one.value, one.secret) for one in row["changes"]]
        for row in reversed(rows)
    ] == [
        [("slots", None, 8, False)],
        [("slots", 4, 8, False)],
        [("bucket", "first-archives", "second-archives", False)],
        [("aws_secret_access_key", True, True, True)],
        [],
        [],
    ]


async def test_the_trail_reads_back_newest_first_with_decoded_details(
    store: PostgresAuditRepository, log: PostgresAuditLogRepository
) -> None:
    """The page shows the latest change at the top, details as an object."""
    await _record(store, action="agent.runner_host.drain")
    await _record(store, action="agent.runner_host.undrain", details={"host": "runner-b"})

    rows = await log.list_admin_actions(limit=10)

    assert [row["action"] for row in rows] == [
        "agent.runner_host.undrain",
        "agent.runner_host.drain",
    ]
    assert rows[0]["details"] == {"host": "runner-b"}
    assert rows[0]["actor_id"] == _ACTOR
    assert rows[0]["created_at"] is not None


async def test_pages_follow_one_another_without_repeating_a_row(
    store: PostgresAuditRepository, log: PostgresAuditLogRepository
) -> None:
    """``before_id`` continues exactly where the previous page ended."""
    ids = [await _record(store, details={"n": n}) for n in range(5)]

    first = await log.list_admin_actions(limit=2)
    second = await log.list_admin_actions(limit=2, before_id=first[-1]["id"])
    third = await log.list_admin_actions(limit=2, before_id=second[-1]["id"])

    seen = [row["id"] for row in first + second + third]
    assert seen == sorted(ids, reverse=True)


async def test_exact_actions_filter_the_read(
    store: PostgresAuditRepository, log: PostgresAuditLogRepository
) -> None:
    """A filter is the exact list of actions it shows; ``_`` is not a wildcard."""
    await _record(store, action="agent.runner_host.drain")
    await _record(store, action="agent.runner_host.set_settings")
    await _record(store, action="agent.compute.server.add")
    await _record(store, action="agent.runnerXhost.drain")

    assert await _actions(log, actions=("agent.runner_host.drain", "agent.compute.server.add")) == [
        "agent.compute.server.add",
        "agent.runner_host.drain",
    ]


@pytest.mark.parametrize(
    ("actor_id", "actor_type"),
    [
        ("admin:01KQ", "admin"),
        ("token:atk_01KQ", "named_token"),
        ("self:01M6", "user"),
        ("anonymous", "anonymous"),
        ("admin-token", "break_glass"),
        ("operator:realtmxi", "break_glass"),
        ("service:deploy-pipeline", "service"),
        ("sandbox-deletion-worker", "system"),
    ],
)
async def test_the_database_names_the_kind_of_actor(
    store: PostgresAuditRepository, pool, actor_id: str, actor_type: str
) -> None:
    row_id = await _record(store, actor_id=actor_id)
    async with pool.acquire() as conn:
        assert (
            await conn.fetchval(
                "SELECT actor_type FROM agent_admin_audit_log WHERE id = $1", row_id
            )
            == actor_type
        )


async def test_people_users_and_targets_narrow_the_read(
    store: PostgresAuditRepository, log: PostgresAuditLogRepository
) -> None:
    await _record(
        store, action="agent.runner_host.drain", actor_id="admin-token", target_user_id=None
    )
    await _record(
        store,
        action="agent.sandbox.delete.requested",
        actor_id="admin:u-1",
        target_user_id="owner-1",
        details={"sandbox_id": "asbx_1", "request_id": "req-1"},
    )
    await _record(
        store, action="agent.local_account.signup", actor_id="anonymous", target_user_id="new-1"
    )
    await _record(
        store, action="agent.local_account.approve", actor_id="admin:u-1", target_user_id="new-1"
    )

    assert await _actions(log, actor_types=("admin", "break_glass")) == [
        "agent.local_account.approve",
        "agent.sandbox.delete.requested",
        "agent.runner_host.drain",
    ]
    assert await _actions(log, subject_user_id="new-1") == [
        "agent.local_account.approve",
        "agent.local_account.signup",
    ]
    assert await _actions(log, target=("sandbox", "asbx_1")) == ["agent.sandbox.delete.requested"]
    assert await _actions(log, target=("host", "runner-a")) == ["agent.runner_host.drain"]


async def test_the_oldest_row_of_an_action_says_who_added_each_target(
    store: PostgresAuditRepository, log: PostgresAuditLogRepository
) -> None:
    """Who added each compute account and SSH key: its first ``connection.create`` row."""
    created = "agent.compute.connection.create"
    updated = "agent.compute.connection.update"
    for action, actor_id, key in (
        # Older than key-1's create row: only the action filter skips it.
        (updated, "admin-token", "key-1"),
        (created, "admin:u-1", "key-1"),
        (updated, "admin-token", "key-1"),
        (created, "admin-token", "key-2"),
        # Never written for one connection twice; the first stays the answer.
        (created, "admin:u-2", "key-2"),
        (created, "admin:u-3", "key-3"),
        # No create row at all, as when its audit write failed.
        (updated, "admin:u-4", "key-4"),
    ):
        await _record(
            store,
            action=action,
            actor_id=actor_id,
            target_user_id=None,
            details={"connection_id": key},
        )

    first = await log.first_actions(
        action=created,
        target_type="compute_connection",
        target_ids=["key-1", "key-2", "key-4", "key-9"],
    )

    assert {key: (row["actor_id"], row["actor_type"]) for key, row in first.items()} == {
        "key-1": ("admin:u-1", "admin"),
        "key-2": ("admin-token", "break_glass"),
    }
    assert first["key-1"]["action"] == created
    assert first["key-1"]["actor_deleted"] is False
    assert (
        await log.first_actions(action=created, target_type="compute_connection", target_ids=[])
        == {}
    )
    assert (
        await log.first_actions(action=created, target_type="compute_server", target_ids=["key-1"])
        == {}
    )


async def test_a_row_stores_what_it_acted_on_and_its_outcome(
    store: PostgresAuditRepository, log: PostgresAuditLogRepository, pool
) -> None:
    await _record(
        store,
        action="agent.sandbox.delete.requested",
        target_user_id="owner-1",
        details={"sandbox_id": "asbx_1", "request_id": "req-1"},
    )
    await _record(
        store, action="agent.profiling.start", details={"outcome": "refused"}, success=False
    )
    async with pool.acquire() as conn:
        await insert_audit_row(
            conn,
            action="agent.local_account.reject",
            actor_id=_ACTOR,
            admin_ip="203.0.113.9",
            target_user_id="new-1",
            reason="not a member",
        )

    # Three rows: a failed action is recorded rather than skipped.
    reject, start, delete = await log.list_admin_actions(limit=10)

    assert start["success"] is False
    assert (delete["target_type"], delete["target_id"]) == ("sandbox", "asbx_1")
    assert (delete["outcome"], delete["correlation_id"]) == ("requested", "req-1")
    assert delete["result"] is None
    assert (start["target_type"], start["outcome"]) == ("measurement", "refused")
    assert (reject["target_type"], reject["target_id"], reject["reason"]) == (
        "account",
        "new-1",
        "not a member",
    )


async def test_a_name_survives_the_account_that_had_it(
    store: PostgresAuditRepository, log: PostgresAuditLogRepository, pool
) -> None:
    """An erased account's last recorded name labels the rows written after it."""
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_admin_audit_log "
            "(action, actor_id, admin_ip, target_user_id, success, subject_label, "
            "target_type, target_id, outcome) "
            "VALUES ('agent.local_account.delete', 'admin:u-1', 'x', 'gone-1', TRUE, 'alice', "
            "'account', 'gone-1', 'applied')"
        )
    await _record(store, action="agent.local_account.erase", target_user_id="gone-1", details={})

    erase = (await log.list_admin_actions(limit=1))[0]
    assert (erase["subject_label"], erase["target_label"]) == ("alice", "alice")


async def test_a_write_that_fails_is_counted_and_the_transaction_carries_on(pool) -> None:
    from cloud_agent.storage._sql.admin_audit import insert_audit_row

    async with pool.acquire() as conn:
        await conn.execute(
            "ALTER TABLE agent_admin_audit_log ADD CONSTRAINT reject_audit_test "
            "CHECK (action <> 'agent.runner_host.forget')"
        )
        try:
            async with conn.transaction():
                assert (
                    await insert_audit_row(
                        conn,
                        action="agent.runner_host.forget",
                        actor_id="admin:u-1",
                        admin_ip="x",
                        details={"host": "h"},
                    )
                    is None
                )
                # The caller's transaction is intact and commits its own work.
                assert await conn.fetchval("SELECT 1") == 1
        finally:
            await conn.execute(
                "ALTER TABLE agent_admin_audit_log DROP CONSTRAINT reject_audit_test"
            )
        failure = await conn.fetchrow(
            "SELECT action, actor_id, error FROM agent_admin_audit_write_failures"
        )
    assert tuple(failure) == ("agent.runner_host.forget", "admin:u-1", "CheckViolationError")


async def test_recent_write_failures_are_counted(log: PostgresAuditLogRepository, pool) -> None:
    from datetime import UTC, datetime, timedelta

    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_admin_audit_write_failures (action, error, created_at) VALUES "
            "('a', 'E', NOW() - INTERVAL '8 days'), ('b', 'E', NOW() - INTERVAL '1 day'), ('c', 'E', NOW())"
        )
    count, latest = await log.write_failures_since(datetime.now(UTC) - timedelta(days=7))
    assert count == 2 and latest is not None


async def test_a_requested_row_reads_with_its_reported_result(
    store: PostgresAuditRepository, log: PostgresAuditLogRepository, pool
) -> None:
    from cloud_agent.storage._sql.admin_audit import report_final_outcome

    requested = ("agent.sandbox.delete.requested",)
    await _record(
        store,
        action="agent.sandbox.delete.requested",
        details={"sandbox_id": "asbx_1", "request_id": "req-1"},
    )
    async with pool.acquire() as conn:
        await report_final_outcome(
            conn,
            requested_actions=requested,
            correlation_id="req-1",
            outcome="failed",
            reported_by="w",
        )
        assert (await log.list_admin_actions(limit=1))[0]["result"] == "failed"
        # Reported again: the newer word wins.
        await report_final_outcome(
            conn,
            requested_actions=requested,
            correlation_id="req-1",
            outcome="applied",
            reported_by="w",
        )
        # A request nobody recorded is left alone.
        await report_final_outcome(
            conn,
            requested_actions=requested,
            correlation_id="req-x",
            outcome="applied",
            reported_by="w",
        )
        assert await conn.fetchval("SELECT count(*) FROM agent_admin_audit_outcomes") == 1
    row = (await log.list_admin_actions(limit=1))[0]
    assert row["result"] == "applied" and row["result_at"] is not None


async def test_a_compute_request_reads_with_its_operations_state(
    store: PostgresAuditRepository, log: PostgresAuditLogRepository, pool
) -> None:
    """The operation's own state is the result; nothing copies it."""
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_compute_operations (id, request_id, fingerprint, kind, state, completed_at) "
            "VALUES ('op-audit-1', 'r1', 'f', 'add', 'succeeded', NOW()), "
            "('op-audit-2', 'r2', 'f', 'add', 'running', NULL)"
        )
    await _record(store, action="agent.compute.server.add", details={"operation_id": "op-audit-1"})
    await _record(store, action="agent.compute.server.add", details={"operation_id": "op-audit-2"})

    running, done = await log.list_admin_actions(limit=10)

    assert (done["outcome"], done["result"]) == ("requested", "applied")
    assert done["result_at"] is not None
    assert (running["result"], running["result_at"]) == (None, None)


async def test_a_running_operation_reads_with_its_last_change(
    store: PostgresAuditRepository, log: PostgresAuditLogRepository, pool
) -> None:
    """How long a request has gone without news is the operation's, not the row's."""
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_compute_operations "
            "(id, request_id, fingerprint, kind, state, updated_at, completed_at) VALUES "
            "('op-audit-3', 'r3', 'f', 'add', 'blocked', NOW() - INTERVAL '21 hours', NULL), "
            "('op-audit-4', 'r4', 'f', 'add', 'failed', NOW() - INTERVAL '2 hours', NOW())"
        )
    await _record(store, action="agent.compute.server.add", details={"operation_id": "op-audit-3"})
    await _record(store, action="agent.compute.server.add", details={"operation_id": "op-audit-4"})
    # An operation whose record is gone, and a row that ran at once.
    await _record(store, action="agent.compute.server.add", details={"operation_id": "op-audit-x"})
    await _record(store, action="agent.runner_host.drain")

    drained, gone, failed, blocked = await log.list_admin_actions(limit=10)

    assert blocked["result"] is None
    async with pool.acquire() as conn:
        assert blocked["progress_at"] == await conn.fetchval(
            "SELECT updated_at FROM agent_compute_operations WHERE id = 'op-audit-3'"
        )
    assert failed["result"] == "failed" and failed["progress_at"] is None
    assert gone["progress_at"] is None
    assert drained["progress_at"] is None
    # The operation that is gone is not one still running, nor a row that never waited for one.
    assert (gone["result"], gone["result_at"]) == ("unrecorded", None)
    assert drained["result"] is None


async def test_text_filters_match_who_what_and_anything(
    store: PostgresAuditRepository, log: PostgresAuditLogRepository, pool
) -> None:
    """Each text filter looks in its own columns, case-insensitively, wildcards literal."""
    await _record(
        store, action="agent.runner_host.drain", actor_id="admin:u-1", target_user_id=None
    )
    async with pool.acquire() as conn:
        await insert_audit_row(
            conn,
            action="agent.local_account.approve",
            actor_id="admin-token",
            admin_ip="203.0.113.9",
            target_user_id="acct-7",
            reason="Lab member, 100%",
            details={},
        )
    await _record(
        store,
        action="agent.sandbox.archive",
        actor_id="sandbox-deletion-worker",
        target_user_id="acct-7",
        details={"sandbox_id": "asbx_9", "note": "moved_to cold storage"},
    )
    async with pool.acquire() as conn:
        # Names are read when the row is written; set them as a writer would have.
        await conn.execute(
            "UPDATE agent_admin_audit_log SET actor_label = 'Juncheng' WHERE actor_id = 'admin:u-1'"
        )
        await conn.execute(
            "UPDATE agent_admin_audit_log SET subject_label = 'alice@example.com' "
            "WHERE target_user_id = 'acct-7'"
        )

    archive, approve, drain = (
        "agent.sandbox.archive",
        "agent.local_account.approve",
        "agent.runner_host.drain",
    )
    assert await _actions(log, actor="JUNCH") == [drain]
    assert await _actions(log, actor="admin") == [approve, drain]
    # What was acted on, as the page shows it, or whose it is.
    assert await _actions(log, target_text="host runner-a") == [drain]
    assert await _actions(log, target_text="ALICE") == [archive, approve]
    assert await _actions(log, target_text="asbx_9") == [archive]
    # Anywhere: the reason, the details, the action.
    assert await _actions(log, text="lab MEMBER") == [approve]
    assert await _actions(log, text="cold storage") == [archive]
    assert await _actions(log, text="runner_host") == [drain]
    # ``%`` and ``_`` are the characters themselves, not wildcards.
    assert await _actions(log, text="100%") == [approve]
    assert await _actions(log, text="moved_to") == [archive]
    # As wildcards they would match "Lab member, 100%".
    assert await _actions(log, text="lab_member") == []
    assert await _actions(log, text="lab%100") == []
    # Filters narrow together.
    assert await _actions(log, text="alice", actor="token") == [approve]
    assert await _actions(log, action=archive, target_text="alice") == [archive]


async def test_text_filters_match_the_name_an_account_has_now(
    store: PostgresAuditRepository, log: PostgresAuditLogRepository, pool
) -> None:
    """The page names both people by their accounts' current names, not by the recorded ones."""
    ada, grace = "0" * 25 + "A", "0" * 25 + "G"
    async with pool.acquire() as conn:
        for account_id, name, email in (
            (ada, "Ada Byron", "first@example.com"),
            (grace, "Grace Hopper", "second@example.com"),
        ):
            await conn.execute(
                "INSERT INTO agent_local_accounts (id, user_name) VALUES ($1, $2)",
                account_id,
                name,
            )
            await conn.execute(
                "INSERT INTO agent_local_login_identities "
                "(account_id, kind, value, value_normalized) VALUES ($1, 'email', $2, $2)",
                account_id,
                email,
            )
    drain, approve = "agent.runner_host.drain", "agent.local_account.approve"
    await _record(store, action=drain, actor_id=f"admin:{ada}", target_user_id=None)
    await _record(store, action=approve, target_user_id=grace, details={})
    rows = await log.list_admin_actions(limit=5)
    assert [(row["actor_label"], row["subject_label"]) for row in rows] == [
        (None, "second@example.com"),
        ("first@example.com", None),
    ]

    assert await _actions(log, actor="ada byron") == [drain]
    assert await _actions(log, target_text="Hopper") == [approve]
    assert await _actions(log, text="hopper") == [approve]
    assert await _actions(log, text="Byron") == [drain]
    # Each still looks in its own columns.
    assert await _actions(log, actor="Hopper") == []


async def test_a_stretch_of_time_narrows_the_read(
    store: PostgresAuditRepository, log: PostgresAuditLogRepository, pool
) -> None:
    from datetime import UTC, datetime

    for day in (1, 2, 3):
        row_id = await _record(store, details={"day": day})
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_admin_audit_log SET created_at = $2 WHERE id = $1",
                row_id,
                datetime(2026, 12, day, 12, 0, tzinfo=UTC),
            )

    async def days(**query) -> list[int]:
        rows = await log.list_admin_actions(limit=10, **query)
        return [row["details"]["day"] for row in rows]

    second = datetime(2026, 12, 2, tzinfo=UTC)
    third = datetime(2026, 12, 3, tzinfo=UTC)
    assert await days(since=second) == [3, 2]
    assert await days(until=second) == [1]
    assert await days(since=second, until=third) == [2]
    # ``since`` keeps a row at its instant; ``until`` does not.
    noon = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    assert await days(since=noon, until=third) == [2]
    assert await days(since=second, until=noon) == []


async def test_filtered_pages_follow_one_another_without_repeating_a_row(
    store: PostgresAuditRepository, log: PostgresAuditLogRepository
) -> None:
    """The next page of a filtered list is the same filters below the last id shown."""
    wanted = []
    for n in range(7):
        row_id = await _record(store, details={"host": f"runner-{'a' if n % 2 else 'b'}", "n": n})
        if n % 2:
            wanted.append(row_id)

    seen: list[int] = []
    before = None
    while True:
        page = await log.list_admin_actions(limit=2, target_text="runner-a", before_id=before)
        seen += [row["id"] for row in page]
        if len(page) < 2:
            break
        before = page[-1]["id"]

    assert seen == sorted(wanted, reverse=True)
