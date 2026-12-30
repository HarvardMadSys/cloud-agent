"""The events of an attempt whose host does not write records, in the caller's transaction.

Nothing here notifies anyone: the caller wakes the job's readers and its owner
once the transaction has committed (``cloud_agent.ports.change_wakes``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.storage._sql.events import insert_events, mirror_landed_event
from cloud_agent.storage._sql.fences import lock_live_attempt
from cloud_agent.storage._sql.incidents import ADVANCE_INCIDENT_CURSOR_SQL
from cloud_agent.storage._sql.turn_log import set_sign_in_wait
from cloud_agent_shared.subscriptions import SIGN_IN_WAITING, SIGNED_IN

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent.domain.execution import ReportedEvent


async def append_attempt_events(
    conn: Any,
    *,
    attempt_id: int,
    lease_generation: int,
    events: Sequence[ReportedEvent],
) -> list[int] | None:
    """Append events in order, fenced by the live lease.

    Returns their ids in the order given, or ``None`` when the attempt no
    longer holds its lease, and then writes nothing. A number the attempt
    already stored answers with that row's id. The caller wakes the owner of a conversation an answer
    moved, after its commit
    (:func:`~cloud_agent.storage._sql.transcript.add_answer`).
    """
    job_id = await lock_live_attempt(conn, attempt_id, lease_generation)
    if job_id is None:
        return None
    stored = await insert_events(conn, job_id=job_id, attempt_id=attempt_id, events=events)
    event_ids = [event_id for event_id, _ in stored]
    for event, (event_id, landed) in zip(events, stored, strict=True):
        await _act_on(conn, attempt_id, job_id, event, landed=landed)
        if landed:
            await mirror_landed_event(
                conn,
                job_id=job_id,
                event_id=event_id,
                event_type=event.event_type,
                payload=event.payload,
            )
    return event_ids


async def _act_on(
    conn: Any, attempt_id: int, job_id: str, event: ReportedEvent, *, landed: bool
) -> None:
    """What a lifecycle event's phase sets on its attempt."""
    phase = (event.payload or {}).get("phase") if event.event_type == "lifecycle" else None
    if phase == "turn_started":
        # The runner writes this once the sandbox manager has dispatched the
        # prompt, not at ``started`` (the container), before which the
        # workspace, uploads and runtime may still fail: only now is what
        # the prompt told of the sandbox's incidents told.
        await conn.execute(ADVANCE_INCIDENT_CURSOR_SQL, attempt_id)
    elif landed and phase in (SIGN_IN_WAITING, SIGNED_IN):
        # Only one stored now: a host sends a batch again when its answer is lost, and the copy may
        # be handled after the events that followed it.
        await set_sign_in_wait(conn, attempt_id, job_id, phase == SIGN_IN_WAITING)
