"""Drop the schema kept for releases before this one.

The service has not been released (AGENTS.md §4), and every database that runs
it, deployed or built by the tests and local stacks, is at the previous
revision. Earlier revisions kept these only for the release being replaced;
this one neither reads nor writes any of them:

- ``agent_attempt_ledger``, the copy of each attempt's Gateway grant
  (``0135_drop_attempt_grant``);
- ``agent_identity_namespace`` and ``agent_local_identity_namespace``, which
  refused a Gateway-era database and bound an empty one to the account system;
- the Gateway grant of a membership's residency (``residency_grant_id``,
  ``residency_binding_id``) and the grants a Fork's rotation replaced
  (``previous_source_grant_id``, ``previous_target_grant_id``);
- ``agent_threads.mcp_servers`` with its ``CHECK``, and
  ``agent_mcp_connections.server``: the provider-name MCP columns an API from
  before per-user connections read;
- ``agent_runner_hosts.settings_late_imported`` (``0134``), and
  ``last_worker_id``, which no host has reported since hosts stopped joining
  by polling;
- ``agent_environment_bindings.overrides``, the task-only variables a
  workspace kept after they were removed; no binding holds any;
- ``http-sse`` from the MCP transports, ``stopped_dirty`` from the sandbox
  states and ``migration`` from the sandbox event sources (``0046``'s one-time
  import): nothing writes any of them, and no row holds one;
- two actor ids of the retired production database's operations scripts from
  ``agent_admin_audit_log.actor_type``, which is computed again for every row;
- ``ledger_idle_s``, a setting nothing reads, from ``agent_settings``.

The id is the baseline's. The change after this one replaces the chain with a
single revision under this id that builds the schema this one leaves, so a
database at this revision is already at that baseline.

A deploy migrates while the previous control plane still serves. Until its
replacement starts, that control plane fails to mint a residency (it clears
the grant columns) or to save a model connection (it reads the account
namespace); a turn whose claim fails stays queued for the next one. No earlier
release is supported before the first one, so nothing here bridges that.

Each statement changes the catalog under its table's ``ACCESS EXCLUSIVE``
lock; only ``actor_type`` rewrites its table, the audit log. Memberships,
sandboxes and hosts are written on every heartbeat, so the revision waits at
most ``lock_timeout`` (five seconds) for each lock: a long transaction holding
one fails the migration, which rolls back with nothing changed and can be
applied again, instead of stalling every heartbeat behind it.

The downgrade puts every column, constraint and table back, empty. The setting
is not restored: nothing read it.

Revision ID: 0141_schema_baseline
Revises: 0140_provider_sign_in
"""

from __future__ import annotations

from alembic import op

revision = "0141_schema_baseline"
down_revision = "0140_provider_sign_in"
branch_labels = None
depends_on = None

#: The longest either direction waits for a table's lock. ``LOCAL``: it ends
#: with the revision's own transaction (``transaction_per_migration``).
_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"

#: ``agent_sandboxes.state`` without ``stopped_dirty``.
_SANDBOX_STATES = (
    "'provisioning', 'starting', 'running', 'stopping', 'stopped', 'lost', 'cold', 'restoring'"
)

_ACTOR_TYPE = """
    CASE
        WHEN starts_with(actor_id, 'service:') THEN 'service'
        WHEN starts_with(actor_id, 'admin:') THEN 'admin'
        WHEN starts_with(actor_id, 'self:') THEN 'user'
        WHEN actor_id IN ('admin-token', 'deployment-bootstrap', 'first-run-setup')
            OR starts_with(actor_id, 'operator:') THEN 'break_glass'
        WHEN actor_id IN ('anonymous', 'password-reset') THEN 'anonymous'
        ELSE 'system'
    END
"""

#: ``actor_type`` as ``0114_admin_audit_attribution`` defined it.
_PREVIOUS_ACTOR_TYPE = """
    CASE
        WHEN actor_id IN ('admin:staging-cleanup', 'codex-ops-stale-cleanup')
            OR starts_with(actor_id, 'service:') THEN 'service'
        WHEN starts_with(actor_id, 'admin:') THEN 'admin'
        WHEN starts_with(actor_id, 'self:') THEN 'user'
        WHEN actor_id IN ('admin-token', 'deployment-bootstrap', 'first-run-setup')
            OR starts_with(actor_id, 'operator:') THEN 'break_glass'
        WHEN actor_id IN ('anonymous', 'password-reset') THEN 'anonymous'
        ELSE 'system'
    END
"""


def _replace_actor_type(expression: str) -> None:
    """Compute ``actor_type`` from ``expression``, and index it as before."""
    op.execute("ALTER TABLE agent_admin_audit_log DROP COLUMN actor_type")
    op.execute(
        "ALTER TABLE agent_admin_audit_log "
        f"ADD COLUMN actor_type TEXT GENERATED ALWAYS AS ({expression}) STORED"
    )
    op.execute(
        "CREATE INDEX idx_agent_admin_audit_actor ON agent_admin_audit_log (actor_type, id DESC)"
    )


def upgrade() -> None:
    """Drop the tables, columns and values kept for the release before this one."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("DROP TABLE agent_attempt_ledger")
    op.execute("DROP TABLE agent_identity_namespace")
    op.execute("DROP TABLE agent_local_identity_namespace")
    op.execute(
        "ALTER TABLE agent_thread_sandbox_memberships "
        "DROP COLUMN residency_grant_id, DROP COLUMN residency_binding_id"
    )
    op.execute(
        "ALTER TABLE agent_session_forks "
        "DROP COLUMN previous_source_grant_id, DROP COLUMN previous_target_grant_id"
    )
    op.execute(
        "ALTER TABLE agent_threads "
        "DROP CONSTRAINT ck_agent_threads_legacy_mcp_empty, DROP COLUMN mcp_servers"
    )
    op.execute(
        """
        ALTER TABLE agent_mcp_connections
            DROP COLUMN server,
            DROP CONSTRAINT agent_mcp_connections_transport_check,
            ADD CONSTRAINT agent_mcp_connections_transport_check
                CHECK (transport IN ('streamable-http', 'stdio'))
        """
    )
    op.execute(
        "ALTER TABLE agent_runner_hosts "
        "DROP COLUMN settings_late_imported, DROP COLUMN last_worker_id"
    )
    op.execute("ALTER TABLE agent_environment_bindings DROP COLUMN overrides")
    op.execute(
        """
        ALTER TABLE agent_sandbox_events
            DROP CONSTRAINT agent_sandbox_events_source_check,
            ADD CONSTRAINT agent_sandbox_events_source_check
                CHECK (source IN ('system', 'admin', 'host'))
        """
    )
    op.execute(
        f"""
        ALTER TABLE agent_sandboxes
            DROP CONSTRAINT agent_sandboxes_state_check,
            ADD CONSTRAINT agent_sandboxes_state_check CHECK (state IN ({_SANDBOX_STATES}))
        """
    )
    _replace_actor_type(_ACTOR_TYPE)
    op.execute(
        """UPDATE agent_settings SET "values" = "values" - 'ledger_idle_s' """
        """WHERE "values" ? 'ledger_idle_s'"""
    )


def downgrade() -> None:
    """Put every dropped table, column and constraint back, empty."""
    op.execute(_LOCK_TIMEOUT_SQL)
    _replace_actor_type(_PREVIOUS_ACTOR_TYPE)
    op.execute(
        """
        ALTER TABLE agent_sandboxes
            DROP CONSTRAINT agent_sandboxes_state_check,
            ADD CONSTRAINT agent_sandboxes_state_check CHECK (state IN (
                'provisioning', 'starting', 'running', 'stopping', 'stopped', 'stopped_dirty',
                'lost', 'cold', 'restoring'
            ))
        """
    )
    op.execute(
        """
        ALTER TABLE agent_sandbox_events
            DROP CONSTRAINT agent_sandbox_events_source_check,
            ADD CONSTRAINT agent_sandbox_events_source_check
                CHECK (source IN ('system', 'admin', 'host', 'migration'))
        """
    )
    op.execute(
        "ALTER TABLE agent_environment_bindings "
        "ADD COLUMN overrides JSONB DEFAULT '[]'::jsonb NOT NULL"
    )
    op.execute(
        "ALTER TABLE agent_runner_hosts "
        "ADD COLUMN settings_late_imported TEXT[] DEFAULT '{}'::text[] NOT NULL, "
        "ADD COLUMN last_worker_id TEXT"
    )
    op.execute(
        """
        ALTER TABLE agent_mcp_connections
            ADD COLUMN server TEXT GENERATED ALWAYS AS (NULL::text) STORED,
            DROP CONSTRAINT agent_mcp_connections_transport_check,
            ADD CONSTRAINT agent_mcp_connections_transport_check
                CHECK (transport IN ('streamable-http', 'http-sse', 'stdio'))
        """
    )
    op.execute(
        """
        ALTER TABLE agent_threads
            ADD COLUMN mcp_servers TEXT[] DEFAULT '{}'::text[],
            ADD CONSTRAINT ck_agent_threads_legacy_mcp_empty
                CHECK (mcp_servers IS NULL OR cardinality(mcp_servers) = 0)
        """
    )
    op.execute(
        "ALTER TABLE agent_session_forks "
        "ADD COLUMN previous_source_grant_id TEXT, ADD COLUMN previous_target_grant_id TEXT"
    )
    op.execute(
        "ALTER TABLE agent_thread_sandbox_memberships "
        "ADD COLUMN residency_grant_id TEXT, ADD COLUMN residency_binding_id TEXT"
    )
    op.execute(
        """
        CREATE TABLE agent_local_identity_namespace (
            singleton BOOLEAN DEFAULT true NOT NULL,
            created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
            CONSTRAINT agent_local_identity_namespace_singleton_check CHECK (singleton),
            CONSTRAINT agent_local_identity_namespace_pkey PRIMARY KEY (singleton)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE agent_identity_namespace (
            singleton BOOLEAN DEFAULT true NOT NULL,
            gateway_issuer TEXT NOT NULL,
            created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
            CONSTRAINT agent_identity_namespace_gateway_issuer_check
                CHECK (length(gateway_issuer) > 0),
            CONSTRAINT agent_identity_namespace_singleton_check CHECK (singleton),
            CONSTRAINT agent_identity_namespace_pkey PRIMARY KEY (singleton)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE agent_attempt_ledger (
            id BIGSERIAL,
            attempt_id BIGINT NOT NULL,
            grant_id TEXT NOT NULL,
            residency_generation BIGINT NOT NULL,
            binding_id TEXT NOT NULL,
            window_since TIMESTAMPTZ NOT NULL,
            snapshot JSONB,
            queried_at TIMESTAMPTZ,
            last_error_code TEXT,
            next_refresh_at TIMESTAMPTZ,
            last_refresh_attempt_at TIMESTAMPTZ,
            refresh_generation BIGINT DEFAULT 0 NOT NULL,
            refresh_lease_expires_at TIMESTAMPTZ,
            terminal_refresh_count INTEGER DEFAULT 0 NOT NULL,
            CONSTRAINT agent_attempt_ledger_refresh_generation_check
                CHECK (refresh_generation >= 0),
            CONSTRAINT agent_attempt_ledger_residency_generation_check
                CHECK (residency_generation > 0),
            CONSTRAINT agent_attempt_ledger_terminal_refresh_count_check
                CHECK (terminal_refresh_count >= 0),
            CONSTRAINT agent_attempt_ledger_pkey PRIMARY KEY (id),
            CONSTRAINT uq_agent_attempt_ledger_grant UNIQUE (attempt_id, grant_id),
            CONSTRAINT agent_attempt_ledger_attempt_id_fkey FOREIGN KEY (attempt_id)
                REFERENCES agent_attempts(id) ON DELETE CASCADE
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_agent_attempt_ledger_due ON agent_attempt_ledger (next_refresh_at) "
        "WHERE next_refresh_at IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX idx_agent_attempt_ledger_initial ON agent_attempt_ledger (attempt_id) "
        "WHERE terminal_refresh_count = 0"
    )
    op.execute(
        "CREATE INDEX idx_agent_attempt_ledger_leased ON agent_attempt_ledger "
        "(refresh_lease_expires_at) WHERE refresh_lease_expires_at IS NOT NULL"
    )
