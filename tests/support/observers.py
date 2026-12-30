"""Read what a process holds in memory and never reports.

How many streams an account holds open, who waits on a signal, what the
notification outbox still holds, which changes a host may still take and the
wake-ups kept for it, and the control state the profiler acts on: production
keeps each of these and acts on it, but nothing in production asks for it.
Tests do, so they read it here, from the objects' own state, rather than
through methods production would carry only for them.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent_shared.profiling import policy

if TYPE_CHECKING:
    from cloud_agent.api._stream_slots import StreamSlots
    from cloud_agent.workers.change_wakes import NotifyOutbox
    from cloud_agent.workers.notifications import KeyedSignal
    from cloud_agent.workers.owner_change_signal import OwnerChangeSignal, SharedReads
    from cloud_agent.workers.work_signal import WorkSignal
    from cloud_agent_shared.profiling.models import ControlState


def open_streams(slots: StreamSlots, user_id: str) -> int:
    """How many event streams ``user_id`` holds open on ``slots``."""
    return slots._open.get(user_id, 0)


def subscribers(signal: KeyedSignal | OwnerChangeSignal, key: str) -> int:
    """How many wait on ``key``: a job's waiters, or an owner's streams."""
    return len(signal._waiting.get(key, ()))


def owners_remembered(signal: OwnerChangeSignal) -> int:
    """How many owners' last changes are kept."""
    return len(signal._changed_at)


def running_reads(reads: SharedReads) -> int:
    """How many shared reads are under way."""
    return len(reads._running)


def held_notifications(outbox: NotifyOutbox) -> int:
    """How many notifications wait to be sent."""
    return len(outbox._pending)


def open_changes(signal: WorkSignal) -> int:
    """How many changes any host may take are still open."""
    return len(signal._open)


def kept_wake_ups(signal: WorkSignal) -> int:
    """How many wake-ups are kept for hosts whose claims were in flight."""
    return len(signal._spares) + (signal._tried is not None)


def parked_waits(signal: WorkSignal, host: str) -> int:
    """How many of ``host``'s waits are parked."""
    return len(signal._waits.get(host, ()))


def acting_control_state() -> ControlState:
    """The profiling control state this process acts on.

    Under Admin control it is the published snapshot; in any other mode it
    is empty, whatever the store holds.
    """
    return policy._load()
