"""Keep the context size a provider lists for each provided model.

The composer shows owners each provided model's listed prices and context size.
The prices are in ``agent_operator_model_limits`` already; the listing's
``context_length`` was read and dropped. ``context_length`` holds it, in
tokens. It is ``NULL`` for a model whose listing gives none, and for every row
that exists when this revision runs: nothing is guessed for them. Such a row
gets its value the next time an administrator has the listing read, with
**Read models again** or by saving a new key or Base URL. A row may now hold a
context size and no prices.

Adding a column without a default changes only the catalog; validating the new
``CHECK`` reads the table once while holding its ``ACCESS EXCLUSIVE`` lock, so
the revision waits at most ``lock_timeout`` (five seconds) for the lock and
otherwise fails with nothing changed. The table holds one row per provided
model. The control plane this release replaces neither writes nor reads the
column.

The downgrade drops the column, and with it every context size.

Revision ID: 0162_provided_model_context
Revises: 0161_pending_native_memories
"""

from __future__ import annotations

from alembic import op

revision = "0162_provided_model_context"
down_revision = "0161_pending_native_memories"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add each provided model's listed context size, unknown to start with."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        ALTER TABLE agent_operator_model_limits
            ADD COLUMN IF NOT EXISTS context_length BIGINT,
            DROP CONSTRAINT IF EXISTS agent_operator_model_limits_context_length_check,
            ADD CONSTRAINT agent_operator_model_limits_context_length_check
                CHECK (context_length > 0)
        """
    )


def downgrade() -> None:
    """Drop the context sizes; the prices stay."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        ALTER TABLE agent_operator_model_limits
            DROP CONSTRAINT IF EXISTS agent_operator_model_limits_context_length_check,
            DROP COLUMN IF EXISTS context_length
        """
    )
