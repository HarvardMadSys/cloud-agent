"""Drop the schema of features that are gone, and settle the rows only they left.

The chain still carried the tables, triggers and columns of four retired
mechanisms. Nothing in this release reads or writes any of them:

- **The platform publisher** (removed in #1103): ``agent_sandbox_snapshots``,
  ``agent_snapshot_jobs`` and ``agent_jobs.published_commit_sha``, the
  snapshot triggers' ``agent_notify_publication_changed()`` and
  ``agent_notify_background_snapshot_state()``, and ``0032``'s wake-ups for its
  coordinator and publisher on ``agent_background_work``:
  ``agent_sandboxes_snapshot_due``, ``agent_sandboxes_import_due``,
  ``agent_thread_sandbox_memberships_quiet``, ``agent_jobs_snapshot_due``,
  ``agent_attempts_ledger_due``, ``agent_wake_background_from_trigger()`` and
  ``agent_notify_background(text)``. No process listens on that channel.
- **The Gateway's per-residency grants and its usage ledger** (the Gateway was
  removed, AGENTS.md §5): ``agent_attempt_ledger`` with its triggers and
  ``agent_notify_usage_changed()``, ``agent_attempts.grant_id``,
  ``agent_thread_sandbox_memberships.residency_grant_id`` and
  ``residency_binding_id``, and ``agent_session_forks``'
  ``previous_source_grant_id`` and ``previous_target_grant_id``. Every
  residency minted since cleared both, so the ledger received no row.
- **User-run MCP connectors** (retired by ``0115``, which left the tables for
  this revision): ``agent_mcp_connectors``, ``agent_mcp_connector_connections``
  and ``agent_mcp_connections.connector_id``; and ``0008``'s quarantine of
  provider-named MCP bindings, ``agent_mcp_legacy_bindings``, read only by
  ``0008``'s own downgrade.
- **Three tables nothing has read for several releases**:
  ``agent_user_model_preferences`` (the Gateway catalog's model pin),
  ``agent_pr_archive_checks`` (merge-time archiving, removed in #736) and
  ``agent_mcp_catalog_cache`` (replaced by ``agent_mcp_catalog_snapshots``).

What they hold is lost. Two kinds of row that only an earlier release produced
are settled first, as the control plane used to on every pass:

- a queued follow-up of a successful turn whose conversation has no sandbox
  membership, which no claim takes, fails with the detail the periodic sweep
  gave it, and an active goal of its conversation pauses as the sweep paused it;
- an environment snapshot saved from a test run (its start script may have
  written runtime values into it) is retired, and its host deletes its object.

The revision first takes, in the store's lock order, the exclusive locks of
``agent_session_forks``, ``agent_attempts``, ``agent_threads``, ``agent_jobs``,
``agent_thread_sandbox_memberships`` and ``agent_sandboxes``, so nothing it does
afterwards waits for a writer on them. It waits at most ``lock_timeout`` (five
seconds) for each lock; one it does not get fails the revision, whose
transaction rolls back with nothing changed and can be applied again. Nothing
of what stays is rewritten. A control plane from before this revision still
names the residency grant and the ledger: while one serves, it cannot start,
renew or release a residency, admit a turn or prepare a Fork.

The downgrade puts every table, column, index, constraint, function and
trigger back as the chain left them, empty.

Revision ID: 0132_drop_retired_schema
Revises: 0131_thread_stats_resume_state
"""

from __future__ import annotations

from alembic import op

revision = "0132_drop_retired_schema"
down_revision = "0131_thread_stats_resume_state"
branch_labels = None
depends_on = None

#: The longest either direction waits for each lock. ``LOCAL``: it ends with
#: the revision's own transaction (``transaction_per_migration``).
_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"

#: The hot tables this revision changes, in the store's lock order.
_LOCK_HOT_TABLES_SQL = (
    "LOCK TABLE agent_session_forks, agent_attempts, agent_threads, agent_jobs, "
    "agent_thread_sandbox_memberships, agent_sandboxes IN ACCESS EXCLUSIVE MODE"
)

#: Queued follow-ups of a successful turn whose conversation never had a
#: sandbox membership: claiming never sends them to a fresh sandbox.
_STRANDED_THREADS = """
    SELECT DISTINCT child.thread_id
    FROM agent_jobs child
    JOIN agent_jobs parent ON parent.id = child.parent_job_id
    WHERE child.state = 'queued' AND parent.state = 'succeeded'
      AND NOT EXISTS (
          SELECT 1 FROM agent_thread_sandbox_memberships m WHERE m.thread_id = child.thread_id
      )
"""


def upgrade() -> None:
    """Settle the rows only retired code left, then drop its schema."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(_LOCK_HOT_TABLES_SQL)
    _settle_stranded_follow_ups()
    op.execute(
        """
        UPDATE agent_environment_snapshots s
        SET state = 'deleting', detail = 'Saved by an environment test', updated_at = NOW()
        WHERE s.state IN ('ready', 'superseded')
          AND EXISTS (
              SELECT 1 FROM agent_environment_runs r
              WHERE r.id = s.run_id AND r.purpose = 'test'
          )
        """
    )

    op.execute("DROP TRIGGER agent_attempts_ledger_due ON agent_attempts")
    op.execute("DROP TRIGGER agent_jobs_snapshot_due ON agent_jobs")
    op.execute(
        "DROP TRIGGER agent_thread_sandbox_memberships_quiet ON agent_thread_sandbox_memberships"
    )
    op.execute("DROP TRIGGER agent_sandboxes_snapshot_due ON agent_sandboxes")
    op.execute("DROP TRIGGER agent_sandboxes_import_due ON agent_sandboxes")

    op.execute("DROP TABLE agent_snapshot_jobs, agent_sandbox_snapshots")
    op.execute("DROP TABLE agent_attempt_ledger")
    op.execute("DROP TABLE agent_pr_archive_checks")
    op.execute("DROP TABLE agent_user_model_preferences")
    op.execute("DROP TABLE agent_mcp_catalog_cache")
    op.execute("DROP TABLE agent_mcp_legacy_bindings")
    op.execute("ALTER TABLE agent_mcp_connections DROP COLUMN connector_id")
    op.execute("DROP TABLE agent_mcp_connector_connections")
    op.execute("DROP TABLE agent_mcp_connectors")

    op.execute("DROP FUNCTION agent_notify_publication_changed()")
    op.execute("DROP FUNCTION agent_notify_background_snapshot_state()")
    op.execute("DROP FUNCTION agent_wake_background_from_trigger()")
    op.execute("DROP FUNCTION agent_notify_background(text)")
    op.execute("DROP FUNCTION agent_notify_usage_changed()")

    op.execute(
        "ALTER TABLE agent_session_forks "
        "DROP COLUMN previous_source_grant_id, DROP COLUMN previous_target_grant_id"
    )
    op.execute("ALTER TABLE agent_attempts DROP COLUMN grant_id")
    op.execute("ALTER TABLE agent_jobs DROP COLUMN published_commit_sha")
    op.execute(
        "ALTER TABLE agent_thread_sandbox_memberships "
        "DROP COLUMN residency_grant_id, DROP COLUMN residency_binding_id"
    )


def _settle_stranded_follow_ups() -> None:
    """Fail what no claim takes, and pause the goals that queued it, as the sweep did."""
    op.execute(
        f"""
        UPDATE agent_threads t
        SET goal_state = 'paused', goal_pause_reason = 'context_lost',
            goal_pause_detail =
                'the conversation''s session is gone; it cannot be resumed from a transcript',
            goal_completion_basis = NULL, goal_completed_by_job_id = NULL,
            goal_revision = t.goal_revision + 1,
            goal_updated_at = NOW(), updated_at = NOW()
        WHERE t.id IN ({_STRANDED_THREADS}) AND t.goal_state = 'active'
        """
    )
    op.execute(
        f"""
        UPDATE agent_jobs pending
        SET state = 'failed',
            detail = 'not run because its parent predates retained-session continuity',
            updated_at = NOW()
        WHERE pending.thread_id IN ({_STRANDED_THREADS}) AND pending.state = 'queued'
        """
    )


def downgrade() -> None:
    """Put every dropped object back as the chain left it, empty."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(_LOCK_HOT_TABLES_SQL)
    op.execute(
        "ALTER TABLE agent_thread_sandbox_memberships "
        "ADD COLUMN residency_grant_id TEXT, ADD COLUMN residency_binding_id TEXT"
    )
    op.execute("ALTER TABLE agent_jobs ADD COLUMN published_commit_sha TEXT")
    op.execute("ALTER TABLE agent_attempts ADD COLUMN grant_id TEXT")
    op.execute(
        "CREATE INDEX idx_agent_attempts_grant ON agent_attempts (grant_id) "
        "WHERE grant_id IS NOT NULL"
    )
    op.execute(
        "ALTER TABLE agent_session_forks "
        "ADD COLUMN previous_source_grant_id TEXT, ADD COLUMN previous_target_grant_id TEXT"
    )
    _restore_functions()
    _restore_mcp_tables()
    _restore_publisher_and_ledger_tables()
    _restore_retired_tables()
    _restore_wake_triggers()


def _restore_functions() -> None:
    op.execute(
        "CREATE FUNCTION agent_notify_background(kind text) RETURNS void "
        "LANGUAGE sql AS $$ SELECT pg_notify('agent_background_work', kind) $$"
    )
    op.execute(
        """
        CREATE FUNCTION agent_wake_background_from_trigger() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM agent_notify_background(TG_ARGV[0]);
            RETURN NULL;
        END;
        $$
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
        CREATE FUNCTION agent_notify_usage_changed() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM agent_notify_owner(j.user_id, 'usage', j.id)
            FROM agent_attempts a JOIN agent_jobs j ON j.id = a.job_id
            WHERE a.id = NEW.attempt_id;
            RETURN NULL;
        END;
        $$
        """
    )


def _restore_mcp_tables() -> None:
    op.execute(
        """
        CREATE TABLE agent_mcp_connectors (
            id BIGSERIAL PRIMARY KEY,
            user_id TEXT NOT NULL,
            name TEXT NOT NULL,
            registration_hash TEXT NOT NULL UNIQUE,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'online', 'offline', 'revoked')),
            mounts TEXT[] NOT NULL DEFAULT '{}',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            last_seen_at TIMESTAMPTZ,
            revoked_at TIMESTAMPTZ
        )
        """
    )
    op.execute("CREATE INDEX idx_agent_mcp_connectors_user ON agent_mcp_connectors (user_id)")
    op.execute(
        """
        CREATE TABLE agent_mcp_connector_connections (
            connector_id BIGINT NOT NULL REFERENCES agent_mcp_connectors (id) ON DELETE CASCADE,
            connection_id BIGINT NOT NULL REFERENCES agent_mcp_connections (id) ON DELETE CASCADE,
            authorized_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (connector_id, connection_id),
            CONSTRAINT uq_agent_mcp_connector_connections_connection UNIQUE (connection_id)
        )
        """
    )
    op.execute(
        "ALTER TABLE agent_mcp_connections ADD COLUMN connector_id BIGINT, "
        "ADD CONSTRAINT fk_agent_mcp_connections_connector "
        "FOREIGN KEY (connector_id) REFERENCES agent_mcp_connectors (id) ON DELETE SET NULL"
    )
    op.execute(
        "CREATE INDEX idx_agent_mcp_connections_connector ON agent_mcp_connections (connector_id)"
    )
    op.execute(
        """
        CREATE TABLE agent_mcp_legacy_bindings (
            thread_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            server TEXT NOT NULL,
            reason TEXT NOT NULL,
            quarantined_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (thread_id, server)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE agent_mcp_catalog_cache (
            singleton BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (singleton),
            entries JSONB NOT NULL CHECK (jsonb_typeof(entries) = 'array'),
            synced_at TIMESTAMPTZ NOT NULL
        )
        """
    )


def _restore_publisher_and_ledger_tables() -> None:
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
            state TEXT NOT NULL DEFAULT 'pending' CHECK (state IN (
                'pending', 'capturing', 'captured', 'publishing', 'published', 'failed'
            )),
            published_commit_sha TEXT,
            published_pr_url TEXT,
            last_error TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            captured_at TIMESTAMPTZ,
            published_at TIMESTAMPTZ,
            retry_at TIMESTAMPTZ,
            publish_attempt_count INTEGER NOT NULL DEFAULT 0,
            pushed_commit_sha TEXT,
            title_context JSONB NOT NULL
                DEFAULT '{"messages": [], "summaries": [], "summary_count": 0}'::jsonb,
            CONSTRAINT uq_agent_sandbox_snapshots_epoch UNIQUE (sandbox_id, workspace_epoch),
            CONSTRAINT ck_agent_sandbox_snapshots_publish_attempt_count
                CHECK (publish_attempt_count >= 0),
            CONSTRAINT ck_agent_sandbox_snapshots_title_context_object
                CHECK (jsonb_typeof(title_context) = 'object')
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX idx_agent_sandbox_snapshots_pending "
        "ON agent_sandbox_snapshots (sandbox_id) WHERE state = 'pending'"
    )
    op.execute(
        "CREATE UNIQUE INDEX idx_agent_sandbox_snapshots_capturing "
        "ON agent_sandbox_snapshots (sandbox_id) WHERE state = 'capturing'"
    )
    op.execute(
        "CREATE INDEX idx_agent_sandbox_snapshots_publish "
        "ON agent_sandbox_snapshots (state, updated_at)"
    )
    op.execute(
        "CREATE INDEX idx_agent_sandbox_snapshots_retry "
        "ON agent_sandbox_snapshots (retry_at) WHERE retry_at IS NOT NULL"
    )
    op.execute(
        """
        CREATE TABLE agent_snapshot_jobs (
            snapshot_id BIGINT NOT NULL REFERENCES agent_sandbox_snapshots (id) ON DELETE CASCADE,
            job_id TEXT NOT NULL REFERENCES agent_jobs (id) ON DELETE RESTRICT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (snapshot_id, job_id)
        )
        """
    )
    op.execute("CREATE INDEX idx_agent_snapshot_jobs_job ON agent_snapshot_jobs (job_id)")
    op.execute(
        "ALTER TABLE agent_sandbox_snapshots "
        "ADD CONSTRAINT fk_agent_sandbox_snapshots_anchor_included "
        "FOREIGN KEY (id, anchor_job_id) REFERENCES agent_snapshot_jobs (snapshot_id, job_id) "
        "DEFERRABLE INITIALLY DEFERRED"
    )
    op.execute(
        "CREATE TRIGGER agent_sandbox_snapshots_publication_changed "
        "AFTER INSERT OR UPDATE OF state ON agent_sandbox_snapshots "
        "FOR EACH ROW EXECUTE FUNCTION agent_notify_publication_changed()"
    )
    op.execute(
        "CREATE TRIGGER agent_sandbox_snapshots_background "
        "AFTER INSERT OR UPDATE OF state ON agent_sandbox_snapshots "
        "FOR EACH ROW EXECUTE FUNCTION agent_notify_background_snapshot_state()"
    )
    op.execute(
        """
        CREATE TABLE agent_attempt_ledger (
            id BIGSERIAL PRIMARY KEY,
            attempt_id BIGINT NOT NULL REFERENCES agent_attempts (id) ON DELETE CASCADE,
            grant_id TEXT NOT NULL,
            residency_generation BIGINT NOT NULL CHECK (residency_generation > 0),
            binding_id TEXT NOT NULL,
            window_since TIMESTAMPTZ NOT NULL,
            snapshot JSONB,
            queried_at TIMESTAMPTZ,
            last_error_code TEXT,
            next_refresh_at TIMESTAMPTZ,
            last_refresh_attempt_at TIMESTAMPTZ,
            refresh_generation BIGINT NOT NULL DEFAULT 0 CHECK (refresh_generation >= 0),
            refresh_lease_expires_at TIMESTAMPTZ,
            terminal_refresh_count INTEGER NOT NULL DEFAULT 0 CHECK (terminal_refresh_count >= 0),
            CONSTRAINT uq_agent_attempt_ledger_grant UNIQUE (attempt_id, grant_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_agent_attempt_ledger_due ON agent_attempt_ledger (next_refresh_at) "
        "WHERE next_refresh_at IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX idx_agent_attempt_ledger_initial ON agent_attempt_ledger (attempt_id) "
        "WHERE terminal_refresh_count = 0"
    )
    op.execute(
        "CREATE INDEX idx_agent_attempt_ledger_leased "
        "ON agent_attempt_ledger (refresh_lease_expires_at) "
        "WHERE refresh_lease_expires_at IS NOT NULL"
    )
    op.execute(
        "CREATE TRIGGER agent_attempt_ledger_usage_inserted AFTER INSERT ON agent_attempt_ledger "
        "FOR EACH ROW EXECUTE FUNCTION agent_notify_usage_changed()"
    )
    op.execute(
        "CREATE TRIGGER agent_attempt_ledger_usage_changed AFTER UPDATE ON agent_attempt_ledger "
        "FOR EACH ROW WHEN (OLD.snapshot IS DISTINCT FROM NEW.snapshot "
        "OR OLD.queried_at IS DISTINCT FROM NEW.queried_at "
        "OR OLD.last_error_code IS DISTINCT FROM NEW.last_error_code) "
        "EXECUTE FUNCTION agent_notify_usage_changed()"
    )
    op.execute(
        "CREATE TRIGGER agent_attempt_ledger_refresh_scheduled "
        "AFTER UPDATE OF next_refresh_at ON agent_attempt_ledger "
        "FOR EACH ROW WHEN (NEW.next_refresh_at IS NOT NULL "
        "AND NEW.next_refresh_at IS DISTINCT FROM OLD.next_refresh_at) "
        "EXECUTE FUNCTION agent_wake_background_from_trigger('ledger')"
    )


def _restore_retired_tables() -> None:
    op.execute(
        """
        CREATE TABLE agent_pr_archive_checks (
            thread_id TEXT NOT NULL,
            pr_url TEXT NOT NULL CONSTRAINT agent_pr_archive_checks_pr_url_check
                CHECK (length(pr_url) > 0),
            job_id TEXT NOT NULL,
            state TEXT NOT NULL DEFAULT 'pending' CONSTRAINT agent_pr_archive_checks_state_check
                CHECK (state IN ('pending', 'archived', 'skipped')),
            claim_token TEXT,
            lease_expires_at TIMESTAMPTZ,
            next_check_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            failures INTEGER NOT NULL DEFAULT 0 CONSTRAINT agent_pr_archive_checks_failures_check
                CHECK (failures >= 0),
            last_error TEXT CONSTRAINT agent_pr_archive_checks_last_error_check
                CHECK (last_error ~ '^[a-z][a-z0-9_]{0,63}$'),
            merged_at TIMESTAMPTZ,
            merge_sha TEXT,
            archived_at TIMESTAMPTZ,
            completed_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (thread_id, pr_url),
            FOREIGN KEY (thread_id, job_id) REFERENCES agent_jobs (thread_id, id) ON DELETE CASCADE,
            CONSTRAINT agent_pr_archive_checks_check
                CHECK ((claim_token IS NULL) = (lease_expires_at IS NULL)),
            CONSTRAINT agent_pr_archive_checks_check1
                CHECK ((state = 'pending') = (completed_at IS NULL)),
            CONSTRAINT agent_pr_archive_checks_check2
                CHECK (state = 'pending' OR claim_token IS NULL),
            CONSTRAINT agent_pr_archive_checks_check3
                CHECK (state <> 'archived' OR (merged_at IS NOT NULL AND archived_at IS NOT NULL))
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
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            CONSTRAINT ck_user_model_preference_default_model CHECK (
                default_model IS NULL
                OR (
                    char_length(default_model) BETWEEN 1 AND 200
                    AND default_model !~ '[[:cntrl:]]'
                )
            )
        )
        """
    )


def _restore_wake_triggers() -> None:
    op.execute(
        "CREATE TRIGGER agent_attempts_ledger_due AFTER UPDATE OF status ON agent_attempts "
        "FOR EACH ROW WHEN (OLD.status = 'running' AND NEW.status <> 'running') "
        "EXECUTE FUNCTION agent_wake_background_from_trigger('ledger')"
    )
    op.execute(
        "CREATE TRIGGER agent_jobs_snapshot_due AFTER UPDATE OF state ON agent_jobs "
        "FOR EACH ROW WHEN (OLD.state IS DISTINCT FROM NEW.state "
        "AND NEW.state IN ('succeeded', 'failed', 'cancelled')) "
        "EXECUTE FUNCTION agent_wake_background_from_trigger('snapshot')"
    )
    op.execute(
        "CREATE TRIGGER agent_thread_sandbox_memberships_quiet "
        "AFTER UPDATE OF active_attempt_id ON agent_thread_sandbox_memberships "
        "FOR EACH ROW WHEN (OLD.active_attempt_id IS NOT NULL AND NEW.active_attempt_id IS NULL) "
        "EXECUTE FUNCTION agent_wake_background_from_trigger('snapshot')"
    )
    op.execute(
        "CREATE TRIGGER agent_sandboxes_snapshot_due AFTER UPDATE ON agent_sandboxes "
        "FOR EACH ROW WHEN ("
        "(NEW.snapshot_state = 'pending' AND OLD.snapshot_state IS DISTINCT FROM 'pending' "
        "AND OLD.snapshot_state IS DISTINCT FROM 'snapshotting') "
        "OR (NEW.active_operation_count = 0 AND OLD.active_operation_count <> 0) "
        "OR (NEW.snapshot_state = 'pending' AND NEW.state IN ('running', 'stopped') "
        "AND OLD.state IS DISTINCT FROM NEW.state)) "
        "EXECUTE FUNCTION agent_wake_background_from_trigger('snapshot')"
    )
    op.execute(
        "CREATE TRIGGER agent_sandboxes_import_due AFTER UPDATE ON agent_sandboxes "
        "FOR EACH ROW WHEN (NEW.snapshot_state = 'importing' "
        "AND OLD.snapshot_state IS DISTINCT FROM 'importing') "
        "EXECUTE FUNCTION agent_wake_background_from_trigger('publish')"
    )
