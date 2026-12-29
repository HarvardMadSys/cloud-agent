"""Add the sizes of texts, and what the requests of each attempt carried.

A span gets the size of its input and of its output, in characters and in estimated tokens. An
attempt that is over gets, beside its other totals, how many model requests its agents made, how
large they were and what the texts that they carried add up to. The Context view and the Context
part of the Usage page read these instead of the texts themselves.

The columns start empty. The records of an attempt give the values back, and they are written when
the attempt is converted from its events. So that this happens for the attempts converted before,
their logs are marked as older than their events. Until its turn comes, such an attempt's texts
count for nothing in the Context view. ``agent_attempt_context_profiles`` is no longer read or
written. The control plane this release replaces still does both, so it stays, and a downgrade finds
it as it was.

Each table is locked for as long as it takes to add empty columns, for which the revision waits at
most ``lock_timeout`` (five seconds) and otherwise fails with nothing changed. The downgrade drops
the columns.

Revision ID: 0205_context_totals
Revises: 0204_background_work_ids
"""

from __future__ import annotations

from alembic import op

revision = "0205_context_totals"
down_revision = "0204_background_work_ids"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"

_COLUMNS = {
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

#: The newest record of a log says how recent an event the log covers.
_CONVERT_AGAIN_SQL = """
    UPDATE agent_records AS newest SET stored_at = 'epoch'
    FROM (SELECT attempt_id, MAX(seq) AS seq FROM agent_records GROUP BY attempt_id) AS log
    WHERE newest.attempt_id = log.attempt_id AND newest.seq = log.seq
"""


def _alter(action: str) -> None:
    op.execute(_LOCK_TIMEOUT_SQL)
    for table, columns in _COLUMNS.items():
        actions = ", ".join(
            action.format(name=name, kind=kind) for name, kind in columns.items()
        )
        op.execute(f"ALTER TABLE {table} {actions}")


def upgrade() -> None:
    """Add the columns, empty, and mark the logs."""
    _alter("ADD COLUMN {name} {kind}")
    op.execute(_CONVERT_AGAIN_SQL)


def downgrade() -> None:
    """Drop the columns."""
    _alter("DROP COLUMN IF EXISTS {name}")
