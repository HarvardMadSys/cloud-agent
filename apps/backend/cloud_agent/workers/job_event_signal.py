"""Wake an owner's event stream when its job stores an event or changes state.

A job's change of state is notified on ``agent_job_events`` with the job's id
by a trigger (migration ``0030``), and the process's shared listener
(``notifications``) hands it here. A stored event is not: the store hands the
job to this process's :class:`~cloud_agent.workers.change_wakes.ProcessWakes`
once the upload has committed, which wakes these streams at once and notifies
the other processes on the same channel (migration ``0130``). Only streams of
that job are woken; each then reads the events table from its own cursor.
"""

from __future__ import annotations

from cloud_agent.ports.change_wakes import JOB_EVENTS_CHANNEL
from cloud_agent.workers.notifications import KeyedSignal

CHANNEL = JOB_EVENTS_CHANNEL


class JobEventSignal(KeyedSignal):
    """Per-job wake-ups for the event streams of this process."""

    channel = CHANNEL
