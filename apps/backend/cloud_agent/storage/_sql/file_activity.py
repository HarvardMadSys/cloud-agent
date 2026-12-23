"""The slice of a stored event the File Activity reducer reads.

Folded in Postgres, so a whole-file write or a multi-file patch never moves.
Each runtime adapter records its arguments under its own names; the projection
reads those names only, and an unrecognized event yields nothing.

Recorded text moves only up to ``$3`` characters, and the reducer treats a
structure it cannot see whole as unknown. The line counts are computed here, on
the whole text, so a clipped preview never produces a wrong number.

A call's result is the oldest ``tool_result`` of its own attempt that names the
call's id, so a duplicated result row never makes two operations.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, NamedTuple

from cloud_agent.file_activity.scan import Scan, scan_operations
from cloud_agent.storage._sql.rows import load_json

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from cloud_agent.file_activity.models import FileActivityCoverage

#: The recorded arguments object of a tool call, as one JSON value.
_INPUT = "(CASE WHEN jsonb_typeof(e.payload->'input') = 'object' THEN e.payload->'input' END)"

#: The recorded tool name, and its last ``__``/``.`` segment, lower-cased.
_TOOL = "COALESCE(e.payload->>'name', '')"
_SHORT_TOOL = "lower(regexp_replace(" + _TOOL + ", '^.*(__|\\.)', ''))"

#: The tool names a pinned runtime records for a file action. They must agree
#: with the reducer's sets (``tests/unit/test_file_activity.py`` checks).
ACTION_TOOL_NAMES = (
    "read",
    "read_file",
    "readfile",
    "read_text_file",
    "view_file",
    "write",
    "write_file",
    "writefile",
    "create_file",
    "createfile",
    "edit",
    "edit_file",
    "editfile",
    "multiedit",
    "multi_edit",
    "str_replace",
    "str_replace_editor",
    "notebookedit",
    "notebook_edit",
    "apply_patch",
    "applypatch",
    "patch",
    "patch_file",
    "grep",
    "search",
    "search_files",
    "text_search",
    "find",
    "find_files",
    "glob",
    "list",
    "ls",
    "list_files",
    "file_search",
    "view_image",
    "read_image",
    "image",
    "images",
    "screenshot",
)
ACTION_TOOLS = ", ".join(f"'{name}'" for name in ACTION_TOOL_NAMES)

#: Whether this row is a Codex ``fileChange`` notification worth reading.
FILE_CHANGE_SQL = """
(e.event_type = 'raw'
 AND e.payload->>'protocol' = 'codex-app-server'
 AND e.payload->'notification'->'params'->'item'->>'type' = 'fileChange')
"""

#: A lifecycle row that recorded the cwd its turn started in.
CWD_SQL = "(e.event_type = 'lifecycle' AND jsonb_typeof(e.payload->'cwd') = 'string')"

#: Argument keys any pinned runtime records, kept as they are.
_WHITELIST = (
    "file_path",
    "filePath",
    "path",
    "file",
    "notebook_path",
    "pattern",
    "glob",
    "query",
    "directory",
    "replace_all",
)


def _string(key: str) -> str:
    """``input.<key>`` as text, only when the JSON value is a string."""
    return f"(CASE WHEN jsonb_typeof({_INPUT}->'{key}') = 'string' THEN {_INPUT}->>'{key}' END)"


def _first(*keys: str) -> str:
    """The first recorded spelling of one text field, across runtimes."""
    return f"COALESCE({', '.join(_string(key) for key in keys)})"


_CONTENT = _first("content", "file_text", "text")
_OLD = _first("old_string", "old_str", "oldText")
_NEW = _first("new_string", "new_str", "newText")

#: The apply_patch body: a string input, or a ``patch``/``input`` argument.
_PATCH = f"""COALESCE(
    CASE WHEN jsonb_typeof(e.payload->'input') = 'string' THEN e.payload->>'input' END,
    {_string("patch")}, {_string("input")})"""


def line_count_sql(text_sql: str) -> str:
    """File lines a recorded string holds, exactly as the reducer counts them.

    ``""`` holds none; a trailing newline ends the last line rather than
    starting an empty one.
    """
    return f"""CASE WHEN COALESCE(length({text_sql}), 0) = 0 THEN 0 ELSE
        length({text_sql}) - length(replace({text_sql}, E'\\n', ''))
        + CASE WHEN right({text_sql}, 1) = E'\\n' THEN 0 ELSE 1 END END"""


#: The bounded arguments object the reducer reads: whitelisted keys, strings clipped.
_INPUT_JSON = f"""CASE WHEN {_INPUT} IS NOT NULL THEN (
        SELECT COALESCE(jsonb_object_agg(entry.name, CASE
                   WHEN jsonb_typeof(entry.value) = 'string'
                   THEN to_jsonb(left(entry.value #>> '{{}}', $3::integer))
                   ELSE entry.value END), '{{}}'::jsonb)
        FROM jsonb_each({_INPUT}) AS entry(name, value)
        WHERE entry.name IN ({", ".join(f"'{name}'" for name in _WHITELIST)})
    ) END"""

#: A MultiEdit's pairs, each side clipped, with the whole side's length so a
#: clipped pair can be recognized instead of summed. ``replace_all`` is compared
#: as text: the call is stored as the model wrote it, and a cast raises for a
#: value that is not a JSON boolean.
_EDITS_JSON = f"""CASE WHEN jsonb_typeof({_INPUT}->'edits') = 'array' THEN (
        SELECT jsonb_agg(jsonb_build_object(
            'old_string', left(COALESCE(pair.value->>'old_string', pair.value->>'old_str'), $3::integer),
            'new_string', left(COALESCE(pair.value->>'new_string', pair.value->>'new_str'), $3::integer),
            'replace_all', COALESCE(pair.value->>'replace_all' = 'true', FALSE),
            'old_chars', length(COALESCE(pair.value->>'old_string', pair.value->>'old_str')),
            'new_chars', length(COALESCE(pair.value->>'new_string', pair.value->>'new_str'))
        ))
        FROM jsonb_array_elements({_INPUT}->'edits') AS pair(value)
    ) END"""

PAYLOAD_SQL = f"""
jsonb_strip_nulls(jsonb_build_object(
    'id', e.id,
    'attempt_id', e.attempt_id,
    'seq', e.seq,
    'job_id', e.job_id,
    'turn_no', j.turn_no,
    'created_at', e.created_at,
    'tool', {_TOOL},
    'tool_id', e.payload->>'id',
    'attempt_no', a.attempt_no,
    'attempt_running', (a.status = 'running'),
    'superseded', (a.status = 'superseded'),
    'subagent', (e.payload ? 'parent_tool_use_id' OR e.payload ? 'agent_thread_id'),
    'cwd', CASE WHEN {CWD_SQL.strip()} THEN e.payload->>'cwd' END,
    'file_change_method', e.payload->'notification'->>'method',
    -- Read directly: the body below may be clipped.
    'file_change_item_id', e.payload->'notification'->'params'->'item'->>'id',
    'file_change_item_status', e.payload->'notification'->'params'->'item'->>'status',
    'file_change_item_type', e.payload->'notification'->'params'->'item'->>'type',
    'file_change', CASE WHEN {FILE_CHANGE_SQL.strip()}
                        THEN left((e.payload->'notification')::text, $3::integer) END,
    'file_change_clipped', CASE WHEN {FILE_CHANGE_SQL.strip()}
                                THEN length((e.payload->'notification')::text) > $3::integer
                                END,
    'input', {_INPUT_JSON},
    'input_text', CASE WHEN jsonb_typeof(e.payload->'input') = 'string'
                       THEN left(e.payload->>'input', $3::integer) END,
    'edits', {_EDITS_JSON},
    'patch', CASE WHEN e.event_type = 'tool_use' THEN left({_PATCH}, $3::integer) END,
    'patch_source_chars', length({_PATCH}),
    'content_lines', CASE WHEN {_CONTENT} IS NOT NULL THEN {line_count_sql(_CONTENT)} END,
    'edit_added_lines', CASE WHEN {_NEW} IS NOT NULL THEN {line_count_sql(_NEW)} END,
    'edit_removed_lines', CASE WHEN {_OLD} IS NOT NULL THEN {line_count_sql(_OLD)} END
))
"""

#: An argument key that names a file, an edit's text or a search's scope. A
#: tool call carrying none of them (a shell command, a task) is not read.
_FILE_ARG_KEYS = (
    "file_path",
    "filePath",
    "notebook_path",
    "path",
    "file",
    "old_string",
    "new_string",
    "old_str",
    "new_str",
    "oldText",
    "newText",
    "content",
    "file_text",
    "patch",
    "pattern",
    "glob",
    "query",
    "directory",
    "edits",
)

_FILE_ARGS_SQL = f"""EXISTS (
        SELECT 1 FROM jsonb_object_keys(COALESCE({_INPUT}, '{{}}'::jsonb)) AS arg(name)
        WHERE arg.name IN ({", ".join(f"'{name}'" for name in _FILE_ARG_KEYS)})
    )"""

CANDIDATE_SQL = f"""(
    (e.event_type = 'tool_use'
     AND ({_SHORT_TOOL} IN ({ACTION_TOOLS})
          OR jsonb_typeof(e.payload->'input') = 'string'
          OR {_FILE_ARGS_SQL}))
    OR {FILE_CHANGE_SQL.strip()}
    OR {CWD_SQL.strip()}
)"""

#: One page of the scan, newest first. ``answers`` reads each attempt the page
#: holds once, mapping every ``tool_use_id`` to its oldest ``tool_result``; the
#: aggregate keeps that lateral from being flattened into a search per call.
FILE_ACTIVITY_EVENT_SQL = rf"""
    /* file_activity_events */
    WITH page AS MATERIALIZED (
        SELECT e.id, e.attempt_id
        FROM agent_job_events e
        JOIN agent_jobs j ON j.id = e.job_id AND j.thread_id = $1 AND j.user_id = $2
        JOIN agent_threads t ON t.id = j.thread_id AND t.deleted_at IS NULL
        WHERE {CANDIDATE_SQL}
          AND e.id < $4
        ORDER BY e.id DESC
        LIMIT $5
    ),
    answers AS MATERIALIZED (
        SELECT attempt.attempt_id, oldest.result_ids
        FROM (SELECT DISTINCT page.attempt_id FROM page) attempt
        CROSS JOIN LATERAL (
            SELECT jsonb_object_agg(answered.tool_use_id, answered.result_id)
                       FILTER (WHERE answered.tool_use_id IS NOT NULL) AS result_ids
            FROM (
                SELECT r.payload->>'tool_use_id' AS tool_use_id, min(r.id) AS result_id
                FROM agent_job_events r
                WHERE r.attempt_id = attempt.attempt_id
                  AND r.event_type = 'tool_result'
                GROUP BY r.payload->>'tool_use_id'
            ) answered
        ) oldest
    )
    SELECT e.id, e.event_type, e.attempt_id, e.seq, e.job_id, e.created_at,
           {PAYLOAD_SQL} AS payload,
           result.id AS result_id,
           (result.payload->>'is_error')::boolean AS result_error,
           result.payload->>'native_tool_status' AS result_status,
           -- The result with its bulky string values emptied, for image
           -- evidence. The string token is JSON's own grammar, so valid input
           -- stays valid and malformed input stays malformed for json.loads.
           left(regexp_replace(regexp_replace(regexp_replace(
                 COALESCE(result.payload->>'content', ''),
                 '"data"[ \t\r\n]*:[ \t\r\n]*"(?:[^"\\[:cntrl:]]|\\["\\/bfnrt]|\\u[0-9A-Fa-f]{{4}})*"',
                 '"data":""', 'g'),
                 '"text"[ \t\r\n]*:[ \t\r\n]*"(?:[^"\\[:cntrl:]]|\\["\\/bfnrt]|\\u[0-9A-Fa-f]{{4}})*"',
                 '"text":""', 'g'),
                 '"content"[ \t\r\n]*:[ \t\r\n]*"(?:[^"\\[:cntrl:]]|\\["\\/bfnrt]|\\u[0-9A-Fa-f]{{4}})*"',
                 '"content":""', 'g'),
                 4000) AS result_skeleton
    FROM page
    JOIN agent_job_events e ON e.id = page.id
    JOIN agent_jobs j ON j.id = e.job_id
    LEFT JOIN agent_attempts a ON a.id = e.attempt_id
    LEFT JOIN answers ON answers.attempt_id = e.attempt_id
    LEFT JOIN agent_job_events result
           ON result.id = (answers.result_ids ->> (e.payload->>'id'))::bigint
    ORDER BY e.id DESC
"""

#: The cwd each attempt recorded: its ``started`` row is older than its tool
#: calls, so a newest-first window can cut it off.
FILE_ACTIVITY_CWD_SQL = """
    /* file_activity_cwds */
    SELECT DISTINCT ON (e.attempt_id) e.attempt_id, e.payload->>'cwd' AS cwd
    FROM agent_job_events e
    JOIN agent_jobs j ON j.id = e.job_id AND j.thread_id = $1 AND j.user_id = $2
    JOIN agent_threads t ON t.id = j.thread_id AND t.deleted_at IS NULL
    WHERE e.event_type = 'lifecycle'
      AND e.attempt_id = ANY($3::bigint[])
      AND jsonb_typeof(e.payload->'cwd') = 'string'
      AND length(e.payload->>'cwd') <= 4096
    ORDER BY e.attempt_id, e.id
"""

__all__ = [
    "ACTION_TOOL_NAMES",
    "FILE_ACTIVITY_CWD_SQL",
    "FILE_ACTIVITY_EVENT_SQL",
    "line_count_sql",
]

FILE_ACTIVITY_COVERAGE_SQL = """
    /* file_activity_coverage */
    SELECT COUNT(DISTINCT j.id) AS turns,
           COUNT(DISTINCT e.attempt_id) AS attempts
    FROM agent_jobs j
    JOIN agent_threads t ON t.id = j.thread_id AND t.deleted_at IS NULL
    LEFT JOIN agent_job_events e ON e.job_id = j.id
    WHERE j.thread_id = $1 AND j.user_id = $2
"""


def _decoded(row: Any) -> dict[str, Any]:
    payload = load_json(row["payload"])
    return {**dict(row), "payload": payload if isinstance(payload, dict) else {}}


class RecordedRows(NamedTuple):
    """One bounded read's undecoded rows, in ledger order, and what it covered."""

    #: Each attempt's cwd, read to resolve paths and not a scanned event.
    cwds: Sequence[Mapping[str, Any]]
    events: Sequence[Mapping[str, Any]]
    coverage: FileActivityCoverage

    def scan(self) -> Scan:
        """Decode the rows and reduce them to operations: seconds of CPU, so off the loop."""
        rows: list[dict[str, Any]] = [
            {
                "event_type": "lifecycle",
                "attempt_id": int(row["attempt_id"]),
                "payload": {"id": 0, "attempt_id": int(row["attempt_id"]), "cwd": row["cwd"]},
            }
            for row in self.cwds
        ]
        rows.extend(_decoded(row) for row in self.events)
        return Scan(scan_operations(rows), self.coverage)
