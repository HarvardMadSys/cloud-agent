"""Keep the random handle that stands for each owner at a provider that makes accounts.

A model provider may make an owner's account there itself, on the owner's one
click (``docs/agents/specs/2026-12-07-model-provider-accounts.md``). This
service names the owner to it by a handle: a random value made for this alone
on the owner's first setup and sent unchanged after, so that the provider
comes back to the account it made. It says nothing about who the owner is
here, and nothing else is sent.

``claimed_until`` is a short claim on the owner's setup. A setup takes it
before it asks the provider for a key and gives it back when it is done, so
that two setups at once cannot each be issued a key: the provider keeps one
key per account, and the later key would revoke the one the earlier setup
saves.

One new table and nothing else. The control plane being replaced never reads
or writes it. The downgrade drops it: the provider's accounts stay, and an
owner who sets up again afterwards is given a new account there.

Revision ID: 0144_model_account_handles
Revises: 0143_drop_migration_event_source
"""

from __future__ import annotations

from alembic import op

revision = "0144_model_account_handles"
down_revision = "0143_drop_migration_event_source"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the table of handles, one per owner who has set up at the provider."""
    op.execute(
        """
        CREATE TABLE agent_model_account_handles (
            user_id TEXT PRIMARY KEY,
            handle TEXT NOT NULL UNIQUE
                CHECK (handle ~ '^[A-Za-z0-9_-]{32,128}$'),
            claimed_until TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )


def downgrade() -> None:
    """Drop the handles; an owner who sets up again is given a new account at the provider."""
    op.execute("DROP TABLE agent_model_account_handles")
