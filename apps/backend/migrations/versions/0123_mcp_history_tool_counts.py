"""Index MCP history pages and the admin runs list's tool-call counts.

Revision ID: 0123_mcp_history_tool_counts
Revises: 0122_drop_goal_report_routing

An MCP history page names a job or a conversation and reads newest first by
``id``. Nothing indexed either column, so every page scanned the whole
invocation table, and the session panel reads a job's page again on each MCP
change. ``(job_id, id)`` and ``(thread_id, id)`` let a page seek to its rows
and stop. The partial ``idx_agent_mcp_invocations_open`` stays: it holds only
open calls, for the approval, expiry and revocation lookups. A row is written
only for a call held for its owner's approval, so the two indexes add little
to writes.

The admin runs list counts each turn's ``tool_use`` events. No existing index
holds ``event_type``, so the count read every event of the turn, tens of
thousands in a long one, whether through ``(job_id, id)`` or through the
turn's attempts and ``(attempt_id, seq)``. The partial index holds only
``tool_use`` events: only their inserts write to it, and the count reads the
index alone once a vacuum has marked the heap pages visible.

Online builds do not block inserts. Retrying an interrupted build drops the
invalid index first. Offline conversion runs inside a transaction and uses a
plain build. No row changes.
"""

from alembic import context, op

revision = "0123_mcp_history_tool_counts"
down_revision = "0122_drop_goal_report_routing"
branch_labels = None
depends_on = None

_INDEXES = {
    "idx_agent_mcp_invocations_job_page": "ON agent_mcp_invocations (job_id, id)",
    "idx_agent_mcp_invocations_thread_page": "ON agent_mcp_invocations (thread_id, id)",
    "idx_agent_job_events_tool_use": "ON agent_job_events (job_id) WHERE event_type = 'tool_use'",
}


def upgrade() -> None:
    """Build the history and tool-count access paths without blocking writers."""
    if context.is_offline_mode():
        for name, definition in _INDEXES.items():
            op.execute(f"DROP INDEX IF EXISTS {name}")
            op.execute(f"CREATE INDEX {name} {definition}")
        return
    with op.get_context().autocommit_block():
        for name, definition in _INDEXES.items():
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
            op.execute(f"CREATE INDEX CONCURRENTLY {name} {definition}")


def downgrade() -> None:
    """Remove the read optimizations without changing any row."""
    if context.is_offline_mode():
        for name in _INDEXES:
            op.execute(f"DROP INDEX {name}")
        return
    with op.get_context().autocommit_block():
        for name in _INDEXES:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
