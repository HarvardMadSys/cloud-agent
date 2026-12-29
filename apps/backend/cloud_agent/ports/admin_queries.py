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
    from cloud_agent.schemas.admin_conversations import (
        AdminConversationDetail,
        AdminConversationList,
        ConversationCursor,
        ConversationTurnsCursor,
    )
    from cloud_agent.schemas.admin_database import (
        DatabaseQuery,
        DatabaseQueryResult,
        DatabaseTables,
    )
    from cloud_agent.schemas.admin_observability import AdminRunList, RunCursor, RunFilters
    from cloud_agent.schemas.admin_sandbox_inventory import (
        AdminSandboxInventoryPage,
        SandboxInventoryCursor,
    )
    from cloud_agent.schemas.admin_sandboxes import (
        AdminSandboxDetail,
        AdminSandboxHistoryPage,
        AdminSandboxList,
        SandboxCursor,
        SandboxHistoryCursor,
        SandboxStateFilter,
    )


class UsageQueryUnavailable(Exception):
    """The usage could not be read in time."""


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


class AdminConversationQueries(Protocol):
    """Conversations whose turns match a run cohort, and one conversation's turns."""

    async def list_conversations(
        self,
        *,
        filters: RunFilters,
        since: datetime,
        until: datetime,
        cursor: ConversationCursor | None,
        limit: int,
    ) -> AdminConversationList:
        """Conversations ordered by their newest matching turn, then identity.

        A Fork's copied turns match nothing, except that a Fork without a turn
        of its own is listed by them while ``filters`` names no state.
        """
        ...

    async def detail(
        self,
        thread_id: str,
        *,
        filters: RunFilters,
        since: datetime | None,
        until: datetime | None,
        cursor: ConversationTurnsCursor | None,
        limit: int,
    ) -> AdminConversationDetail | None:
        """Keep all turns in context, marking matches instead of hiding siblings."""
        ...


class AdminCredentialQueries(Protocol):
    """What one account has connected that holds a credential, never the credential."""

    async def account_credentials(self, account_id: str) -> dict[str, list[dict[str, Any]]]:
        """The account's live rows of each kind, oldest first, without a secret column.

        ``model_connections`` (id, name, base_url, enabled, created_at),
        ``kept_sign_ins`` (runtime, updated_at), ``github`` (github_user_id,
        login, connected_at), ``gitlab`` (id, username, web_url, created_at),
        ``mcp`` (id, label, url, auth_kind, account_label, hint, enabled,
        status, created_at) and ``ssh_servers`` (id, name, address, port,
        username, public_key, status, created_at). ``last_turns`` has one row
        per source the account's turns ran on (``source``, ``at``): the newest
        turn it started there, a Fork's copied turns left out.
        """
        ...


class AdminAccountImpactQueries(Protocol):
    """What an action on an account, or an issuer change, would reach; read before it is taken."""

    async def account_impact(self, account_id: str) -> dict[str, Any]:
        """The account's counts, and ``termination_open``.

        What ending its access stops: ``running_turns``, ``queued_turns``,
        ``waiting_messages`` (in queues not paused yet), ``active_goals``,
        ``live_sandboxes`` (running groups whose every member is its own),
        ``resident_chats``, ``environment_runs`` (tests and prebuilds queued
        or running), ``environment_actions`` and ``sessions`` (live sign-ins).
        What erasure checks and settles: ``sandboxes`` not yet deleted,
        ``unsettled_environment_runs`` a host has yet to clean up,
        ``hosts_to_clear``, asked to delete what moved sandboxes left there,
        ``left_on_removed_hosts`` with what removed hosts may still hold,
        ``retained_archives`` and ``retained_snapshots`` left in the bucket,
        ``team_environments`` it made in active teams, and the active teams it owns, ``teams_alone`` and ``teams_shared``.
        """
        ...

    async def provider_links(self, issuer: str, actor_account_id: str | None) -> dict[str, Any]:
        """Accounts linked to the sign-in provider at ``issuer``.

        ``accounts``, ``administrators``, ``provider_only`` (no other way to
        sign in) and ``includes_you`` (``actor_account_id`` is one of them).
        """
        ...


class AdminDatabaseQueries(Protocol):
    """Read-only, parameterized access to explicitly reviewed Agent columns."""

    async def list_tables(self) -> DatabaseTables:
        """The reviewed tables and the columns of each that may be read."""
        ...

    async def query(self, request: DatabaseQuery) -> DatabaseQueryResult:
        """One bounded, filtered page of a reviewed table.

        Raises:
            DatabaseQueryInvalid: If the request names an unreviewed column or value.
            DatabaseQueryTimeout: If the statement exceeds its timeout.
            DatabaseQueryUnavailable: If the database cannot answer.
        """
        ...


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


class AdminOverviewQueries(Protocol):
    """The counts the admin Overview shows that no other admin read gives."""

    async def pending_applications(self, *, named: int) -> PendingApplications:
        """How many applications wait for review, and who the ``named`` longest waiting are."""
        ...

    async def unfinished_turns(self) -> UnfinishedTurns:
        """How many turns run now, and how many wait to be started."""
        ...

    async def unfinished_deletions(self, *, before: datetime, named: int) -> UnfinishedDeletions:
        """The sandbox deletions requested before ``before`` that have not finished.

        However old, and also those whose automatic retries stopped, which wait for an
        administrator to resume them. The ``named`` longest waiting are named.
        """
        ...

    async def failed_turns(self, *, since: datetime, until: datetime) -> FailedTurns:
        """The turns created in ``[since, until)`` that ended failed.

        The same turns the admin runs list shows for ``state=failed`` and that
        window, so a Fork's copies of its source's turns are left out.
        """
        ...

    async def shared_token_actions(self, *, since: datetime) -> tuple[int, datetime | None]:
        """How many audit entries the shared ``ADMIN_TOKEN`` wrote from ``since``, and the newest.

        The entries the Audit log lists for that actor: what the token changed
        or read there, not every request it made.
        """
        ...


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
        :meth:`AdminConversationQueries.detail` returns them.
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


class AdminSandboxInventory(Protocol):
    """Consistent pages of every sandbox group, then only the groups that changed."""

    async def read(
        self,
        *,
        cursor: SandboxInventoryCursor | None,
        state: str,
        include_archived: bool,
        limit: int,
    ) -> AdminSandboxInventoryPage:
        """Return one projected snapshot page or one bounded change page."""
        ...


class AdminSandboxQueries(Protocol):
    """Sandbox groups, one group's detail, and its history."""

    @property
    def inventory(self) -> AdminSandboxInventory:
        """The snapshot-and-changes reader behind the console's sandbox list."""
        ...

    async def list_sandboxes(
        self,
        *,
        cursor: SandboxCursor | None,
        limit: int,
        state: SandboxStateFilter,
        include_archived: bool = False,
    ) -> AdminSandboxList:
        """A page of the groups in ``state``, archived ones only when asked for."""
        ...

    async def detail(self, sandbox_id: str) -> AdminSandboxDetail | None:
        """One group with its members, checkpoints and deletion attempts."""
        ...

    async def history(
        self,
        sandbox_id: str,
        *,
        cursor: SandboxHistoryCursor | None,
        limit: int,
    ) -> AdminSandboxHistoryPage | None:
        """A page of one group's lifecycle events, or None when it does not exist."""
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
    ) -> list[dict[str, Any]]:
        """What the model relay recorded for provided models over ``[first_day, last_day]``.

        One row adds up every request the relay recorded on those UTC days
        that matches ``user_id`` and ``model`` (``level`` ``"total"``). Then
        one row per account of ``user_ids`` (``"user"``) and one per model of
        ``models`` (``"model"``) among them. Each row has ``level``,
        ``user_id``, ``model``, ``cost_microusd``, ``requests`` and
        ``estimated_requests``.

        Raises:
            UsageQueryUnavailable: If the read fails or exceeds its timeout.
        """
        ...
