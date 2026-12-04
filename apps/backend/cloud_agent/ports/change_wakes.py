"""Port: wake whoever waits on a change, once the transaction that made it has committed.

An owner's event stream and change stream wait on a Postgres channel, and read
the rows themselves when it says something changed
(``cloud_agent.workers.notifications``). Row triggers used to say so from
inside the writing transaction. Every transaction that notifies takes
Postgres's single notify lock at commit and holds it through its WAL flush, so
no two of them commit together, and a streaming turn uploads its events
several times a second. The writers of job events now name what they changed
here instead, after their own commit (migration ``0130_drop_event_notify_trigger``).

A wake is only a hint to read again: the rows stay the record, and a reader
that misses one reads on its own backstop clock.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Iterable

#: The channel a job's event streams wait on; the payload is the job's id.
JOB_EVENTS_CHANNEL = "agent_job_events"
#: The channel an owner's change streams wait on; the payload is the JSON
#: object ``{"user", "kind", "id"}``, as the owner triggers send it.
OWNER_CHANGES_CHANNEL = "agent_owner_changes"
#: The channel idle hosts wait on (``cloud_agent.workers.work_signal``). The
#: ``agent_jobs`` trigger names a host or a turn on it (migration ``0129``); a
#: queued environment run is announced here too, by its writer.
WORK_CHANNEL = "agent_work_available"
#: What starts the payload that announces a queued environment run, followed by
#: the run's id. Neither a host name nor a turn's payload can start with it.
ENVIRONMENT_RUN_PREFIX = "!"
#: Send many notifications in one statement, and so one transaction: ``$1`` the
#: channels and ``$2`` the payloads, in matching order. The store's own notifier
#: (``cloud_agent.storage``) and a process's listening connection
#: (``cloud_agent.workers.notifications``) both send with it.
NOTIFY_SQL = (
    "SELECT pg_notify(n.channel, n.payload) "
    "FROM unnest($1::text[], $2::text[]) AS n(channel, payload)"
)


@dataclass(frozen=True)
class OwnerChange:
    """One thing an owner's tabs show changed: whose it is, what kind, and its id."""

    user_id: str
    kind: str
    row_id: str

    def payload(self) -> str:
        """The notification's payload, in the owner triggers' shape."""
        return json.dumps({"user": self.user_id, "kind": self.kind, "id": self.row_id})


def environment_run_payload(run_id: str) -> str:
    """The work notification that announces the queued environment run ``run_id``."""
    return ENVIRONMENT_RUN_PREFIX + run_id


class ChangeWakes(Protocol):
    """Port: wake the readers of what a committed transaction changed."""

    async def committed(
        self,
        *,
        job_events: Iterable[str] = (),
        owner_changes: Iterable[OwnerChange] = (),
        environment_runs: Iterable[str] = (),
    ) -> None:
        """Wake the streams of the jobs ``job_events`` names, and the owners of ``owner_changes``.

        ``environment_runs`` names environment runs the transaction queued, for
        the idle hosts that would claim them.

        Called once the transaction that stored them has committed, never
        inside it. It never raises: the change is already stored, and a reader
        that misses its wake reads on its backstop clock.
        """
