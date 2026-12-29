"""Add what each attempt that is over adds up to: its tool calls, times and tokens.

One row per attempt, summed from its spans in the transaction that ends the attempt, and again in
any that changes them later. It saves readers of many turns the spans. An attempt without a row is
summed as it is read, so a missing one never changes a figure.

The table starts empty. The conversion of ended attempts makes the rows of those from before it.
``agent_attempt_thread_stats`` is no longer read or written. The control plane this release replaces
still does both, so it stays, and a downgrade finds it as it was.

Creating the table takes a ``SHARE ROW EXCLUSIVE`` lock on ``agent_attempts`` for the reference, for
which the revision waits at most ``lock_timeout`` (five seconds) and otherwise fails with nothing
changed. The downgrade drops it.

Revision ID: 0202_attempt_totals
Revises: 0201_settings_revision_start
"""

from __future__ import annotations

from alembic import op

revision = "0202_attempt_totals"
down_revision = "0201_settings_revision_start"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"

_TOTALS_SQL = """
    CREATE TABLE agent_attempt_totals (
        attempt_id BIGINT NOT NULL,
        tool_calls INTEGER NOT NULL,
        failed_tool_calls INTEGER NOT NULL,
        untimed_tool_calls INTEGER NOT NULL,
        tools_ms BIGINT NOT NULL,
        tools_exact BOOLEAN NOT NULL,
        recorded_ms BIGINT NOT NULL,
        first_output_at TIMESTAMPTZ,
        prompt_tokens BIGINT,
        input_tokens BIGINT,
        output_tokens BIGINT,
        cache_read_tokens BIGINT,
        cache_write_tokens BIGINT,
        reasoning_tokens BIGINT,
        CONSTRAINT agent_attempt_totals_pkey PRIMARY KEY (attempt_id),
        CONSTRAINT agent_attempt_totals_attempt_id_fkey
            FOREIGN KEY (attempt_id) REFERENCES agent_attempts(id) ON DELETE CASCADE
    )
"""


def upgrade() -> None:
    """Create the table, empty."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(_TOTALS_SQL)


def downgrade() -> None:
    """Drop it."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("DROP TABLE IF EXISTS agent_attempt_totals")
