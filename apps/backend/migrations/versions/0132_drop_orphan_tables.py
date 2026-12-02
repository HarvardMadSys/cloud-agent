"""Drop the five tables nothing reads any more.

``tests/unit/test_migration_hygiene.py`` registered each as an orphan: a table
the chain creates and no code reads.

- ``agent_user_model_preferences`` (``0090``) held an owner's pin of a model
  from the Gateway's catalog. The default model is the one the owner's newest
  turn used, so the pin chooses nothing.
- ``agent_pr_archive_checks`` (``0040``) scheduled archiving a conversation
  when its pull request merged. The feature was removed in #736.
- ``agent_sandbox_snapshots`` and ``agent_snapshot_jobs`` (``0001``) were the
  platform publisher's captures and the turns each included. The publisher
  was removed in #1103. Their two trigger functions,
  ``agent_notify_publication_changed`` (a ``publication`` hint no stream
  forwards) and ``agent_notify_background_snapshot_state`` (a wake-up for the
  publisher's workers), go with them.
- ``agent_mcp_catalog_cache`` (``0014``) was the MCP catalogue's cache before
  ``0061`` replaced it with ``agent_mcp_catalog_snapshots``, which is what the
  control plane reads.

What they hold is lost, and none of it is read. A control plane from before
this revision does not read or write them either.

Dropping ``agent_sandbox_snapshots`` and ``agent_snapshot_jobs`` also removes
their foreign keys' triggers on ``agent_sandboxes`` and ``agent_jobs``, which
locks those hot tables. Each lock is waited for at most ``lock_timeout`` (five
seconds), in both directions: a long read on one of them fails the revision,
whose transaction rolls back with nothing changed and can be applied again,
instead of stalling every claim and settle behind it.

The downgrade puts every table, index, constraint, trigger and function back
as the chain left them, empty.

Revision ID: 0132_drop_orphan_tables
Revises: 0131_thread_stats_resume_state
"""

from __future__ import annotations

from alembic import op

revision = "0132_drop_orphan_tables"
down_revision = "0131_thread_stats_resume_state"
branch_labels = None
depends_on = None


#: The longest either direction waits for a table's lock. ``LOCAL``: it ends
#: with the revision's own transaction (``transaction_per_migration``).
_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Drop the orphan tables and the snapshot tables' trigger functions."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("DROP TABLE agent_user_model_preferences")
    op.execute("DROP TABLE agent_pr_archive_checks")
    # Each references the other; the deferred anchor key goes first.
    op.execute(
        "ALTER TABLE agent_sandbox_snapshots "
        "DROP CONSTRAINT fk_agent_sandbox_snapshots_anchor_included"
    )
    op.execute("DROP TABLE agent_snapshot_jobs")
    op.execute("DROP TABLE agent_sandbox_snapshots")
    op.execute("DROP FUNCTION agent_notify_publication_changed()")
    op.execute("DROP FUNCTION agent_notify_background_snapshot_state()")
    op.execute("DROP TABLE agent_mcp_catalog_cache")


def downgrade() -> None:
    """Put the tables, their triggers and the trigger functions back, empty."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        CREATE TABLE agent_mcp_catalog_cache (
            singleton BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (singleton),
            entries JSONB NOT NULL CHECK (jsonb_typeof(entries) = 'array'),
            synced_at TIMESTAMPTZ NOT NULL
        )
        """
    )
    op.execute(
        """
        CREATE TABLE agent_sandbox_snapshots (
            id BIGSERIAL PRIMARY KEY,
            sandbox_id TEXT NOT NULL REFERENCES agent_sandboxes (id) ON DELETE CASCADE,
            workspace_epoch BIGINT NOT NULL CHECK (workspace_epoch > 0),
            anchor_job_id TEXT NOT NULL REFERENCES agent_jobs (id) ON DELETE RESTRICT,
            base_sha TEXT NOT NULL,
            content_sha256 TEXT,
            patch_content TEXT,
            state TEXT NOT NULL DEFAULT 'pending'
                CHECK (state IN ('pending', 'capturing', 'captured', 'publishing', 'published', 'failed')),
            published_commit_sha TEXT,
            published_pr_url TEXT,
            last_error TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            captured_at TIMESTAMPTZ,
            published_at TIMESTAMPTZ,
            retry_at TIMESTAMPTZ,
            publish_attempt_count INTEGER NOT NULL DEFAULT 0
                CONSTRAINT ck_agent_sandbox_snapshots_publish_attempt_count
                CHECK (publish_attempt_count >= 0),
            pushed_commit_sha TEXT,
            title_context JSONB NOT NULL
                DEFAULT '{"messages": [], "summaries": [], "summary_count": 0}'::jsonb
                CONSTRAINT ck_agent_sandbox_snapshots_title_context_object
                CHECK (jsonb_typeof(title_context) = 'object'),
            CONSTRAINT uq_agent_sandbox_snapshots_epoch UNIQUE (sandbox_id, workspace_epoch)
        )
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX idx_agent_sandbox_snapshots_pending
            ON agent_sandbox_snapshots (sandbox_id) WHERE state = 'pending'
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX idx_agent_sandbox_snapshots_capturing
            ON agent_sandbox_snapshots (sandbox_id) WHERE state = 'capturing'
        """
    )
    op.execute(
        "CREATE INDEX idx_agent_sandbox_snapshots_publish "
        "ON agent_sandbox_snapshots (state, updated_at)"
    )
    op.execute(
        "CREATE INDEX idx_agent_sandbox_snapshots_retry ON agent_sandbox_snapshots (retry_at) "
        "WHERE retry_at IS NOT NULL"
    )
    op.execute(
        """
        CREATE TABLE agent_snapshot_jobs (
            snapshot_id BIGINT NOT NULL
                REFERENCES agent_sandbox_snapshots (id) ON DELETE CASCADE,
            job_id TEXT NOT NULL REFERENCES agent_jobs (id) ON DELETE RESTRICT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (snapshot_id, job_id)
        )
        """
    )
    op.execute("CREATE INDEX idx_agent_snapshot_jobs_job ON agent_snapshot_jobs (job_id)")
    op.execute(
        """
        ALTER TABLE agent_sandbox_snapshots
            ADD CONSTRAINT fk_agent_sandbox_snapshots_anchor_included
            FOREIGN KEY (id, anchor_job_id) REFERENCES agent_snapshot_jobs (snapshot_id, job_id)
            DEFERRABLE INITIALLY DEFERRED
        """
    )
    op.execute(
        """
        CREATE FUNCTION agent_notify_publication_changed() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM agent_notify_owner(m.user_id, 'publication', m.thread_id)
            FROM agent_thread_sandbox_memberships m
            WHERE m.sandbox_id = NEW.sandbox_id;
            RETURN NULL;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER agent_sandbox_snapshots_publication_changed
            AFTER INSERT OR UPDATE OF state ON agent_sandbox_snapshots
            FOR EACH ROW EXECUTE FUNCTION agent_notify_publication_changed()
        """
    )
    op.execute(
        """
        CREATE FUNCTION agent_notify_background_snapshot_state() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                PERFORM agent_notify_background('snapshot');
            ELSIF NEW.state IS DISTINCT FROM OLD.state THEN
                -- Back to pending from capturing is a deferral: retried on the
                -- coordinator's clock, never woken into a loop.
                IF NEW.state = 'pending' AND OLD.state <> 'capturing' THEN
                    PERFORM agent_notify_background('snapshot');
                ELSIF NEW.state = 'captured' THEN
                    PERFORM agent_notify_background('publish');
                ELSIF NEW.state = 'published' THEN
                    PERFORM agent_notify_background('snapshot');
                    PERFORM agent_notify_background('publish');
                ELSIF NEW.state = 'failed' THEN
                    -- The group's later pending snapshot supersedes it, and may be
                    -- capturable now.
                    PERFORM agent_notify_background('snapshot');
                END IF;
            END IF;
            RETURN NULL;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER agent_sandbox_snapshots_background
            AFTER INSERT OR UPDATE OF state ON agent_sandbox_snapshots
            FOR EACH ROW EXECUTE FUNCTION agent_notify_background_snapshot_state()
        """
    )
    op.execute(
        """
        CREATE TABLE agent_pr_archive_checks (
            thread_id TEXT NOT NULL,
            pr_url TEXT NOT NULL CHECK (length(pr_url) > 0),
            job_id TEXT NOT NULL,
            state TEXT NOT NULL DEFAULT 'pending'
                CHECK (state IN ('pending', 'archived', 'skipped')),
            claim_token TEXT,
            lease_expires_at TIMESTAMPTZ,
            next_check_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            failures INTEGER NOT NULL DEFAULT 0 CHECK (failures >= 0),
            last_error TEXT CHECK (last_error ~ '^[a-z][a-z0-9_]{0,63}$'),
            merged_at TIMESTAMPTZ,
            merge_sha TEXT,
            archived_at TIMESTAMPTZ,
            completed_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (thread_id, pr_url),
            FOREIGN KEY (thread_id, job_id)
                REFERENCES agent_jobs (thread_id, id) ON DELETE CASCADE,
            CHECK ((claim_token IS NULL) = (lease_expires_at IS NULL)),
            CHECK ((state = 'pending') = (completed_at IS NULL)),
            CHECK (state = 'pending' OR claim_token IS NULL),
            CHECK (state <> 'archived' OR
                (merged_at IS NOT NULL AND archived_at IS NOT NULL))
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_agent_pr_archive_checks_due "
        "ON agent_pr_archive_checks (next_check_at, thread_id) WHERE state = 'pending'"
    )
    op.execute(
        """
        CREATE TABLE agent_user_model_preferences (
            user_id TEXT PRIMARY KEY,
            default_model TEXT,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_user_model_preference_default_model CHECK (
                default_model IS NULL OR (
                    char_length(default_model) BETWEEN 1 AND 200
                    AND default_model !~ '[[:cntrl:]]'
                )
            )
        )
        """
    )
