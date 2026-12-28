"""Which events one page of a conversation's log holds.

An agent's answer is stored twice: as the pieces streamed while the model wrote it, and as the
complete message that replaces them. A page can leave out the pieces that show nothing once the
message is read, which are most of the log.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.domain.execution import TERMINAL_STATES

if TYPE_CHECKING:
    from collections.abc import Sequence

#: Picks ``page``, the ids of the first ``$3`` events of thread ``$1`` after event ``$2``.
#:
#: The ids are picked first (issue #810): the events of a thread are interleaved with every other
#: thread's in ``agent_job_events``, so ordering the full remaining scan fetched nearly every heap
#: row to keep the first page's worth. Only the picked rows' payloads are fetched.
#:
#: They are picked per job, on the ``(job_id, id)`` index, so that a page costs about its own size:
#: ordering all of the thread's remaining ids made every page cost the rest of the thread, and
#: reading a long history quadratic.
#:
#: - ``bound`` caps the page. Any ``$3`` of the thread's ids after the cursor put the page at or
#:   below the largest of them; it takes them turn by turn from the cursor's turn (from the first
#:   turn when the cursor is 0), where the next ids normally are. It is NULL, and nothing is
#:   capped, when those turns hold fewer, or when the cursor is not one of the thread's events.
#: - ``page`` takes each job's first ``$3`` ids after the cursor, under the cap, then the first
#:   ``$3`` of all of those. Each id of the page is among its own job's first ``$3``, so this is
#:   the page an ordered read of every remaining id gives. Every job is probed, because an earlier
#:   turn can write an event after a later turn's.
THREAD_PAGE_SQL = """
    WITH bound AS MATERIALIZED (
        SELECT CASE WHEN count(*) = $3 THEN max(taken.id) END AS id
        FROM (
            SELECT own.id
            FROM agent_jobs j
            CROSS JOIN LATERAL (
                SELECT own.id
                FROM agent_job_events own
                WHERE own.job_id = j.id AND own.id > $2
                ORDER BY own.id
                LIMIT $3
            ) own
            WHERE j.thread_id = $1
              AND j.turn_no >= COALESCE(
                  (
                      SELECT c.turn_no
                      FROM agent_job_events ce
                      JOIN agent_jobs c ON c.id = ce.job_id
                      WHERE ce.id = $2 AND c.thread_id = $1
                  ),
                  CASE WHEN $2 = 0 THEN 1 END
              )
            ORDER BY j.turn_no
            LIMIT $3
        ) taken
    ),
    page AS MATERIALIZED (
        SELECT e.id
        FROM agent_jobs j
        CROSS JOIN LATERAL (
            SELECT own.id
            FROM agent_job_events own
            WHERE own.job_id = j.id AND own.id > $2
              AND own.id <= COALESCE((SELECT id FROM bound), 9223372036854775807)
            ORDER BY own.id
            LIMIT $3
        ) e
        WHERE j.thread_id = $1
        ORDER BY e.id
        LIMIT $3
    )
"""

#: How many events are looked at before the rest is left to the next page.
SCAN_EVENTS = 1000
MAX_SCANS = 10

#: A complete message of the conversation's own agent, which takes the place of its pieces.
_ANSWER_SQL = """
    e.event_type = 'message'
    AND jsonb_typeof(e.payload->'preview_id') = 'string'
    AND jsonb_typeof(e.payload->'stream_state') IS DISTINCT FROM 'string'
    AND COALESCE(e.payload->>'parent_tool_use_id', '') = ''
    AND COALESCE(e.payload->>'agent_thread_id', '') = ''
"""

_SCAN_SQL = f"""
    {THREAD_PAGE_SQL}
    SELECT e.id, e.job_id, e.attempt_id,
           piece.preview_id AS piece_of,
           piece.delta,
           CASE WHEN {_ANSWER_SQL} THEN e.payload->>'preview_id' END AS answer_of
    FROM page
    JOIN agent_job_events e USING (id)
    JOIN agent_jobs j ON j.id = e.job_id
    LEFT JOIN LATERAL (
        SELECT e.payload->>'preview_id' AS preview_id, e.payload->>'delta' AS delta
        WHERE e.event_type = 'raw'
          AND j.state = ANY($4::text[])
          AND e.payload->>'protocol' = 'reply-preview'
          AND jsonb_typeof(e.payload->'preview_id') = 'string'
          AND jsonb_typeof(e.payload->'delta') = 'string'
    ) piece ON TRUE
    ORDER BY e.id
"""

_LATER_ANSWERS_SQL = f"""
    SELECT e.attempt_id, e.payload->>'preview_id' AS preview_id, MAX(e.id) AS id
    FROM agent_job_events e
    WHERE e.job_id = ANY($1::text[]) AND e.id > $2 AND {_ANSWER_SQL}
    GROUP BY 1, 2
"""

_Answer = tuple[int, str]


class ShownEvents:
    """One page's search for the events that show something, from a cursor on."""

    def __init__(self, conn: Any, thread_id: str, after_id: int) -> None:
        """``after_id`` is the last event the reader has."""
        self._conn = conn
        self._thread_id = thread_id
        #: The last event looked at.
        self.cursor = after_id
        #: Whether events may follow the cursor.
        self.more = True
        self._answers: dict[_Answer, int] = {}
        #: The answers whose message was passed. A piece after it is its message's record.
        self._complete: set[_Answer] = set()
        self._searched: set[str] = set()

    async def next_ids(self) -> list[int]:
        """The ids to send of the next ``SCAN_EVENTS`` events."""
        rows = await self._conn.fetch(
            _SCAN_SQL, self._thread_id, self.cursor, SCAN_EVENTS, list(TERMINAL_STATES)
        )
        self.more = len(rows) == SCAN_EVENTS
        if not rows:
            return []
        self.cursor = rows[-1]["id"]
        await self._find_answers(rows)
        return self._shown(rows)

    async def _find_answers(self, rows: Sequence[Any]) -> None:
        """Learn where the answers of these pieces are complete, here or later in their turns."""
        for row in rows:
            if row["answer_of"] is not None:
                self._answers[row["attempt_id"], row["answer_of"]] = row["id"]
        jobs = {
            row["job_id"]
            for row in rows
            if row["piece_of"] is not None
            and self._answers.get((row["attempt_id"], row["piece_of"]), 0) < row["id"]
        } - self._searched
        if jobs:
            self._searched |= jobs
            for row in await self._conn.fetch(_LATER_ANSWERS_SQL, list(jobs), self.cursor):
                self._answers[row["attempt_id"], row["preview_id"]] = row["id"]

    def _shown(self, rows: Sequence[Any]) -> list[int]:
        """The ids without the pieces that show nothing beside their complete message.

        The first piece with text stays, because the answer keeps the place it began at. So does a
        piece that another event of the attempt follows: the step of that event is timed from it.
        What this read cannot tell, it keeps.
        """
        follower: dict[int, _Answer | None] = {}
        latest: dict[int, int] = {}
        for row in rows:
            attempt = row["attempt_id"]
            name = row["piece_of"] if row["piece_of"] is not None else row["answer_of"]
            if attempt in latest:
                follower[latest[attempt]] = None if name is None else (attempt, name)
            latest[attempt] = row["id"]

        begun: set[_Answer] = set()
        shown: list[int] = []
        for row in rows:
            if row["piece_of"] is not None:
                answer = (row["attempt_id"], row["piece_of"])
                if (
                    answer in begun
                    and answer not in self._complete
                    and follower.get(row["id"]) == answer
                    and self._answers.get(answer, 0) > row["id"]
                ):
                    continue
                # JavaScript also trims this mark, and a row begins with text it does not trim.
                if row["delta"].replace("\ufeff", "").strip():
                    begun.add(answer)
            elif row["answer_of"] is not None:
                self._complete.add((row["attempt_id"], row["answer_of"]))
            shown.append(row["id"])
        return shown
