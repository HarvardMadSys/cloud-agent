"""Ports: the admin console's bounded, read-only projections across every owner.

Nothing here is fenced by ownership: the routes that reach these require an
Agent administrator, except the usage aggregate, which owner routes also read
for one owner at a time. Each protocol is implemented by the class of the same
name with a ``Postgres`` prefix under ``storage/repositories/admin/``.

The usage refusals live here, beside the protocol that raises them, so that a
caller can catch one without importing the implementation.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from datetime import date, datetime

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
        AdminSandboxList,
        AdminSandboxTrajectoryPage,
        SandboxCursor,
        SandboxStateFilter,
        SandboxTrajectoryCursor,
    )


class UsageQueryTooLarge(Exception):
    """The selection exceeds a published bound and is refused as a whole."""


class UsageQueryUnavailable(Exception):
    """The selection could not be read within its bounds."""


#: Owners' sums, then a batch of runs left out of them and those runs' attempt rows; see
#: :meth:`AdminUsageQueries.owner_sums`.
OwnerSumsPart = tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]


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


class AdminOverviewQueries(Protocol):
    """The counts the admin Overview shows that no other admin read gives."""

    async def pending_applications(self) -> tuple[int, datetime | None]:
        """How many applications wait for review, and when the oldest was submitted."""
        ...

    async def failed_turns(self, *, since: datetime, until: datetime) -> int:
        """How many turns created in ``[since, until)`` ended failed.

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
    """Content-free run metadata, attempts, usage inputs and resource rows."""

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

    async def usage_inputs(self, job_id: str) -> dict[str, Any]:
        """Project numeric usage and hashed identities for accounting and timing.

        Hashing response and tool IDs preserves equality without fetching their
        arbitrary text. Tool pairs stay within an execution. Attempt totals,
        duplicate blocks, zero-output detection and each runtime's cache
        convention still use the shared summarizer.
        """
        ...

    async def resources(self, job_id: str, attempt_id: int) -> dict[str, Any] | None:
        """Read one attempt's resource rows with their original source and gaps.

        ``turn_summary`` is returned as the stored snapshot, not as the
        response projection: the caller runs it through the shared reducer,
        which is also what the Runs list uses. Selecting the projection here
        would be a second implementation of the same rules.
        """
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
    """Sandbox groups, one group's detail, and its trajectory."""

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

    async def trajectory(
        self,
        sandbox_id: str,
        *,
        cursor: SandboxTrajectoryCursor | None,
        limit: int,
    ) -> AdminSandboxTrajectoryPage | None:
        """A page of one group's lifecycle events, or None when it does not exist."""
        ...


class AdminUsageQueries(Protocol):
    """Bounded usage aggregation over one repeatable-read view of the database."""

    async def selection(
        self,
        *,
        since: datetime,
        until: datetime,
        user_id: str | None,
        model: str | None,
        runtime: str | None,
        repo: str | None,
        max_runs: int,
        max_attempts: int,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Read one selection's jobs and their attempts' usage from one view.

        Every statement shares one read-only repeatable-read transaction, so
        the job metadata the aggregate counts and the usage it sums can only
        describe the same instant: never a run still ``running`` beside the
        usage its finished attempt had already reported.

        The cohort is read first, then its attempts are counted before any is
        read. An oversized selection is refused rather than trimmed, so no total
        is quietly computed from a subset of the runs that matched.

        Returns:
            The cohort rows, and one row per attempt with ``job_id``, ``attempt_id``,
            ``attempt_no`` and ``rollup``, ``None`` for an attempt without events.

        Raises:
            UsageQueryTooLarge: If the selection exceeds any budget.
            UsageQueryUnavailable: If a statement fails or exceeds its timeout.
        """
        ...

    def batched_selection(
        self,
        *,
        since: datetime,
        until: datetime,
        user_id: str,
        thread_ids: list[str] | None,
        max_runs: int,
        max_attempts: int,
        deadline: float,
    ) -> AsyncIterator[tuple[list[dict[str, Any]], list[dict[str, Any]]]]:
        """Yield one owner's selection as consecutive bounded batches.

        Every batch is read in the same read-only repeatable-read transaction,
        so the batches together describe one instant exactly as a single
        selection would. A batch holds at most ``max_runs`` runs and
        ``max_attempts`` attempts; one that would not is retried at half the
        size, down to :data:`MIN_BATCH_RUNS`. Nothing is skipped: the batches
        partition every run the predicate selects. Rollups reduced on the way
        are stored once the read is over, as :meth:`selection` stores them.

        Yields:
            Each batch's cohort rows and their attempt rows, shaped as
            :meth:`selection` returns them.

        Raises:
            UsageQueryTooLarge: If even the smallest batch exceeds a budget.
            UsageQueryUnavailable: If a statement fails, times out, or the
                whole read passes ``deadline`` (a ``time.monotonic`` instant).
        """
        ...

    def owner_sums(
        self,
        *,
        since: datetime,
        until: datetime,
        max_runs: int,
        max_attempts: int,
        deadline: float,
    ) -> AsyncIterator[OwnerSumsPart]:
        """Yield every owner's runs created in ``[since, until)``, summed where they can be.

        The first part holds one row per owner, summed by the database: ``user_id`` (``None``
        when empty) and the fields of ``AdminUsageAggregate``. A run is in it only when every
        attempt's stored usage covers its newest event. The runs that are not come after it as
        batches shaped and bounded as :meth:`batched_selection` yields them, with no owner
        rows. Every part is read in one view, no run is in two, and an owner may be in both.

        Raises:
            UsageQueryTooLarge: If even the smallest batch exceeds a budget.
            UsageQueryUnavailable: If a statement fails, times out, or the
                whole read passes ``deadline`` (a ``time.monotonic`` instant).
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
