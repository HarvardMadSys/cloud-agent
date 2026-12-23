"""Index the foreign keys an erasure checks, and drop the indexes nothing reads.

Deleting a turn or an attempt makes PostgreSQL look for rows that still
reference it. Four of those foreign keys had no index, so each deleted row read
the whole referencing table: erasing an account with 2,000 turns took over half
a minute, holding its conversations locked. Each gets a partial index of the
rows that have a reference, which is few of them:

- ``agent_thread_sandbox_memberships (forked_from_thread_id, fork_anchor_job_id)``
- ``agent_session_forks (source_thread_id, source_job_id)``, whose columns are
  never NULL, so this one is whole
- ``agent_mcp_invocations (attempt_id)``
- ``agent_sandboxes (restore_attempt_id)``

Thirteen indexes go. Every write of their tables kept them up to date, and no
statement needs one:

- The expiry and window indexes (``agent_mcp_invocations``,
  ``agent_oauth_states``, ``agent_mcp_oauth_flows``,
  ``agent_web_search_admissions``) and the idle one of ``agent_sandboxes``:
  their columns are compared with ``clock_timestamp()`` or not at all, and
  PostgreSQL cannot search an index for a value that changes as it reads.
- ``idx_agent_jobs_current_attempt``, both of ``agent_attempt_resources``, the
  refresh lease one of ``agent_mcp_connections`` and the creation time one of
  ``agent_operation_profiling_commands``: every statement, and every foreign
  key check, finds those rows by their primary key.
- ``idx_agent_jobs_pending_thread``: ``idx_agent_jobs_unfinished_thread`` finds
  a conversation's queued turns too.

No row changes. The control plane this release replaces keeps writing, so every
index is built and dropped ``CONCURRENTLY``, in an autocommit block. A build
reads its table twice and waits for the transactions already running to finish.
One that is interrupted leaves an invalid index; running the migration again
drops it and builds it again. That control plane serves on this revision.

The downgrade drops the four, builds the thirteen again, and refuses nothing.

Revision ID: 0167_foreign_key_indexes
Revises: 0166_disconnected_mcp_secrets
"""

from __future__ import annotations

from alembic import op

revision = "0167_foreign_key_indexes"
down_revision = "0166_disconnected_mcp_secrets"
branch_labels = None
depends_on = None

#: Name -> what it indexes.
ADDED = {
    "idx_agent_memberships_fork_anchor": (
        "agent_thread_sandbox_memberships (forked_from_thread_id, fork_anchor_job_id) "
        "WHERE forked_from_thread_id IS NOT NULL"
    ),
    "idx_agent_session_forks_source_job": "agent_session_forks (source_thread_id, source_job_id)",
    "idx_agent_mcp_invocations_attempt": (
        "agent_mcp_invocations (attempt_id) WHERE attempt_id IS NOT NULL"
    ),
    "idx_agent_sandboxes_restore_attempt": (
        "agent_sandboxes (restore_attempt_id) WHERE restore_attempt_id IS NOT NULL"
    ),
}

#: The same of the dropped ones, as the baseline created them.
DROPPED = {
    "idx_agent_jobs_current_attempt": (
        "agent_jobs (current_attempt_id) WHERE current_attempt_id IS NOT NULL"
    ),
    "idx_agent_jobs_pending_thread": "agent_jobs (thread_id) WHERE state = 'queued'",
    "idx_agent_attempt_resources_job": "agent_attempt_resources (job_id)",
    "idx_agent_attempt_resources_turn_summary": (
        "agent_attempt_resources (job_id, attempt_id) WHERE turn_summary IS NOT NULL"
    ),
    "idx_agent_sandboxes_idle": (
        "agent_sandboxes (idle_deadline) WHERE (state = 'running') AND (active_operation_count = 0)"
    ),
    "idx_agent_mcp_invocations_expiry": "agent_mcp_invocations (expires_at)",
    "idx_agent_web_search_active": "agent_web_search_admissions (active_until)",
    "idx_agent_web_search_admitted": "agent_web_search_admissions (admitted_at)",
    "idx_agent_web_search_user_admitted": "agent_web_search_admissions (user_id, admitted_at)",
    "idx_agent_mcp_oauth_flows_expiry": "agent_mcp_oauth_flows (expires_at)",
    "idx_agent_mcp_connections_refresh_lease": (
        "agent_mcp_connections (refresh_lease_expires_at) "
        "WHERE refresh_lease_expires_at IS NOT NULL"
    ),
    "idx_agent_oauth_states_expiry": "agent_oauth_states (expires_at)",
    "ix_agent_operation_profiling_commands_created": (
        "agent_operation_profiling_commands (deployment, created_at DESC)"
    ),
}


def _swap(build: dict[str, str], drop: dict[str, str]) -> None:
    """Build the first indexes, then drop the others, holding off no write."""
    with op.get_context().autocommit_block():
        for name, target in build.items():
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
            op.execute(f"CREATE INDEX CONCURRENTLY {name} ON {target}")
        for name in drop:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")


def upgrade() -> None:
    """Build the foreign keys' indexes and drop the unused ones."""
    _swap(build=ADDED, drop=DROPPED)


def downgrade() -> None:
    """Build the dropped indexes again and drop the foreign keys'."""
    _swap(build=DROPPED, drop=ADDED)
