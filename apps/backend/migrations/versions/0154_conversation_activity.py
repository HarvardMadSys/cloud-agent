"""Keep each conversation's activity time on its row, for the conversation list.

The conversation list pages an owner's conversations by activity: the later of
a conversation's own ``updated_at`` and the newest ``updated_at`` among its
turns. Worked out as each page was read, it cost a probe of every conversation
the owner has, however many the page shows (#815).
``agent_threads.last_activity_at`` now holds that time, and is ``NULL`` while
the conversation has no turn, which the list leaves out as it did. Two partial
indexes hold the conversations the list shows, in its order, one per owner and
one per owner's repository, so a page is one range of one of them:
``idx_agent_threads_activity`` and ``idx_agent_threads_repo_activity``.

Triggers keep the column equal to that time whichever code path writes:
``agent_threads_track_activity`` and ``agent_threads_track_activity_moved``
work it out for a conversation being inserted, or whose ``updated_at`` (or the
column itself) changes, and ``agent_jobs_track_activity`` and
``agent_jobs_track_activity_moved`` work it out again for a turn's
conversation when a turn is inserted or deleted, or its ``updated_at`` or
conversation changes. It is worked out, not raised to the
newer time: a turn's ``updated_at`` is ``NOW()``, the start of the transaction
that writes it, so a later write can carry an earlier time, and the list's
order follows the turn's time as it stands. The turn's trigger locks the
conversation first and reads its turns in a statement of its own, which in
READ COMMITTED sees what every writer that held the conversation before it
committed; every writer of these tables runs in READ COMMITTED.

So a turn's write is now a write to its conversation, and a writer takes the
conversation before the turn, as the lock order in ``cloud_agent.storage``
already asks. The writers that did not are changed with this revision: a
claim, which holds its turn by then, waits for the turn's conversation at most
200 milliseconds at a time and never later than 0.8 of ``deadlock_timeout``
after it selected the turn, before an owner waiting for that turn would look
for a deadlock, and passes the turn over for the next one if the conversation
stays busy; the passes that fail queued turns or cancel stale automatic rounds
take the conversations first, ``SKIP LOCKED``; recording a pull request, an
activation released while its group ran out of restores, a round created
outside the goal controller, a Fork's finalization and an account's erasure
take the conversation first.

A change of ``last_activity_at`` alone no longer moves the conversation's
``revision``: ``agent_threads_bump_revision`` is replaced by one that compares
the row without it. The owner's open tabs hear of a turn's change from the
turn, as before, and a conversation's revision moves exactly as it did.

``pinned_at`` gains a check that it is later than ``-infinity``: it is only
ever ``NOW()``. The indexes order by ``COALESCE(pinned_at, '-infinity')``,
which is the list's ``pinned_at DESC NULLS LAST`` only for such a time.
Statistics of that expression, ``agent_threads_pin_key``, tell the planner how
many conversations are unpinned.

Locks: adding the column and the check, and filling the column, hold
``agent_threads`` ``ACCESS EXCLUSIVE``, which keeps it from being read too,
until that first transaction commits, and creating the turns' triggers keeps
turns from being written meanwhile. Filling the column reads every turn once
and writes every conversation that has one, so that time grows linearly with
both: about 6 seconds for 65,000 conversations and 80,000 turns, nearly all of
it the fill. ``CREATE OR REPLACE TRIGGER`` and statistics on an expression
need PostgreSQL 14 or later.
Each of these locks is waited for at most ``lock_timeout`` (five seconds): a
long transaction fails the migration, which rolls back with nothing changed.
The two indexes are then built ``CONCURRENTLY``, which writes go on during,
and the table is analyzed (a sample of at most 30,000 rows). An index build
waits for the transactions already running to finish; one interrupted leaves
an invalid index, which running the migration again drops and builds again,
as it does everything before it.

The control plane this release replaces works activity out from the turns, as
it did, and serves on this revision until its replacement does. Its claims and
sweeps write a turn before its conversation, and the triggers now write the
conversation too, so until it is replaced Postgres can abort one of such a
writer and a writer of the same conversation as a deadlock; a claim is tried
again at its host's next poll, and a sweep at its next pass.

The downgrade drops the triggers, their functions, the statistics, the
indexes, the check and the column, and puts the revision trigger back as it
was. It refuses nothing: the column is worked out from the turns, which stay.

Revision ID: 0154_conversation_activity
Revises: 0153_autoscaling_provider
"""

from __future__ import annotations

from alembic import op

revision = "0154_conversation_activity"
down_revision = "0153_autoscaling_provider"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"

#: The list's order, newest first when read backwards: pinned conversations by
#: when they were pinned, then the rest, each by activity, the id breaking ties.
#: Only conversations the list can show are in it.
_INDEXES = {
    "idx_agent_threads_activity": """
        ON agent_threads (user_id, (COALESCE(pinned_at, '-infinity'::timestamptz)),
                          last_activity_at, id)
        WHERE deleted_at IS NULL AND archived_at IS NULL AND last_activity_at IS NOT NULL
    """,
    "idx_agent_threads_repo_activity": """
        ON agent_threads (user_id, repo, (COALESCE(pinned_at, '-infinity'::timestamptz)),
                          last_activity_at, id)
        WHERE deleted_at IS NULL AND archived_at IS NULL AND last_activity_at IS NOT NULL
    """,
}

_REVISION_TRIGGER_SQL = """
    CREATE OR REPLACE TRIGGER agent_threads_bump_revision BEFORE UPDATE ON agent_threads
    FOR EACH ROW WHEN ({condition}) EXECUTE FUNCTION agent_bump_revision()
"""

#: Every column but the activity time, so that a change of that time alone does
#: not move the revision. Comparing the rows as JSON keeps a column added later
#: counted without naming it here; it is asked only of a write that moves the
#: activity time, and any other write is compared as before.
_CHANGED_BUT_ACTIVITY = (
    "old.* IS DISTINCT FROM new.* AND ("
    "old.last_activity_at IS NOT DISTINCT FROM new.last_activity_at"
    " OR (to_jsonb(old) - 'last_activity_at') IS DISTINCT FROM (to_jsonb(new) - 'last_activity_at'))"
)

_ACTIVITY_FUNCTION_SQL = r"""
    CREATE OR REPLACE FUNCTION agent_conversation_activity(
        conversation_id text, own_update timestamptz
    )
    RETURNS timestamptz
    LANGUAGE plpgsql STABLE AS $$
    DECLARE
        newest_turn timestamptz;
    BEGIN
        SELECT max(j.updated_at) INTO newest_turn
        FROM agent_jobs j
        WHERE j.thread_id = conversation_id;
        -- A conversation with no turn is not listed.
        IF newest_turn IS NULL THEN
            RETURN NULL;
        END IF;
        RETURN GREATEST(own_update, newest_turn);
    END;
    $$
"""

#: The conversation's own write. Its row is locked while this runs, and the
#: read below is a statement of its own, so it sees every turn whose
#: transaction committed before this one took the row.
_TRACK_CONVERSATION_SQL = r"""
    CREATE OR REPLACE FUNCTION agent_track_conversation_activity()
    RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
        SELECT agent_conversation_activity(NEW.id, NEW.updated_at) INTO NEW.last_activity_at;
        RETURN NEW;
    END;
    $$
"""

#: A turn's write. The conversation is locked first and read in a statement of
#: its own: a statement's snapshot is taken as it starts, so one that waited
#: for the lock would not see the turns its holder wrote. The column is written
#: only when it moves.
_TRACK_TURN_SQL = r"""
    CREATE OR REPLACE FUNCTION agent_track_turn_activity()
    RETURNS trigger
    LANGUAGE plpgsql AS $$
    DECLARE
        before_write text;
        after_write text;
        conversation text;
        stored timestamptz;
        activity timestamptz;
    BEGIN
        IF TG_OP <> 'INSERT' THEN
            before_write := OLD.thread_id;
        END IF;
        IF TG_OP <> 'DELETE' THEN
            after_write := NEW.thread_id;
        END IF;
        FOR conversation IN
            SELECT DISTINCT id FROM unnest(ARRAY[before_write, after_write]) AS ids(id)
            WHERE id IS NOT NULL
            ORDER BY id
        LOOP
            PERFORM 1 FROM agent_threads WHERE id = conversation FOR NO KEY UPDATE;
            SELECT t.last_activity_at, agent_conversation_activity(t.id, t.updated_at)
            INTO stored, activity
            FROM agent_threads t
            WHERE t.id = conversation;
            IF FOUND AND stored IS DISTINCT FROM activity THEN
                UPDATE agent_threads SET last_activity_at = activity WHERE id = conversation;
            END IF;
        END LOOP;
        RETURN NULL;
    END;
    $$
"""

_FUNCTIONS = {
    "agent_conversation_activity(text, timestamptz)": _ACTIVITY_FUNCTION_SQL,
    "agent_track_conversation_activity()": _TRACK_CONVERSATION_SQL,
    "agent_track_turn_activity()": _TRACK_TURN_SQL,
}

#: Each trigger with its table. Whether a row changed is asked of the rows
#: themselves, not of the columns an ``UPDATE`` names: a column a trigger
#: changes is not named.
_CONVERSATION_TRIGGERS = {
    "agent_threads_track_activity": """
        BEFORE INSERT ON agent_threads
        FOR EACH ROW EXECUTE FUNCTION agent_track_conversation_activity()
    """,
    "agent_threads_track_activity_moved": """
        BEFORE UPDATE ON agent_threads
        FOR EACH ROW
        WHEN (old.updated_at IS DISTINCT FROM new.updated_at
              OR old.last_activity_at IS DISTINCT FROM new.last_activity_at)
        EXECUTE FUNCTION agent_track_conversation_activity()
    """,
}
_TURN_TRIGGERS = {
    "agent_jobs_track_activity": """
        AFTER INSERT OR DELETE ON agent_jobs
        FOR EACH ROW EXECUTE FUNCTION agent_track_turn_activity()
    """,
    "agent_jobs_track_activity_moved": """
        AFTER UPDATE ON agent_jobs
        FOR EACH ROW
        WHEN (old.updated_at IS DISTINCT FROM new.updated_at
              OR old.thread_id IS DISTINCT FROM new.thread_id)
        EXECUTE FUNCTION agent_track_turn_activity()
    """,
}

#: How many conversations are unpinned, for the planner. It has no statistics
#: of a partial index's expression, and without these it takes an owner's
#: unpinned conversations for a handful and sorts them all rather than read a
#: page of an index in order.
_STATISTICS_SQL = """
    CREATE STATISTICS IF NOT EXISTS agent_threads_pin_key
    ON (COALESCE(pinned_at, '-infinity'::timestamptz)) FROM agent_threads
"""

#: What the list worked out on every read, written once.
_FILL_SQL = """
    UPDATE agent_threads t
       SET last_activity_at = GREATEST(t.updated_at, turns.newest_turn)
      FROM (
            SELECT thread_id, max(updated_at) AS newest_turn
            FROM agent_jobs
            GROUP BY thread_id
      ) turns
     WHERE turns.thread_id = t.id
"""


def upgrade() -> None:
    """Add the column, fill it, keep it current and index the list's order.

    Every step can run again over what an interrupted try left, so running the
    migration again finishes it.
    """
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        ALTER TABLE agent_threads
            ADD COLUMN IF NOT EXISTS last_activity_at TIMESTAMPTZ,
            DROP CONSTRAINT IF EXISTS agent_threads_pinned_at_check,
            ADD CONSTRAINT agent_threads_pinned_at_check
                CHECK (pinned_at > '-infinity'::timestamptz)
        """
    )
    # Before anything writes the column, or every conversation's revision moves.
    op.execute(_REVISION_TRIGGER_SQL.format(condition=_CHANGED_BUT_ACTIVITY))
    for function in _FUNCTIONS.values():
        op.execute(function)
    # The turns' triggers before the fill: creating them keeps turns from being
    # written until this commits, so none is written between the two.
    for name, definition in _TURN_TRIGGERS.items():
        op.execute(f"CREATE OR REPLACE TRIGGER {name} {definition}")
    op.execute(_FILL_SQL)
    # The conversation's own after it, which would otherwise work out once more
    # each row the fill writes. Adding the column locked the conversations
    # exclusively, so none is written meanwhile.
    for name, definition in _CONVERSATION_TRIGGERS.items():
        op.execute(f"CREATE OR REPLACE TRIGGER {name} {definition}")
    op.execute(_STATISTICS_SQL)
    # The running control plane writes conversations: the indexes are built
    # without holding its writes off, after the transaction above commits.
    with op.get_context().autocommit_block():
        for name, definition in _INDEXES.items():
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
            op.execute(f"CREATE INDEX CONCURRENTLY {name} {definition}")
    # Now rather than whenever autovacuum next gets to the table: until then
    # the planner has neither the new column's statistics nor these.
    op.execute("ANALYZE agent_threads")


def downgrade() -> None:
    """Drop all of it, and count every change in the revision again."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("DROP STATISTICS IF EXISTS agent_threads_pin_key")
    for name in _INDEXES:
        op.execute(f"DROP INDEX IF EXISTS {name}")
    for table, triggers in (
        ("agent_jobs", _TURN_TRIGGERS),
        ("agent_threads", _CONVERSATION_TRIGGERS),
    ):
        for name in triggers:
            op.execute(f"DROP TRIGGER IF EXISTS {name} ON {table}")
    for signature in _FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {signature}")
    op.execute(_REVISION_TRIGGER_SQL.format(condition="old.* IS DISTINCT FROM new.*"))
    op.execute(
        """
        ALTER TABLE agent_threads
            DROP CONSTRAINT IF EXISTS agent_threads_pinned_at_check,
            DROP COLUMN IF EXISTS last_activity_at
        """
    )
