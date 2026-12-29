"""The owner's pending messages: the values a queue row and its thread can carry.

A pending message was written while a turn was running and is not a turn yet; once sent, the job and
transcript row it became are the record. A paused queue stays paused until the owner continues.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from cloud_agent.domain.execution import JobRow

#: Waiting for the turn in front of it to end.
PENDING_QUEUED = "queued"
#: Being edited, or refused by a turn's checks. The queue waits for it.
PENDING_HELD = "held"
#: Chosen to go into the live turn ("send now"). It leaves the queue when the turn's stream records
#: it (``user_message``); a turn that ends without taking it puts it back in line.
PENDING_SENDING = "sending"


#: The owner stopped the turn this queue was waiting behind.
QUEUE_PAUSED_STOPPED = "stopped"
#: The turn this queue was waiting behind failed.
QUEUE_PAUSED_FAILED = "failed"
#: The conversation was archived with messages still waiting.
QUEUE_PAUSED_ARCHIVED = "archived"

#: How long a process that claimed a message sent now keeps it from the others. Longer than a
#: sandbox manager request (30 s), so a second process never replays while the host can still
#: accept the first.
HAND_OVER_LEASE_S = 60.0

#: The longest refusal kept on a held message; the column enforces the same.
MAX_PENDING_ERROR_CHARS = 2000


@dataclass(frozen=True)
class PreparedHead:
    """The queue's first message, checked by the rules every turn passes.

    Made outside the settling transaction, because the checks can reach the source-control provider.
    It applies only to the same id, revision and parent turn; otherwise the settlement asks again.
    With ``error`` set the message is held with that sentence.
    """

    message_id: str
    revision: int
    parent_job_id: str
    model: str | None = None
    reasoning_effort: str | None = None
    reset_reasoning_effort: bool = False
    skills: list[dict[str, Any]] | None = None
    attachments: list[dict[str, Any]] | None = None
    error: str | None = None
    #: The source of ``model`` when it is set.
    model_connection_id: str | None = None


@dataclass(frozen=True)
class SettleOutcome:
    """What one settlement did.

    ``job`` and ``message_id``: it turned the first message into the next turn. ``head`` and
    ``parent_job_id``: the message still has to be prepared for that turn. ``live``: a turn is
    queued or running, so nothing was settled. ``over_limit``: its owner has as many queued turns
    as allowed. ``unchecked``: the first message is due, but whether it may go could not be found
    out, so it still waits.
    """

    job: JobRow | None = None
    message_id: str | None = None
    head: dict[str, Any] | None = None
    parent_job_id: str | None = None
    live: bool = False
    over_limit: bool = False
    unchecked: bool = False
