"""Drop the last two columns of the MCP tables that no program uses.

- ``request_timeout_s`` of ``agent_mcp_connections``, a time limit that only the
  API could set. Every connection uses the setting ``mcp_request_timeout_s``.
- ``support`` of ``agent_mcp_capabilities``, which said what of a server's
  protocol the platform supports.

Their values are deleted for good. A control plane from before the code stopped
using them still names them, so it cannot serve on this revision: apply it with
the writers stopped. ``docs/developer/upgrade-notes.md`` says which one that is.

Each statement commits by itself, so the revision never holds one table while it
waits for the other. It changes only the catalog. A statement waits at most five
seconds for its lock and then fails the revision; applying it again does what is
left. The downgrade puts both columns back, with their defaults, in the same way.

Revision ID: 0214_drop_unused_mcp_columns
Revises: 0213_sign_up_domains_setting
"""

from __future__ import annotations

from alembic import op

revision = "0214_drop_unused_mcp_columns"
down_revision = "0213_sign_up_domains_setting"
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
    """Drop both columns."""
    _run_each(
        "ALTER TABLE agent_mcp_connections DROP COLUMN IF EXISTS request_timeout_s",
        "ALTER TABLE agent_mcp_capabilities DROP COLUMN IF EXISTS support",
    )


def downgrade() -> None:
    """Put both columns back, without the values they held."""
    _run_each(
        """
        ALTER TABLE agent_mcp_connections
            ADD COLUMN IF NOT EXISTS request_timeout_s DOUBLE PRECISION
        """,
        """
        ALTER TABLE agent_mcp_capabilities
            ADD COLUMN IF NOT EXISTS support JSONB DEFAULT '{}'::jsonb NOT NULL
        """,
    )
