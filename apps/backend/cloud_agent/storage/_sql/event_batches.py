"""An attempt's events, appended in order inside the caller's transaction.

What a single append and a runner's batch both run, a single event being a
batch of one. One lock on the live attempt fences the whole batch. Each event
then has the side effects of its own append, in order: the terminal readiness
its lifecycle phase sets, then its row and transcript mirror. Nothing here
notifies anyone: the caller wakes the job's readers, and its owner's when a
model call's usage arrived, once the transaction has committed
(``cloud_agent.ports.change_wakes``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.storage._sql.events import insert_event
from cloud_agent.storage._sql.fences import lock_live_attempt
from cloud_agent.storage._sql.incidents import ADVANCE_INCIDENT_CURSOR_SQL

if TYPE_CHECKING:
    from collections.abc import Sequence


async def append_attempt_events(
    conn: Any,
    *,
    attempt_id: int,
    lease_generation: int,
    events: Sequence[tuple[str, dict[str, Any] | None, int | None]],
) -> list[int] | None:
    """Append ``(event_type, payload, event_seq)`` events in order, fenced by the live lease.

    Returns their ids in the order given, or ``None`` when the attempt no
    longer holds its lease, and then writes nothing. A number the attempt
    already stored answers with that row's id, its side effects run again as a
    replayed single append's do.
    """
    job_id = await lock_live_attempt(conn, attempt_id, lease_generation)
    if job_id is None:
        return None
    event_ids: list[int] = []
    for event_type, payload, event_seq in events:
        phase = (payload or {}).get("phase") if event_type == "lifecycle" else None
        if phase == "workspace_ready":
            await conn.execute(
                "UPDATE agent_attempts SET terminal_ready = TRUE WHERE id = $1", attempt_id
            )
        elif phase in {"workspace_preparing", "workspace_finalizing"}:
            await conn.execute(
                "UPDATE agent_attempts SET terminal_ready = FALSE WHERE id = $1", attempt_id
            )
        elif phase == "turn_started":
            # The runner writes this once the sandbox manager has dispatched the
            # prompt, not at ``started`` (the container), before which the
            # workspace, uploads and runtime may still fail: only now is what
            # the prompt told of the sandbox's incidents told.
            await conn.execute(ADVANCE_INCIDENT_CURSOR_SQL, attempt_id)
        event_ids.append(
            await insert_event(
                conn,
                job_id=job_id,
                attempt_id=attempt_id,
                event_type=event_type,
                payload=payload,
                client_seq=event_seq,
            )
        )
    return event_ids
