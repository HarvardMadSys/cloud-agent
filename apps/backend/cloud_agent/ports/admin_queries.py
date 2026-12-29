"""Ports: the admin console's bounded, read-only projections across every owner.

Nothing here is fenced by ownership: the routes that reach these require an
Agent administrator, except the usage aggregate, which owner routes also read
for one owner at a time. Each protocol is implemented by the class of the same
name with a ``Postgres`` prefix under ``storage/repositories/admin/``.

The refusal of a usage read lives here, beside the protocol that raises it, so that
a caller can catch it without importing the implementation.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, Protocol

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import date, datetime

    from cloud_agent.domain.usage_sums import AdminUsageAggregate, BucketSize
    from cloud_agent.schemas.admin_observability import (
        AdminRunCounts,
        AdminRunList,
        RunCursor,
        RunFilters,
    )
    from cloud_agent.schemas.admin_startups import (
        AdminStartupList,
        AdminStartupSummary,
        StartupCursor,
        StartupFilters,
        StartupListFilters,
    )


class UsageQueryUnavailable(Exception):
    """The usage could not be read in time."""


class StartupWindowTooWide(Exception):
    """The window has more startups than can be summed up in time."""


#: What usage can be summed by. ``bucket`` is the UTC day, week or month a turn was created in, and
#: its first day names it.
UsageKey = Literal["user_id", "model", "bucket", "thread_id"]


@dataclass(frozen=True, slots=True, kw_only=True)
class UsageSelection:
    """The turns created in ``[since, until)`` that match every filter given."""

    since: datetime
    until: datetime
    user_id: str | None = None
    model: str | None = None
    runtime: str | None = None
    repo: str | None = None
    thread_ids: Sequence[str] | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class SummedUsage:
    """The usage of a selection, every turn counted once in all and once by each key asked for."""

    total: AdminUsageAggregate
    #: A key without turns is absent. None is the key of turns that have none.
    by: Mapping[UsageKey, Mapping[str | None, AdminUsageAggregate]]


class AdminRunQueries(Protocol):
    """Content-free run metadata and attempts."""

    async def list_runs(
        self,
        *,
        filters: RunFilters,
        since: datetime,
        until: datetime,
        cursor: RunCursor | None,
        limit: int,
    ) -> AdminRunList:
        """A creation-time window of runs and a keyset page within it.

        A Fork's copies of its source's turns are left out: they never ran.
        ``Storage.admin_conversations.detail`` returns them.
        """
        ...

    async def count_runs(
        self, *, filters: RunFilters, since: datetime, until: datetime, step_hours: int
    ) -> AdminRunCounts:
        """Count the runs that :meth:`list_runs` lists, by the step they were created in.

        Steps are counted from midnight UTC, so one of 24 hours is a UTC day.
        """
        ...

    async def get_run(self, job_id: str) -> dict[str, Any] | None:
        """Fetch the list's metadata fields, the session's sandbox and a failure's reason name.

        Never SELECT *, and never a failure's stored message. For a failed turn
        the reason is the name of the first failure pattern its stored message
        matches, and the exit code the message names; the message itself stays
        in the database (:mod:`cloud_agent.domain.turn_failures`).
        """
        ...

    async def attempts(self, job_id: str) -> list[dict[str, Any]]:
        """Read execution identities and their server names, without credentials or failure text."""
        ...


class AdminStartupQueries(Protocol):
    """How turns start, from the stages recorded of every attempt."""

    async def summary(
        self, *, filters: StartupFilters, since: datetime, until: datetime
    ) -> AdminStartupSummary:
        """Sum up the startups of the attempts claimed in ``[since, until)``.

        The stages alone are from one startup in some, when there are very many, and the answer
        says in how many.

        Raises:
            StartupWindowTooWide: If the window has too many to read in time.
        """
        ...

    async def list_startups(
        self,
        *,
        filters: StartupListFilters,
        since: datetime | None,
        until: datetime,
        cursor: StartupCursor | None,
        limit: int,
    ) -> AdminStartupList:
        """The startups of the attempts claimed in ``[since, until)``, and a keyset page of them.

        An attempt whose process never started has none. A page looks at a bounded number of
        attempts: with a filter that few pass it can be short, or empty, and still have a cursor.
        """
        ...


class AdminUsageQueries(Protocol):
    """Sums over what the agents reported and what the model relay recorded."""

    async def sums(
        self,
        selection: UsageSelection,
        *,
        by: Sequence[UsageKey],
        bucket: BucketSize = "day",
    ) -> SummedUsage:
        """Sum what the agents of the selected turns reported, in all and by one key or more.

        A Fork's copied turns are left out: they ran, and count, where they were copied from.

        One statement reads it all, so no turn counts as running with usage from after its end.

        Raises:
            UsageQueryUnavailable: If the read fails or exceeds its timeout.
        """
        ...

    async def account_states(self, account_ids: list[str]) -> dict[str, tuple[str, str]]:
        """Each listed account's state and application state, as People shows them.

        An id with no account is absent: an owner may be gone, or not a local
        account at all.

        Raises:
            UsageQueryUnavailable: If the read fails or exceeds its timeout.
        """
        ...

    async def provided_cost(
        self,
        *,
        first_day: date,
        last_day: date,
        user_id: str | None,
        model: str | None,
        user_ids: list[str],
        models: list[str],
        by_day: bool,
    ) -> list[dict[str, Any]]:
        """What the model relay recorded for provided models over ``[first_day, last_day]``.

        One row adds up every request the relay recorded on those UTC days
        that matches ``user_id`` and ``model`` (``level`` ``"total"``). Then
        one row per account of ``user_ids`` (``"user"``) and one per model of
        ``models`` (``"model"``) among them, and with ``by_day`` one per day
        that has a request (``"day"``). Each row has ``level``, ``user_id``,
        ``model``, ``day``, ``cost_microusd``, ``requests``,
        ``estimated_requests`` and ``unpriced_requests``: the requests recorded
        at no cost, of a model its connection still lists without a price.

        Raises:
            UsageQueryUnavailable: If the read fails or exceeds its timeout.
        """
        ...
