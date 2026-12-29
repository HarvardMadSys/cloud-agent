"""The announcements finished before their counts were stored are counted once, by the revision."""

from __future__ import annotations

import asyncpg
import pytest
from tests.support.db import db_config
from tests.support.migrations import apply_migrations, downgrade_to

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BEFORE = "0198_drop_unused_tables"
_REVISION = "0199_announcement_request_key"


@pytest.fixture
async def conn(storage):
    connection = await asyncpg.connect(**db_config())
    yield connection
    await connection.close()
    apply_migrations(db_config())


async def _message(conn, name: str, status: str, outcomes: list[str]) -> None:
    await conn.execute(
        """INSERT INTO agent_local_broadcasts
               (id, subject, body_html, body_text, target_statuses, target_admissions, status,
                recipient_count, created_by)
           VALUES ($1, 's', 'h', 't', '{active}', '{approved}', $2, $3, 'admin-token')""",
        name,
        status,
        len(outcomes),
    )
    for at, outcome in enumerate(outcomes):
        account = f"{at:026d}"
        await conn.execute(
            "INSERT INTO agent_local_accounts (id) VALUES ($1) ON CONFLICT DO NOTHING", account
        )
        await conn.execute(
            """INSERT INTO agent_local_broadcast_recipients (broadcast_id, account_id, email, status)
               VALUES ($1, $2, 'someone@example.edu', $3)""",
            name,
            account,
            outcome,
        )


async def test_only_finished_messages_are_counted(conn):
    downgrade_to(db_config(), _BEFORE)
    await _message(conn, "sent", "sent", ["sent", "sent", "failed", "skipped"])
    await _message(conn, "nobody-left", "sent", [])
    await _message(conn, "failed", "failed", ["failed"])
    await _message(conn, "sending", "sending", ["sent", "pending"])
    await _message(conn, "scheduled", "scheduled", ["pending"])
    apply_migrations(db_config(), _REVISION)
    rows = await conn.fetch(
        "SELECT id, sent_count, failed_count, skipped_count FROM agent_local_broadcasts"
    )
    assert {row[0]: tuple(row)[1:] for row in rows} == {
        "sent": (2, 1, 1),
        "nobody-left": (0, 0, 0),
        "failed": (0, 1, 0),
        "sending": (None, None, None),
        "scheduled": (None, None, None),
    }
