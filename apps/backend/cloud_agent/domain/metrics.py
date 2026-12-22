"""What one read of the database tells the metrics endpoint.

Counts, ages and Host names only. The turn ids are how one read is compared
with the next (:mod:`cloud_agent.metrics.turns`); they are never exposed.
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


@dataclass(frozen=True, slots=True)
class HostSlots:
    """One Host's slots. ``slots`` is ``None`` until the Host reports how many it has."""

    host: str
    slots: int | None
    used: int


@dataclass(frozen=True, slots=True)
class DeploymentReading:
    """The queue, the Hosts and the turns' progress, from one snapshot."""

    #: The database's own time of the snapshot.
    read_at: datetime
    #: Queued turns a Host could take now, or once their claim backoff ends;
    #: not those behind an unfinished turn of their own conversation, nor those
    #: that their owner's cap on running turns holds back.
    queued: int
    #: How long the first of ``queued`` has waited; 0 when none does.
    oldest_wait_s: float
    hosts: tuple[HostSlots, ...]
    turns: tuple[TurnProgress, ...]
