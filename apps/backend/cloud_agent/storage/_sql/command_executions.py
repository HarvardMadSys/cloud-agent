"""The bounded projection the Command Executions read needs.

Command and result text are cut in Postgres, so a whole file never moves.
Nothing here derives a value the records do not carry.
"""

from __future__ import annotations

from cloud_agent.context.command_executions import (
    MAX_COMMAND_CHARS,
    MAX_OUTPUT_PREVIEW,
    SUPPORTED_RUNTIMES,
    runtime_command_tools,
)

#: The exact (runtime, tool name) pairs this build knows as commands: matched as
#: pairs, so one runtime's name cannot admit another runtime's call.
_RUNTIME_TOOLS = "VALUES " + ", ".join(
    f"('{runtime}', '{tool}')"
    for runtime in SUPPORTED_RUNTIMES
    for tool in sorted(runtime_command_tools(runtime) or ())
)

_RUNTIME_FILTER = f"""(
    j.runtime, LOWER(COALESCE(e.payload->>'name', ''))
) IN (SELECT runtime, tool FROM ({_RUNTIME_TOOLS}) AS known(runtime, tool))"""

#: The command text a recorded call carried, in the three shapes the adapters
#: write: Claude's ``input.command``, Codex's top-level ``command``/``input``
#: string, and OpenCode/Kilo/pi's ``input.command``.
_COMMAND = """COALESCE(
        CASE WHEN jsonb_typeof(e.payload->'input') = 'object'
                  AND e.payload->'input'->>'command' IS NOT NULL
             THEN e.payload->'input'->>'command'
             WHEN jsonb_typeof(e.payload->'input') = 'object'
                  AND e.payload->'input'->>'cmd' IS NOT NULL
             THEN e.payload->'input'->>'cmd'
             WHEN jsonb_typeof(e.payload->'input') = 'string'
             THEN e.payload->>'input'
             WHEN e.payload->>'command' IS NOT NULL
             THEN e.payload->>'command'
        END, '')"""

CWD_SQL = """
    COALESCE(
        CASE WHEN jsonb_typeof(e.payload->'input') = 'object'
             THEN e.payload->'input'->>'cwd' END,
        e.payload->>'cwd')
"""

#: The command session a call or poll continues. Claude names it ``task_id``, or
#: ``bash_id`` and ``shell_id`` in earlier versions, on a poll or a stop.
SESSION_SQL = """
    COALESCE(
        CASE WHEN jsonb_typeof(e.payload->'input') = 'object'
             THEN COALESCE(e.payload->'input'->>'session_id',
                           e.payload->'input'->>'task_id',
                           e.payload->'input'->>'bash_id',
                           e.payload->'input'->>'shell_id') END,
        e.payload->>'session_id',
        e.payload->>'bash_id',
        e.payload->>'shell_id',
        e.payload->>'shellId')
"""

BACKGROUND_SQL = """
    (COALESCE(
        CASE WHEN jsonb_typeof(e.payload->'input') = 'object'
             THEN e.payload->'input'->'run_in_background' END,
        e.payload->'run_in_background',
        CASE WHEN jsonb_typeof(e.payload->'input') = 'object'
             THEN e.payload->'input'->'background' END,
        e.payload->'background') = 'true'::jsonb
     OR e.payload->>'status' IN ('background', 'detached'))
"""

#: The conversation of job ``$1``, while it is owner ``$2``'s and not deleted.
_OWNED = """WITH owned AS MATERIALIZED (
        SELECT j.thread_id
        FROM agent_jobs j
        JOIN agent_threads t ON t.id = j.thread_id
        WHERE j.id = $1 AND j.user_id = $2 AND t.deleted_at IS NULL
    )"""

#: The attempts and calls this read covers, newest first. One row per call
#: event; a repeated event of the same identity is merged by the assembler.
CALLS_SQL = f"""
    /* command_executions_calls */
    {_OWNED}
    SELECT e.id AS event_id, e.job_id, e.attempt_id, e.event_type,
           e.seq, e.created_at AS at,
           j.turn_no, j.state AS job_state, j.runtime,
           (j.fork_source_job_id IS NOT NULL) AS copied,
           a.attempt_no, a.status AS attempt_status,
           left({_COMMAND}, {MAX_COMMAND_CHARS}) AS command_text,
           length({_COMMAND}) AS command_chars,
           e.payload->>'name' AS tool_name,
           e.payload->>'id' AS call_id,
           {CWD_SQL.strip()} AS cwd,
           CASE WHEN jsonb_typeof(e.payload->'input') = 'object'
                THEN e.payload->'input'->>'description' END AS description,
           {SESSION_SQL.strip()} AS session_id,
           {BACKGROUND_SQL.strip()} AS background,
           r.duration_ms, r.timing_source
    FROM owned
    JOIN agent_jobs j ON j.thread_id = owned.thread_id AND j.user_id = $2
    JOIN agent_attempts a ON a.job_id = j.id
    JOIN agent_job_events e ON e.attempt_id = a.id AND e.event_type = 'tool_use'
    LEFT JOIN agent_tool_call_resources r
           ON r.attempt_id = a.id AND r.tool_use_id = e.payload->>'id'
    WHERE j.fork_source_job_id IS NULL
      AND {_RUNTIME_FILTER}
      AND {_COMMAND} <> ''
    ORDER BY e.id DESC
    LIMIT $3
"""

#: Claude Code records a native tool's structured outcome outside the content
#: block. Only these small scalars are projected, never the whole object, whose
#: stdout/stderr can be megabytes and would be invalid JSON once cut.
#: ``task_status`` is how a background task was when a call read it.
STRUCTURED_SQL = "jsonb_strip_nulls(jsonb_build_object('task_status', {}, {}))".format(
    "left(COALESCE(e.payload->'structured_output'->'task'->>'status',"
    " e.payload->'structured_output'->>'status'), 32)",
    ", ".join(
        f"'{key}', CASE WHEN jsonb_typeof(e.payload->'structured_output'->'{key}') = '{kind}' "
        f"THEN e.payload->'structured_output'->'{key}' END"
        for key, kind in (
            ("backgroundTaskId", "string"),
            ("shellId", "string"),
            ("bash_id", "string"),
            ("exitCode", "number"),
            ("exit_code", "number"),
            ("interrupted", "boolean"),
            ("timedOut", "boolean"),
            ("background", "boolean"),
        )
    ),
)

#: The results that answer the covered calls, matched by the call or poll id, or
#: by a session one of them named; never by command text.
RESULTS_SQL = f"""
    /* command_executions_results */
    SELECT e.id AS event_id, e.job_id, e.attempt_id, e.event_type,
           e.seq, e.created_at AS at,
           e.payload->>'tool_use_id' AS tool_use_id,
           e.payload->>'id' AS call_id,
           e.payload->>'name' AS tool_name,
           e.payload->>'is_error' AS is_error,
           CASE WHEN e.payload->>'exit_code' ~ '^-?[0-9]{{1,9}}$'
                THEN (e.payload->>'exit_code')::integer END AS exit_code,
           left(COALESCE(e.payload->>'content', ''), {MAX_OUTPUT_PREVIEW}) AS content,
           length(COALESCE(e.payload->>'content', '')) AS content_chars,
           -- Where some CLIs state the exit code (``ExitCodeLine.at_end``).
           CASE WHEN e.payload->>'is_error' = 'true'
                THEN right(e.payload->>'content', 80) END AS content_tail,
           e.payload->>'status' AS status,
           {SESSION_SQL.strip()} AS session_id,
           {BACKGROUND_SQL.strip()} AS background,
           {STRUCTURED_SQL} AS structured_output
    FROM agent_attempts a
    JOIN agent_jobs j ON j.id = a.job_id
    JOIN agent_threads t ON t.id = j.thread_id
    CROSS JOIN LATERAL (
        -- ``||`` decompresses the payload once, where each ``->`` on the stored
        -- column would do so again. OFFSET 0 keeps this from being flattened.
        SELECT r.id, r.job_id, r.attempt_id, r.event_type, r.seq, r.created_at,
               r.payload || '{{}}'::jsonb AS payload
        FROM agent_job_events r
        WHERE r.attempt_id = a.id AND r.event_type = 'tool_result'
        OFFSET 0
    ) e
    WHERE a.id = ANY($1::bigint[])
      AND j.user_id = $2 AND t.deleted_at IS NULL
      AND j.thread_id = (
          SELECT owner_job.thread_id FROM agent_jobs owner_job
          WHERE owner_job.id = $3 AND owner_job.user_id = $2
      )
      AND (
          e.payload->>'tool_use_id' = ANY($4::text[])
          OR ({SESSION_SQL.strip()}) = ANY($5::text[])
      )
    ORDER BY e.id
    LIMIT $6
"""

#: The poll calls that continue a covered session, so their ids can be matched
#: to their own results even when a poll result repeats no session.
POLLS_SQL = f"""
    /* command_executions_polls */
    SELECT e.id AS event_id, e.job_id, e.attempt_id, e.event_type,
           e.seq, e.created_at AS at,
           e.payload->>'id' AS call_id,
           e.payload->>'name' AS tool_name,
           {SESSION_SQL.strip()} AS session_id
    FROM agent_job_events e
    JOIN agent_jobs j ON j.id = e.job_id
    JOIN agent_threads t ON t.id = j.thread_id
    WHERE e.attempt_id = ANY($1::bigint[])
      AND j.user_id = $2 AND t.deleted_at IS NULL
      AND j.thread_id = (
          SELECT owner_job.thread_id FROM agent_jobs owner_job
          WHERE owner_job.id = $3 AND owner_job.user_id = $2
      )
      AND e.event_type = 'tool_use'
      AND LOWER(COALESCE(e.payload->>'name', '')) = ANY($4::text[])
    ORDER BY e.id
    LIMIT $5
"""

#: The recorded ends of the background tasks that the calls ``$3`` of job ``$1``'s conversation
#: started, from attempt ``$5`` on. An end between two turns is in the next one, which may hold
#: no command.
ENDS_SQL = f"""
    /* command_executions_ends */
    {_OWNED}
    SELECT e.id AS event_id, e.job_id, e.attempt_id, e.event_type, e.seq, e.created_at AS at,
           e.payload->>'tool_use_id' AS tool_use_id,
           e.payload->>'task_id' AS session_id,
           e.payload->>'status' AS status
    FROM owned
    JOIN agent_jobs j ON j.thread_id = owned.thread_id AND j.user_id = $2
    JOIN agent_attempts a ON a.job_id = j.id
    JOIN agent_job_events e ON e.attempt_id = a.id AND e.event_type = 'lifecycle'
    WHERE j.fork_source_job_id IS NULL AND a.id >= $5
      AND e.payload->>'phase' = 'background_task_ended'
      AND e.payload->>'tool_use_id' = ANY($3::text[])
    ORDER BY e.id
    LIMIT $4
"""

#: Command calls the conversation records in total, for honest coverage.
TOTAL_SQL = f"""
    /* command_executions_total */
    {_OWNED}
    SELECT COUNT(DISTINCT (e.attempt_id,
                           COALESCE(e.payload->>'id', 'seq' || e.seq::text)))::bigint
    FROM owned
    JOIN agent_jobs j ON j.thread_id = owned.thread_id AND j.user_id = $2
    JOIN agent_attempts a ON a.job_id = j.id
    JOIN agent_job_events e ON e.attempt_id = a.id AND e.event_type = 'tool_use'
    WHERE j.fork_source_job_id IS NULL
      AND {_RUNTIME_FILTER}
      AND {_COMMAND} <> ''
"""

#: Every turn of the conversation, for counts and copied-turn reporting.
TURNS_SQL = f"""
    /* command_executions_turns */
    {_OWNED}
    SELECT j.thread_id, j.id AS job_id, j.turn_no, j.state, j.runtime,
           (j.fork_source_job_id IS NOT NULL) AS copied
    FROM owned
    JOIN agent_jobs j ON j.thread_id = owned.thread_id AND j.user_id = $2
    ORDER BY j.turn_no
"""
