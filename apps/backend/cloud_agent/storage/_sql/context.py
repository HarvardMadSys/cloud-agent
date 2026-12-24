"""The slice of a stored event the context reducer reads.

A context profile needs a request's usage, a compaction's report, and how many
characters of conversation content an event holds, never the content itself.
This projection is computed in Postgres so a tool result that carried a whole
file moves as its length. Raw protocol rows are passed on only when they are
one of the few kinds that carry context evidence (see
:mod:`cloud_agent.context.context_profile`); every other raw row moves as nothing.
"""

from __future__ import annotations

#: Codex app-server notifications that carry context evidence.
_CODEX_METHODS = (
    "turn/started",
    "thread/tokenUsage/updated",
    "thread/compacted",
    "item/completed",
)
_CODEX_METHODS_SQL = ", ".join(f"'{method}'" for method in _CODEX_METHODS)

#: Stored OpenCode/Kilo bridge lines that may carry evidence. The match is a
#: cheap prefilter; the reducer parses the line.
_RAW_TEXT_MARKERS_SQL = """(
    e.payload->>'text' LIKE '%"step-finish"%'
    OR e.payload->>'text' LIKE '%"session.compacted"%'
    OR e.payload->>'text' LIKE '%"type":"compaction"%'
)"""

_CODEX_NOTIFICATION_SQL = f"""
CASE WHEN e.event_type = 'raw'
      AND e.payload->>'protocol' = 'codex-app-server'
      AND e.payload->'notification'->>'method' IN ({_CODEX_METHODS_SQL})
      AND (e.payload->'notification'->>'method' <> 'item/completed'
           OR e.payload->'notification'->'params'->'item'->>'type' = 'contextCompaction')
     THEN jsonb_build_object(
         'method', e.payload->'notification'->'method',
         'params', jsonb_build_object(
             'turnId', e.payload->'notification'->'params'->'turnId',
             'turn', jsonb_build_object('id', e.payload->'notification'->'params'->'turn'->'id'),
             'tokenUsage', e.payload->'notification'->'params'->'tokenUsage',
             'item', jsonb_build_object(
                 'id', e.payload->'notification'->'params'->'item'->'id',
                 'type', e.payload->'notification'->'params'->'item'->'type'
             )
         )
     )
END
"""

#: Characters of conversation content an event holds, by its normalized kind.
_CHARS_SQL = """
CASE e.event_type
    WHEN 'message' THEN length(e.payload->>'text')
    WHEN 'thinking' THEN length(e.payload->>'text')
    WHEN 'tool_use' THEN COALESCE(length(e.payload->>'name'), 0)
                         + COALESCE(length((e.payload->'input')::text), 0)
    WHEN 'tool_result' THEN length(e.payload->>'content')
    WHEN 'user_message' THEN length(e.payload->>'text')
END
"""

#: A platform bound or an adapter clipped this event's content.
_TRUNCATED_SQL = """
CASE WHEN (e.event_type IN ('message', 'thinking', 'tool_use', 'tool_result')
           OR e.event_type = 'lifecycle'
              AND e.payload->>'phase' IN ('compaction_summary', 'context_injection'))
      AND (e.payload->>'truncated' = 'true' OR e.payload ? 'original_payload_bytes')
     THEN TRUE
END
"""

#: The characters outside a class of the token estimate (:mod:`cloud_agent_shared.text_tokens`),
#: a whole run in one match: what remains without them is the class's count. A match for each
#: character takes up to twenty times as long.
CJK_CLASS = r"[^぀-ヿ㐀-䶿一-鿿가-힯豈-﫿＀-￯]+"
ASCII_CLASS = r"[^\x01-\x7f]+"


def ascii_count_sql(text: str) -> str:
    """SQL counting ``text``'s ASCII characters. Every statement that sizes text uses these two."""
    return _count_sql(text, ASCII_CLASS, all_ascii=f"length({text})")


def cjk_count_sql(text: str) -> str:
    """SQL counting ``text``'s CJK characters. What is in neither class is the rest of its length."""
    return _count_sql(text, CJK_CLASS, all_ascii="0")


def _count_sql(text: str, outside: str, *, all_ascii: str) -> str:
    """Count what is left of ``text`` without the ``outside`` of a class.

    As many bytes as characters is all ASCII: that is ``all_ascii``, without a search.
    """
    return f"""CASE WHEN octet_length({text}) = length({text}) THEN {all_ascii}
                ELSE length(regexp_replace({text}, '{outside}', '', 'g')) END"""


def token_estimate_join_sql(text: str, name: str) -> str:
    """Join ``name.tokens``, the ``chars_cjk_v1`` estimate of ``text``, computed in Postgres.

    ``OFFSET 0`` keeps each count from being computed again wherever the estimate uses it.
    """
    return f"""CROSS JOIN LATERAL (
        SELECT CEIL(n.ascii / 4.0) + n.cjk + CEIL(GREATEST(n.chars - n.ascii - n.cjk, 0) / 2.0)
               AS tokens
        FROM (
            SELECT length(given.text) AS chars,
                   {cjk_count_sql("given.text")} AS cjk,
                   {ascii_count_sql("given.text")} AS ascii
            FROM (SELECT {text} AS text) given
            OFFSET 0
        ) n
    ) {name}"""


#: The stored text whose size a profile counts: conversation content, and the
#: compaction summaries and injected messages the CLI carries forward.
_COUNTED_TEXT_SQL = """
CASE e.event_type
    WHEN 'message' THEN e.payload->>'text'
    WHEN 'thinking' THEN e.payload->>'text'
    WHEN 'tool_use' THEN COALESCE(e.payload->>'name', '') || COALESCE((e.payload->'input')::text, '')
    WHEN 'tool_result' THEN e.payload->>'content'
    WHEN 'user_message' THEN e.payload->>'text'
    WHEN 'lifecycle' THEN CASE
        WHEN e.payload->>'phase' IN ('compaction_summary', 'context_injection')
            THEN e.payload->>'text'
        WHEN e.payload->>'phase' = 'compact_boundary' THEN e.payload->>'summary_text'
    END
END
"""

#: Joins an event ``e`` to that text, once for all its counts.
COUNTED_TEXT_JOIN_SQL = f"""
CROSS JOIN LATERAL (SELECT {_COUNTED_TEXT_SQL.strip()} AS text OFFSET 0) counted
"""

#: Over ``agent_job_events e`` and :data:`COUNTED_TEXT_JOIN_SQL`.
CONTEXT_EVENT_PAYLOAD_SQL = f"""
jsonb_strip_nulls(jsonb_build_object(
    'usage', CASE WHEN jsonb_typeof(e.payload->'usage') = 'object' THEN e.payload->'usage' END,
    'usage_id', e.payload->'usage_id',
    'usage_scope', e.payload->'usage_scope',
    'parent_tool_use_id', e.payload->'parent_tool_use_id',
    'agent_thread_id', e.payload->'agent_thread_id',
    'phase', CASE WHEN e.event_type = 'lifecycle' THEN e.payload->'phase' END,
    'model', CASE WHEN e.event_type IN ('lifecycle', 'usage') THEN e.payload->'model' END,
    'compaction', e.payload->'compaction',
    'snapshot', CASE WHEN e.event_type = 'lifecycle' AND e.payload->>'phase' = 'context_snapshot'
                     THEN jsonb_build_object(
                         'source', e.payload->'snapshot'->'source',
                         'status', e.payload->'snapshot'->'status',
                         'total_tokens', e.payload->'snapshot'->'total_tokens',
                         'context_window', e.payload->'snapshot'->'context_window')
                     -- Claude's own start-up report: names of the tools and
                     -- MCP servers it offers, no sizes (context_request).
                     WHEN e.event_type = 'lifecycle' AND e.payload->>'phase' = 'init'
                          AND jsonb_typeof(e.payload->'harness') = 'object'
                     THEN jsonb_build_object('source', 'claude_init', 'status', 'ok') END,
    -- The request meter's sizes (cloud_agent_shared.request_prefix); its tools'
    -- names stay on the event, read only for one request's composition.
    'prefix', CASE WHEN e.event_type = 'lifecycle' AND e.payload->>'phase' = 'request_prefix'
                        AND jsonb_typeof(e.payload->'prefix') = 'object'
                   THEN (e.payload->'prefix') - 'entries' END,
    'completed', CASE WHEN e.event_type = 'lifecycle' THEN e.payload->'completed' END,
    'context_windows', e.payload->'context_windows',
    'input_tokens', CASE WHEN e.event_type = 'usage' THEN e.payload->'input_tokens' END,
    'output_tokens', CASE WHEN e.event_type = 'usage' THEN e.payload->'output_tokens' END,
    'cache_read_tokens', CASE WHEN e.event_type = 'usage' THEN e.payload->'cache_read_tokens' END,
    'cache_write_tokens', CASE WHEN e.event_type = 'usage' THEN e.payload->'cache_write_tokens' END,
    'context_window', CASE WHEN e.event_type = 'usage' THEN e.payload->'context_window' END,
    'notification', {_CODEX_NOTIFICATION_SQL.strip()},
    'raw_text', CASE WHEN e.event_type = 'raw' AND e.payload->>'protocol' IS NULL
                      AND {_RAW_TEXT_MARKERS_SQL.strip()}
                     THEN to_jsonb(left(e.payload->>'text', 4000)) END,
    'chars', {_CHARS_SQL.strip()},
    'cjk', {cjk_count_sql("counted.text")},
    'ascii', {ascii_count_sql("counted.text")},
    'text_chars', CASE WHEN e.event_type = 'lifecycle'
                       THEN length(counted.text) END,
    'truncated', {_TRUNCATED_SQL.strip()},
    -- Context events (cloud_agent.context.context_events): what the platform wrapped
    -- the prompt in at claim, what the CLI injected or pruned, the mode it
    -- started in, and the plan-mode tools. Sizes and names, never content.
    'context_injections', CASE WHEN e.event_type = 'lifecycle' AND e.payload->>'phase' = 'started'
                               THEN e.payload->'context_injections' END,
    'injection', CASE WHEN e.event_type = 'lifecycle' AND e.payload->>'phase' = 'context_injection'
                      THEN jsonb_build_object(
                          'source', e.payload->'source', 'label', e.payload->'label',
                          'chars', e.payload->'chars') END,
    'prune', CASE WHEN e.event_type = 'lifecycle' AND e.payload->>'phase' = 'context_prune'
                  THEN jsonb_build_object(
                      'source', e.payload->'source', 'tool', e.payload->'tool',
                      'call_id', e.payload->'call_id', 'chars', e.payload->'chars') END,
    'permission_mode', CASE WHEN e.event_type = 'lifecycle' AND e.payload->>'phase' = 'init'
                            THEN e.payload->'harness'->'permission_mode' END,
    'tool_name', CASE WHEN e.event_type = 'tool_use'
                           AND e.payload->>'name' IN ('EnterPlanMode', 'ExitPlanMode', 'Skill')
                      THEN e.payload->'name' END,
    -- Timing (cloud_agent.context.context_running): a call's id and its result's
    -- reference pair them; a Claude block's streaming duration on the host.
    'tool_id', CASE e.event_type WHEN 'tool_use' THEN e.payload->'id'
                                 WHEN 'tool_result' THEN e.payload->'tool_use_id' END,
    'block_ms', CASE WHEN jsonb_typeof(e.payload->'block_ms') = 'number'
                     THEN e.payload->'block_ms' END
))
"""
