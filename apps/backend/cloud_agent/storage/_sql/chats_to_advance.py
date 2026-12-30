"""Which chats the periodic sweep looks at: those whose next turn no request started."""

from __future__ import annotations

UNLEASED_WAKEUP_SQL = "(w.lease_expires_at IS NULL OR w.lease_expires_at < clock_timestamp())"
#: Of a wakeup ``w``: it waits for no turn, and for no time a failure put it off to.
TIME_TO_JUDGE_SQL = """w.waiting_job_id IS NULL
          AND w.not_before <= NOW()"""
#: Of a wakeup ``w``: it may be judged now, but for its owner's limit on queued turns.
DUE_WAKEUP_SQL = f"""w.state = 'pending'
          AND {TIME_TO_JUDGE_SQL}
          AND {UNLEASED_WAKEUP_SQL}"""

#: Chats with a goal to judge.
_GOALS_SQL = f"""
        SELECT w.thread_id AS id FROM agent_goal_wakeups w
        WHERE {DUE_WAKEUP_SQL} AND ($2::text IS NULL OR w.thread_id > $2)"""

#: A ``WITH`` list of each owner's chats that have a goal to judge, the longest due first. The rank
#: is among all of them, also those before a page, or each page would name other ones as first.
GOALS_BY_OWNER_SQL = f"""
    WITH goals AS (
        SELECT w.thread_id AS id, t.user_id,
               row_number() OVER (
                   PARTITION BY t.user_id ORDER BY min(w.not_before), min(w.created_at)
               ) AS nth
        FROM agent_goal_wakeups w
        LEFT JOIN agent_threads t ON t.id = w.thread_id
        WHERE {DUE_WAKEUP_SQL}
        GROUP BY w.thread_id, t.user_id
    )"""


def goals_with_room_sql(limit: str) -> str:
    """Of the chats in ``GOALS_BY_OWNER_SQL``, as many as their owners may queue turns for.

    ``limit`` is the parameter with the number of queued turns an owner may have. Each list is read
    once, whatever plan PostgreSQL picks. In a join it can read one of them again for each row of
    the other, so an owner's queued turns stand next to their chats in one list.
    """
    return f"""
        SELECT id FROM (
            SELECT id, nth, SUM(turns) OVER (PARTITION BY user_id) AS turns
            FROM (
                SELECT id, nth, user_id, 0 AS turns FROM goals
                UNION ALL
                SELECT NULL, NULL, user_id, count(*) FROM agent_jobs
                WHERE state = 'queued' AND EXISTS (SELECT 1 FROM goals) GROUP BY user_id
            ) of_one_owner
        ) beside
        WHERE nth <= {limit}::bigint - turns"""


#: Whether thread ``t``'s owner has room for another queued turn, of ``$3`` in all.
_OWNER_HAS_ROOM_SQL = """
                    AND t.user_id NOT IN (
                        SELECT user_id FROM agent_jobs WHERE state = 'queued'
                        GROUP BY user_id HAVING count(*) >= $3::bigint
                    )"""


def _messages_sql(has_room: str) -> str:
    """Chats with messages that a settlement would send, pause or put back in line.

    That compares a chat with its newest turn, which no index can hold, so every chat with a
    message is read, paused ones too. The states of live turns are named, since PostgreSQL uses the
    index of unfinished turns for no other condition. The chats with one are listed once: a join
    can read that list again for each chat.
    """
    return f"""
        SELECT t.id
        FROM (
            SELECT DISTINCT thread_id FROM agent_pending_messages
            WHERE $2::text IS NULL OR thread_id > $2
        ) waiting
        JOIN agent_threads t ON t.id = waiting.thread_id
        WHERE t.deleted_at IS NULL
          AND t.id NOT IN (SELECT thread_id FROM agent_jobs WHERE state IN ('queued', 'running'))
          AND (
                t.queue_settled_job_id IS DISTINCT FROM (
                    SELECT latest.id FROM agent_jobs latest
                    WHERE latest.thread_id = t.id
                    ORDER BY latest.turn_no DESC LIMIT 1
                )
                OR EXISTS (
                    SELECT 1 FROM agent_pending_messages stranded
                    WHERE stranded.thread_id = t.id AND stranded.state = 'sending'
                )
                OR (
                    t.queue_paused_reason IS NULL AND t.archived_at IS NULL
                    AND (
                        SELECT head.state FROM agent_pending_messages head
                        WHERE head.thread_id = t.id
                        ORDER BY head.position LIMIT 1
                    ) = 'queued'{has_room}
                )
          )"""


def chats_to_advance_sql(*, limited: bool) -> str:
    """The first ``$1`` such chats in the order of their ids, from past ``$2`` when given.

    With ``limited``, an owner may have ``$3`` turns queued.
    """
    with_room = f"{goals_with_room_sql('$3')} AND ($2::text IS NULL OR id > $2)"
    goals = with_room if limited else _GOALS_SQL
    messages = _messages_sql(_OWNER_HAS_ROOM_SQL if limited else "")
    return f"""{GOALS_BY_OWNER_SQL if limited else ""}
    SELECT id FROM ({goals}
        UNION{messages}
    ) due
    ORDER BY id
    LIMIT $1"""
