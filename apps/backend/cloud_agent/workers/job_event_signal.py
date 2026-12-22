"""Wake an owner's event stream when its job stores an event or changes state."""

from __future__ import annotations

from cloud_agent.ports.change_wakes import JOB_EVENTS_CHANNEL
from cloud_agent.workers.notifications import KeyedSignal


class JobEventSignal(KeyedSignal):
    """Per-job wake-ups for the event streams of this process."""

    channel = JOB_EVENTS_CHANNEL
