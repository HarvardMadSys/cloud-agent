"""What an administrator says about each model a provided connection offers.

The composer listed a provided connection's models by their ids alone, with
nothing to tell an owner which to choose. ``agent_operator_model_connections
.model_notes`` holds, for each model the connection lists, the short
description an administrator gave it (``"Fast"``) and whether they recommend
it, as ``{"<model>": {"description": "Fast", "recommended": true}}``. A model
with no note has no key. Nothing reads the provider for it: the administrator
writes every note, and a model the connection stops listing takes its note
along, as it takes its verification and its prices.

Adding the column with a constant default changes only the catalog;
validating the new ``CHECK`` reads the table once while holding its
``ACCESS EXCLUSIVE`` lock, so the revision waits at most ``lock_timeout``
(five seconds) for the lock and otherwise fails with nothing changed. The
table holds one row per provided connection. The control plane this release
replaces neither writes nor reads the column.

The downgrade drops the column, and with it every note.

Revision ID: 0159_provided_model_notes
Revises: 0158_one_ssh_key
"""

from __future__ import annotations

from alembic import op

revision = "0159_provided_model_notes"
down_revision = "0158_one_ssh_key"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add each provided connection's notes on its models, none to start with."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        ALTER TABLE agent_operator_model_connections
            ADD COLUMN IF NOT EXISTS model_notes JSONB NOT NULL DEFAULT '{}'::jsonb,
            DROP CONSTRAINT IF EXISTS agent_operator_model_connections_model_notes_check,
            ADD CONSTRAINT agent_operator_model_connections_model_notes_check
                CHECK (jsonb_typeof(model_notes) = 'object')
        """
    )


def downgrade() -> None:
    """Drop the notes; models are listed by their ids alone again."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        ALTER TABLE agent_operator_model_connections
            DROP COLUMN IF EXISTS model_notes
        """
    )
