"""Keep the email a sign-in provider vouches for beside the link to it.

``provider_email`` on ``agent_local_login_identities`` is what the provider's last sign-in
said, for administrators to read. It is no identity: nothing signs in with it, and no
account is matched, verified or approved by it.

The column is nullable without a default, so no row is rewritten; the check is read over a
table with a few rows an account. It waits at most ``lock_timeout`` (five seconds), or fails
with nothing changed. The control plane this release replaces serves on this revision and
ignores the column. The downgrade drops it with what it holds.

Revision ID: 0216_provider_email
Revises: 0215_drop_unused_mcp_columns
"""

from __future__ import annotations

from alembic import op

revision = "0216_provider_email"
down_revision = "0215_drop_unused_mcp_columns"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add the column, for provider links alone."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        "ALTER TABLE agent_local_login_identities ADD COLUMN IF NOT EXISTS provider_email TEXT "
        "CONSTRAINT agent_local_login_identities_provider_email_check CHECK "
        "(provider_email IS NULL "
        "OR (kind = 'provider' AND length(provider_email) BETWEEN 3 AND 320))"
    )


def downgrade() -> None:
    """Drop the column."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_local_login_identities DROP COLUMN IF EXISTS provider_email")
