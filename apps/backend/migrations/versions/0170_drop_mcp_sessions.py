"""Drop the table of upstream MCP sessions and a goal counter, which nothing reads.

- ``agent_mcp_transport_sessions``, one row per upstream MCP session a listener
  held. Nothing read the rows, and nothing writes them any more.
- ``agent_threads.goal_repairs_used``, the retries a goal's report had used.
  Nothing increments or reads it. ``ck_agent_threads_goal_shape`` named it, so
  the constraint is made again without it.

The rows of the table and the values of the column are deleted for good.

A control plane from before both stopped being used still reads and writes
them, so it cannot serve on this revision: apply it with the writers stopped.
``docs/developer/upgrade-notes.md`` says which one that is.

Conversations are written all the time, so the revision waits at most
``lock_timeout`` (five seconds) for each lock and otherwise fails with nothing
changed; apply it again. Making the constraint again reads every conversation
once while holding the table's lock.

The downgrade puts both back, empty.

Revision ID: 0170_drop_mcp_sessions
Revises: 0169_erase_sandbox_events
"""

from __future__ import annotations

from alembic import op

revision = "0170_drop_mcp_sessions"
down_revision = "0169_erase_sandbox_events"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"

_GOAL_SHAPE = """
    ((goal_objective IS NULL) = (goal_id IS NULL))
    AND ((goal_max_rounds IS NULL) OR ((goal_objective IS NOT NULL) AND (goal_max_rounds >= 1)))
    AND ((goal_pause_reason IS NOT NULL) OR (goal_pause_detail IS NULL))
"""


def upgrade() -> None:
    """Drop the table and the column."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("DROP TABLE agent_mcp_transport_sessions")
    op.execute(
        f"""
        ALTER TABLE agent_threads
            DROP CONSTRAINT ck_agent_threads_goal_shape,
            DROP COLUMN goal_repairs_used,
            ADD CONSTRAINT ck_agent_threads_goal_shape CHECK ({_GOAL_SHAPE})
        """
    )


def downgrade() -> None:
    """Put the table and the column back, empty."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        f"""
        ALTER TABLE agent_threads
            ADD COLUMN goal_repairs_used INTEGER DEFAULT 0 NOT NULL,
            DROP CONSTRAINT ck_agent_threads_goal_shape,
            ADD CONSTRAINT ck_agent_threads_goal_shape
                CHECK ({_GOAL_SHAPE} AND (goal_repairs_used >= 0))
        """
    )
    op.execute(
        """
        CREATE TABLE agent_mcp_transport_sessions (
            handle TEXT NOT NULL,
            connection_id BIGINT NOT NULL,
            member TEXT NOT NULL,
            job_id TEXT,
            attempt_id BIGINT,
            owner_lease_generation BIGINT DEFAULT 0 NOT NULL,
            protocol_version TEXT NOT NULL,
            upstream_session_id TEXT,
            config_revision BIGINT NOT NULL,
            authorization_epoch BIGINT NOT NULL,
            created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
            last_used_at TIMESTAMPTZ DEFAULT now() NOT NULL,
            CONSTRAINT agent_mcp_transport_sessions_pkey PRIMARY KEY (handle),
            CONSTRAINT agent_mcp_transport_sessions_connection_id_fkey
                FOREIGN KEY (connection_id) REFERENCES agent_mcp_connections(id) ON DELETE CASCADE
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_agent_mcp_transport_sessions_member "
        "ON agent_mcp_transport_sessions (connection_id, member)"
    )
