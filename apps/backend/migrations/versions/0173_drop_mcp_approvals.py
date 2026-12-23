"""Drop the table of MCP calls held for their owner's approval.

``agent_mcp_invocations`` held one row for each MCP call that waited for its
owner, with the decision. Agents run without tool approvals, so nothing writes
or reads it. Its four triggers go with it, and so do the functions they ran,
``agent_notify_mcp_changed`` and ``agent_notify_mcp_decided``. The rows are
deleted for good.

A control plane from before the approvals were removed still reads and writes
the table, so it cannot serve on this revision: apply it with the writers
stopped. ``docs/developer/upgrade-notes.md`` says which one that is.

The table's foreign keys name turns, attempts and connections, so the revision
locks those tables too. It waits at most ``lock_timeout`` (five seconds) for
each lock and otherwise fails with nothing changed; apply it again.

The downgrade puts the table, the functions and the triggers back, empty.

Revision ID: 0173_drop_mcp_approvals
Revises: 0172_foreign_key_indexes
"""

from __future__ import annotations

from alembic import op

revision = "0173_drop_mcp_approvals"
down_revision = "0172_foreign_key_indexes"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Drop the table and the functions its triggers ran."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("DROP TABLE agent_mcp_invocations")
    op.execute("DROP FUNCTION agent_notify_mcp_changed(), agent_notify_mcp_decided()")


def downgrade() -> None:
    """Put the table, the functions and the triggers back, empty."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        CREATE TABLE agent_mcp_invocations (
            id BIGSERIAL,
            job_id TEXT NOT NULL,
            attempt_id BIGINT,
            lease_generation BIGINT DEFAULT 0 NOT NULL,
            thread_id TEXT NOT NULL,
            connection_id BIGINT NOT NULL,
            capability_name TEXT NOT NULL,
            capability_kind TEXT DEFAULT 'tool' NOT NULL,
            arguments_digest TEXT NOT NULL,
            arguments_ciphertext TEXT,
            status TEXT DEFAULT 'pending' NOT NULL,
            config_revision BIGINT NOT NULL,
            authorization_epoch BIGINT NOT NULL,
            capability_revision BIGINT NOT NULL,
            policy_revision BIGINT NOT NULL,
            dispatch_generation BIGINT DEFAULT 0 NOT NULL,
            decided_by TEXT,
            decided_at TIMESTAMPTZ,
            result_summary TEXT,
            created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
            expires_at TIMESTAMPTZ NOT NULL,
            always_allow_rule JSONB,
            always_allow_status TEXT,
            residency_generation BIGINT,
            CONSTRAINT agent_mcp_invocations_residency_generation_check CHECK
                (residency_generation > 0),
            CONSTRAINT agent_mcp_invocations_status_check CHECK (status IN ('pending',
                'approved', 'denied', 'expired', 'dispatching', 'completed', 'failed',
                'outcome_unknown')),
            CONSTRAINT ck_mcp_remembered_approval CHECK (((always_allow_rule IS NULL) AND
                (always_allow_status IS NULL)) OR ((always_allow_rule IS NOT NULL) AND
                (always_allow_status IS NOT NULL) AND (always_allow_status IN ('pending',
                'applied', 'discarded')))),
            CONSTRAINT agent_mcp_invocations_pkey PRIMARY KEY (id),
            CONSTRAINT agent_mcp_invocations_attempt_id_fkey FOREIGN KEY (attempt_id)
                REFERENCES agent_attempts(id) ON DELETE SET NULL,
            CONSTRAINT agent_mcp_invocations_connection_id_fkey FOREIGN KEY (connection_id)
                REFERENCES agent_mcp_connections(id) ON DELETE CASCADE,
            CONSTRAINT agent_mcp_invocations_job_id_fkey FOREIGN KEY (job_id) REFERENCES
                agent_jobs(id) ON DELETE CASCADE
        )
        """
    )
    op.execute(
        """
        CREATE INDEX idx_agent_mcp_invocations_attempt ON agent_mcp_invocations (attempt_id)
            WHERE attempt_id IS NOT NULL
        """
    )
    op.execute(
        """
        CREATE INDEX idx_agent_mcp_invocations_job_page ON agent_mcp_invocations (job_id,
            id)
        """
    )
    op.execute(
        """
        CREATE INDEX idx_agent_mcp_invocations_open ON agent_mcp_invocations (job_id,
            status) WHERE status = ANY (ARRAY['pending', 'approved'])
        """
    )
    op.execute(
        """
        CREATE INDEX idx_agent_mcp_invocations_thread_page ON agent_mcp_invocations
            (thread_id, id)
        """
    )
    op.execute(
        """
        CREATE INDEX idx_mcp_remembered_approvals ON agent_mcp_invocations (thread_id,
            connection_id) WHERE always_allow_status = 'pending'
        """
    )
    op.execute(
        """
        CREATE FUNCTION agent_notify_mcp_changed() RETURNS trigger
            LANGUAGE plpgsql
            AS $$
                DECLARE
                    changed RECORD;
                BEGIN
                    IF TG_OP = 'DELETE' THEN
                        changed := OLD;
                    ELSE
                        changed := NEW;
                    END IF;
                    PERFORM agent_notify_owner(j.user_id, 'mcp', j.id)
                    FROM agent_jobs j WHERE j.id = changed.job_id;
                    RETURN NULL;
                END;
                $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION agent_notify_mcp_decided() RETURNS trigger
            LANGUAGE plpgsql
            AS $$
                BEGIN
                    PERFORM pg_notify('agent_mcp_decisions', NEW.id::text);
                    RETURN NULL;
                END;
                $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER agent_mcp_invocations_changed AFTER UPDATE OF status ON
            agent_mcp_invocations FOR EACH ROW WHEN (old.status IS DISTINCT FROM new.status)
            EXECUTE FUNCTION agent_notify_mcp_changed()
        """
    )
    op.execute(
        """
        CREATE TRIGGER agent_mcp_invocations_decided AFTER UPDATE OF status ON
            agent_mcp_invocations FOR EACH ROW WHEN ((old.status = 'pending') AND
            (new.status IS DISTINCT FROM 'pending')) EXECUTE FUNCTION
            agent_notify_mcp_decided()
        """
    )
    op.execute(
        """
        CREATE TRIGGER agent_mcp_invocations_deleted AFTER DELETE ON agent_mcp_invocations
            FOR EACH ROW EXECUTE FUNCTION agent_notify_mcp_changed()
        """
    )
    op.execute(
        """
        CREATE TRIGGER agent_mcp_invocations_inserted AFTER INSERT ON agent_mcp_invocations
            FOR EACH ROW EXECUTE FUNCTION agent_notify_mcp_changed()
        """
    )
