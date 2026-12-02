"""Settle the rows only an earlier release wrote, and drop the schema nothing uses.

Each read-time fallback for such a row goes with this revision, so the rows
are first given the shape this release writes:

- **A queued follow-up of a successful turn whose conversation has no sandbox
  membership** came from before retained sessions. No claim takes it, and the
  recovery sweep no longer looks for it. It fails with the detail the sweep
  gave it, and an active goal of its conversation pauses as the sweep paused
  it.
- **An environment snapshot saved from a test run** may hold runtime values a
  start script wrote into the container. A test now queues a prebuild
  instead, and the snapshot maintenance pass no longer looks for these. Each
  ready or superseded one is retired here, and its host deletes its object.
- **A conversation from before environments (``0065``) has no environment
  binding.** Every conversation since has one, made when it was created. Each
  gets a binding with no environment or global version and its script as the
  task's own setup, but not required, so its turns run as they did: a turn
  claims it with no environment, and the host runs the script only when it
  makes a new workspace. A required one would run the script again, through
  environment preparation, in a retained workspace it already ran in, and a
  script that cannot run twice would fail that turn.
- **A compute renewal policy saved before ``move_out_before_seconds``** read
  as two hours. It now says so: every allocation's policy, the CloudLab
  autoscaling policy's renewal policy, and the policy an unfinished operation
  carries for the allocation it creates. Nothing else in them changes, so no
  revision moves.

Then it drops what neither this release nor the one it replaces reads or
writes:

- ``agent_mcp_connectors``, ``agent_mcp_connector_connections`` and
  ``agent_mcp_connections.connector_id`` (with its key and index): user-run
  MCP connectors, retired by ``0115``, which left them for this revision.
- ``agent_mcp_legacy_bindings``: ``0008``'s quarantine of the provider names
  it could not map, read only by ``0008``'s own downgrade.
- ``agent_jobs.published_commit_sha``: the platform publisher's commit,
  unwritten since #1103.

The revision takes ``agent_threads``, ``agent_jobs`` and
``agent_mcp_connections`` in ``ACCESS EXCLUSIVE`` mode first, in the store's
lock order, so no writer is part way through a conversation it binds or a
turn it settles, and nothing it does later waits on one. It waits at most
``lock_timeout`` (five seconds) for each lock and each row; one it does not
get fails the revision, whose transaction rolls back with nothing changed and
can be applied again.

The downgrade puts the dropped tables, columns, keys and indexes back, empty.
The rows it settled stay as they are: the release before this one reads each
of them as it reads rows it wrote itself.

Revision ID: 0138_settle_older_release_rows
Revises: 0137_snapshot_deletion_host
"""

from __future__ import annotations

from alembic import op

revision = "0138_settle_older_release_rows"
down_revision = "0137_snapshot_deletion_host"
branch_labels = None
depends_on = None

#: The longest either direction waits for a lock. ``LOCAL``: it ends with the
#: revision's own transaction (``transaction_per_migration``).
_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"

#: The hot tables this revision changes, in the store's lock order.
_LOCK_HOT_TABLES_SQL = (
    "LOCK TABLE agent_threads, agent_jobs, agent_mcp_connections IN ACCESS EXCLUSIVE MODE"
)

#: Conversations holding a queued follow-up of a successful turn and no
#: sandbox membership: no claim sends them to a fresh sandbox.
_STRANDED_THREADS = """
    SELECT DISTINCT child.thread_id
    FROM agent_jobs child
    JOIN agent_jobs parent ON parent.id = child.parent_job_id
    WHERE child.state = 'queued' AND parent.state = 'succeeded'
      AND NOT EXISTS (
          SELECT 1 FROM agent_thread_sandbox_memberships m WHERE m.thread_id = child.thread_id
      )
"""

#: What a renewal policy that predates the field read it as.
_MOVE_OUT = """'{"move_out_before_seconds": 7200}'::jsonb"""


def upgrade() -> None:
    """Settle the older rows, then drop what nothing uses."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(_LOCK_HOT_TABLES_SQL)
    _settle_stranded_follow_ups()
    _retire_test_snapshots()
    _bind_unbound_conversations()
    _write_move_out_windows()

    op.execute("DROP TABLE agent_mcp_connector_connections")
    op.execute("ALTER TABLE agent_mcp_connections DROP COLUMN connector_id")
    op.execute("DROP TABLE agent_mcp_connectors")
    op.execute("DROP TABLE agent_mcp_legacy_bindings")
    op.execute("ALTER TABLE agent_jobs DROP COLUMN published_commit_sha")


def _settle_stranded_follow_ups() -> None:
    """Pause the goals that queued them, then fail them, as the sweep did."""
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


def _retire_test_snapshots() -> None:
    """Retire every snapshot a test run saved, as the maintenance pass did."""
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


def _bind_unbound_conversations() -> None:
    """Give each conversation without a binding one that keeps how its turns run."""
    op.execute(
        """
        WITH unbound AS (
            SELECT id AS thread_id, gen_random_uuid()::text AS binding_id,
                   user_id, repo, setup_script
            FROM agent_threads
            WHERE environment_binding_id IS NULL
        ),
        bound AS (
            INSERT INTO agent_environment_bindings
                (id, user_id, repo, setup_override, has_setup_override, required)
            SELECT binding_id, user_id, repo, setup_script, setup_script IS NOT NULL, FALSE
            FROM unbound
        )
        UPDATE agent_threads t
        SET environment_binding_id = unbound.binding_id
        FROM unbound
        WHERE t.id = unbound.thread_id
        """
    )


def _write_move_out_windows() -> None:
    """Write the two hours a policy without the field was read as."""
    op.execute(
        f"""
        UPDATE agent_compute_allocations
        SET policy = policy || {_MOVE_OUT}
        WHERE jsonb_typeof(policy) = 'object' AND NOT policy ? 'move_out_before_seconds'
        """
    )
    op.execute(
        f"""
        UPDATE agent_cloudlab_autoscaling_policy
        SET renewal_policy = renewal_policy || {_MOVE_OUT}
        WHERE jsonb_typeof(renewal_policy) = 'object'
          AND NOT renewal_policy ? 'move_out_before_seconds'
        """
    )
    op.execute(
        f"""
        UPDATE agent_compute_operations
        SET parameters = jsonb_set(parameters, '{{policy}}', (parameters -> 'policy') || {_MOVE_OUT})
        WHERE state NOT IN ('succeeded', 'failed', 'cancelled')
          AND jsonb_typeof(parameters -> 'policy') = 'object'
          AND NOT (parameters -> 'policy') ? 'move_out_before_seconds'
        """
    )


def downgrade() -> None:
    """Put the dropped schema back, empty; the settled rows stay."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(_LOCK_HOT_TABLES_SQL)
    op.execute("ALTER TABLE agent_jobs ADD COLUMN published_commit_sha TEXT")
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
    op.execute("ALTER TABLE agent_mcp_connections ADD COLUMN connector_id BIGINT")
    op.execute(
        "ALTER TABLE agent_mcp_connections ADD CONSTRAINT fk_agent_mcp_connections_connector "
        "FOREIGN KEY (connector_id) REFERENCES agent_mcp_connectors (id) ON DELETE SET NULL"
    )
    op.execute(
        "CREATE INDEX idx_agent_mcp_connections_connector ON agent_mcp_connections (connector_id)"
    )
    op.execute(
        """
        CREATE TABLE agent_mcp_connector_connections (
            connector_id BIGINT NOT NULL REFERENCES agent_mcp_connectors (id) ON DELETE CASCADE,
            connection_id BIGINT NOT NULL
                REFERENCES agent_mcp_connections (id) ON DELETE CASCADE,
            authorized_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (connector_id, connection_id),
            CONSTRAINT uq_agent_mcp_connector_connections_connection UNIQUE (connection_id)
        )
        """
    )
