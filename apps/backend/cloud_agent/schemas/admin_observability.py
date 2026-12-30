"""Content-free admin read models and scoped pagination for stored observations."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Literal, Protocol

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from cloud_agent.domain.attempt_totals import (
    SessionStatistics,  # noqa: TC001 — Pydantic resolves this at runtime.
)
from cloud_agent.domain.turn_failures import (
    TurnFailureReason,  # noqa: TC001 — Pydantic resolves this at runtime.
)
from cloud_agent.domain.turn_wait import (
    TurnWaitCause,  # noqa: TC001 — Pydantic resolves this at runtime.
    TurnWaitScope,  # noqa: TC001 — Pydantic resolves this at runtime.
)
from cloud_agent.schemas.resources import (
    RunResourceSummary,  # noqa: TC001 — Pydantic resolves this at runtime.
)
from cloud_agent.usage.turn_report import (
    JobUsageResponse,  # noqa: TC001 — Pydantic resolves this at runtime.
)


class AdminRun(BaseModel):
    """One user turn, without its prompt, result, raw error or caller metadata."""

    id: str
    thread_id: str | None = None
    title: str | None = None
    turn_no: int
    user_id: str
    #: Null for a temporary workspace and for a chat of a project.
    repo: str | None
    project_name: str | None = Field(
        default=None, description="The project the chat works in; null outside of one."
    )
    project_repositories: list[str] = Field(
        default_factory=list, description="The project's repositories, as the chat has them."
    )
    runtime: str
    model: str
    reasoning_effort: str | None = None
    execution_profile: str
    state: str
    created_at: datetime
    updated_at: datetime
    hosts: list[str] = Field(default_factory=list)
    physical_hosts: list[str] = Field(
        default_factory=list,
        description="Distinct physical host labels, falling back to runner IDs when unreported.",
    )
    tool_calls: int | None = Field(
        default=None, description="Null while an attempt is not converted from its events."
    )
    resource_summary: RunResourceSummary | None = Field(
        default=None, description="Compact resources of this run; null when no attempt has them."
    )


class AdminRunList(BaseModel):
    """A stable creation-time window and a keyset page within it."""

    runs: list[AdminRun]
    since: datetime
    until: datetime
    next_cursor: str | None = None


class AdminRunCount(BaseModel):
    """The turns created within one step."""

    since: datetime = Field(description="When the step starts, also where the window starts later.")
    turns: int = Field(ge=1, description="Every turn created in it, whatever became of it.")
    failed: int = Field(ge=0)


class AdminRunCounts(BaseModel):
    """How many turns were created in each step of a window, oldest first, without empty steps."""

    since: datetime
    until: datetime
    step_hours: int
    counts: list[AdminRunCount]


class AdminAttempt(BaseModel):
    """The execution identity needed to scope events and resource measurements."""

    attempt_id: int
    attempt_no: int
    host: str | None = None
    physical_host: str | None = Field(
        default=None,
        description="The host's physical server name, else its ID; null when no host claimed it.",
    )
    status: str
    started_at: datetime
    finished_at: datetime | None = None


class AdminRunFailure(BaseModel):
    """Why a failed turn ended, as a fixed reason, never the stored message, which can quote content."""

    reason: TurnFailureReason
    exit_code: int | None = Field(
        default=None, description="The exit code the message names, for an agent or setup exit."
    )


class AdminEarlierTurn(BaseModel):
    """The unfinished turn of the same task that runs first."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    turn_no: int
    state: str


class AdminTurnWait(BaseModel):
    """The one cause a turn that has not begun waits for, and what it is about."""

    model_config = ConfigDict(from_attributes=True)

    cause: TurnWaitCause = Field(
        description=(
            "The first cause in the order that servers are handed turns; `said_of` says which "
            "servers a cause about servers means. `unknown` when nothing that is known keeps it, "
            "or that could not be read."
        )
    )
    said_of: TurnWaitScope | None = Field(
        description=(
            "Which servers the cause is about: `host`, the `only` one that can run the turn; "
            "`every` one that could; or, where their causes differ, `host`, the `nearest` to "
            "taking it."
        )
    )
    host: str | None = Field(
        description=(
            "The server it waits for, that starts it, that had it when it was given back, or that "
            "its sandbox left."
        )
    )
    physical_host: str | None = Field(
        description="That server's physical server name, else its ID."
    )
    sandbox_id: str | None = Field(
        description=(
            "The turn's sandbox, with `sandbox_busy`, `sandbox_left_server`, `archives_off`, "
            "`restore_failed` and `restoring`."
        )
    )
    slots_used: int | None = Field(
        description="With `server_full`: the slots in use on that server, or on all of them."
    )
    slots: int | None = Field(description="With `server_full`: how many slots there are.")
    earlier: AdminEarlierTurn | None = Field(description="With `earlier_turn`: that turn.")
    running_turns: int | None = Field(
        description="With `account_limit`: how many turns the account runs."
    )
    turn_limit: int | None = Field(description="With `account_limit`: how many it may run at once.")
    own_limit: bool | None = Field(
        description="With `account_limit`: whether the limit was set for this account alone."
    )
    retry_at: datetime | None = Field(
        description="With `handed_back`: when it is offered to a server again, if not yet."
    )
    reason: str | None = Field(
        description="With `handed_back`: the code of the reason, which a server or the control plane gave."
    )


class AdminRunDetail(BaseModel):
    """Stored activities and usage, with no queue analytics."""

    run: AdminRun
    attempts: list[AdminAttempt]
    usage: JobUsageResponse
    session_statistics: SessionStatistics | None = None
    sandbox_id: str | None = Field(
        default=None, description="The sandbox the turn's session is a member of now, if any."
    )
    failure: AdminRunFailure | None = Field(
        default=None, description="Why the turn failed; null unless it failed."
    )
    wait: AdminTurnWait | None = Field(
        default=None,
        description="Why the turn has not begun; null once its agent has the message, or it ended.",
    )


class RunFilters(BaseModel):
    """Exact-match selectors; none of them searches event or prompt content."""

    user_id: str | None = Field(None, max_length=256)
    repo: str | None = Field(None, max_length=256)
    state: str | None = Field(None, max_length=64)
    runtime: str | None = Field(None, max_length=128)
    model: str | None = Field(None, max_length=256)
    host: str | None = Field(None, max_length=256)


class RunCursor(BaseModel):
    """Creation-time tie breaker, bound to the filters and original window."""

    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    scope: str
    since: AwareDatetime
    until: AwareDatetime
    created_at: AwareDatetime
    job_id: str = Field(min_length=1, max_length=256)


#: How many steps a window may have, which is more than a chart has room for.
MAX_RUN_STEPS = 400


def check_run_steps(*, since: datetime, until: datetime, step_hours: int) -> None:
    """Refuse a step so short that the answer would be long."""
    # A window that starts within a step touches one more than its length holds.
    if (until - since) / timedelta(hours=step_hours) > MAX_RUN_STEPS - 1:
        raise ValueError(f"Use a longer step: a window has at most {MAX_RUN_STEPS} steps.")


class CreationWindowCursor(Protocol):
    """The timestamp fields shared by run and conversation list cursors."""

    since: datetime
    until: datetime
    created_at: datetime


def resolve_run_window(
    *,
    since: datetime | None,
    until: datetime | None,
    cursor: CreationWindowCursor | None,
) -> tuple[datetime, datetime]:
    """Keep a seven-day default stable on later pages; bound each query to a year."""
    if cursor is not None:
        if (since is not None and since != cursor.since) or (
            until is not None and until != cursor.until
        ):
            raise ValueError("The pagination cursor belongs to a different time window.")
        since, until = cursor.since, cursor.until
    until = until or datetime.now(UTC)
    try:
        since = since or until - timedelta(days=7)
        if since.tzinfo is None or until.tzinfo is None:
            raise ValueError("Time window boundaries must include a time zone.")
        # Near the calendar's edges a boundary has no UTC instant.
        since, until = since.astimezone(UTC), until.astimezone(UTC)
    except OverflowError:
        raise ValueError("Use a time window between the years 1 and 9999, in UTC.") from None
    if not since < until or until - since > timedelta(days=366):
        raise ValueError("Use a positive time window of at most 366 days.")
    if cursor is not None and not since <= cursor.created_at < until:
        raise ValueError("The pagination cursor is outside its time window.")
    return since, until
