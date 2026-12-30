"""What the model requests of an owner's conversation carried.

What the texts of a conversation add up to is read from their stored sizes. A text itself is read
only for its preview, or when its reader asks for it.
"""

from __future__ import annotations

import asyncio
from operator import attrgetter
from typing import TYPE_CHECKING, Any, Final, NamedTuple

from cloud_agent.domain.attempt_timing import WRITTEN_KINDS, AttemptTiming
from cloud_agent.domain.carried_context import PLATFORM
from cloud_agent.domain.conversation_context import (
    CarriedText,
    CarriedTexts,
    ContextMark,
    ContextOverview,
    ContextRequest,
    Conversation,
    ConversationTurn,
    LeftOut,
    RequestContext,
    Requests,
    SpanText,
    TurnAttempt,
    recorded_texts,
)
from cloud_agent.storage._sql.attempt_totals import (
    ATTEMPT_TIMES_SQL,
    CONTEXT_COLUMNS_SQL,
    JOIN_CONTEXT_SQL,
    STARTED_SQL,
    context_of_row,
)
from cloud_agent.storage._sql.context_steps import (
    CARRIED_SQL,
    COMPACTIONS_SQL,
    CONTEXT_STEPS_SQL,
)
from cloud_agent.storage._sql.rows import load_json
from cloud_agent.storage._sql.text_sizes import token_estimate_join_sql
from cloud_agent.storage._sql.timed_read import timed_read
from cloud_agent.storage._sql.trajectory import JOIN_LOG_SQL, OUTPUT_SQL

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    import asyncpg

    from cloud_agent.domain.conversation_context import Part, Side, Sources

#: The newest texts that one read lists. No model carries so many.
_MOST_TEXTS: Final = 20_000
#: The newest marks that one read lists.
_MOST_MARKS: Final = 10_000
_PREVIEW_CHARS: Final = 200
_LONGEST_S: Final = 10

_CONVERSATION_SQL: Final = f"""
    SELECT j.thread_id, j.id AS job_id, j.turn_no, j.created_at, j.runtime, j.model, j.state,
           j.fork_source_job_id IS NOT NULL AS copied,
           LENGTH(j.task_prompt) AS prompt_chars, prompt.tokens::bigint AS prompt_tokens,
           a.id AS attempt_id, {CONTEXT_COLUMNS_SQL}
    FROM agent_jobs asked
    JOIN agent_threads t ON t.id = asked.thread_id AND t.deleted_at IS NULL
    JOIN agent_jobs j ON j.thread_id = asked.thread_id AND j.user_id = asked.user_id
    {token_estimate_join_sql("COALESCE(j.task_prompt, '')", "prompt")}
    LEFT JOIN agent_attempts a ON a.job_id = j.id
    {JOIN_CONTEXT_SQL}
    WHERE asked.id = $1 AND asked.user_id = $2
    ORDER BY j.turn_no, j.id, a.attempt_no, a.id
"""

#: The requests of the attempts ``$1``. The end of an attempt is looked up for its last one alone.
#: ``OFFSET 0`` as in ``JOIN_LOG_SQL``.
_REQUESTS_SQL: Final = f"""
    SELECT r.attempt_id, r.no, r.place, r.compactions, r.carried, s.started_at AS at, s.facts,
           CASE WHEN s.started_at IS NOT NULL THEN GREATEST(0, COALESCE(
               LEAD({STARTED_SQL}) OVER (PARTITION BY r.attempt_id ORDER BY r.place),
               (SELECT MAX({STARTED_SQL} + COALESCE(duration_ms, 0)) FROM agent_spans
                WHERE attempt_id = r.attempt_id AND kind NOT IN ('process', 'stage'))
           ) - {STARTED_SQL}) END AS step_ms
    FROM ({CARRIED_SQL.format(spans="s.attempt_id = ANY($1::bigint[])")}) AS r
    JOIN LATERAL (
        SELECT started_at, facts FROM agent_spans
        WHERE attempt_id = r.attempt_id AND no = r.no OFFSET 0
    ) AS s ON TRUE
"""


def _marks_sql(which: str, data: str) -> str:
    """The newest ``$2`` events ``s`` of the attempts ``$1`` that ``which`` picks, oldest first.

    They are picked before the log is read for ``data`` of ``said``, what each told by name.
    """
    return f"""
        SELECT s.attempt_id, s.no, s.name, s.place, s.started_at AS at,
               s.output_chars AS chars, s.output_estimate AS tokens, s.compacts, {data} AS data
        FROM (
            SELECT s.*, COALESCE(s.ended, s.opened) AS place,
                   s.kind = 'event' AND s.state = 'done' AND s.name IN {COMPACTIONS_SQL}
                       AS compacts
            FROM agent_spans s
            WHERE s.attempt_id = ANY($1::bigint[]) AND s.agent IS NULL AND ({which})
            ORDER BY s.attempt_id DESC, place DESC
            LIMIT $2
        ) AS s
        {JOIN_LOG_SQL}
        CROSS JOIN LATERAL (
            SELECT COALESCE(opening.value->'data', '{{}}')
                || COALESCE(ending.value->'data', '{{}}') AS data
            OFFSET 0
        ) AS said
        ORDER BY s.attempt_id, s.place
    """


_CHANGES_SQL: Final = _marks_sql(
    f"""
        s.kind = 'event' AND (
            s.name IN ('context_injection', 'context_prune', 'init')
            OR s.name IN {COMPACTIONS_SQL} OR STARTS_WITH(s.name, '{PLATFORM}')
        ) OR s.kind = 'tool' AND s.name IN ('EnterPlanMode', 'ExitPlanMode')
    """,
    """JSONB_STRIP_NULLS(JSONB_BUILD_OBJECT(
        'source', said.data->'source', 'label', said.data->'label', 'tool', said.data->'tool',
        'chars', said.data->'chars', 'names', said.data->'names', 'items', said.data->'items',
        'compaction', said.data->'compaction',
        'permission_mode', said.data->'harness'->'permission_mode'
    ))""",
)
_REPORTS_SQL: Final = _marks_sql(
    f"""
        s.kind = 'event' AND (s.name IN ('init', 'context_snapshot', 'request_prefix')
                              OR s.name IN {COMPACTIONS_SQL})
    """,
    """JSONB_STRIP_NULLS(JSONB_BUILD_OBJECT(
        'harness', said.data->'harness', 'snapshot', said.data->'snapshot',
        'prefix', said.data->'prefix'
    ))""",
)

#: The reports of the request meter in the newest of the attempts ``$1`` that has any.
_PREFIXES_SQL: Final = f"""
    SELECT (opening.value->'data'->'prefix') - 'entries' AS prefix
    FROM agent_spans s {JOIN_LOG_SQL}
    WHERE s.kind = 'event' AND s.name = 'request_prefix' AND s.attempt_id = (
        SELECT MAX(attempt_id) FROM agent_spans
        WHERE attempt_id = ANY($1::bigint[]) AND kind = 'event' AND name = 'request_prefix'
    ) AND JSONB_TYPEOF(opening.value->'data'->'prefix') = 'object'
    ORDER BY s.no
"""

#: The newest ``$4`` texts of the attempts ``$1``, each after ``$2`` compactions and before the
#: place ``$3`` if there is one. An output that stands at the place of its call's input is newer.
_TEXTS_SQL: Final = f"""
    SELECT {", ".join(f"steps.{name}" for name in CarriedText._fields)}
    FROM ({CONTEXT_STEPS_SQL.format(spans="s.attempt_id = ANY($1::bigint[])")}) AS steps
    JOIN UNNEST($1::bigint[], $2::integer[], $3::integer[]) AS part(attempt_id, compactions, before)
        ON part.attempt_id = steps.attempt_id AND part.compactions = steps.compactions
           AND (part.before IS NULL OR steps.place < part.before)
    WHERE steps.side <> 'request' AND steps.chars > 0
    ORDER BY steps.attempt_id DESC, steps.place DESC, steps.side DESC
    LIMIT $4
"""

#: How many texts of the attempts ``$1`` a request did not carry: those from before their last
#: compaction, those of subagents, and what its own answer ``$4`` in the attempt ``$5`` wrote.
_LEFT_OUT_SQL: Final = f"""
    SELECT (
        SELECT COUNT(*)
        FROM ({CONTEXT_STEPS_SQL.format(spans="s.attempt_id = ANY($1::bigint[])")}) AS steps
        JOIN UNNEST($1::bigint[], $2::integer[]) AS part(attempt_id, compactions)
            ON part.attempt_id = steps.attempt_id AND part.compactions > steps.compactions
        WHERE steps.side <> 'request' AND steps.chars > 0 AND NOT steps.platform
    ) AS compacted, (
        SELECT COUNT(*) FILTER (WHERE s.input_chars > 0) + COUNT(*) FILTER (WHERE s.output_chars > 0)
        FROM agent_spans s
        JOIN UNNEST($1::bigint[], $3::integer[]) AS part(attempt_id, before)
            ON part.attempt_id = s.attempt_id AND (part.before IS NULL OR s.opened < part.before)
        WHERE s.agent IS NOT NULL
    ) AS subagent, (
        SELECT COUNT(*) FROM agent_spans s
        WHERE s.attempt_id = $5 AND s.parent = $4 AND s.agent IS NULL
              AND CASE s.kind WHEN 'tool' THEN s.input_chars > 0
                              WHEN 'text' THEN s.output_chars > 0
                              WHEN 'thinking' THEN s.output_chars > 0 END
    ) AS own_output
"""


def _side_sql(side: str) -> str:
    return f"CASE {side} WHEN 'input' THEN opening.value->>'input' ELSE {OUTPUT_SQL} END"


#: ``OFFSET 0`` as in ``JOIN_LOG_SQL``.
_PREVIEWS_SQL: Final = f"""
    SELECT asked.key, LEFT({_side_sql("asked.side")}, {_PREVIEW_CHARS}) AS preview
    FROM UNNEST($1::text[], $2::bigint[], $3::integer[], $4::text[])
             AS asked(key, attempt_id, no, side)
    JOIN LATERAL (
        SELECT * FROM agent_spans WHERE attempt_id = asked.attempt_id AND no = asked.no OFFSET 0
    ) AS s ON TRUE
    {JOIN_LOG_SQL}
    UNION ALL
    SELECT id, LEFT(task_prompt, {_PREVIEW_CHARS}) FROM agent_jobs WHERE id = ANY($5::text[])
"""

_TEXT_SQL: Final = f"""
    SELECT s.kind, s.name, COALESCE(LENGTH(whole.text), 0) AS chars,
           COALESCE(SUBSTR(whole.text, $6 + 1, $7), '') AS text,
           COALESCE((s.facts->($5 || '_truncated'))::boolean, FALSE) AS cut
    FROM agent_jobs asked
    JOIN agent_threads t ON t.id = asked.thread_id AND t.deleted_at IS NULL
    JOIN agent_attempts a ON a.id = $3 AND a.thread_id = asked.thread_id
    JOIN agent_spans s ON s.attempt_id = a.id AND s.no = $4
    {JOIN_LOG_SQL}
    CROSS JOIN LATERAL (SELECT {_side_sql("$5::text")} AS text OFFSET 0) AS whole
    WHERE asked.id = $1 AND asked.user_id = $2
"""


class PostgresConversationContexts:
    """Reads one conversation, named by any of its turns.

    Every answer comes from one moment, and one that takes too long is given up. It is None for a conversation that is not the user's or was
    deleted, and for a request or a text that is not in it.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    async def overview(self, job_id: str, *, user_id: str, newest: int) -> ContextOverview | None:
        """The conversation with its ``newest`` requests."""
        async with timed_read(self._pool, seconds=_LONGEST_S) as conn:
            conversation = await _conversation(conn, job_id, user_id)
            if conversation is None:
                return None
            attempts = conversation.attempts
            total = conversation.requests
            # The one before the first says how much that one added.
            requests = await _requests(conn, conversation, total - newest - 1, total - 1)
            kept = [turn.attempts[-1].id for turn in conversation.turns if turn.attempts]
            return ContextOverview(
                conversation=conversation,
                requests=requests,
                largest=await _largest(conn, conversation, requests),
                marks=await _marks(conn, _CHANGES_SQL, [each.id for _, each in attempts]),
                prefixes=[
                    load_json(row["prefix"]) for row in await conn.fetch(_PREFIXES_SQL, kept)
                ],
            )

    async def carried(
        self, job_id: str, *, user_id: str, first: int, last: int
    ) -> CarriedTexts | None:
        """The texts that the requests with the indices ``first`` to ``last`` carried."""
        async with timed_read(self._pool, seconds=_LONGEST_S) as conn:
            conversation = await _conversation(conn, job_id, user_id)
            if conversation is None:
                return None
            requests = await _requests(conn, conversation, first, last)
            wanted = range(first, last + 1)
            return await _texts(conn, requests, [i for i in wanted if i in requests.indices])

    async def request(
        self, job_id: str, *, user_id: str, answer: tuple[int, int], previews: int
    ) -> RequestContext | None:
        """The request that ``answer`` answered, with a preview of its ``previews`` largest texts."""
        attempt_id, no = answer
        async with timed_read(self._pool, seconds=_LONGEST_S) as conn:
            conversation = await _conversation(conn, job_id, user_id)
            if conversation is None or attempt_id not in conversation.places:
                return None
            first = conversation.first_request(attempt_id)
            _, attempt = conversation.attempts[conversation.places[attempt_id]]
            last = first + attempt.totals.requests - 1
            requests = await _requests(conn, conversation, first - 1, last)
            asked = (attempt_id, no)
            index = next(
                (i for i in requests.indices if (requests[i].attempt_id, requests[i].no) == asked),
                None,
            )
            if index is None:
                return None
            carried = await _texts(conn, requests, [index])
            return RequestContext(
                index=index,
                carried=carried,
                previews=await _previews(conn, carried, carried.sources[index], previews),
                left_out=await _left_out(
                    conn, requests[index], carried.sources[index], conversation
                ),
                marks=await _marks(conn, _REPORTS_SQL, [attempt_id]),
            )

    async def times(self, job_id: str, *, user_id: str) -> list[AttemptTiming] | None:
        """What the time of each attempt went to, for those that recorded any."""
        async with timed_read(self._pool, seconds=_LONGEST_S) as conn:
            conversation = await _conversation(conn, job_id, user_id)
            if conversation is None:
                return None
            rows = await conn.fetch(ATTEMPT_TIMES_SQL, list(conversation.places))
        return [
            AttemptTiming(
                started=row["started"],
                ended=row["ended"],
                tools=[(start, end) for start, end in row["tools"]],
                tool_calls=row["tool_calls"],
                untimed_tool_calls=row["untimed_tool_calls"],
                written={kind: (row[f"{kind}_ms"], row[kind]) for kind in WRITTEN_KINDS},
            )
            for row in rows
        ]

    async def text(
        self,
        job_id: str,
        *,
        user_id: str,
        span: tuple[int, int],
        side: Side,
        offset: int,
        limit: int,
    ) -> SpanText | None:
        """``limit`` characters after the first ``offset`` of what a span was given or gave."""
        async with timed_read(self._pool, seconds=_LONGEST_S) as conn:
            row = await conn.fetchrow(_TEXT_SQL, job_id, user_id, *span, side, offset, limit)
        return SpanText(**row) if row is not None else None


class _Asked(NamedTuple):
    """A text whose beginning is shown."""

    key: str
    attempt_id: int
    no: int
    side: Side


async def _conversation(conn: Any, job_id: str, user_id: str) -> Conversation | None:
    rows = await conn.fetch(_CONVERSATION_SQL, job_id, user_id)
    if not rows:
        return None
    attempts: dict[str, list[TurnAttempt]] = {}
    for row in rows:
        listed = attempts.setdefault(row["job_id"], [])
        if row["attempt_id"] is not None:
            listed.append(TurnAttempt(id=row["attempt_id"], totals=context_of_row(row)))
    turns = {
        row["job_id"]: ConversationTurn(
            job_id=row["job_id"],
            turn_no=row["turn_no"],
            created_at=row["created_at"],
            runtime=row["runtime"],
            model=row["model"],
            state=row["state"],
            copied=row["copied"],
            prompt_chars=row["prompt_chars"] or 0,
            prompt_tokens=row["prompt_tokens"],
            attempts=attempts[row["job_id"]],
        )
        for row in rows
    }
    return Conversation(rows[0]["thread_id"], list(turns.values()))


async def _requests(conn: Any, conversation: Conversation, first: int, last: int) -> Requests:
    """Every request of the attempts that have those from ``first`` to ``last``."""
    first = max(first, 0)
    attempts = conversation.attempts_of(first, last) if first <= last else []
    rows = await conn.fetch(_REQUESTS_SQL, attempts) if attempts else []
    # A thread, because a long conversation has thousands.
    listed = await asyncio.to_thread(lambda: [_request_of_row(row) for row in rows])
    listed.sort(key=lambda request: (conversation.places[request.attempt_id], request.place))
    return Requests(conversation, listed)


def _request_of_row(row: Any) -> ContextRequest:
    return ContextRequest(**dict(row) | {"facts": load_json(row["facts"])})


async def _largest(conn: Any, conversation: Conversation, requests: Requests) -> Requests | None:
    """The requests of the first attempt that has the largest, and the one before them."""
    sized = [each for _, each in conversation.attempts if each.totals.peak_prompt_tokens]
    if not sized:
        return None
    attempt = max(sized, key=lambda each: each.totals.peak_prompt_tokens or 0)
    first = conversation.first_request(attempt.id)
    if max(first - 1, 0) in requests.indices:
        return requests
    return await _requests(conn, conversation, first - 1, first + attempt.totals.requests - 1)


async def _marks(conn: Any, statement: str, attempts: Sequence[int]) -> list[ContextMark]:
    rows = await conn.fetch(statement, attempts, _MOST_MARKS)
    return [ContextMark(**dict(row) | {"data": load_json(row["data"])}) for row in rows]


async def _texts(conn: Any, requests: Requests, indices: Iterable[int]) -> CarriedTexts:
    """What the requests at ``indices`` carried. Attempts that several carried are read once."""
    sources = {index: requests.conversation.sources_of(requests[index]) for index in indices}
    until: dict[tuple[int, int], int | None] = {}
    for part in (part for found in sources.values() for part in found.parts):
        key = (part.attempt_id, part.compactions)
        known = until.get(key, 0)
        until[key] = None if known is None or part.before is None else max(known, part.before)
    rows = await conn.fetch(
        _TEXTS_SQL,
        [attempt_id for attempt_id, _ in until],
        [compactions for _, compactions in until],
        list(until.values()),
        _MOST_TEXTS + 1,
    )
    texts: dict[tuple[int, int], list[CarriedText]] = {}
    for row in reversed(rows[:_MOST_TEXTS]):
        text = CarriedText(*row)
        texts.setdefault((text.attempt_id, text.compactions), []).append(text)
    return CarriedTexts(
        requests=requests, sources=sources, texts=texts, capped=len(rows) > _MOST_TEXTS
    )


async def _previews(
    conn: Any, carried: CarriedTexts, sources: Sources, most: int
) -> Mapping[str, str]:
    """The beginnings of the ``most`` largest texts, and of the prompts."""
    texts = [text for held in carried.texts.values() for text in held if not text.platform]
    largest = sorted(texts, key=attrgetter("tokens"), reverse=True)[:most]
    asked = [_Asked(text.key, text.attempt_id, text.no, text.side) for text in largest]
    rows = await conn.fetch(
        _PREVIEWS_SQL,
        *(list(column) for column in zip(*asked, strict=True)) if asked else ([], [], [], []),
        [turn.job_id for turn in sources.prompts],
    )
    return {row["key"]: row["preview"] or "" for row in rows}


async def _left_out(
    conn: Any, request: ContextRequest, sources: Sources, conversation: Conversation
) -> LeftOut:
    parts: Sequence[Part] = sources.parts
    row = await conn.fetchrow(
        _LEFT_OUT_SQL,
        [part.attempt_id for part in parts],
        [part.compactions for part in parts],
        [part.before for part in parts],
        request.no,
        request.attempt_id,
    )
    held = {part.attempt_id for part in parts}
    asking = parts[-1].turn
    earlier = conversation.attempts[: conversation.places[request.attempt_id] + 1]
    replaced = [
        attempt.totals
        for turn, attempt in earlier
        if attempt.id not in held and (turn is asking or conversation.is_superseded(attempt.id))
    ]
    older = [
        attempt.totals
        for turn, attempt in earlier
        if attempt.id not in held
        and turn is not asking
        and not conversation.is_superseded(attempt.id)
    ]
    turns = conversation.turns[: conversation.turns.index(asking) + 1]
    prompts = sum(not turn.copied for turn in turns) - len(sources.prompts)
    return LeftOut(
        compacted=row["compacted"] + sum(map(recorded_texts, older)) + prompts,
        superseded_attempts=sum(map(recorded_texts, replaced)),
        subagent=row["subagent"],
        this_request_output=row["own_output"],
    )
