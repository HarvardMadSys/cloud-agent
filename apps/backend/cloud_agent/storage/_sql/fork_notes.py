"""What a fork is told of the restores its files have been through and its conversation has not."""

from __future__ import annotations

from cloud_agent.storage._sql.incidents import INCIDENT_ENDED_SQL
from cloud_agent_shared.sandbox_incidents import FILES_RESTORED_KIND


def next_turn_sql(columns: str, *, thread: str, turn_no: str, before: str) -> str:
    """The turn after ``turn_no`` of a chat, among those there were at ``before``.

    A turn whose prompt never reached the agent changed no file, though a host may have claimed it.
    One whose prompt did has a number in the agent's history, or a point or the reason for none. A
    copy of a turn has them too. A turn that has neither and was given up with its prompt sent lost
    the chat, which cannot be forked.
    """
    return f"""
    SELECT {columns} FROM agent_jobs j
    WHERE j.thread_id = {thread} AND j.turn_no > {turn_no} AND j.created_at < {before}
      AND COALESCE(j.native_turn_no::text, j.files_point, j.files_point_reason) IS NOT NULL
    ORDER BY j.turn_no LIMIT 1
    """


#: Copy the restore notes for fork operation ``$1``, whose files were copied by ``$2``.
#:
#: Its conversation knows what the prompt of its last turn told, or that of the turn it is a copy
#: of. ``recorded`` is the id of the first row of a note, in whichever sandbox that was, so it
#: compares with what a prompt told. The files of a fork in the same sandbox have been through every
#: restore; its cursor began at the newest row, and what came since is told without a copy. A copy
#: of the files has been through those asked for before it was made, or, at a point, before the turn
#: that the point belongs to began: a turn is claimed again only while its prompt was not admitted, so
#: its last attempt took the point. That sandbox also gets the notes its conversation knows, with
#: the scope ``heard``: a fork of an earlier turn may not.
TELL_FORK_OF_RESTORES_SQL = f"""
WITH RECURSIVE fork AS (
    SELECT f.source_job_id, f.source_thread_id, f.target_thread_id, f.created_at, f.sandbox_id,
           source.turn_no, m.sandbox_id AS target_sandbox_id, c.told_through,
           m.sandbox_id <> f.sandbox_id AS own,
           f.host_receipt->'copy'->>'files' = 'point' AS at_point
    FROM agent_session_forks f
    JOIN agent_jobs source ON source.id = f.source_job_id
    JOIN agent_thread_sandbox_memberships m ON m.thread_id = f.target_thread_id
    LEFT JOIN agent_thread_incident_cursors c ON c.thread_id = f.target_thread_id
    WHERE f.id = $1
), origin AS (
    SELECT turn.which, j.id, j.fork_source_job_id
    FROM fork CROSS JOIN LATERAL (
        SELECT 'last' AS which, fork.source_job_id AS id
        UNION ALL
        SELECT 'next', ({
    next_turn_sql(
        "j.id", thread="fork.source_thread_id", turn_no="fork.turn_no", before="fork.created_at"
    )
})
    ) turn
    JOIN agent_jobs j ON j.id = turn.id
    UNION ALL
    SELECT origin.which, j.id, j.fork_source_job_id
    FROM origin JOIN agent_jobs j ON j.id = origin.fork_source_job_id
), ran AS (
    SELECT max(k.through_id) FILTER (WHERE origin.which = 'last') AS heard,
           max(a.started_at) FILTER (WHERE origin.which = 'next') AS next_began
    FROM origin
    JOIN agent_attempts a ON a.job_id = origin.id
    LEFT JOIN agent_attempt_incident_marks k ON k.attempt_id = a.id
), note AS (
    SELECT DISTINCT ON (first.recorded) first.recorded, e.event_type, e.details,
           first.recorded > COALESCE(ran.heard, 0) AS untold
    FROM fork
    CROSS JOIN ran
    JOIN agent_sandbox_events e ON e.sandbox_id = fork.sandbox_id
    CROSS JOIN LATERAL (
        SELECT COALESCE((e.details->>'recorded')::bigint, e.id) AS recorded
    ) first
    WHERE e.event_type = 'incident.{FILES_RESTORED_KIND}'
      AND NOT {INCIDENT_ENDED_SQL}
      AND CASE
          WHEN NOT fork.own THEN first.recorded <= fork.told_through
          ELSE (e.details->>'observed_at')::timestamptz
              < CASE WHEN fork.at_point THEN COALESCE(ran.next_began, $2) ELSE $2 END
      END
    ORDER BY first.recorded, e.id
)
INSERT INTO agent_sandbox_events (sandbox_id, generation, event_type, source, details)
SELECT g.id, g.generation, note.event_type, 'system',
       -- What comes of a restore whose end is not known is told where the original is.
       note.details - 'thread_id' - CASE WHEN fork.own THEN 'restore_id' ELSE '' END
       || jsonb_build_object(
           'incident_id',
           '{FILES_RESTORED_KIND}:' || note.recorded || ':' || fork.target_thread_id,
           'recorded', note.recorded
       )
       || CASE WHEN note.untold
          THEN jsonb_build_object('scope', 'member', 'thread_id', fork.target_thread_id)
          ELSE jsonb_build_object('scope', 'heard') END
FROM fork
JOIN agent_sandboxes g ON g.id = fork.target_sandbox_id
CROSS JOIN note
WHERE note.untold OR fork.own
ORDER BY note.recorded
"""
