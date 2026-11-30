"""Let lease renewals update their rows in place (HOT).

Revision ID: 0124_hot_lease_renewals
Revises: 0123_mcp_history_tool_counts

A running attempt renews ``agent_attempts.lease_expires_at`` about every 30
seconds, and a host's heartbeat renews ``residency_lease_expires_at`` and
``residency_last_active_at`` of each hot residency it holds. PostgreSQL can
update a row in place, without touching any index (a HOT update), only when no
column an index refers to changes and the row's page has room for the new
version. Each renewal changed the key of a partial index, so none was HOT:
every one wrote a new entry into each index on its table whose predicate the
row meets (up to seven on ``agent_attempts``, five on
``agent_thread_sandbox_memberships``) and left the old ones for vacuum.

No reader used the expiry as an index condition. The reapers and the lease
fences compare it with ``clock_timestamp()``, which is volatile and so never
one, and the host-scoped reads do not look at it. They used the indexes for
their predicates, as the set of running attempts or hot residencies. The
replacements keep the predicates on columns no renewal changes:
``agent_attempts (id)`` while ``running``, which also hands the attempt reaper
its ``ORDER BY id``, and ``agent_thread_sandbox_memberships (thread_id)`` while
``hot``. The residency reaper read the hot set in expiry order and now sorts
what it finds; this release cuts its page before reading any group
(``REAP_EXPIRED_RESIDENCIES_MEMBERS_SQL``).

``fillfactor = 85`` keeps room on each page for a renewal's new version. It
applies to pages written from now on; existing pages stay as full as they are,
and nothing rewrites the table. A live row on a full page takes one ordinary
update to a page with room, after which its renewals stay in place, and pruning
frees the room old versions held.

Each replacement is built concurrently before its predecessor is dropped, so
the live sets stay indexed throughout. Building, dropping and changing the
storage parameter take ``SHARE UPDATE EXCLUSIVE``, which blocks no read or
write. Retrying an interrupted build drops its invalid index first. Offline
SQL builds and drops plainly inside its transaction. The downgrade restores the
expiry indexes the same way and resets the fillfactor; pages already written
keep their free space.
"""

from __future__ import annotations

from alembic import context, op

revision = "0124_hot_lease_renewals"
down_revision = "0123_mcp_history_tool_counts"
branch_labels = None
depends_on = None

_FILLFACTOR = 85
#: Each table, its expiry index and that index's live-set replacement.
_TABLES = (
    (
        "agent_attempts",
        (
            "idx_agent_attempts_expiry",
            "ON agent_attempts (lease_expires_at) WHERE status = 'running'",
        ),
        ("idx_agent_attempts_running", "ON agent_attempts (id) WHERE status = 'running'"),
    ),
    (
        "agent_thread_sandbox_memberships",
        (
            "idx_agent_memberships_hot_residency",
            "ON agent_thread_sandbox_memberships (residency_lease_expires_at) "
            "WHERE residency_status = 'hot'",
        ),
        (
            "idx_agent_memberships_hot",
            "ON agent_thread_sandbox_memberships (thread_id) WHERE residency_status = 'hot'",
        ),
    ),
)


def _replace(*, create: str, definition: str, remove: str) -> None:
    """Build the replacement before retiring the usable predecessor."""
    if context.is_offline_mode():
        op.execute(f"DROP INDEX IF EXISTS {create}")
        op.execute(f"CREATE INDEX {create} {definition}")
        op.execute(f"DROP INDEX IF EXISTS {remove}")
        return
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {create}")
        op.execute(f"CREATE INDEX CONCURRENTLY {create} {definition}")
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {remove}")


def upgrade() -> None:
    """Index the live sets by stable keys and leave room for renewals."""
    for table, (expiry, _), (live, live_definition) in _TABLES:
        _replace(create=live, definition=live_definition, remove=expiry)
        op.execute(f"ALTER TABLE {table} SET (fillfactor = {_FILLFACTOR})")


def downgrade() -> None:
    """Restore the expiry indexes and the default fillfactor."""
    for table, (expiry, expiry_definition), (live, _) in _TABLES:
        _replace(create=expiry, definition=expiry_definition, remove=live)
        op.execute(f"ALTER TABLE {table} RESET (fillfactor)")
