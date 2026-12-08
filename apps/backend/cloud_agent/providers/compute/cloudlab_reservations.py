"""What the CloudLab adapter still knows of reservations.

Acquisitions never reserve a node. Servers an earlier release added may still
carry the reservation their acquisition made and the start CloudLab scheduled
their experiment for: until then such a server waits, and releasing it deletes
the reservation after the experiment. This module holds the parts of that which
need no HTTP.
"""

from __future__ import annotations

from datetime import datetime

#: Outputs of a submission that reserved a node, which servers made before
#: acquisitions stopped reserving still carry. They never steer a new one.
SCHEDULE_FIELDS = ("reservation_id", "scheduled_start_at")


def portal_timestamp(value: object) -> datetime | None:
    """A timezone-aware Portal timestamp, or None."""
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else None
