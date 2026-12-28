"""Which events one page of a conversation's log holds.

An agent's answer is stored twice: as the pieces streamed while the model wrote it, and as the
complete message that replaces them. A page can leave out the pieces that show nothing once the
message is read, which are most of the log.
"""

from __future__ import annotations

from typing import Any

from cloud_agent.domain.execution import TERMINAL_STATES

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
    SELECT e.id, e.attempt_id,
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

_Answer = tuple[int, str]


class ShownEvents:
    """One page's search for the events that show something, from a cursor on.

    A piece is left out only from a page that has its message too: a page's reader may draw it
    before it has the next one, and must not draw an answer with holes.
    """

    def __init__(self, conn: Any, thread_id: str, after_id: int) -> None:
        """``after_id`` is the last event the reader has."""
        self._conn = conn
        self._thread_id = thread_id
        #: The last event looked at.
        self.cursor = after_id
        #: Whether events may follow the cursor.
        self.more = True
        self._rows: list[Any] = []
        #: The message of each piece left out.
        self._left_out: dict[int, int] = {}
        #: The messages whose pieces all stay.
        self._whole: set[int] = set()

    async def find(self, limit: int) -> None:
        """Look at the next events, until ``limit`` of them would be sent or many were seen."""
        for _ in range(MAX_SCANS):
            found = await self._conn.fetch(
                _SCAN_SQL, self._thread_id, self.cursor, SCAN_EVENTS, list(TERMINAL_STATES)
            )
            self.more = len(found) == SCAN_EVENTS
            if found:
                self._rows += found
                self.cursor = found[-1]["id"]
                self._decide()
            if not self.more or len(self._rows) - len(self._left_out) >= limit:
                return

    def ids(self) -> list[int]:
        """The ids to send of the events looked at."""
        return [row["id"] for row in self._rows if row["id"] not in self._left_out]

    def keeps_answers_whole(self, last: int) -> bool:
        """Whether a page that ends with event ``last`` has the message of every piece left out.

        If not, the pieces of those answers now stay, and :meth:`ids` has more of them.
        """
        cut = {message for piece, message in self._left_out.items() if piece <= last < message}
        if cut:
            self._whole |= cut
            self._decide()
        return not cut

    def _decide(self) -> None:
        """Find the pieces that show nothing beside their complete message.

        The first piece with text stays, because the answer keeps the place it began at. So does a
        piece that another event of the attempt follows: the step of that event is timed from it.
        """
        follower: dict[int, _Answer | None] = {}
        message_of: dict[int, int] = {}
        next_answer: dict[int, _Answer | None] = {}
        next_message: dict[_Answer, int] = {}
        for row in reversed(self._rows):
            answer = _answer(row)
            follower[row["id"]] = next_answer.get(row["attempt_id"])
            next_answer[row["attempt_id"]] = answer
            if answer is None:
                continue
            if row["piece_of"] is None:
                next_message[answer] = row["id"]
            elif answer in next_message:
                message_of[row["id"]] = next_message[answer]

        self._left_out = {}
        begun: set[_Answer] = set()
        #: The answers whose message was passed. A piece after it is its message's record.
        complete: set[_Answer] = set()
        for row in self._rows:
            answer = _answer(row)
            if answer is None:
                continue
            if row["piece_of"] is None:
                complete.add(answer)
                continue
            message = message_of.get(row["id"])
            if (
                answer in begun
                and answer not in complete
                and follower[row["id"]] == answer
                and message is not None
                and message not in self._whole
            ):
                self._left_out[row["id"]] = message
            # JavaScript also trims this mark, and a row begins with text it does not trim.
            elif row["delta"].replace("\ufeff", "").strip():
                begun.add(answer)


def _answer(row: Any) -> _Answer | None:
    """The answer that the event is a piece or the message of."""
    name = row["answer_of"] if row["piece_of"] is None else row["piece_of"]
    return None if name is None else (row["attempt_id"], name)
