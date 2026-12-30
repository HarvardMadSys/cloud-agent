"""SQL for sandbox incidents that more than one module runs.

The cursor's advance runs inside the attempt's own event transaction
(``cloud_agent.storage._sql.event_batches``), when its ``turn_started`` event
is stored: the runner writes that once the sandbox manager dispatched the
prompt, so what the prompt told is told. The lease fence that event already
passes fences the advance too, and it only moves forward.
"""

from __future__ import annotations

from cloud_agent.domain.file_restores import UNKNOWN
from cloud_agent_shared.sandbox_incidents import (
    FILES_RESTORED_KIND,
    KINDS_ENDED_BY_CHECKPOINT,
    REPEATED_SUFFIX,
)

_ENDED_BY_CHECKPOINT = ", ".join(
    f"'incident.{kind}{suffix}'"
    for kind in sorted(KINDS_ENDED_BY_CHECKPOINT)
    for suffix in ("", REPEATED_SUFFIX)
)

#: Whether incident ``e`` said that a sandbox was not saved, and a later checkpoint of it was stored.
#: Both times are the host's. Or that a restore's outcome is not known, and it is now, or the restore
#: was forgotten because it did nothing. A copy's note of a restore that its files began with names no
#: request: what comes of that one is told where the original is.
INCIDENT_ENDED_SQL = f"""
CASE WHEN e.event_type IN ({_ENDED_BY_CHECKPOINT}) THEN EXISTS (
    SELECT 1 FROM agent_sandbox_checkpoints c
    WHERE c.sandbox_id = e.sandbox_id
      AND c.captured_at >= (e.details->>'observed_at')::timestamptz
) WHEN e.event_type = 'incident.{FILES_RESTORED_KIND}'
    AND e.details->>'outcome' = 'unknown' AND e.details ? 'restore_id' THEN NOT EXISTS (
    SELECT 1 FROM agent_file_restores r
    WHERE r.id = e.details->>'restore_id'
      AND (r.finished_at IS NULL OR r.result->>'error' = '{UNKNOWN}')
      -- Not a request that was forgotten, and sent again under its id since.
      AND r.requested_at <= e.created_at
) ELSE FALSE END
"""

#: Move the thread's cursor to what attempt ``$1``'s prompt told, if anything.
ADVANCE_INCIDENT_CURSOR_SQL = """
INSERT INTO agent_thread_incident_cursors (thread_id, told_through)
SELECT thread_id, through_id FROM agent_attempt_incident_marks WHERE attempt_id = $1
ON CONFLICT (thread_id) DO UPDATE
SET told_through = GREATEST(agent_thread_incident_cursors.told_through, EXCLUDED.told_through),
    updated_at = NOW()
"""
