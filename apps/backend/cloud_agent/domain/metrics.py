"""What one read of the database tells the metrics endpoint: counts, ages and Host names only.

Turn ids only compare one read with the next; they are never exposed.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime


@dataclass(frozen=True, slots=True)
class PoolUsage:
    """How many pooled database connections are taken, of how many."""

    in_use: int
    size: int


@dataclass(frozen=True, slots=True)
class TurnProgress:
    """Where one turn is."""

    turn_id: str
    state: str
    #: Seconds from when the turn could start to its first attempt; ``None``
    #: unless that attempt began since the time the read was asked about.
    start_wait_s: float | None
    #: The Host of its last attempt; ``None`` when it has none, or its Host was deleted since.
    host: str | None


@dataclass(frozen=True, slots=True)
class HostSlots:
    """One Host's slots. ``slots`` is ``None`` until the Host reports how many it has."""

    host: str
    slots: int | None
    used: int


@dataclass(frozen=True, slots=True)
class DeploymentReading:
    """The queue, the Hosts and the turns' progress, from one snapshot."""

    read_at: datetime
    #: Turns a Host could take now or after their claim backoff: not those behind an unfinished turn
    #: of their conversation or held back by their owner's cap.
    queued: int
    #: How long the first of ``queued`` has waited; 0 when none does.
    oldest_wait_s: float
    hosts: tuple[HostSlots, ...]
    turns: tuple[TurnProgress, ...]
