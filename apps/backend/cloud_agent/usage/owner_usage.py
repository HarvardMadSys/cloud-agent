"""An owner's own containers and what they have used, for the Usage page.

Nothing here names a host, container ID, image or generation: those describe the platform, not the
owner's work.
"""

from __future__ import annotations

import math
import re
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.domain.cursors import cursor_scope
from cloud_agent.domain.usage_sums import AdminUsageAggregate  # noqa: TC001
from cloud_agent.usage.admin_usage import AdminUsageBreakdown, AdminUsageDay  # noqa: TC001
from cloud_agent.usage.usage_range import UsageRange  # noqa: TC001

ContainerState = Literal[
    "starting", "running", "stopping", "stopped", "stored", "deleting", "unavailable"
]
#: The order counts are reported in, and the order a page lists containers in.
CONTAINER_STATES: tuple[ContainerState, ...] = (
    "running",
    "starting",
    "stopping",
    "stopped",
    "stored",
    "deleting",
    "unavailable",
)
#: How each stored lifecycle state reads to its owner: ``cold`` is kept only as a
#: checkpoint, ``lost`` is one the host no longer reports.
_STATE_VIEW: dict[str, ContainerState] = {
    "provisioning": "starting",
    "starting": "starting",
    "restoring": "starting",
    "running": "running",
    "stopping": "stopping",
    "stopped": "stopped",
    "cold": "stored",
    "lost": "unavailable",
}
#: Stored states that hold a CPU and memory reservation: running time is spent in one.
RUNNING_STATES: tuple[str, ...] = ("starting", "running", "stopping")
#: Stored states listed before the rest, newest activity first within each.
ACTIVE_STATES: tuple[str, ...] = ("provisioning", "starting", "restoring", "running", "stopping")

#: Containers on one page, and the most a client may ask for.
DEFAULT_CONTAINER_PAGE = 50
MAX_CONTAINER_PAGE = 100
#: Chats named on one container; the rest are counted.
MAX_CONTAINER_CHATS = 20
#: A sample older than this no longer describes a running container's use.
READING_STALE_SECONDS = 90.0
#: Running containers whose current use is summed, against one unbounded read.
MAX_SUMMED_CONTAINERS = 1000

#: Longest gap between two samples that still counts as continuous use. Hosts report every 30
#: seconds; a longer gap means reports were lost.
MAX_SAMPLE_GAP_SECONDS = 120.0
CONTAINER_CURSOR_SCOPE = cursor_scope(["owner-containers"])

_MEMORY_LIMIT = re.compile(r"(\d+(?:\.\d+)?)([bkmgt]?)b?")
_MEMORY_UNITS = {"": 1, "b": 1, "k": 1024, "m": 1024**2, "g": 1024**3, "t": 1024**4}


def container_state(state: str, deletion_state: str) -> ContainerState:
    """Name a stored lifecycle state the way its owner reads it.

    A deletion is ``pending`` until its archive is uploaded, ``archived`` until the container is
    gone.
    """
    if deletion_state in {"pending", "archived"}:
        return "deleting"
    return _STATE_VIEW.get(state, "unavailable")


def memory_limit_bytes(value: str | None) -> int | None:
    """Read a Docker memory limit such as ``4g`` or ``512m``; None when unreadable."""
    match = _MEMORY_LIMIT.fullmatch((value or "").strip().lower())
    if match is None:
        return None
    amount = float(match.group(1)) * _MEMORY_UNITS[match.group(2)]
    return int(amount) if amount > 0 and math.isfinite(amount) else None


def cpu_limit_cores(value: str | None) -> float | None:
    """Read a Docker CPU limit such as ``2`` or ``1.5``; None when unreadable."""
    try:
        cores = float((value or "").strip())
    except ValueError:
        return None
    return cores if cores > 0 and math.isfinite(cores) else None


def measured_interval(
    *,
    sampled_at: datetime,
    previous_sampled_at: datetime | None,
    cpu_window_seconds: float | None,
) -> float:
    """The seconds of use one new sample of a running container stands for.

    The control plane sees about every other sample, so each stands for the time since the previous
    one accepted.

    After a start, or too long a gap, it stands only for the interval its own CPU rate covered.
    """
    if previous_sampled_at is not None:
        gap = (sampled_at - previous_sampled_at).total_seconds()
        if 0 < gap <= MAX_SAMPLE_GAP_SECONDS:
            return gap
    if cpu_window_seconds is None or not cpu_window_seconds > 0:
        return 0.0
    return min(cpu_window_seconds, MAX_SAMPLE_GAP_SECONDS)


def utc_day_shares(*, ended_at: datetime, seconds: float) -> list[tuple[date, float]]:
    """How much of ``seconds`` of use ending at ``ended_at`` falls on each UTC day, earliest first.

    A sample taken exactly at midnight stands wholly for the day before.
    """
    shares: list[tuple[date, float]] = []
    end = ended_at.astimezone(UTC)
    left = seconds
    while left > 0:
        start = end.replace(hour=0, minute=0, second=0, microsecond=0)
        if start == end:
            start -= timedelta(days=1)
        share = min(left, (end - start).total_seconds())
        shares.append((start.date(), share))
        left -= share
        end = start
    return shares[::-1]


class OwnerContainerChat(BaseModel):
    """A chat whose work runs in this container."""

    model_config = ConfigDict(extra="forbid")

    thread_id: str
    #: The chat's latest turn, which is what a chat link opens.
    job_id: str | None = None
    title: str | None = None
    archived: bool = False


class OwnerContainerReading(BaseModel):
    """The latest Docker sample of a running container."""

    model_config = ConfigDict(extra="forbid")

    cpu_cores: float | None = Field(None, ge=0)
    memory_bytes: int | None = Field(None, ge=0)
    sampled_at: datetime
    stale: bool


class OwnerContainer(BaseModel):
    """One container and the chats that share it."""

    model_config = ConfigDict(extra="forbid")

    id: str
    state: ContainerState
    repo: str | None = None
    chats: list[OwnerContainerChat] = Field(max_length=MAX_CONTAINER_CHATS)
    chat_count: int = Field(ge=0)
    cpu_limit_cores: float | None = None
    memory_limit_bytes: int | None = None
    reading: OwnerContainerReading | None = None
    created_at: datetime
    last_activity_at: datetime
    idle_deadline: datetime | None = None


class OwnerCurrentUse(BaseModel):
    """What the owner's running containers use now, from their fresh samples."""

    model_config = ConfigDict(extra="forbid")

    cpu_cores: float = Field(ge=0)
    memory_bytes: int = Field(ge=0)
    #: Running containers whose fresh sample is in the sums.
    measured: int = Field(ge=0)
    #: Running containers without one, left out of the sums.
    unmeasured: int = Field(ge=0)


class OwnerContainerList(BaseModel):
    """A page of the owner's containers, with counts and sums over all of them."""

    model_config = ConfigDict(extra="forbid")

    observed_at: datetime
    counts: dict[ContainerState, int]
    total_count: int = Field(ge=0)
    current: OwnerCurrentUse
    containers: list[OwnerContainer]
    next_cursor: str | None = None


class OwnerContainerCursor(BaseModel):
    """Continue a container page after the last row of the previous one."""

    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    scope: str
    rank: int = Field(ge=0, le=1)
    last_activity_at: datetime
    id: str = Field(min_length=1, max_length=256)


class OwnerResourceTotals(BaseModel):
    """Running and measured time, and the CPU and memory used over it."""

    model_config = ConfigDict(extra="forbid")

    running_seconds: float = Field(ge=0)
    #: Running time covered by samples. CPU and memory describe only this.
    measured_seconds: float = Field(ge=0)
    cpu_core_seconds: float = Field(ge=0)
    memory_byte_seconds: float = Field(ge=0)


class OwnerResourceDay(OwnerResourceTotals):
    """One UTC day of the window; the last one ends now."""

    date: str
    since: datetime
    until: datetime


class OwnerResourceHistory(BaseModel):
    """The owner's container use per UTC bucket, summed over every container."""

    model_config = ConfigDict(extra="forbid")

    since: datetime
    until: datetime
    generated_at: datetime
    totals: OwnerResourceTotals
    days: list[OwnerResourceDay]
    period: UsageRange | None = None


class OwnerTokenUsage(BaseModel):
    """The owner's model usage for runs created in the window, as the admin Usage page counts it."""

    model_config = ConfigDict(extra="forbid")

    since: datetime
    until: datetime
    generated_at: datetime
    summary: AdminUsageAggregate
    #: One entry per bucket of ``period`` (a day, week or month).
    days: list[AdminUsageDay]
    by_model: AdminUsageBreakdown
    period: UsageRange | None = None
