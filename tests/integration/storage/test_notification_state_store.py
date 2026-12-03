"""PostgreSQL incremental browser notification state."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from tests.integration.storage.test_agent_job_store import _create_job
from tests.integration.storage.test_conversation_queries_store import (
    _OWNER as _HEAVY_OWNER,
    _seed_one_heavy_owner,
)
from tests.support.plans import PLANNED_EVERY_RUN, read_on_one_connection

from cloud_agent.schemas.notification_state import (
    NotificationStateCursor,
    decode_notification_cursor,
)
from cloud_agent.storage import notification_state as notification_state_storage
from cloud_agent.storage.repositories import (
    notification_maintenance as notification_maintenance_storage,
)

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


# Incremental browser notification state


async def _finish_for_notification(pool, job: dict) -> int:
    """Create the terminal attempt projection the notification feed returns."""
    async with pool.acquire() as conn, conn.transaction():
        attempt_id = await conn.fetchval(
            """
            INSERT INTO agent_attempts (
                job_id,thread_id,attempt_no,lease_owner,lease_generation,
                lease_expires_at,status,finished_at
            ) VALUES ($1,$2,1,'notification-test',1,NOW(),'finished',clock_timestamp())
            RETURNING id
            """,
            job["id"],
            job["thread_id"],
        )
        await conn.execute(
            """
            UPDATE agent_jobs
            SET state='failed',current_attempt_id=$2,updated_at=clock_timestamp()
            WHERE id=$1
            """,
            job["id"],
            attempt_id,
        )
    return attempt_id


async def test_notification_state_ignores_lifetime_history_but_bootstraps_recent_work(
    job_pool, job_store: Storage
):
    """A thousand archived chats do not enter the active/recent bootstrap."""
    async with job_pool.acquire() as conn, conn.transaction():
        await conn.execute(
            """
            INSERT INTO agent_threads (
                id,user_id,repo,title,execution_profile,archived_at,created_at,updated_at
            )
            SELECT 'athr_notification_history_' || n,'user-1','owner/history',
                   'Old task ' || n,'trusted-v1',NOW()-interval '25 hours',
                   NOW()-interval '25 hours',NOW()-interval '25 hours'
            FROM generate_series(1,1001) AS n
            """
        )
        await conn.execute(
            """
            INSERT INTO agent_jobs (
                id,thread_id,user_id,turn_no,task_prompt,runtime,model,state,created_at,updated_at
            )
            SELECT 'ajob_notification_history_' || n,
                   'athr_notification_history_' || n,'user-1',1,
                   'old task','claude-code','glm-5.1','cancelled',
                   NOW()-interval '25 hours',NOW()-interval '25 hours'
            FROM generate_series(1,1001) AS n
            """
        )
        await conn.execute(
            """
            UPDATE agent_notification_changes
            SET changed_at=NOW()-interval '25 hours'
            WHERE entity_id LIKE 'a%_notification_history_%'
            """
        )

    recent = await _create_job(job_store, task_prompt="recent terminal")
    recent_attempt = await _finish_for_notification(job_pool, recent)
    unclaimed = await _create_job(job_store, task_prompt="recent unclaimed cancellation")
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET state='cancelled',updated_at=clock_timestamp() WHERE id=$1",
            unclaimed["id"],
        )
    active = [await _create_job(job_store, task_prompt=f"active {index}") for index in range(3)]
    await _create_job(job_store, user_id="user-2", task_prompt="foreign active")

    first = await job_store.conversation_queries.notification_state(user_id="user-1", limit=200)
    assert first["mode"] == "snapshot"
    assert first["next_cursor"] is None
    assert first["change_cursor"]
    assert {row["id"] for row in first["jobs"]} == {
        recent["id"],
        unclaimed["id"],
        *(job["id"] for job in active),
    }
    terminal = next(row for row in first["jobs"] if row["id"] == recent["id"])
    assert terminal["state"] == "failed"
    assert terminal["current_attempt_id"] == recent_attempt
    assert terminal["finished_at"] is not None
    cancellation = next(row for row in first["jobs"] if row["id"] == unclaimed["id"])
    assert cancellation["state"] == "cancelled"
    assert cancellation["current_attempt_id"] is None
    assert cancellation["finished_at"] is None

    unchanged = await job_store.conversation_queries.notification_state(
        user_id="user-1", cursor=first["change_cursor"], limit=200
    )
    assert unchanged["jobs"] == []
    assert unchanged["threads"] == []
    assert unchanged["deleted_job_ids"] == []
    assert unchanged["deleted_thread_ids"] == []
    assert unchanged["next_cursor"] is None
    assert unchanged["change_cursor"]


async def test_notification_bootstrap_pages_100k_recent_terminals_with_bounded_index_reads(
    job_pool, job_store: Storage, monkeypatch
):
    """Every bootstrap page touches one index-sized slice, not the 24-hour population."""
    count = 100_000
    async with job_pool.acquire() as conn, conn.transaction():
        # These are synthetic scale rows, not a trigger test. Avoid 200,000
        # irrelevant NOTIFY calls and write the exact derived markers directly.
        await conn.execute("SET LOCAL session_replication_role = 'replica'")
        await conn.execute(
            """
            INSERT INTO agent_threads (id,user_id,repo,title,execution_profile)
            SELECT 'athr_notification_scale_' || lpad(n::text,6,'0'),
                   'notification-scale','owner/scale','Scale ' || n,'trusted-v1'
            FROM generate_series(1,$1) AS n
            """,
            count,
        )
        await conn.execute(
            """
            INSERT INTO agent_jobs (
                id,thread_id,user_id,turn_no,task_prompt,runtime,model,state
            )
            SELECT 'ajob_notification_scale_' || lpad(n::text,6,'0'),
                   'athr_notification_scale_' || lpad(n::text,6,'0'),
                   'notification-scale',1,'scale','claude-code','glm-5.1','cancelled'
            FROM generate_series(1,$1) AS n
            """,
            count,
        )
        await conn.execute("SET LOCAL session_replication_role = 'origin'")
        await conn.execute(
            """
            INSERT INTO agent_notification_changes (
                kind,entity_id,user_id,change_xid,changed_at,terminal
            )
            SELECT 'job','ajob_notification_scale_' || lpad(n::text,6,'0'),
                   'notification-scale',pg_current_xact_id(),
                   NOW() - n * interval '1 microsecond',TRUE
            FROM generate_series(1,$1) AS n
            """,
            count,
        )
    async with job_pool.acquire() as conn:
        await conn.execute("ANALYZE agent_jobs")
        await conn.execute("ANALYZE agent_notification_changes")

    scans: list[int] = []
    original = notification_state_storage._recent_candidates

    async def counted(*args, **kwargs):
        scans.append(kwargs["scan_limit"])
        return await original(*args, **kwargs)

    monkeypatch.setattr(notification_state_storage, "_recent_candidates", counted)
    first = await job_store.conversation_queries.notification_state(
        user_id="notification-scale", limit=200
    )
    assert len(first["jobs"]) == 200
    assert first["next_cursor"] and first["change_cursor"] is None
    cursor = decode_notification_cursor(
        first["next_cursor"], user_id="notification-scale", limit=200
    )
    assert cursor is not None
    assert cursor.bootstrap_phase == "recent"
    assert cursor.after_changed_at is not None

    second = await job_store.conversation_queries.notification_state(
        user_id="notification-scale", cursor=first["next_cursor"], limit=200
    )
    assert len(second["jobs"]) == 200
    assert {row["id"] for row in first["jobs"]}.isdisjoint(row["id"] for row in second["jobs"])
    assert scans == [201, 201]

    async with job_pool.acquire() as conn:
        raw_plan = await conn.fetchval(
            "EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) "
            + notification_state_storage._RECENT_CANDIDATES_SQL,
            "notification-scale",
            cursor.bootstrap_at,
            None,
            None,
            201,
        )
    plan = json.loads(raw_plan)[0]["Plan"]

    def nodes(node):
        yield node
        for child in node.get("Plans", []):
            yield from nodes(child)

    marker_nodes = [
        node for node in nodes(plan) if node.get("Relation Name") == "agent_notification_changes"
    ]
    assert any(
        node.get("Index Name") == "idx_agent_notification_changes_owner_recent"
        for node in marker_nodes
    )
    examined = sum(
        (node.get("Actual Rows", 0) + node.get("Rows Removed by Filter", 0))
        * node.get("Actual Loops", 1)
        for node in marker_nodes
    )
    assert examined <= 201, f"examined {examined} markers for a 200-row page"


async def test_notification_delta_continuation_reads_one_keyset_page(job_pool):
    """A continuation seeks past history instead of rebuilding the whole interval."""
    count = 100_000
    owner = "notification-delta-scale"
    async with job_pool.acquire() as conn:
        base = await conn.fetchval("SELECT pg_current_snapshot()::text")
        await conn.execute(
            """
            INSERT INTO agent_notification_changes (
                kind,entity_id,user_id,change_xid,changed_at,terminal
            )
            SELECT 'job','job_notification_delta_scale_' || lpad(n::text,6,'0'),
                   $1,pg_current_xact_id(),clock_timestamp(),FALSE
            FROM generate_series(1,$2) AS n
            """,
            owner,
            count,
        )
        after_xid = int(
            await conn.fetchval(
                """
                SELECT change_xid::text FROM agent_notification_changes
                WHERE user_id=$1 LIMIT 1
                """,
                owner,
            )
        )
        target = await conn.fetchval("SELECT pg_current_snapshot()::text")
        await conn.execute("ANALYZE agent_notification_changes")

        cursor = NotificationStateCursor(
            scope="plan",
            database_snapshot=base,
            target_snapshot=target,
            after_kind="job",
            after_xid=after_xid,
            after_id="job_notification_delta_scale_050000",
        )
        statement = notification_state_storage._change_page_statement(cursor)
        raw_plan = await conn.fetchval(
            "EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) " + statement,
            owner,
            base,
            target,
            201,
            str(after_xid),
            cursor.after_id,
        )

    plan = json.loads(raw_plan)[0]["Plan"]

    def nodes(node):
        yield node
        for child in node.get("Plans", []):
            yield from nodes(child)

    marker_nodes = [
        node for node in nodes(plan) if node.get("Relation Name") == "agent_notification_changes"
    ]
    assert any(
        node.get("Index Name") == "idx_agent_notification_changes_owner_kind_xid"
        for node in marker_nodes
    )
    examined = sum(
        (node.get("Actual Rows", 0) + node.get("Rows Removed by Filter", 0))
        * node.get("Actual Loops", 1)
        for node in marker_nodes
    )
    assert examined <= 201, f"examined {examined} markers for a 200-row continuation"


async def test_notification_delayed_xid_continuation_reads_one_keyset_page(job_pool):
    """A base-snapshot XID seeks directly to its continuation boundary."""
    count = 100_000
    owner = "notification-delta-xip-scale"
    writer = await job_pool.acquire()
    transaction = writer.transaction()
    await transaction.start()
    committed = False
    try:
        await writer.execute(
            """
            INSERT INTO agent_notification_changes (
                kind,entity_id,user_id,change_xid,changed_at,terminal
            )
            SELECT 'job','job_notification_delta_xip_' || lpad(n::text,6,'0'),
                   $1,pg_current_xact_id(),clock_timestamp(),FALSE
            FROM generate_series(1,$2) AS n
            """,
            owner,
            count,
        )
        after_xid = int(
            await writer.fetchval(
                """
                SELECT change_xid::text FROM agent_notification_changes
                WHERE user_id=$1 LIMIT 1
                """,
                owner,
            )
        )
        async with job_pool.acquire() as observer:
            # Put the delayed writer below xmax so the snapshot records it in xip.
            await observer.fetchval("SELECT pg_current_xact_id()")
            base = await observer.fetchval("SELECT pg_current_snapshot()::text")
        assert str(after_xid) in base.split(":", 2)[2].split(",")
        await transaction.commit()
        committed = True
    finally:
        if not committed:
            await transaction.rollback()
        await job_pool.release(writer)

    async with job_pool.acquire() as conn:
        target = await conn.fetchval("SELECT pg_current_snapshot()::text")
        await conn.execute("ANALYZE agent_notification_changes")
        cursor = NotificationStateCursor(
            scope="plan",
            database_snapshot=base,
            target_snapshot=target,
            after_kind="job",
            after_xid=after_xid,
            after_id="job_notification_delta_xip_050000",
        )
        raw_plan = await conn.fetchval(
            "EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) "
            + notification_state_storage._change_page_statement(cursor),
            owner,
            base,
            target,
            201,
            str(after_xid),
            cursor.after_id,
        )

    plan = json.loads(raw_plan)[0]["Plan"]

    def nodes(node):
        yield node
        for child in node.get("Plans", []):
            yield from nodes(child)

    marker_nodes = [
        node for node in nodes(plan) if node.get("Relation Name") == "agent_notification_changes"
    ]
    assert any(
        node.get("Index Name") == "idx_agent_notification_changes_owner_kind_xid"
        for node in marker_nodes
    )
    examined = sum(
        (node.get("Actual Rows", 0) + node.get("Rows Removed by Filter", 0))
        * node.get("Actual Loops", 1)
        for node in marker_nodes
    )
    assert examined <= 201, f"examined {examined} markers for a delayed-XID continuation"


async def test_notification_delayed_xids_share_one_global_page(job_pool):
    """Many base-snapshot XIDs stop after one globally bounded marker page."""
    owner = "notification-delta-many-xips"
    rows_per_xid = 500
    xids: list[int] = []
    async with job_pool.acquire() as conn:
        for batch in range(10):
            xid = await conn.fetchval(
                """
                WITH inserted AS (
                    INSERT INTO agent_notification_changes (
                        kind,entity_id,user_id,change_xid,changed_at,terminal
                    )
                    SELECT 'job',
                           'job_notification_delta_xips_' || lpad($2::text,2,'0')
                               || '_' || lpad(n::text,6,'0'),
                           $1,pg_current_xact_id(),clock_timestamp(),FALSE
                    FROM generate_series(1,$3) AS n
                    RETURNING change_xid
                )
                SELECT change_xid::text FROM inserted LIMIT 1
                """,
                owner,
                str(batch),
                rows_per_xid,
            )
            xids.append(int(xid))
        base = f"{xids[0]}:{xids[-1] + 1}:{','.join(map(str, xids))}"
        target = await conn.fetchval("SELECT pg_current_snapshot()::text")
        await conn.execute("ANALYZE agent_notification_changes")
        cursor = NotificationStateCursor(
            scope="plan",
            database_snapshot=base,
            target_snapshot=target,
            after_kind="job",
            after_xid=xids[0],
            after_id=f"job_notification_delta_xips_00_{rows_per_xid:06d}",
        )
        raw_plan = await conn.fetchval(
            "EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) "
            + notification_state_storage._change_page_statement(cursor),
            owner,
            base,
            target,
            201,
            str(cursor.after_xid),
            cursor.after_id,
        )

    plan = json.loads(raw_plan)[0]["Plan"]

    def nodes(node):
        yield node
        for child in node.get("Plans", []):
            yield from nodes(child)

    marker_nodes = [
        node for node in nodes(plan) if node.get("Relation Name") == "agent_notification_changes"
    ]
    assert any(
        node.get("Index Name") == "idx_agent_notification_changes_owner_kind_xid"
        for node in marker_nodes
    )
    examined = sum(
        (node.get("Actual Rows", 0) + node.get("Rows Removed by Filter", 0))
        * node.get("Actual Loops", 1)
        for node in marker_nodes
    )
    assert examined <= 202, f"examined {examined} markers across delayed XIDs"


async def test_notification_state_recovers_delayed_commit_once_and_reports_deletion(
    job_pool, job_store: Storage
):
    """A transaction in the bootstrap snapshot survives a stream gap exactly once."""
    job = await _create_job(job_store)
    writer = await job_pool.acquire()
    transaction = writer.transaction()
    await transaction.start()
    try:
        await writer.execute(
            """
            UPDATE agent_jobs
            SET state='cancelled',updated_at=clock_timestamp()
            WHERE id=$1
            """,
            job["id"],
        )
        first = await job_store.conversation_queries.notification_state(user_id="user-1", limit=200)
        assert [(row["id"], row["state"]) for row in first["jobs"]] == [(job["id"], "queued")]
        await transaction.commit()
    except BaseException:
        await transaction.rollback()
        raise
    finally:
        await job_pool.release(writer)

    terminal = await job_store.conversation_queries.notification_state(
        user_id="user-1", cursor=first["change_cursor"], limit=200
    )
    assert [(row["id"], row["state"]) for row in terminal["jobs"]] == [(job["id"], "cancelled")]
    after_terminal = await job_store.conversation_queries.notification_state(
        user_id="user-1", cursor=terminal["change_cursor"], limit=200
    )
    assert after_terminal["jobs"] == []

    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_threads SET deleted_at=clock_timestamp() WHERE id=$1",
            job["thread_id"],
        )
    deleted = await job_store.conversation_queries.notification_state(
        user_id="user-1", cursor=after_terminal["change_cursor"], limit=200
    )
    assert deleted["deleted_thread_ids"] == [job["thread_id"]]
    assert deleted["jobs"] == []

    await _create_job(job_store, user_id="user-2")
    isolated = await job_store.conversation_queries.notification_state(
        user_id="user-1", cursor=deleted["change_cursor"], limit=200
    )
    assert isolated["jobs"] == []
    assert isolated["threads"] == []


async def test_terminal_job_carries_title_revision_before_the_thread_delta_page(
    job_pool, job_store: Storage
):
    """A terminal notice has the fresh title even when its thread marker is page two."""
    job = await _create_job(job_store)
    initial = await job_store.conversation_queries.notification_state(user_id="user-1", limit=1)
    while initial["next_cursor"]:
        initial = await job_store.conversation_queries.notification_state(
            user_id="user-1", cursor=initial["next_cursor"], limit=1
        )
    assert initial["change_cursor"]

    async with job_pool.acquire() as conn:
        thread_revision = await conn.fetchval(
            """
            UPDATE agent_threads SET title='Fresh title' WHERE id=$1
            RETURNING revision
            """,
            job["thread_id"],
        )
    await _finish_for_notification(job_pool, job)

    first = await job_store.conversation_queries.notification_state(
        user_id="user-1", cursor=initial["change_cursor"], limit=1
    )
    assert [
        (row["id"], row["title"], row["thread_revision"], row["state"]) for row in first["jobs"]
    ] == [(job["id"], "Fresh title", thread_revision, "failed")]
    assert first["threads"] == []
    assert first["next_cursor"] and first["change_cursor"] is None

    second = await job_store.conversation_queries.notification_state(
        user_id="user-1", cursor=first["next_cursor"], limit=1
    )
    assert second["jobs"] == []
    assert [(row["id"], row["title"], row["revision"]) for row in second["threads"]] == [
        (job["thread_id"], "Fresh title", thread_revision)
    ]
    assert second["next_cursor"] is None
    assert second["change_cursor"]


async def test_notification_markers_skip_churn_and_expire_explicitly(job_pool, job_store: Storage):
    """Prune generations expire only pre-prune cursors across older XIDs."""
    job = await _create_job(job_store)
    initial = await job_store.conversation_queries.notification_state(user_id="user-1", limit=200)

    older = await job_pool.acquire()
    transaction = older.transaction()
    await transaction.start()
    committed = False
    try:
        older_xid = int(await older.fetchval("SELECT pg_current_xact_id()::text"))
        async with job_pool.acquire() as conn:
            before_thread = await conn.fetchrow(
                """
                SELECT change_xid::text,changed_at
                FROM agent_notification_changes WHERE kind='thread' AND entity_id=$1
                """,
                job["thread_id"],
            )
            before_job = await conn.fetchrow(
                """
                SELECT change_xid::text,changed_at
                FROM agent_notification_changes WHERE kind='job' AND entity_id=$1
                """,
                job["id"],
            )
            await conn.execute(
                "UPDATE agent_threads SET updated_at=clock_timestamp() WHERE id=$1",
                job["thread_id"],
            )
            await conn.execute(
                "UPDATE agent_jobs SET published_pr_url='https://example.test/pr/1' WHERE id=$1",
                job["id"],
            )
            assert (
                await conn.fetchrow(
                    """
                    SELECT change_xid::text,changed_at
                    FROM agent_notification_changes WHERE kind='thread' AND entity_id=$1
                    """,
                    job["thread_id"],
                )
                == before_thread
            )
            assert (
                await conn.fetchrow(
                    """
                    SELECT change_xid::text,changed_at
                    FROM agent_notification_changes WHERE kind='job' AND entity_id=$1
                    """,
                    job["id"],
                )
                == before_job
            )

            await conn.execute(
                "UPDATE agent_threads SET title='A durable title' WHERE id=$1",
                job["thread_id"],
            )
            durable_thread = await conn.fetchrow(
                """
                SELECT change_xid::text,changed_at
                FROM agent_notification_changes WHERE kind='thread' AND entity_id=$1
                """,
                job["thread_id"],
            )
            assert durable_thread != before_thread
            await conn.execute(
                """
                UPDATE agent_notification_changes
                SET changed_at=NOW()-interval '25 hours'
                WHERE user_id='user-1'
                """
            )
        durable_xid = int(durable_thread["change_xid"])
        assert older_xid < durable_xid

        assert await job_store.notification_maintenance.prune_notification_changes() > 0
        expired = await job_store.conversation_queries.notification_state(
            user_id="user-1", cursor=initial["change_cursor"], limit=200
        )
        assert expired["reset_required"] is True
        assert expired["change_cursor"] is None

        async with job_pool.acquire() as conn:
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM agent_notification_changes WHERE user_id='user-1'"
                )
                == 0
            )
            floor = int(
                await conn.fetchval(
                    """
                    SELECT floor_xid::text
                    FROM agent_notification_change_floors WHERE user_id='user-1'
                    """
                )
            )
        assert durable_xid < floor

        current = await job_store.conversation_queries.notification_state(
            user_id="user-1", limit=200
        )
        assert [(row["id"], row["title"]) for row in current["jobs"]] == [
            (job["id"], "A durable title")
        ]
        assert current["change_cursor"]
        steady = await job_store.conversation_queries.notification_state(
            user_id="user-1", cursor=current["change_cursor"], limit=200
        )
        assert steady["reset_required"] is False
        assert steady["jobs"] == []
        assert steady["threads"] == []
        assert steady["change_cursor"]

        await older.execute(
            "UPDATE agent_threads SET title='Late lower-XID title' WHERE id=$1",
            job["thread_id"],
        )
        late_xid = int(
            await older.fetchval(
                """
                SELECT change_xid::text FROM agent_notification_changes
                WHERE kind='thread' AND entity_id=$1
                """,
                job["thread_id"],
            )
        )
        assert late_xid == older_xid
        await transaction.commit()
        committed = True
    except BaseException:
        if not committed:
            await transaction.rollback()
        raise
    finally:
        await job_pool.release(older)

    delta = await job_store.conversation_queries.notification_state(
        user_id="user-1", cursor=steady["change_cursor"], limit=200
    )
    assert delta["reset_required"] is False
    assert [(row["id"], row["title"]) for row in delta["threads"]] == [
        (job["thread_id"], "Late lower-XID title")
    ]
    assert delta["change_cursor"]
    final = await job_store.conversation_queries.notification_state(
        user_id="user-1", cursor=delta["change_cursor"], limit=200
    )
    assert final["reset_required"] is False
    assert final["jobs"] == []
    assert final["threads"] == []


async def test_notification_prune_floor_tracks_last_committer(job_pool, job_store: Storage):
    """A later commit with an older XID replaces the visible prune generation."""
    job = await _create_job(job_store)
    initial = await job_store.conversation_queries.notification_state(user_id="user-1", limit=200)

    older = await job_pool.acquire()
    transaction = older.transaction()
    await transaction.start()
    committed = False
    try:
        older_xid = int(await older.fetchval("SELECT pg_current_xact_id()::text"))
        async with job_pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE agent_notification_changes
                SET changed_at=NOW()-interval '25 hours'
                WHERE user_id='user-1'
                """
            )

        assert await job_store.notification_maintenance.prune_notification_changes() > 0
        expired = await job_store.conversation_queries.notification_state(
            user_id="user-1", cursor=initial["change_cursor"], limit=200
        )
        assert expired["reset_required"] is True
        async with job_pool.acquire() as conn:
            newer_floor = int(
                await conn.fetchval(
                    """
                    SELECT floor_xid::text
                    FROM agent_notification_change_floors WHERE user_id='user-1'
                    """
                )
            )
        assert older_xid < newer_floor

        current = await job_store.conversation_queries.notification_state(
            user_id="user-1", limit=200
        )
        assert current["change_cursor"]
        await older.execute(
            "UPDATE agent_threads SET title='Committed after the newer prune' WHERE id=$1",
            job["thread_id"],
        )
        await older.execute(
            """
            UPDATE agent_notification_changes
            SET changed_at=NOW()-interval '25 hours'
            WHERE kind='thread' AND entity_id=$1
            """,
            job["thread_id"],
        )
        assert (
            await notification_maintenance_storage._prune_notification_changes(older, limit=500) > 0
        )
        assert (
            int(
                await older.fetchval(
                    """
                SELECT floor_xid::text
                FROM agent_notification_change_floors WHERE user_id='user-1'
                """
                )
            )
            == older_xid
        )
        await transaction.commit()
        committed = True
    except BaseException:
        if not committed:
            await transaction.rollback()
        raise
    finally:
        await job_pool.release(older)

    reset = await job_store.conversation_queries.notification_state(
        user_id="user-1", cursor=current["change_cursor"], limit=200
    )
    assert reset["reset_required"] is True
    rebuilt = await job_store.conversation_queries.notification_state(user_id="user-1", limit=200)
    assert [(row["id"], row["title"]) for row in rebuilt["jobs"]] == [
        (job["id"], "Committed after the newer prune")
    ]


async def test_notification_delta_pages_recover_an_older_xid_behind_the_page(
    job_pool, job_store: Storage
):
    """The target snapshot catches a late lower-XID overwrite exactly once."""
    async with job_pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_threads (id,user_id,repo,title,execution_profile)
            VALUES
                ('athr_notification_page_a','user-1','owner/repo','original-a','trusted-v1'),
                ('athr_notification_page_b','user-1','owner/repo','original-b','trusted-v1')
            """
        )
    initial = await job_store.conversation_queries.notification_state(user_id="user-1", limit=1)
    assert initial["jobs"] == []
    assert initial["change_cursor"]

    older = await job_pool.acquire()
    transaction = older.transaction()
    await transaction.start()
    committed = False
    try:
        older_xid = int(await older.fetchval("SELECT pg_current_xact_id()::text"))
        async with job_pool.acquire() as newer:
            await newer.execute(
                "UPDATE agent_threads SET title='visible-a' WHERE id='athr_notification_page_a'"
            )
            await newer.execute(
                "UPDATE agent_threads SET title='visible-b' WHERE id='athr_notification_page_b'"
            )
            newer_xid = int(
                await newer.fetchval(
                    """
                    SELECT change_xid::text FROM agent_notification_changes
                    WHERE kind='thread' AND entity_id='athr_notification_page_b'
                    """
                )
            )
        assert older_xid < newer_xid

        first = await job_store.conversation_queries.notification_state(
            user_id="user-1", cursor=initial["change_cursor"], limit=1
        )
        assert [(row["id"], row["title"]) for row in first["threads"]] == [
            ("athr_notification_page_a", "visible-a")
        ]
        assert first["next_cursor"] and first["change_cursor"] is None

        await older.execute(
            "UPDATE agent_threads SET title='late-a' WHERE id='athr_notification_page_a'"
        )
        await transaction.commit()
        committed = True
    except BaseException:
        if not committed:
            await transaction.rollback()
        raise
    finally:
        await job_pool.release(older)

    second = await job_store.conversation_queries.notification_state(
        user_id="user-1", cursor=first["next_cursor"], limit=1
    )
    assert [(row["id"], row["title"]) for row in second["threads"]] == [
        ("athr_notification_page_b", "visible-b")
    ]
    assert second["next_cursor"] is None
    assert second["change_cursor"]

    behind = await job_store.conversation_queries.notification_state(
        user_id="user-1", cursor=second["change_cursor"], limit=1
    )
    assert [(row["id"], row["title"]) for row in behind["threads"]] == [
        ("athr_notification_page_a", "late-a")
    ]
    final = await job_store.conversation_queries.notification_state(
        user_id="user-1", cursor=behind["change_cursor"], limit=1
    )
    assert final["jobs"] == []
    assert final["threads"] == []


async def test_notification_delta_pages_defer_post_target_overwrites(job_pool, job_store: Storage):
    """A continuation cannot emit a post-target overwrite and replay it next cycle."""
    async with job_pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_threads (id,user_id,repo,title,execution_profile)
            VALUES
                ('athr_notification_target_a','user-1','owner/repo','original-a','trusted-v1'),
                ('athr_notification_target_b','user-1','owner/repo','original-b','trusted-v1')
            """
        )
    initial = await job_store.conversation_queries.notification_state(user_id="user-1", limit=1)
    assert initial["change_cursor"]

    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_threads SET title='visible-a' WHERE id='athr_notification_target_a'"
        )
        await conn.execute(
            "UPDATE agent_threads SET title='visible-b' WHERE id='athr_notification_target_b'"
        )

    first = await job_store.conversation_queries.notification_state(
        user_id="user-1", cursor=initial["change_cursor"], limit=1
    )
    assert [(row["id"], row["title"]) for row in first["threads"]] == [
        ("athr_notification_target_a", "visible-a")
    ]
    assert first["next_cursor"] and first["change_cursor"] is None

    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_threads SET title='after-target-b' WHERE id='athr_notification_target_b'"
        )

    completed = await job_store.conversation_queries.notification_state(
        user_id="user-1", cursor=first["next_cursor"], limit=1
    )
    assert completed["threads"] == []
    assert completed["next_cursor"] is None
    assert completed["change_cursor"]

    after_target = await job_store.conversation_queries.notification_state(
        user_id="user-1", cursor=completed["change_cursor"], limit=1
    )
    assert [(row["id"], row["title"]) for row in after_target["threads"]] == [
        ("athr_notification_target_b", "after-target-b")
    ]
    final = await job_store.conversation_queries.notification_state(
        user_id="user-1", cursor=after_target["change_cursor"], limit=1
    )
    assert final["threads"] == []


async def test_notification_state_never_hydrates_fork_history_jobs(job_pool, job_store: Storage):
    """Copied turns neither write durable markers nor replay through legacy markers."""
    source = await _create_job(job_store, task_prompt="fork source")
    copy_thread_id = "athr_notification_fork_copy"
    copy_job_id = "ajob_notification_fork_copy"
    async with job_pool.acquire() as conn, conn.transaction():
        await conn.execute(
            """
            INSERT INTO agent_threads (id,user_id,repo,title,execution_profile)
            VALUES ($1,$2,$3,$4,$5)
            """,
            copy_thread_id,
            "user-1",
            "owner/repo",
            "Copied history",
            "trusted-v1",
        )
        await conn.execute(
            """
            INSERT INTO agent_jobs (
                id,thread_id,user_id,turn_no,task_prompt,runtime,model,state,
                fork_source_job_id
            ) VALUES ($1,$2,$3,1,$4,$5,$6,$7,$8)
            """,
            copy_job_id,
            copy_thread_id,
            "user-1",
            "copied prompt",
            "claude-code",
            "glm-5.1",
            "cancelled",
            source["id"],
        )
        assert (
            await conn.fetchval(
                """
                SELECT count(*) FROM agent_notification_changes
                WHERE kind=$1 AND entity_id=$2
                """,
                "job",
                copy_job_id,
            )
            == 0
        )

    initial = await job_store.conversation_queries.notification_state(user_id="user-1", limit=200)
    assert copy_job_id not in {row["id"] for row in initial["jobs"]}

    async with job_pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_notification_changes (
                kind,entity_id,user_id,change_xid,changed_at
            ) VALUES ($1,$2,$3,pg_current_xact_id(),clock_timestamp())
            """,
            "job",
            copy_job_id,
            "user-1",
        )
    delta = await job_store.conversation_queries.notification_state(
        user_id="user-1", cursor=initial["change_cursor"], limit=200
    )
    assert copy_job_id not in {row["id"] for row in delta["jobs"]}
    assert delta["deleted_job_ids"] == [copy_job_id]


async def test_notification_state_is_planned_for_its_owner_on_every_read(job_pool):
    """A connection that has served the read five times still plans it for its owner.

    The generic plan hydrated a page by walking all of the owner's
    conversations and reading their turns for each: with 10,000
    conversations, 14 s for five active jobs, so the read ran into its 5 s
    timeout instead of taking a millisecond. Seven bootstraps on one
    connection: every statement is planned for the owner every time, and
    nothing the read sets stays on the connection.
    """
    async with job_pool.acquire() as conn:
        await _seed_one_heavy_owner(conn)
        # Five conversations are working, so each bootstrap hydrates active
        # turns as well as recent ones.
        await conn.execute(
            "UPDATE agent_jobs SET state = 'running' "
            "WHERE user_id = $1 AND turn_no = 5 AND thread_id = ANY($2::text[])",
            _HEAVY_OWNER,
            [f"athr_heavy_{n}" for n in range(1, 6)],
        )
        await conn.execute("ANALYZE agent_jobs, agent_notification_changes")

    answers, plans, setting = await read_on_one_connection(
        lambda reading: notification_state_storage.read_notification_state(
            reading, user_id=_HEAVY_OWNER, cursor_value=None, limit=200
        ),
        "agent_",
    )

    # Candidates, then their rows, for active turns and for recent ones.
    assert plans == [PLANNED_EVERY_RUN] * 4
    assert setting == "auto"
    assert all(answer["jobs"] == answers[0]["jobs"] for answer in answers)
    assert len(answers[0]["jobs"]) == 200
    assert answers[0]["next_cursor"] is not None
