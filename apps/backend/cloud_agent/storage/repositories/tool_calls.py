"""The calls of an owner's conversation that ran commands or worked on files.

The spans of a conversation's calls are picked first. Only then is the log read, by its key, for
what went into those calls and came out of them. Texts are cut, counted and outlined there, since a
call can have written or read a whole file.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Final, TypeVar

from cloud_agent.domain.tool_calls import (
    COMMAND_KIND,
    COMMAND_TOOLS,
    FILE_KINDS,
    FILE_TOOLS,
    CallOutput,
    CommandCall,
    ConversationCalls,
    FileCall,
    TextEdit,
    ToolCall,
)
from cloud_agent.storage._sql.rows import load_json
from cloud_agent.storage._sql.timed_read import timed_read
from cloud_agent.storage._sql.trajectory import JOIN_LOG_SQL, OUTPUT_SQL, span_of_row

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    import asyncpg

_Call = TypeVar("_Call")

_LONGEST_S: Final = 10


def _texts(values: Iterable[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


_CONVERSATION_SQL: Final = """
    SELECT j.thread_id,
           COUNT(DISTINCT j.id) FILTER (WHERE j.fork_source_job_id IS NULL) AS turns,
           COUNT(DISTINCT j.id) FILTER (WHERE j.fork_source_job_id IS NOT NULL) AS copied_turns,
           COUNT(a.id) AS attempts
    FROM agent_jobs asked
    JOIN agent_threads t ON t.id = asked.thread_id AND t.deleted_at IS NULL
    JOIN agent_jobs j ON j.thread_id = asked.thread_id AND j.user_id = asked.user_id
    LEFT JOIN agent_attempts a ON a.job_id = j.id
    WHERE asked.id = $1 AND asked.user_id = $2
    GROUP BY j.thread_id
"""


def _calls_sql(named: str, kinds: Iterable[str]) -> str:
    """The newest ``$3`` calls of conversation ``$1`` that ``named`` picks, and how many it has.

    An agent over ACP says the kind of a call in the record that opened it. The ``CASE`` keeps
    PostgreSQL from reading that record for the calls of the other runtimes.
    """
    return f"""(
        SELECT j.id AS job_id, j.turn_no, a.attempt_no, a.status AS attempt_status, s.*,
               COUNT(*) OVER () AS total
        FROM agent_jobs j
        JOIN agent_attempts a ON a.job_id = j.id
        JOIN agent_spans s ON s.attempt_id = a.id AND s.kind = 'tool'
        WHERE j.thread_id = $1 AND j.user_id = $2 AND j.fork_source_job_id IS NULL
          AND ({named} OR CASE WHEN j.runtime NOT IN ({_texts(COMMAND_TOOLS)}) THEN (
              SELECT r.value->'data'->>'kind' FROM agent_records r
              WHERE r.attempt_id = s.attempt_id AND r.seq = s.opened
          ) IN ({_texts(kinds)}) END)
        ORDER BY s.attempt_id DESC, s.opened DESC
        LIMIT $3
    )"""


#: What the call ``s`` was given. Without ``OFFSET 0`` the record would be unpacked again for each
#: use of it.
_GIVEN_SQL: Final = """
    JOIN LATERAL (
        SELECT r.value->'input' AS input, r.value->'data' AS data FROM agent_records r
        WHERE r.attempt_id = s.attempt_id AND r.seq = s.opened
        OFFSET 0
    ) AS given ON TRUE
"""

_COMMAND_PAIRS: Final = ", ".join(
    f"('{runtime}', '{name}')" for runtime, names in COMMAND_TOOLS.items() for name in names
)
_COMMANDS_SQL: Final = f"""
    SELECT s.*, LEFT(said.command, $4) AS command, LENGTH(said.command) AS command_chars,
           COALESCE(given.input->>'cwd', given.input->>'workdir') AS cwd,
           s.facts ? 'returned_ms' OR 'true' IN (
               given.input->>'run_in_background', given.input->>'background'
           ) AS background
    FROM {_calls_sql(f"(j.runtime, LOWER(s.name)) IN ({_COMMAND_PAIRS})", [COMMAND_KIND])} AS s
    {_GIVEN_SQL}
    CROSS JOIN LATERAL (
        SELECT CASE JSONB_TYPEOF(given.input) WHEN 'object'
               THEN COALESCE(given.input->>'command', given.input->>'cmd',
                             CASE WHEN given.data ? 'kind' THEN s.name END)
               ELSE given.input #>> '{{}}' END AS command
    ) AS said
    ORDER BY s.attempt_id DESC, s.opened DESC
"""

#: The ends of work in the background that attempts after ``$3`` told of, for the work ``$4``.
_LATER_ENDS_SQL: Final = """
    SELECT e.facts->>'call_id' AS call_id, e.facts->>'task_id' AS task_id, e.state
    FROM agent_jobs asked
    JOIN agent_jobs j ON j.thread_id = asked.thread_id AND j.user_id = asked.user_id
    JOIN agent_attempts a ON a.job_id = j.id AND a.id > $3
    JOIN agent_spans e ON e.attempt_id = a.id AND e.kind = 'event'
                      AND e.name = 'background_task_ended'
    WHERE asked.id = $1 AND asked.user_id = $2 AND e.facts->>'task_id' = ANY($4::text[])
"""

#: ``OFFSET 0`` as in ``JOIN_LOG_SQL``, and to put each output together once.
_OUTPUTS_SQL: Final = f"""
    SELECT LEFT(gave.output, $4) AS text, COALESCE(LENGTH(gave.output), 0) AS chars
    FROM UNNEST($1::bigint[], $2::integer[]) WITH ORDINALITY AS asked(attempt_id, no, place)
    LEFT JOIN LATERAL (
        SELECT s.* FROM agent_spans s
        JOIN agent_attempts a ON a.id = s.attempt_id
        JOIN agent_jobs j ON j.id = a.job_id AND j.user_id = $3
        WHERE s.attempt_id = asked.attempt_id AND s.no = asked.no
        OFFSET 0
    ) AS s ON TRUE
    {JOIN_LOG_SQL}
    CROSS JOIN LATERAL (SELECT {OUTPUT_SQL} AS output OFFSET 0) AS gave
    ORDER BY asked.place
"""


def _text(key: str, given: str = "given.input") -> str:
    """The argument ``key``, where it is a text."""
    return f"CASE JSONB_TYPEOF({given}->'{key}') WHEN 'string' THEN {given}->>'{key}' END"


def _first(*keys: str, given: str = "given.input") -> str:
    """The first text among ``keys``, the names that one argument has in different tools."""
    return f"COALESCE({', '.join(_text(key, given) for key in keys)})"


def _outline(text: str) -> str:
    """The lines of ``text``, each cut to what tells a header from an added or a removed line."""
    return f"""COALESCE((
        SELECT STRING_AGG(CASE WHEN line LIKE '*** %' THEN line ELSE LEFT(line, 4) END, E'\\n'
                          ORDER BY no)
        FROM STRING_TO_TABLE({text}, E'\\n') WITH ORDINALITY AS lines(line, no)
    ), LEFT({text}, 0))"""


def _numbered(*keys: str) -> str:
    """A side of a replacement as a number for each line, and null for an empty line."""
    side = _first(*keys, given="edit")
    return f"""CASE WHEN {side} IS NOT NULL THEN ARRAY(
        SELECT HASHTEXTEXTENDED(line, 0)
        FROM UNNEST(STRING_TO_ARRAY({side}, E'\\n', '')) WITH ORDINALITY AS lines(line, no)
        ORDER BY no
    ) END"""


#: The last part of the tool's name.
_SHORT_NAME: Final = r"LOWER(REGEXP_REPLACE(s.name, '^.*(__|\.)', ''))"
_READERS: Final = _texts(name for name, (use, _) in FILE_TOOLS.items() if use == "read")
_WRITTEN: Final = _first("content", "file_text", "text")
#: The body of a patch, which can be all that a tool takes.
_PATCH: Final = f"""CASE JSONB_TYPEOF(given.input) WHEN 'string' THEN given.input #>> '{{}}'
    ELSE {_first("patch", "patchText", "input")} END"""
#: Whether the arguments are those of a search, whose path is most often a directory.
_SEARCHES: Final = f"COALESCE({_first('pattern', 'glob', 'query', 'directory')}, '') <> ''"

_FILES_SQL: Final = f"""
    SELECT s.*, {_SHORT_NAME} AS tool, given.data->>'kind' AS call_kind,
           COALESCE(
               CASE WHEN given.data ? 'kind'
                    THEN COALESCE(given.data->>'path', ending.value->'data'->>'path') END,
               {_first("file_path", "filePath", "notebook_path")},
               CASE WHEN NOT {_SEARCHES} THEN {_first("path", "file")} END
           ) AS path,
           CARDINALITY(STRING_TO_ARRAY({_WRITTEN}, E'\\n'))
               - (RIGHT({_WRITTEN}, 1) = E'\\n')::integer AS lines,
           (
               SELECT JSONB_AGG(JSONB_BUILD_OBJECT(
                   'old', {_numbered("old_string", "old_str", "oldText", "oldString")},
                   'new', {_numbered("new_string", "new_str", "newText", "newString")},
                   'everywhere', JSONB_BUILD_ARRAY(edit->'replace_all', edit->'replaceAll')
               ))
               FROM JSONB_PATH_QUERY(
                   CASE WHEN given.input ? 'edits' THEN given.input->'edits' ELSE given.input END,
                   '$[*]'
               ) AS edit
           ) AS edits,
           {_outline(_PATCH)} AS patch,
           (
               SELECT JSONB_AGG(JSONB_BUILD_OBJECT(
                   'path', change->'path', 'kind', change->'kind',
                   'diff', {_outline("change->>'diff'")}
               ))
               FROM JSONB_PATH_QUERY(
                   CASE WHEN s.name = 'fileChange'
                        THEN COALESCE(ending.value->'output', given.input) END,
                   '$.changes[*] ? (@.type() == "object")'
               ) AS change
           ) AS changes,
           {_SHORT_NAME} IN ({_READERS}) AND ending.value->>'output' LIKE '[{{"type": "%'
               AND ending.value->>'output' LIKE '%{{"type": "image"%' AS image
    FROM {_calls_sql(f"{_SHORT_NAME} IN ({_texts(FILE_TOOLS)})", FILE_KINDS)} AS s
    {_GIVEN_SQL}
    {JOIN_LOG_SQL}
    ORDER BY s.attempt_id DESC, s.opened DESC
"""


class PostgresToolCalls:
    """A conversation is named by one of its turns. None for one that is not the owner's."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    async def commands(
        self, job_id: str, *, user_id: str, limit: int, chars: int
    ) -> ConversationCalls[CommandCall] | None:
        """The newest ``limit`` calls that ran a command, each with ``chars`` of the command."""
        async with timed_read(self._pool, seconds=_LONGEST_S) as conn:
            read = await _newest(
                conn, _command_of_row, _COMMANDS_SQL, job_id, user_id, limit, chars
            )
            left = [told.call for told in read.calls if _is_left(told.call)] if read else []
            if read is None or not left:
                return read
            # The end of work that outlived its attempt is told in a later one.
            rows = await conn.fetch(
                _LATER_ENDS_SQL,
                job_id,
                user_id,
                min(call.attempt_id for call in left),
                [call.span.facts["task_id"] for call in left],
            )
        ends = {(row["call_id"], row["task_id"]): row["state"] for row in rows}
        return replace(
            read,
            calls=[
                replace(told, ended_later=ends.get(_task_of(told.call)))
                if _is_left(told.call)
                else told
                for told in read.calls
            ],
        )

    async def outputs(
        self, calls: Sequence[ToolCall], *, user_id: str, chars: int
    ) -> list[CallOutput]:
        """What each of ``calls`` gave back, up to ``chars`` of it."""
        async with timed_read(self._pool, seconds=_LONGEST_S) as conn:
            rows = await conn.fetch(
                _OUTPUTS_SQL,
                [call.attempt_id for call in calls],
                [call.span.no for call in calls],
                user_id,
                chars,
            )
        return [CallOutput(text=row["text"] or "", chars=row["chars"]) for row in rows]

    async def file_calls(
        self, job_id: str, *, user_id: str, limit: int
    ) -> ConversationCalls[FileCall] | None:
        """The newest ``limit`` calls that may have worked on files."""
        async with timed_read(self._pool, seconds=_LONGEST_S) as conn:
            return await _newest(conn, _file_call_of_row, _FILES_SQL, job_id, user_id, limit)


async def _newest(
    conn: Any,
    read: Callable[[Any], _Call | None],
    statement: str,
    job_id: str,
    user_id: str,
    *more: int,
) -> ConversationCalls[_Call] | None:
    """What ``read`` makes of the statement's rows. It leaves out a row by answering None."""
    conversation = await conn.fetchrow(_CONVERSATION_SQL, job_id, user_id)
    if conversation is None:
        return None
    rows = await conn.fetch(statement, conversation["thread_id"], user_id, *more)
    calls = await asyncio.to_thread(lambda: [call for row in rows if (call := read(row))])
    return ConversationCalls(
        turns=conversation["turns"],
        copied_turns=conversation["copied_turns"],
        attempts=conversation["attempts"],
        total=(rows[0]["total"] if rows else 0) - (len(rows) - len(calls)),
        calls=calls,
    )


def _call_of_row(row: Any) -> ToolCall:
    return ToolCall(
        job_id=row["job_id"],
        turn_no=row["turn_no"],
        attempt_id=row["attempt_id"],
        attempt_no=row["attempt_no"],
        attempt_status=row["attempt_status"],
        span=span_of_row(row),
    )


def _task_of(call: ToolCall) -> tuple[str | None, str | None]:
    """What names a call's work in the background: a runtime may give an id again."""
    return call.span.facts.get("call_id"), call.span.facts.get("task_id")


def _is_left(call: ToolCall) -> bool:
    """Whether the call's work went on in the background and no end of it is known."""
    return call.span.state == "open" and "task_id" in call.span.facts


def _command_of_row(row: Any) -> CommandCall | None:
    """None for a call that was not told what to run."""
    if not row["command"]:
        return None
    return CommandCall(
        call=_call_of_row(row),
        command=row["command"],
        command_chars=row["command_chars"],
        cwd=row["cwd"],
        background=bool(row["background"]),
    )


def _file_call_of_row(row: Any) -> FileCall:
    return FileCall(
        call=_call_of_row(row),
        tool=row["tool"] or "",
        kind=row["call_kind"],
        path=row["path"],
        lines=row["lines"],
        edits=[
            TextEdit(old=edit["old"], new=edit["new"], everywhere=any(edit["everywhere"]))
            for edit in load_json(row["edits"]) or ()
        ],
        patch=row["patch"],
        changes=load_json(row["changes"]),
        image=bool(row["image"]),
    )
