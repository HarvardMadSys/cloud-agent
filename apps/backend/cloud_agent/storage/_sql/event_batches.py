"""An attempt's events, appended in order inside the caller's transaction.

Nothing here notifies anyone: the caller wakes the job's readers and its owner
once the transaction has committed (``cloud_agent.ports.change_wakes``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.storage._sql.events import insert_events, mirror_landed_event
from cloud_agent.storage._sql.fences import lock_live_attempt
from cloud_agent.storage._sql.incidents import ADVANCE_INCIDENT_CURSOR_SQL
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
    already stored answers with that row's id, and its phase is set again,
    except for a sign-in's: a copy of the wait can arrive after the sign-in
    that ended it. The caller wakes the owner of a conversation an answer
    moved, after its commit
    (:func:`~cloud_agent.storage._sql.events.mirror_landed_event`).
    """
    job_id = await lock_live_attempt(conn, attempt_id, lease_generation)
    if job_id is None:
        return None
    stored = await insert_events(conn, job_id=job_id, attempt_id=attempt_id, events=events)
    event_ids = [event_id for event_id, _ in stored]
    for event, (event_id, landed) in zip(events, stored, strict=True):
        event_type, payload = event.event_type, event.payload
        await _set_phase(conn, attempt_id, event_type, payload)
        if landed:
            await _set_sign_in_wait(conn, attempt_id, job_id, event_type, payload)
            await mirror_landed_event(
                conn,
                job_id=job_id,
                event_id=event_id,
                event_type=event_type,
                payload=payload,
            )
    return event_ids


def _phase(event_type: str, payload: dict[str, Any] | None) -> Any:
    """The phase a lifecycle event names."""
    return (payload or {}).get("phase") if event_type == "lifecycle" else None


async def _set_phase(
    conn: Any, attempt_id: int, event_type: str, payload: dict[str, Any] | None
) -> None:
    """What a lifecycle event's phase sets on its attempt, replayed or not."""
    phase = _phase(event_type, payload)
    if phase == "workspace_ready":
        await conn.execute(
            "UPDATE agent_attempts SET terminal_ready = TRUE WHERE id = $1", attempt_id
        )
    elif phase == "workspace_preparing":
        await conn.execute(
            "UPDATE agent_attempts SET terminal_ready = FALSE WHERE id = $1", attempt_id
        )
    elif phase == "turn_started":
        # The runner writes this once the sandbox manager has dispatched the
        # prompt, not at ``started`` (the container), before which the
        # workspace, uploads and runtime may still fail: only now is what
        # the prompt told of the sandbox's incidents told.
        await conn.execute(ADVANCE_INCIDENT_CURSOR_SQL, attempt_id)


async def _set_sign_in_wait(
    conn: Any, attempt_id: int, job_id: str, event_type: str, payload: dict[str, Any] | None
) -> None:
    """Record whether the attempt waits for its owner's sign-in, and tell their open tabs.

    Called only for an event stored now. A host sends a batch again when its answer is lost, and
    the copy may be handled after the events that followed it.

    A tab takes a pushed turn only with a new revision, so the turn's row is touched. Its
    conversation is locked first, the order a Stop takes them in.
    """
    phase = _phase(event_type, payload)
    if phase not in (SIGN_IN_WAITING, SIGNED_IN):
        return
    changed = await conn.fetchval(
        "UPDATE agent_attempts SET waiting_for_sign_in = $2 "
        "WHERE id = $1 AND waiting_for_sign_in <> $2 RETURNING TRUE",
        attempt_id,
        phase == SIGN_IN_WAITING,
    )
    if not changed:
        return
    await conn.execute(
        "SELECT t.id FROM agent_threads t JOIN agent_jobs j ON j.thread_id = t.id "
        "WHERE j.id = $1 FOR NO KEY UPDATE OF t",
        job_id,
    )
    await conn.execute("UPDATE agent_jobs SET updated_at = NOW() WHERE id = $1", job_id)
