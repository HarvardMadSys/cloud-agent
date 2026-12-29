"""What the admin Overview counts: applications, turns and sandbox deletions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime


@dataclass(frozen=True, slots=True)
class PendingApplications:
    """The sign-up applications that wait for review."""

    count: int
    oldest_submitted_at: datetime | None
    #: Who has waited longest: each account's own name, else what it signs in with.
    names: list[str]


@dataclass(frozen=True, slots=True)
class UnfinishedTurns:
    """The turns running now and those waiting to be started."""

    running: int
    #: A turn behind an unfinished one of its conversation waits for that, and is not counted.
    waiting: int


@dataclass(frozen=True, slots=True)
class HostTurns:
    """How many turns a host had, with the name its server reports."""

    host: str
    name: str
    count: int


@dataclass(frozen=True, slots=True)
class FailedTurns:
    """The turns of a window that failed, and the host most of them last ran on."""

    count: int
    #: ``None`` when no host had taken any of them.
    most_on: HostTurns | None


@dataclass(frozen=True, slots=True)
class SandboxDeletion:
    """A sandbox whose deletion was requested and has not finished."""

    sandbox_id: str
    requested_at: datetime


@dataclass(frozen=True, slots=True)
class UnfinishedDeletions:
    """The sandbox deletions that stand open, with the longest waiting first."""

    count: int
    oldest: list[SandboxDeletion]
