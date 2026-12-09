"""Keep an owner's own vendor sign-in to an agent, encrypted, across their chats.

A deployment may keep the one file an agent's CLI keeps its login in, per
owner and agent, so that the owner signs in once rather than in every chat
(``docs/agents/specs/2026-12-09-kept-subscription-sign-in.md``). The file is
stored encrypted (``login_ciphertext``) beside its SHA-256 (``login_digest``),
which a host compares with a chat's own copy, and the SHA-256s of the last 32
copies the row held before (``previous_digests``): one of them given again,
by a chat that could not record giving it, changes nothing. A row with neither is a sign-in
forgotten, by its owner or by an administrator who stopped keeping the
agent's sign-ins: a chat still holding the forgotten file drops it at its
next start, and nothing a chat refreshes brings it back.

One new table and nothing else. The control plane being replaced never reads
or writes it. The downgrade drops it: owners then sign in in each chat again.

Revision ID: 0145_subscription_logins
Revises: 0144_model_account_handles
"""

from __future__ import annotations

from alembic import op

revision = "0145_subscription_logins"
down_revision = "0144_model_account_handles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the table of kept sign-ins, one per owner and agent."""
    op.execute(
        """
        CREATE TABLE agent_subscription_logins (
            user_id TEXT NOT NULL,
            runtime TEXT NOT NULL CHECK (runtime ~ '^[a-z][a-z0-9-]{0,31}$'),
            login_ciphertext TEXT,
            login_digest TEXT CHECK (login_digest ~ '^[0-9a-f]{64}$'),
            previous_digests TEXT[] NOT NULL DEFAULT '{}'
                CHECK (cardinality(previous_digests) <= 32),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (user_id, runtime),
            CONSTRAINT agent_subscription_logins_forgotten_check
                CHECK ((login_ciphertext IS NULL) = (login_digest IS NULL))
        )
        """
    )


def downgrade() -> None:
    """Drop every kept sign-in; owners sign in in each chat again."""
    op.execute("DROP TABLE agent_subscription_logins")
