"""How turns start, as the admin pages read it from the recorded stages, without any text."""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 — Pydantic resolves annotations at runtime.
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from cloud_agent.schemas.admin_observability import resolve_run_window
from cloud_agent_shared.storable_fields import (
    DbBigint,
)

#: Selects the startups for which an agent version or a path was not recorded.
NOT_RECORDED = "unknown"

StartupState = Literal["open", "done", "failed", "stopped", "lost"]

_Milliseconds = Annotated[
    float | None, Field(description="Of those that are done; null when none is.")
]


class StartupFilters(BaseModel):
    """Exact-match selectors of the startups that are summed up."""

    runtime: str | None = Field(None, max_length=128)
    runtime_version: str | None = Field(None, max_length=128)
    execution_profile: str | None = Field(None, max_length=64)
    path: str | None = Field(None, max_length=128)
    host: str | None = Field(None, max_length=256)


class StartupListFilters(StartupFilters):
    """And those of the list alone."""

    state: StartupState | None = None
    job_id: str | None = Field(None, max_length=256)
    thread_id: str | None = Field(None, max_length=256)
    attempt_id: DbBigint | None = None

    @property
    def name_one(self) -> bool:
        """Whether they select one turn's, one conversation's or one attempt's startups."""
        return any(named is not None for named in (self.job_id, self.thread_id, self.attempt_id))


class StartupFigures(BaseModel):
    """How many there were, and how long those took that are done."""

    count: int
    failed: int
    p50_ms: _Milliseconds
    p95_ms: _Milliseconds


class StartupLengths(StartupFigures):
    """And the shortest and the longest."""

    min_ms: _Milliseconds
    max_ms: _Milliseconds


class AdminStartupTotals(StartupLengths):
    """All the startups, by how each stands."""

    done: int
    stopped: int
    lost: int = Field(description="Cut off with its attempt: a process died or a lease ran out.")
    open: int = Field(description="Still under way.")


class AdminStartupGroup(StartupLengths):
    """The startups of one agent version, in one execution profile, that took one path."""

    runtime: str
    runtime_version: str | None = Field(description="Null when it was not recorded.")
    execution_profile: str
    path: str | None = Field(
        description="What the start had to do for a running agent, from `new_group` to "
        "`reuse_live`. Null when it ended before that was known."
    )


class AdminStartupStage(StartupFigures):
    """One stage of the startups. Stages can overlap, so they add up to nothing."""

    name: str | None = Field(description="Null for a stage that this release does not know.")
    part: Literal["runner", "sandbox_manager"] = Field(description="Which part of a host ran it.")
    within: str | None = Field(description="The runner's stage it ran inside, if any.")


class AdminStartupSummary(BaseModel):
    """How the turns of a time window started."""

    since: datetime
    until: datetime
    recorded_since: datetime | None = Field(
        description="When stages were first recorded; null if none are. Nothing is counted from "
        "before then."
    )
    attempts: int = Field(
        description="The attempts of turns in the window, whatever the filters, since stages are "
        "recorded."
    )
    never_started: int = Field(
        description="Attempts that ended without a startup, since their process never started. "
        "`attempts` counts them too, and no other figure does."
    )
    startups: AdminStartupTotals
    groups: list[AdminStartupGroup] = Field(description="Those with most startups first.")
    stages_one_in: int = Field(
        ge=1,
        description="The stages are those of one startup in this many. 1 means every startup, as "
        "for all but very many. Every other figure is of them all.",
    )
    stages: list[AdminStartupStage] = Field(
        description="In about the order they run, each followed by those that ran inside it."
    )


class AdminStartup(BaseModel):
    """The startup of one attempt of a turn."""

    attempt_id: int
    attempt_no: int
    job_id: str
    turn_no: int
    thread_id: str
    host: str | None
    physical_host: str | None = Field(
        description="The host's physical server name, else its ID; null when no host claimed it."
    )
    runtime: str
    runtime_version: str | None
    execution_profile: str
    path: str | None
    container_action: str | None
    resident_action: str | None
    workspace_action: str | None
    started_at: datetime = Field(description="When the turn was claimed.")
    duration_ms: int | None = Field(description="Null for one that did not end.")
    state: StartupState = Field(
        description="`open` is still under way. `lost` was cut off with its attempt."
    )


class AdminStartupList(BaseModel):
    """A stable window of startups, newest first, and a keyset page within it."""

    startups: list[AdminStartup]
    since: datetime | None = Field(description="Null when all of a turn's startups are listed.")
    until: datetime
    next_cursor: str | None = Field(
        default=None,
        description="Null on the last page. One page looks at a bounded number of attempts, so it "
        "can have fewer startups than asked for, or none, and still have a next one.",
    )


class StartupCursor(BaseModel):
    """The last startup of a page, bound to the filters and the original window."""

    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    scope: str
    since: AwareDatetime | None
    until: AwareDatetime
    started_at: AwareDatetime
    attempt_id: int


def resolve_startup_window(
    *,
    filters: StartupListFilters,
    since: datetime | None,
    until: datetime | None,
    cursor: StartupCursor | None,
) -> tuple[datetime | None, datetime]:
    """The window of a run list, except that a named turn's startups are listed from any time."""
    if cursor is not None:
        if since not in (None, cursor.since) or until not in (None, cursor.until):
            raise ValueError("The pagination cursor belongs to a different time window.")
        return cursor.since, cursor.until
    from_any_time = filters.name_one and since is None
    since, until = resolve_run_window(since=since, until=until, cursor=None)
    return None if from_any_time else since, until
