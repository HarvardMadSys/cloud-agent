"""Drop the MCP revocation endpoints nothing reads.

``0008_generic_mcp_connections`` recorded an authorization server's revocation
endpoint on each connection (``agent_mcp_connections``) and on each
authorization flow in progress (``agent_mcp_oauth_flows``). Nothing revokes a
token through it: this release neither reads nor writes either column. The
product has not been released, so no release that still writes them is kept
running beside this one, and both columns are dropped.

Each drop takes its table's ``ACCESS EXCLUSIVE`` lock for a catalog change
only: a column is marked dropped, and no row is rewritten. A control plane from
before #1198 selects and writes both columns, so if one is still serving when
this revision runs, its MCP connection reads and authorization flows fail until
it is replaced; the upgrade notes say how to apply this revision with it
stopped.

A downgrade adds both columns back, empty.

Revision ID: 0121_drop_mcp_revocation
Revises: 0120_operator_model_budgets
"""

from __future__ import annotations

from alembic import op

revision = "0121_drop_mcp_revocation"
down_revision = "0120_operator_model_budgets"
branch_labels = None
depends_on = None

_TABLES = ("agent_mcp_connections", "agent_mcp_oauth_flows")


def upgrade() -> None:
    """Drop the column from both tables."""
    for table in _TABLES:
        op.execute(f"ALTER TABLE {table} DROP COLUMN revocation_endpoint")


def downgrade() -> None:
    """Add the column back to both tables, nullable and empty, as ``0008`` made it."""
    for table in _TABLES:
        op.execute(f"ALTER TABLE {table} ADD COLUMN revocation_endpoint TEXT")
