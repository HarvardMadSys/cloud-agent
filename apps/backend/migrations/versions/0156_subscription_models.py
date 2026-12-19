"""The models each owner's own vendor sign-in offers, as its agent's CLI listed them.

No administrator lists a subscription's models any longer
(``cloud_agent_shared.subscription_models``): the host reports what the
owner's signed-in CLI lists when its process starts, and the composer offers
that. One row per owner and agent, replaced by each later report; an owner
with none is offered the vendor's defaults.

A new table, and the stored values of the settings that listed the models
(``subscription.<agent>.models``) removed from ``agent_settings``: no release
from this one on defines them, and the release before reads a missing one as
its default list. The downgrade drops the table and leaves the settings at
those defaults: owners are offered them again.

Revision ID: 0156_subscription_models
Revises: 0155_email_code_failures
"""

from __future__ import annotations

from alembic import op

revision = "0156_subscription_models"
down_revision = "0155_email_code_failures"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the table of listed models, and forget the lists administrators kept."""
    op.execute(
        """
        CREATE TABLE agent_subscription_models (
            user_id TEXT NOT NULL,
            runtime TEXT NOT NULL CHECK (runtime ~ '^[a-z][a-z0-9-]{0,31}$'),
            models TEXT[] NOT NULL CHECK (cardinality(models) BETWEEN 1 AND 16),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (user_id, runtime)
        )
        """
    )
    op.execute(
        """
        UPDATE agent_settings
        SET "values" = "values" - ARRAY[
            'subscription.claude_code.models',
            'subscription.codex.models',
            'subscription.grok.models',
            'subscription.muse.models',
            'subscription.antigravity.models'
        ]::text[]
        """
    )


def downgrade() -> None:
    """Drop every listed model; owners are offered the defaults again."""
    op.execute("DROP TABLE agent_subscription_models")
