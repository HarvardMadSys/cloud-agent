"""Add the sizes of texts, what the requests of each attempt carried, and the version of its log.

A span gets the size of its input and of its output, in characters and in estimated tokens. An
attempt that is over gets, beside its other totals, how many model requests its agents made, how
large they were and what the texts that they carried add up to. The Context view and the Context
part of the Usage page read these instead of the texts themselves.

``agent_attempts.log_version`` says which version of the event reader made the attempt's log. It is
0 for every attempt from before this revision, so the worker makes the logs of those that are over
again, newest first. That fills the new columns and names the work that calls left in the
background. An attempt keeps the log it has until then, and its texts count for nothing in the
Context view. The version goes when hosts write records themselves.

``agent_attempt_context_profiles`` is no longer read or written. The control plane this release
replaces still does both, so it stays, and a downgrade finds it as it was. That control plane serves
on this revision, and an attempt it claims or converts meanwhile is of version 0, too. What it
stores of a turn that the new release claimed lacks the sizes until the version is raised next.

Each table is locked for as long as it takes to add columns without rewriting a row, for which the
revision waits at most ``lock_timeout`` (five seconds) and otherwise fails with nothing changed. The
downgrade drops the columns.

Revision ID: 0207_context_totals
Revises: 0206_configuration_history_index
"""

from __future__ import annotations

from alembic import op

revision = "0207_context_totals"
down_revision = "0206_configuration_history_index"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"

_COLUMNS = {
    "agent_attempts": {"log_version": "INTEGER NOT NULL DEFAULT 0"},
    "agent_spans": {
        "input_chars": "INTEGER",
        "input_estimate": "INTEGER",
        "output_chars": "INTEGER",
        "output_estimate": "INTEGER",
    },
    "agent_attempt_totals": {
        "requests": "INTEGER",
        "subagent_requests": "INTEGER",
        "peak_prompt_tokens": "BIGINT",
        "latest_prompt_tokens": "BIGINT",
        "latest_request_at": "TIMESTAMPTZ",
        "context_window": "BIGINT",
        "compactions": "INTEGER",
        "recorded": "JSONB",
        "carried": "JSONB",
        "texts_cut": "BOOLEAN",
    },
}


def _alter(action: str) -> None:
    op.execute(_LOCK_TIMEOUT_SQL)
    for table, columns in _COLUMNS.items():
        actions = ", ".join(
            action.format(name=name, kind=kind) for name, kind in columns.items()
        )
        op.execute(f"ALTER TABLE {table} {actions}")


def upgrade() -> None:
    """Add the columns, all empty but the version, which is 0."""
    _alter("ADD COLUMN {name} {kind}")


def downgrade() -> None:
    """Drop the columns."""
    _alter("DROP COLUMN IF EXISTS {name}")
