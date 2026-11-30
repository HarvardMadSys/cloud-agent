"""Drop what provided models kept for limits, budgets and access answers.

``0118_operator_model_connections`` gave each provided model a daily request
limit and a cap on requests in flight (``agent_operator_model_limits``:
``user_daily_requests``, ``global_concurrency``), each account its own limit
(``agent_operator_model_user_limits``), and each connection a default model,
an end-user header and a per-owner concurrency. ``0120_operator_model_budgets``
replaced the limits with daily budgets and per-account answers on who may use
a model (``named_only``, ``agent_operator_model_user_access``,
``agent_operator_user_budgets``, ``user_daily_budget_microusd``). None of it
survived: a provided connection offers its models to every admitted owner and
limits nothing, and the model relay only records what each request cost. So
nothing reads any of it. The control plane still wrote a request limit of
``0`` beside each new price, for a release from before 0120 that read only
that, and deleted from the two per-account tables when a connection stopped
listing a model. It stops, and this revision drops:

- from ``agent_operator_model_limits``, which keeps each model's prices:
  ``user_daily_requests``, ``global_concurrency`` and ``named_only``;
- from ``agent_operator_model_connections``: ``default_model``, ``is_default``
  and the index that kept it unique, ``end_user_header``, ``user_concurrency``
  and ``user_daily_budget_microusd``;
- the tables ``agent_operator_model_user_limits``,
  ``agent_operator_model_user_access`` and ``agent_operator_user_budgets``.

What they hold is lost; no row of what stays is rewritten. A control plane
from before this revision writes ``user_daily_requests`` when it prices a
model, and deletes from the two per-account tables when a connection stops
listing one: while one still serves, an administrator's save, edit or re-read
of a provided connection fails. Nothing else it does touches what goes.

The downgrade puts every column, index and table back as 0118 and 0120 made
them, empty or at their defaults.

Revision ID: 0127_drop_operator_allowances
Revises: 0126_drop_audit_rollout_trigger
"""

from __future__ import annotations

from alembic import op

revision = "0127_drop_operator_allowances"
down_revision = "0126_drop_audit_rollout_trigger"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Drop the retired columns, the unique default and the per-account tables."""
    op.execute(
        """
        ALTER TABLE agent_operator_model_limits
            DROP COLUMN user_daily_requests,
            DROP COLUMN global_concurrency,
            DROP COLUMN named_only
        """
    )
    op.execute("DROP INDEX uq_agent_operator_model_connections_default")
    op.execute(
        """
        ALTER TABLE agent_operator_model_connections
            DROP COLUMN default_model,
            DROP COLUMN is_default,
            DROP COLUMN end_user_header,
            DROP COLUMN user_concurrency,
            DROP COLUMN user_daily_budget_microusd
        """
    )
    op.execute("DROP TABLE agent_operator_model_user_limits")
    op.execute("DROP TABLE agent_operator_model_user_access")
    op.execute("DROP TABLE agent_operator_user_budgets")


def downgrade() -> None:
    """Put the columns, the index and the tables back, empty or at their defaults."""
    op.execute(
        """
        CREATE TABLE agent_operator_model_user_limits (
            operator_connection_id TEXT NOT NULL
                REFERENCES agent_operator_model_connections (id),
            user_id TEXT NOT NULL,
            model TEXT NOT NULL,
            daily_requests INTEGER CHECK (daily_requests >= 0),
            PRIMARY KEY (operator_connection_id, user_id, model)
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_agent_operator_model_user_limits_user "
        "ON agent_operator_model_user_limits (user_id)"
    )
    op.execute(
        """
        CREATE TABLE agent_operator_model_user_access (
            operator_connection_id TEXT NOT NULL
                REFERENCES agent_operator_model_connections (id),
            user_id TEXT NOT NULL,
            model TEXT NOT NULL,
            offered BOOLEAN NOT NULL,
            PRIMARY KEY (operator_connection_id, user_id, model)
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_agent_operator_model_user_access_user "
        "ON agent_operator_model_user_access (user_id)"
    )
    op.execute(
        """
        CREATE TABLE agent_operator_user_budgets (
            operator_connection_id TEXT NOT NULL
                REFERENCES agent_operator_model_connections (id),
            user_id TEXT NOT NULL,
            daily_budget_microusd BIGINT NOT NULL CHECK (daily_budget_microusd >= 0),
            PRIMARY KEY (operator_connection_id, user_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_agent_operator_user_budgets_user ON agent_operator_user_budgets (user_id)"
    )
    op.execute(
        """
        ALTER TABLE agent_operator_model_connections
            ADD COLUMN default_model TEXT,
            ADD COLUMN is_default BOOLEAN NOT NULL DEFAULT FALSE,
            ADD COLUMN end_user_header TEXT,
            ADD COLUMN user_concurrency INTEGER NOT NULL DEFAULT 4
                CHECK (user_concurrency BETWEEN 1 AND 64),
            ADD COLUMN user_daily_budget_microusd BIGINT
                CHECK (user_daily_budget_microusd >= 0)
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_agent_operator_model_connections_default "
        "ON agent_operator_model_connections ((TRUE)) WHERE is_default AND deleted_at IS NULL"
    )
    op.execute(
        """
        ALTER TABLE agent_operator_model_limits
            ADD COLUMN user_daily_requests INTEGER CHECK (user_daily_requests >= 0),
            ADD COLUMN global_concurrency INTEGER CHECK (global_concurrency >= 1),
            ADD COLUMN named_only BOOLEAN NOT NULL DEFAULT FALSE
        """
    )
