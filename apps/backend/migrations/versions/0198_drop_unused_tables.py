"""Drop two tables and four columns that no program uses.

- ``agent_native_session_edges``, from which native session each Fork came.
  ``agent_session_forks`` records the same.
- ``agent_model_connection_scan_keys``, encrypted copies of model keys, which
  ``0179_delete_model_key_copies`` emptied.
- ``goal_repair_round``, ``goal_report_evidence`` and ``goal_report_digest`` of
  ``agent_jobs``, and ``slot_policy`` of ``agent_cloudlab_autoscaling_policy``,
  which no code reads or writes any more.

The rows of earlier Forks and the values of the columns are deleted for good.

A control plane from before the last of them went out of use still writes them,
so it cannot serve on this revision: apply it with the writers stopped.
``docs/developer/upgrade-notes.md`` says which one that is.

Each statement commits by itself and locks one table that requests use. A single
transaction would hold ``agent_jobs`` while it waits for ``agent_threads``, or
the other way round, and a request that joins the two could then deadlock with
it. Dropping a table with foreign keys locks every table they name at once, so
the foreign keys go first, one at a time. The locks change only the catalog. A
statement waits at most five seconds for its lock and then fails the revision;
applying it again does what is left.

The downgrade puts the tables and the columns back, empty, in the same way: the
tables without their foreign keys, then each foreign key by itself.

Revision ID: 0198_drop_unused_tables
Revises: 0197_host_loops
"""

from __future__ import annotations

from alembic import op

revision = "0198_drop_unused_tables"
down_revision = "0197_host_loops"
branch_labels = None
depends_on = None


def _run_each(*statements: str) -> None:
    """Commit each statement by itself, with a limit on its wait for a lock."""
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout = '5s'")
        try:
            for statement in statements:
                op.execute(statement)
        finally:
            op.execute("RESET lock_timeout")


def upgrade() -> None:
    """Drop the columns and the tables, one busy table at a time."""
    _run_each(
        """
        ALTER TABLE agent_jobs
            DROP COLUMN IF EXISTS goal_repair_round,
            DROP COLUMN IF EXISTS goal_report_evidence,
            DROP COLUMN IF EXISTS goal_report_digest
        """,
        "ALTER TABLE agent_cloudlab_autoscaling_policy DROP COLUMN IF EXISTS slot_policy",
        """
        ALTER TABLE IF EXISTS agent_native_session_edges
            DROP CONSTRAINT IF EXISTS agent_native_session_edges_operation_id_fkey
        """,
        """
        ALTER TABLE IF EXISTS agent_native_session_edges
            DROP CONSTRAINT IF EXISTS agent_native_session_edges_source_thread_id_fkey,
            DROP CONSTRAINT IF EXISTS agent_native_session_edges_target_thread_id_fkey
        """,
        """
        ALTER TABLE IF EXISTS agent_native_session_edges
            DROP CONSTRAINT IF EXISTS agent_native_session_edges_sandbox_id_fkey
        """,
        "DROP TABLE IF EXISTS agent_native_session_edges",
        """
        ALTER TABLE IF EXISTS agent_model_connection_scan_keys
            DROP CONSTRAINT IF EXISTS agent_model_connection_scan_keys_connection_id_fkey
        """,
        """
        ALTER TABLE IF EXISTS agent_model_connection_scan_keys
            DROP CONSTRAINT IF EXISTS agent_model_connection_scan_keys_sandbox_id_fkey
        """,
        "DROP TABLE IF EXISTS agent_model_connection_scan_keys",
    )


def downgrade() -> None:
    """Put the tables and the columns back, empty, one busy table at a time."""
    _run_each(
        """
        CREATE TABLE IF NOT EXISTS agent_model_connection_scan_keys (
            id BIGSERIAL,
            sandbox_id TEXT NOT NULL,
            connection_id TEXT NOT NULL,
            credential_revision BIGINT NOT NULL,
            thread_id TEXT NOT NULL,
            key_ciphertext TEXT NOT NULL,
            created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
            CONSTRAINT agent_model_connection_scan_keys_pkey PRIMARY KEY (id),
            CONSTRAINT uq_agent_model_connection_scan_keys
                UNIQUE (sandbox_id, connection_id, credential_revision)
        )
        """,
        """
        ALTER TABLE agent_model_connection_scan_keys
            DROP CONSTRAINT IF EXISTS agent_model_connection_scan_keys_connection_id_fkey,
            ADD CONSTRAINT agent_model_connection_scan_keys_connection_id_fkey
                FOREIGN KEY (connection_id)
                REFERENCES agent_model_connections(id) ON DELETE CASCADE
        """,
        """
        ALTER TABLE agent_model_connection_scan_keys
            DROP CONSTRAINT IF EXISTS agent_model_connection_scan_keys_sandbox_id_fkey,
            ADD CONSTRAINT agent_model_connection_scan_keys_sandbox_id_fkey
                FOREIGN KEY (sandbox_id) REFERENCES agent_sandboxes(id) ON DELETE CASCADE
        """,
        """
        CREATE TABLE IF NOT EXISTS agent_native_session_edges (
            id BIGSERIAL,
            operation_id TEXT NOT NULL,
            sandbox_id TEXT NOT NULL,
            source_thread_id TEXT NOT NULL,
            target_thread_id TEXT NOT NULL,
            source_native_session_id TEXT NOT NULL,
            target_native_session_id TEXT NOT NULL,
            created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
            CONSTRAINT ck_agent_native_session_edges_distinct
                CHECK (source_native_session_id <> target_native_session_id),
            CONSTRAINT agent_native_session_edges_operation_id_key UNIQUE (operation_id),
            CONSTRAINT agent_native_session_edges_pkey PRIMARY KEY (id),
            CONSTRAINT agent_native_session_edges_target_thread_id_key UNIQUE (target_thread_id),
            CONSTRAINT uq_agent_native_session_edges_target
                UNIQUE (sandbox_id, target_native_session_id)
        )
        """,
        """
        ALTER TABLE agent_native_session_edges
            DROP CONSTRAINT IF EXISTS agent_native_session_edges_operation_id_fkey,
            ADD CONSTRAINT agent_native_session_edges_operation_id_fkey
                FOREIGN KEY (operation_id)
                REFERENCES agent_session_forks(id) ON DELETE RESTRICT
        """,
        """
        ALTER TABLE agent_native_session_edges
            DROP CONSTRAINT IF EXISTS agent_native_session_edges_source_thread_id_fkey,
            DROP CONSTRAINT IF EXISTS agent_native_session_edges_target_thread_id_fkey,
            ADD CONSTRAINT agent_native_session_edges_source_thread_id_fkey
                FOREIGN KEY (source_thread_id) REFERENCES agent_threads(id) ON DELETE RESTRICT,
            ADD CONSTRAINT agent_native_session_edges_target_thread_id_fkey
                FOREIGN KEY (target_thread_id) REFERENCES agent_threads(id) ON DELETE RESTRICT
        """,
        """
        ALTER TABLE agent_native_session_edges
            DROP CONSTRAINT IF EXISTS agent_native_session_edges_sandbox_id_fkey,
            ADD CONSTRAINT agent_native_session_edges_sandbox_id_fkey
                FOREIGN KEY (sandbox_id) REFERENCES agent_sandboxes(id) ON DELETE RESTRICT
        """,
        """
        ALTER TABLE agent_cloudlab_autoscaling_policy
            ADD COLUMN IF NOT EXISTS slot_policy JSONB DEFAULT '{}'::jsonb NOT NULL,
            DROP CONSTRAINT IF EXISTS agent_cloudlab_autoscaling_slot_object,
            ADD CONSTRAINT agent_cloudlab_autoscaling_slot_object
                CHECK (jsonb_typeof(slot_policy) = 'object')
        """,
        """
        ALTER TABLE agent_jobs
            ADD COLUMN IF NOT EXISTS goal_repair_round INTEGER,
            ADD COLUMN IF NOT EXISTS goal_report_evidence JSONB,
            ADD COLUMN IF NOT EXISTS goal_report_digest TEXT
        """,
    )
