"""Add an attempt's trajectory: the log of its records, and the spans they add up to.

``agent_records`` holds what a turn did, one row per record, in the order it was stored. ``seq``
counts the records of one attempt from 1; whoever appends holds the lock of the attempt's row, so
the pair is a complete cursor. ``no`` is the span a record is about, and ``value`` the rest of it as
``write_record`` gives it. Rows are added and never changed.

``agent_spans`` holds what a span's records add up to: when it ran, how it ended and its facts, but
none of its text. It is written in the transaction that stores the records and can be made again
from them.

Both refer to the attempt only. A reference to the turn would lock it before its conversation,
against the order every writer keeps.

The tables start empty, and the control plane this release replaces neither reads nor writes them.
Creating them takes a ``SHARE ROW EXCLUSIVE`` lock on ``agent_attempts`` for the references, for
which the revision waits at most ``lock_timeout`` (five seconds) and otherwise fails with nothing
changed. The downgrade drops both, and what they hold.

Revision ID: 0193_trajectory
Revises: 0192_trajectory_times
"""

from __future__ import annotations

from alembic import op

revision = "0193_trajectory"
down_revision = "0192_trajectory_times"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"

#: ``stored_at`` is read from the clock, not from the start of the transaction: records are written
#: one after another under the attempt's row lock, so their times are in the order of ``seq``.
_RECORDS_SQL = """
    CREATE TABLE agent_records (
        attempt_id BIGINT NOT NULL,
        seq INTEGER NOT NULL,
        no INTEGER NOT NULL,
        record TEXT NOT NULL,
        at TIMESTAMPTZ,
        stored_at TIMESTAMPTZ DEFAULT clock_timestamp() NOT NULL,
        value JSONB NOT NULL,
        CONSTRAINT agent_records_seq_check CHECK (seq > 0),
        CONSTRAINT agent_records_record_check
            CHECK (record IN ('open', 'grow', 'note', 'end')),
        CONSTRAINT agent_records_pkey PRIMARY KEY (attempt_id, seq),
        CONSTRAINT agent_records_attempt_id_fkey
            FOREIGN KEY (attempt_id) REFERENCES agent_attempts(id) ON DELETE CASCADE
    )
"""

#: The fill factor leaves room on a page for the row a span's end writes.
_SPANS_SQL = """
    CREATE TABLE agent_spans (
        attempt_id BIGINT NOT NULL,
        no INTEGER NOT NULL,
        kind TEXT NOT NULL,
        name TEXT,
        parent INTEGER NOT NULL,
        agent INTEGER,
        state TEXT NOT NULL,
        started_at TIMESTAMPTZ,
        duration_ms BIGINT,
        clock TEXT NOT NULL,
        facts JSONB NOT NULL,
        opened INTEGER NOT NULL,
        ended INTEGER,
        CONSTRAINT agent_spans_kind_check CHECK (kind IN ('attempt', 'stage', 'answer', 'thinking',
            'text', 'tool', 'message', 'request', 'process', 'event')),
        CONSTRAINT agent_spans_state_check
            CHECK (state IN ('open', 'done', 'failed', 'stopped')),
        CONSTRAINT agent_spans_clock_check CHECK (clock IN ('exact', 'read', 'stored')),
        CONSTRAINT agent_spans_duration_ms_check CHECK (duration_ms >= 0),
        CONSTRAINT ck_agent_spans_attempt CHECK ((no = 0) = (kind = 'attempt')),
        CONSTRAINT ck_agent_spans_ended CHECK ((state = 'open') = (ended IS NULL)),
        CONSTRAINT agent_spans_pkey PRIMARY KEY (attempt_id, no),
        CONSTRAINT agent_spans_attempt_id_fkey
            FOREIGN KEY (attempt_id) REFERENCES agent_attempts(id) ON DELETE CASCADE
    ) WITH (fillfactor='90')
"""


def upgrade() -> None:
    """Create the log and its spans, both empty."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(_RECORDS_SQL)
    op.execute(_SPANS_SQL)


def downgrade() -> None:
    """Drop both."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("DROP TABLE IF EXISTS agent_spans, agent_records")
