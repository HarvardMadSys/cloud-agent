"""Delete the secrets that disconnected MCP connections left behind.

Disconnecting an MCP connection cleared its token columns and marked the row
deleted, but left three things. For connections already marked deleted, this
removes them:

- a program's keys, sealed under ``env_secrets`` in ``launch_spec``;
- the ``hint`` in ``auth_config``: the first and last two characters of a
  static key, in plain text;
- the connection's finished OAuth sign-ins in ``agent_mcp_oauth_flows``, which
  hold a sealed copy of the client secret, and any unfinished one.

Nothing else changes: the rest of ``launch_spec`` and ``auth_config``, every
other column (``updated_at`` included) and every other row stay as they are. A
connection that is only paused, untested or failing has no ``deleted_at`` and
keeps everything. Nothing needs these values of a deleted connection.

Running it again changes nothing, because its conditions no longer match.

It reads both tables and locks only the rows it changes, which no request
needs; reads and writes of live connections go on. It waits at most
``lock_timeout`` (five seconds) for each lock and otherwise fails with nothing
changed. The control plane this release replaces serves on this revision, but a
connection disconnected through it after this ran leaves the same things
behind: the upgrade notes give these statements to run once it is gone, and a
test keeps the two the same.

The deleted keys, hints and sign-ins cannot be restored: the downgrade changes
nothing.

Revision ID: 0166_disconnected_mcp_secrets
Revises: 0165_account_running_turns
"""

from __future__ import annotations

from alembic import op

revision = "0166_disconnected_mcp_secrets"
down_revision = "0165_account_running_turns"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"

#: What the upgrade runs, and what the upgrade notes tell an operator to run
#: again. A document that is not an object, or lacks the key, does not match;
#: an empty ``env_secrets`` holds nothing to remove.
STATEMENTS = (
    """
    UPDATE agent_mcp_connections SET launch_spec = launch_spec - 'env_secrets'
     WHERE deleted_at IS NOT NULL AND launch_spec -> 'env_secrets' <> '{}'::jsonb
    """,
    """
    UPDATE agent_mcp_connections SET auth_config = auth_config - 'hint'
     WHERE deleted_at IS NOT NULL
       AND jsonb_typeof(auth_config) = 'object' AND auth_config ? 'hint'
    """,
    """
    DELETE FROM agent_mcp_oauth_flows f USING agent_mcp_connections c
     WHERE c.id = f.connection_id AND c.deleted_at IS NOT NULL
    """,
)


def upgrade() -> None:
    """Remove what deleted connections still hold of their secrets."""
    op.execute(_LOCK_TIMEOUT_SQL)
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    """Change nothing: the deleted keys, hints and sign-ins cannot be restored."""
