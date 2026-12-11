"""Drop the schema ``0141_schema_baseline`` kept for the control plane it replaced.

``0141_schema_baseline`` kept these because the control plane its release
replaced read them while the deployment migrated. The release that brought
``0141`` reads none of them, so a deployment running it, or any later one,
serves on this revision until its replacement does:

- ``agent_runner_hosts.last_worker_id``, which nothing writes;
- the membership's ``residency_grant_id`` and ``residency_binding_id``, the
  Gateway grant a residency was minted under;
- ``agent_environment_bindings.overrides``, the task-only variables a binding
  kept from before their removal;
- ``agent_identity_namespace`` and ``agent_local_identity_namespace``, which
  told a database bound to a Gateway issuer from one bound to the account
  system.

A control plane from before ``0141`` still reads all of them, so a deployment
that skipped that release applies this revision with the writers stopped.

Each statement changes only the catalog, under its table's ``ACCESS
EXCLUSIVE`` lock. Hosts and memberships are written on every heartbeat and
claim, so the revision waits at most ``lock_timeout`` (five seconds) for each
lock: a long transaction fails the migration, which rolls back with nothing
changed and can be applied again, instead of stalling every heartbeat behind
it.

The downgrade puts every column and table back, empty.

Revision ID: 0142_drop_retired_schema
Revises: 0141_schema_baseline
"""

from __future__ import annotations

from alembic import op

revision = "0142_drop_retired_schema"
down_revision = "0141_schema_baseline"
branch_labels = None
depends_on = None

#: The longest either direction waits for a table's lock. ``LOCAL``: it ends
#: with the revision's own transaction (``transaction_per_migration``).
_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Drop the columns and tables no supported control plane reads."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("DROP TABLE agent_identity_namespace, agent_local_identity_namespace")
    op.execute("ALTER TABLE agent_runner_hosts DROP COLUMN last_worker_id")
    op.execute(
        "ALTER TABLE agent_thread_sandbox_memberships "
        "DROP COLUMN residency_grant_id, DROP COLUMN residency_binding_id"
    )
    op.execute("ALTER TABLE agent_environment_bindings DROP COLUMN overrides")


def downgrade() -> None:
    """Put every dropped column and table back, empty."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        "ALTER TABLE agent_environment_bindings "
        "ADD COLUMN overrides JSONB DEFAULT '[]'::jsonb NOT NULL"
    )
    op.execute(
        "ALTER TABLE agent_thread_sandbox_memberships "
        "ADD COLUMN residency_grant_id TEXT, ADD COLUMN residency_binding_id TEXT"
    )
    op.execute("ALTER TABLE agent_runner_hosts ADD COLUMN last_worker_id TEXT")
    op.execute(
        """
        CREATE TABLE agent_local_identity_namespace (
            singleton BOOLEAN DEFAULT TRUE NOT NULL,
            created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
            CONSTRAINT agent_local_identity_namespace_singleton_check CHECK (singleton),
            CONSTRAINT agent_local_identity_namespace_pkey PRIMARY KEY (singleton)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE agent_identity_namespace (
            singleton BOOLEAN DEFAULT TRUE NOT NULL,
            gateway_issuer TEXT NOT NULL,
            created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
            CONSTRAINT agent_identity_namespace_gateway_issuer_check
                CHECK (length(gateway_issuer) > 0),
            CONSTRAINT agent_identity_namespace_singleton_check CHECK (singleton),
            CONSTRAINT agent_identity_namespace_pkey PRIMARY KEY (singleton)
        )
        """
    )
