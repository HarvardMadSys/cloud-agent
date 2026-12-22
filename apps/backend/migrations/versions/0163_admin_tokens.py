"""Named admin tokens, and their own kind of actor in the audit trail.

Until now the only credential for automation that called the admin API was the
deployment's shared ``ADMIN_TOKEN``, and the audit trail recorded everything it
did as ``admin-token``, which no person can be traced from.
``agent_admin_tokens`` keeps one row per named admin token: its name, purpose,
owner (the administrator who created it), scope and expiry, who created and
who revoked it, and when and from which address it was last used. The secret
itself is never stored, only its keyed hash (``token_hash``, 32 bytes, as the
account sessions keep theirs). ``key_fingerprint`` is 8 bytes of an HMAC of a
fixed label under the key that hash was made with, so after
``AGENT_LOCAL_SESSION_SECRET`` is rotated the list can tell the tokens made
before it, which no request can present any more; it reveals nothing of the
key. A name is unique among unrevoked tokens, ignoring case, so one name
means one live token in the Audit log. Rows are never deleted: a revoked or
expired token stays listed, and the audit trail names it by its id. The
owner's account row is never deleted either (erasing an account marks it), so
the foreign key never blocks a write.

What a named token does is recorded with the actor ``token:<token id>``. The
generated column ``agent_admin_audit_log.actor_type`` gains the kind
``named_token`` for it. PostgreSQL 15 cannot change a generated column's
expression, so the column is dropped and added again with the new expression,
and its index rebuilt: this rewrites the audit log once, under an exclusive
lock on it, waited for at most ``lock_timeout`` (five seconds); a long
transaction fails the migration, which rolls back with nothing changed. Every
existing row keeps the kind it had: no row was written with a ``token:`` actor
before this release.

The downgrade drops the table and restores the column's previous expression,
which reads a ``token:`` actor as ``system``.

Revision ID: 0163_admin_tokens
Revises: 0162_provided_model_context
"""

from __future__ import annotations

from alembic import op

revision = "0163_admin_tokens"
down_revision = "0162_provided_model_context"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def _actor_type(named_token: str) -> str:
    """The audit log's ``actor_type`` column, with ``named_token`` line given or empty."""
    return f"""
        ALTER TABLE agent_admin_audit_log
            DROP COLUMN actor_type,
            ADD COLUMN actor_type TEXT GENERATED ALWAYS AS (
    CASE
        WHEN starts_with(actor_id, 'service:') THEN 'service'
        WHEN starts_with(actor_id, 'admin:') THEN 'admin'{named_token}
        WHEN starts_with(actor_id, 'self:') THEN 'user'
        WHEN ((actor_id IN ('admin-token', 'deployment-bootstrap', 'first-run-setup')) OR starts_with(actor_id, 'operator:')) THEN 'break_glass'
        WHEN (actor_id IN ('anonymous', 'password-reset')) THEN 'anonymous'
        ELSE 'system'
    END) STORED
        """


_INDEX_SQL = """
    CREATE INDEX idx_agent_admin_audit_actor ON agent_admin_audit_log (actor_type, id DESC)
"""


def upgrade() -> None:
    """Add the tokens' table and the ``named_token`` kind of actor."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        CREATE TABLE agent_admin_tokens (
            id TEXT NOT NULL,
            name TEXT NOT NULL,
            purpose TEXT NOT NULL,
            owner_account_id TEXT NOT NULL,
            scope TEXT NOT NULL,
            token_hash BYTEA NOT NULL,
            key_fingerprint BYTEA NOT NULL,
            created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
            created_by TEXT NOT NULL,
            expires_at TIMESTAMPTZ NOT NULL,
            revoked_at TIMESTAMPTZ,
            revoked_by TEXT,
            last_used_at TIMESTAMPTZ,
            last_used_ip TEXT,
            CONSTRAINT agent_admin_tokens_pkey PRIMARY KEY (id),
            CONSTRAINT agent_admin_tokens_token_hash_key UNIQUE (token_hash),
            CONSTRAINT agent_admin_tokens_token_hash_check CHECK (octet_length(token_hash) = 32),
            CONSTRAINT agent_admin_tokens_key_fingerprint_check
                CHECK (octet_length(key_fingerprint) = 8),
            CONSTRAINT agent_admin_tokens_name_check
                CHECK (name ~ '^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$'),
            CONSTRAINT agent_admin_tokens_purpose_check CHECK (length(purpose) BETWEEN 1 AND 500),
            CONSTRAINT agent_admin_tokens_scope_check CHECK (scope IN ('read', 'deploy', 'servers')),
            CONSTRAINT agent_admin_tokens_expiry_check
                CHECK (expires_at > created_at AND expires_at <= created_at + interval '365 days'),
            CONSTRAINT agent_admin_tokens_revoked_check CHECK ((revoked_at IS NULL) = (revoked_by IS NULL)),
            CONSTRAINT agent_admin_tokens_used_check CHECK ((last_used_at IS NULL) = (last_used_ip IS NULL)),
            CONSTRAINT agent_admin_tokens_owner_account_id_fkey
                FOREIGN KEY (owner_account_id) REFERENCES agent_local_accounts(id) ON DELETE RESTRICT
        )
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX idx_agent_admin_tokens_live_name
            ON agent_admin_tokens (lower(name)) WHERE revoked_at IS NULL
        """
    )
    op.execute(
        "CREATE INDEX idx_agent_admin_tokens_created ON agent_admin_tokens (created_at DESC, id)"
    )
    op.execute(
        _actor_type(
            "\n        WHEN starts_with(actor_id, 'token:') THEN 'named_token'",
        )
    )
    op.execute(_INDEX_SQL)


def downgrade() -> None:
    """Drop the tokens; a ``token:`` actor reads as ``system`` again."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(_actor_type(""))
    op.execute(_INDEX_SQL)
    op.execute("DROP TABLE IF EXISTS agent_admin_tokens")
