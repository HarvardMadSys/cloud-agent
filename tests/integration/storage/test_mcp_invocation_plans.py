"""How Postgres plans the owner's read of all their MCP calls, against a real database.

Every tab polls the owner's pending calls, every three seconds without a push
channel. A pooled connection that has served that read five times still plans
it for the owner it reads.
"""

from __future__ import annotations

import pytest
from tests.integration.storage.test_conversation_queries_store import (
    _OWNER as _HEAVY_OWNER,
    _seed_one_heavy_owner,
)
from tests.support.db import db as db
from tests.support.plans import PLANNED_EVERY_RUN, read_on_one_connection

from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

#: The heavy owner's calls still waiting on them; their other turns' are done.
_PENDING = ["ajob_heavy_1_5", "ajob_heavy_2_5", "ajob_heavy_3_5"]


async def test_the_owners_pending_calls_are_planned_for_that_owner_on_every_read(db) -> None:
    """The pending inbox is planned for its owner on every read.

    Its generic plan gathered every job the owner had run before reading a
    call: with 50,000 jobs, 150 ms instead of half a millisecond. Seven reads
    on one connection: planned for the owner every time, and nothing the read
    sets stays on the connection.
    """
    async with db.acquire() as conn:
        await _seed_one_heavy_owner(conn)
        await conn.execute(
            """
            INSERT INTO agent_mcp_connections (user_id, label, transport, location, url)
            SELECT DISTINCT user_id, 'Issues', 'streamable-http', 'remote',
                   'https://mcp.example.com/mcp'
            FROM agent_threads
            """
        )
        # One call per turn. Every light owner's latest turn is waiting on
        # theirs, so pending calls are common, as on a busy deployment: the
        # owner's own are then cheaper to find through their jobs, for an
        # owner of average size.
        await conn.execute(
            """
            INSERT INTO agent_mcp_invocations
                (job_id, thread_id, connection_id, capability_name, arguments_digest,
                 status, config_revision, authorization_epoch, capability_revision,
                 policy_revision, expires_at)
            SELECT j.id, j.thread_id, c.id, 'get_issue', 'digest-' || j.id,
                   CASE WHEN j.id = ANY($1::text[]) OR (j.user_id <> $2 AND j.turn_no = 2)
                        THEN 'pending' ELSE 'completed' END,
                   c.config_revision, c.authorization_epoch, c.capability_revision, 1,
                   NOW() + interval '1 hour'
            FROM agent_jobs j JOIN agent_mcp_connections c ON c.user_id = j.user_id
            """,
            _PENDING,
            _HEAVY_OWNER,
        )
        await conn.execute("ANALYZE agent_mcp_connections, agent_mcp_invocations")

    answers, plans, setting = await read_on_one_connection(
        lambda pool: Storage(pool).mcp.list_mcp_invocations(
            user_id=_HEAVY_OWNER, statuses=["pending"], limit=51
        ),
        "agent_mcp_invocations",
    )

    assert plans == [PLANNED_EVERY_RUN]
    assert setting == "auto"
    assert all(answer == answers[0] for answer in answers)
    assert sorted(row["job_id"] for row in answers[0]) == _PENDING
