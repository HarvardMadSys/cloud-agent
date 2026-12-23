"""One conversation's context, assembled from its attempts' stored profiles.

Every number keeps its kind: nothing here calls the latest request the live context or a drop a
compaction.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime  # noqa: TC003 — Pydantic resolves the model annotations.
from itertools import repeat
from operator import itemgetter
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.context.context_dashboard import (  # Pydantic resolves the models.
    CategoryCarry,
    SessionTokens,
    session_tokens,
    step_durations,
)
from cloud_agent.context.context_events import (  # Pydantic resolves the models.
    ContextEvent,
    EventCapability,
    assemble_context_events,
    event_capabilities,
)
from cloud_agent.context.context_profile import (
    POINT_FIELDS,
    profile_is_current,
)
from cloud_agent.context.context_running import POINT_CATEGORIES

#: Request points one view returns, the latest; peak, totals and turns still cover every request.
MAX_VIEW_POINTS = 5_000
#: Job states in which the latest turn may still add requests.
_ACTIVE_JOB_STATES = frozenset({"queued", "waiting", "running"})
#: Where a stored request point keeps what the walk reads without building it.
_SEQ, _EVENT_ID, _PROMPT = map(POINT_FIELDS.index, ("seq", "event_id", "prompt_tokens"))


class ContextPoint(BaseModel):
    """One model request of the conversation's own agent."""

    model_config = ConfigDict(extra="forbid")

    index: int = Field(ge=0)
    job_id: str
    turn_no: int
    attempt_id: int
    seq: int
    event_id: int | None = None
    at: datetime | None = None
    #: The request's whole input; None when the endpoint reported no size.
    prompt_tokens: int | None = Field(default=None, ge=0)
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    uncached_input_tokens: int | None = None
    output_tokens: int | None = None
    context_window: int | None = None
    model: str | None = None
    #: Change from the previous request of the conversation; None for the first, and where
    #: either size was not reported.
    delta_tokens: int | None = None
    #: A reported compaction lies between the previous request and this one.
    after_compaction: bool = False
    #: Recorded content before this request by ``category_keys`` (estimate).
    categories: list[int] | None = None
    #: This request's usage event to the next one's in the same attempt (or its last event).
    step_ms: int | None = None
    #: The provider's id for this response where the CLI reported it (Claude Code).
    usage_id: str | None = None


class LatestContext(BaseModel):
    """The latest observed request, and what is known about it."""

    model_config = ConfigDict(extra="forbid")

    point: ContextPoint
    #: The CLI reported a compaction after this request: the observation is older.
    compacted_after: bool
    turn_active: bool


class ContextTurn(BaseModel):
    """One turn: its state and how many requests its attempts made."""

    model_config = ConfigDict(extra="forbid")

    job_id: str
    turn_no: int
    state: str | None = None
    requests: int = Field(default=0, ge=0)


class ContextCompaction(BaseModel):
    """A compaction the CLI reported, with the requests observed around it."""

    model_config = ConfigDict(extra="forbid")

    job_id: str
    turn_no: int
    attempt_id: int
    seq: int
    event_id: int | None = None
    at: datetime | None = None
    source: str
    trigger: str | None = None
    #: The CLI's own sizes.
    pre_tokens: int | None = None
    post_tokens: int | None = None
    #: None when the stored record cannot say whether it finished.
    completed: bool | None = None
    #: Observed request sizes just before and after it, where reported: context, not proof.
    observed_before: int | None = None
    observed_after: int | None = None


class ContextCoverage(BaseModel):
    """How much of the conversation was observed."""

    model_config = ConfigDict(extra="forbid")

    attempts_observed: int = Field(default=0, ge=0)
    main_requests: int = Field(default=0, ge=0)
    subagent_requests: int = Field(default=0, ge=0)


class ThreadContextView(BaseModel):
    """The Context view of one conversation."""

    model_config = ConfigDict(extra="forbid")

    thread_id: str
    generated_at: datetime
    latest: LatestContext | None = None
    peak: ContextPoint | None = None
    turns: list[ContextTurn]
    requests: list[ContextPoint]
    compactions: list[ContextCompaction]
    coverage: ContextCoverage
    #: The order of every point's ``categories``.
    category_keys: list[str] = Field(default_factory=lambda: list(POINT_CATEGORIES))
    tokens: SessionTokens | None = None
    events: list[ContextEvent] = Field(default_factory=list)
    event_counts: dict[str, int] = Field(default_factory=dict)
    events_omitted: int = Field(default=0, ge=0)
    event_capabilities: list[EventCapability] = Field(default_factory=list)


@dataclass(frozen=True, slots=True)
class _Owner:
    """The turn and attempt a request's point names, and the content its attempt began with."""

    job_id: str
    turn_no: int
    attempt_id: int
    base: list[int]


class RequestPoints:
    """A conversation's model requests in view order, kept as stored until one is read.

    The walk's aggregates cover every request but few are listed, and building a
    :class:`ContextPoint` for each took most of a long conversation's poll.
    """

    def __init__(self) -> None:
        self.rows: list[Sequence[Any]] = []
        self.owners: list[_Owner] = []
        self.prompts: list[int | None] = []
        #: Requests with a reported compaction right before them.
        self.after_compaction: set[int] = set()
        self.attempt_ends: dict[int, int] = {}

    def __len__(self) -> int:
        return len(self.rows)

    @property
    def first_listed(self) -> int:
        """The first request the view lists; it counts the earlier ones as omitted."""
        return max(0, len(self.rows) - MAX_VIEW_POINTS)

    @property
    def peak(self) -> int | None:
        """The first request of the largest reported size."""
        largest = max((size for size in self.prompts if size is not None), default=None)
        return self.prompts.index(largest) if largest is not None else None

    def points(self, start: int, stop: int) -> list[ContextPoint]:
        """Requests ``start`` to ``stop - 1`` as points, with their step times."""
        built = [self._point(index) for index in range(start, stop)]
        after = [self._point(stop)] if built and stop < len(self.rows) else []
        for index, step in step_durations([*built, *after], self.attempt_ends).items():
            if index < stop:
                built[index - start].step_ms = step
        return built

    def find(self, event_id: int) -> ContextPoint | None:
        """The listed request that ``event_id`` reported, or None."""
        for index in range(self.first_listed, len(self.rows)):
            if self.rows[index][_EVENT_ID] == event_id:
                return self.points(index, index + 1)[0]
        return None

    def listed(self, first: int, last: int) -> list[ContextPoint]:
        """The listed requests from index ``first`` to ``last`` that an event reported."""
        start, stop = max(first, self.first_listed), min(last + 1, len(self.rows))
        return [point for point in self.points(start, stop) if point.event_id is not None]

    def _point(self, index: int) -> ContextPoint:
        owner = self.owners[index]
        stored = dict(zip(POINT_FIELDS, self.rows[index], strict=False))
        stored["categories"] = CategoryCarry.point(owner.base, stored)
        stored.pop("compacted_in_attempt", None)
        size, before = self.prompts[index], self.prompts[index - 1] if index else None
        return ContextPoint(
            index=index,
            job_id=owner.job_id,
            turn_no=owner.turn_no,
            attempt_id=owner.attempt_id,
            delta_tokens=size - before if size is not None and before is not None else None,
            after_compaction=index in self.after_compaction,
            **stored,
        )


class _Assembly:
    """The conversation's attempts, walked once in turn and sequence order."""

    def __init__(self, jobs: Sequence[Mapping[str, Any]]) -> None:
        self.jobs = jobs
        self.points = RequestPoints()
        self.compactions: list[ContextCompaction] = []
        self.turns: list[ContextTurn] = []
        self.coverage = ContextCoverage()
        self.last_compaction_index = -1
        self._pending_compaction = False
        self._awaiting_after: list[ContextCompaction] = []
        self.carry = CategoryCarry()

    def add_job(self, job: Mapping[str, Any], attempts: Sequence[Mapping[str, Any]]) -> None:
        turn = ContextTurn(
            job_id=str(job["job_id"]),
            turn_no=int(job.get("turn_no") or 1),
            state=job.get("state"),
        )
        self.carry.start_job(job)
        first = len(self.points)
        for attempt in attempts:
            self._add_attempt(turn, attempt)
        self.carry.end_job(attempts[-1] if attempts else None)
        turn.requests = len(self.points) - first
        self.coverage.main_requests += turn.requests
        self.turns.append(turn)

    def _add_attempt(self, turn: ContextTurn, attempt: Mapping[str, Any]) -> None:
        profile = attempt.get("profile")
        if not isinstance(profile, Mapping) or not profile_is_current(profile):
            return
        attempt_id = int(attempt["attempt_id"])
        summary = profile.get("summary") or {}
        if summary.get("main_requests") or profile.get("compactions"):
            self.coverage.attempts_observed += 1
        self.coverage.subagent_requests += int(profile.get("subagent_requests") or 0)
        compactions = sorted(profile.get("compactions") or [], key=lambda c: int(c.get("seq") or 0))
        owner = _Owner(turn.job_id, turn.turn_no, attempt_id, self.carry.attempt_base(profile))
        span = (profile.get("timing") or {}).get("span")
        if isinstance(span, list) and len(span) == 2 and isinstance(span[1], int):
            self.points.attempt_ends[attempt_id] = span[1]
        self._merge(turn, owner, profile.get("requests") or [], compactions)

    def _merge(
        self,
        turn: ContextTurn,
        owner: _Owner,
        rows: Sequence[Sequence[Any]],
        compactions: list[Mapping[str, Any]],
    ) -> None:
        """Interleave one attempt's requests and compactions by sequence."""
        pending = list(compactions)
        done = 0
        while pending and done < len(rows):
            if int(pending[0].get("seq") or 0) < int(rows[done][_SEQ]):
                self._compaction(turn, owner.attempt_id, pending.pop(0))
            else:
                self._request(owner, rows[done])
                done += 1
        if done < len(rows):
            # No compaction lies between the rest: only the first can follow one.
            self._request(owner, rows[done])
            rest = rows[done + 1 :]
            self.points.rows.extend(rest)
            self.points.owners.extend(repeat(owner, len(rest)))
            self.points.prompts.extend(map(itemgetter(_PROMPT), rest))
        for compaction in pending:
            self._compaction(turn, owner.attempt_id, compaction)

    def _request(self, owner: _Owner, row: Sequence[Any]) -> None:
        points = self.points
        if self._pending_compaction:
            points.after_compaction.add(len(points))
            self._pending_compaction = False
        for compaction in self._awaiting_after:
            compaction.observed_after = row[_PROMPT]
        self._awaiting_after = []
        points.rows.append(row)
        points.owners.append(owner)
        points.prompts.append(row[_PROMPT])

    def _compaction(self, turn: ContextTurn, attempt_id: int, raw: Mapping[str, Any]) -> None:
        completed = raw.get("completed")
        if completed is False:
            return
        prompts = self.points.prompts
        compaction = ContextCompaction(
            job_id=turn.job_id,
            turn_no=turn.turn_no,
            attempt_id=attempt_id,
            seq=int(raw.get("seq") or 0),
            event_id=raw.get("event_id"),
            at=raw.get("at"),
            source=str(raw.get("source") or "unknown"),
            trigger=raw.get("trigger"),
            pre_tokens=raw.get("pre_tokens"),
            post_tokens=raw.get("post_tokens"),
            completed=completed if isinstance(completed, bool) else None,
            observed_before=prompts[-1] if prompts else None,
        )
        self.compactions.append(compaction)
        self._awaiting_after.append(compaction)
        self._pending_compaction = True
        self.last_compaction_index = len(prompts)


def _by_job(attempts: Sequence[Mapping[str, Any]]) -> dict[str, list[Mapping[str, Any]]]:
    by_job: dict[str, list[Mapping[str, Any]]] = {}
    for attempt in attempts:
        by_job.setdefault(str(attempt["job_id"]), []).append(attempt)
    return by_job


def _walk(
    jobs: Sequence[Mapping[str, Any]], by_job: Mapping[str, Sequence[Mapping[str, Any]]]
) -> _Assembly:
    assembly = _Assembly(jobs)
    for job in jobs:
        assembly.add_job(job, by_job.get(str(job["job_id"]), []))
    return assembly


def request_points(
    *, jobs: Sequence[Mapping[str, Any]], attempts: Sequence[Mapping[str, Any]]
) -> RequestPoints:
    """The conversation's requests as the view walks them, without assembling the view."""
    return _walk(jobs, _by_job(attempts)).points


def _named(points: RequestPoints, listed: list[ContextPoint], index: int) -> ContextPoint:
    """A point the view names beside its list, its peak or latest: built alone if unlisted."""
    first = points.first_listed
    return listed[index - first] if index >= first else points.points(index, index + 1)[0]


def assemble_thread_context(
    *,
    thread_id: str,
    generated_at: datetime,
    jobs: Sequence[Mapping[str, Any]],
    attempts: Sequence[Mapping[str, Any]],
) -> ThreadContextView:
    """Build the Context view from a conversation's jobs, in turn order, and attempt profiles."""
    by_job = _by_job(attempts)
    assembly = _walk(jobs, by_job)
    points = assembly.points
    listed = points.points(points.first_listed, len(points))
    latest = None
    if len(points):
        latest_point = _named(points, listed, len(points) - 1)
        last_job = jobs[-1] if jobs else {}
        latest = LatestContext(
            point=latest_point,
            compacted_after=assembly.last_compaction_index > latest_point.index,
            turn_active=str(last_job.get("state") or "") in _ACTIVE_JOB_STATES,
        )
    peak = points.peak
    events, event_counts, events_omitted = assemble_context_events(jobs=jobs, by_job=by_job)
    return ThreadContextView(
        thread_id=thread_id,
        generated_at=generated_at,
        latest=latest,
        peak=_named(points, listed, peak) if peak is not None else None,
        turns=assembly.turns,
        requests=listed,
        compactions=assembly.compactions,
        coverage=assembly.coverage,
        events=events,
        event_counts=event_counts,
        events_omitted=events_omitted,
        event_capabilities=event_capabilities(
            list(dict.fromkeys(str(job.get("runtime") or "unknown") for job in jobs))
        ),
        tokens=session_tokens(jobs, by_job),
    )
