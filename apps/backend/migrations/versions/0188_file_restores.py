"""Record that an owner put the files of a sandbox back.

One row of ``agent_file_restores`` per request, written before the server is asked, so that a
restore whose answer never came is known; ``asks`` counts how often it was sent without the host's word that it did nothing. ``point`` names the saved state the files went to, and
``before_point`` the one that reverses it.

The revision only creates a table and its index. Its foreign keys lock ``agent_sandboxes`` and
``agent_jobs``, whose writes would queue behind it for as long as an open transaction makes it wait,
so it waits at most five seconds and then fails without a change. The downgrade drops them: the files stay as they
are, and nothing says that they were put back.

Revision ID: 0188_file_restores
Revises: 0187_files_point
"""

from __future__ import annotations

from alembic import op

revision = "0188_file_restores"
down_revision = "0187_files_point"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Create the table and the index its reads use."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS agent_file_restores (
            id TEXT NOT NULL,
            sandbox_id TEXT NOT NULL,
            thread_id TEXT NOT NULL,
            job_id TEXT NOT NULL,
            reverses TEXT,
            point TEXT NOT NULL,
            before_point TEXT,
            result JSONB,
            asks INTEGER DEFAULT 1 NOT NULL,
            requested_at TIMESTAMPTZ DEFAULT now() NOT NULL,
            finished_at TIMESTAMPTZ,
            CONSTRAINT agent_file_restores_pkey PRIMARY KEY (id),
            CONSTRAINT agent_file_restores_sandbox_id_fkey
                FOREIGN KEY (sandbox_id) REFERENCES agent_sandboxes (id) ON DELETE CASCADE,
            CONSTRAINT agent_file_restores_job_fkey
                FOREIGN KEY (thread_id, job_id)
                REFERENCES agent_jobs (thread_id, id) ON DELETE CASCADE,
            CONSTRAINT agent_file_restores_reverses_fkey
                FOREIGN KEY (reverses) REFERENCES agent_file_restores (id) ON DELETE CASCADE,
            CONSTRAINT agent_file_restores_finished_check
                CHECK ((finished_at IS NULL) = (result IS NULL))
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_agent_file_restores_sandbox "
        "ON agent_file_restores (sandbox_id, requested_at DESC)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_agent_file_restores_job "
        "ON agent_file_restores (thread_id, job_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_agent_file_restores_reverses "
        "ON agent_file_restores (reverses) WHERE reverses IS NOT NULL"
    )


def downgrade() -> None:
    """Drop the table with its indexes."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("DROP TABLE IF EXISTS agent_file_restores")
