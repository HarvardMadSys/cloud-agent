"""One conversation's context, assembled from its attempts' stored profiles.

:mod:`cloud_agent.context.context_profile` reduces each attempt; this module puts a
conversation's attempts in order and answers the questions the Context view
asks: how large the context was at each request, how it grew between turns,
when the CLI compacted it, which changes were largest, and what the stored
content is estimated to weigh. Every number keeps its kind (see the profile
module): nothing here calls the latest request the live context, forms a
percentage without a reported window, or calls a drop a compaction.
"""

from __future__ import annotations

import heapq
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime  # noqa: TC003 — Pydantic resolves the model annotations.
from itertools import pairwise, repeat
from operator import itemgetter
from typing import Any, Literal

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

#: Request points one conversation's view returns. A longer conversation keeps
#: its latest points and says how many earlier ones it left out; its peak,
#: totals and turn rows still cover every request.
MAX_VIEW_POINTS = 5_000
#: Largest changes listed in each direction.
LARGEST_CHANGES = 5

Support = Literal["reported", "partly_reported", "not_reported"]
#: Job states in which the latest turn may still add requests.
_ACTIVE_JOB_STATES = frozenset({"queued", "waiting", "running"})
#: Where a stored request point keeps what the walk reads without building it.
#: Only a current profile is walked, and its reducer writes every field.
_SEQ, _EVENT_ID, _PROMPT, _WINDOW = (
    POINT_FIELDS.index(name) for name in ("seq", "event_id", "prompt_tokens", "context_window")
)


class RuntimeContextCapability(BaseModel):
    """What one runtime's stored events can say about context, and how often they did."""

    model_config = ConfigDict(extra="forbid")

    runtime: str
    turns: int = Field(ge=0)
    #: Per-request input and output as the CLI relayed them from the provider.
    request_usage: Support
    #: Whether the CLI marks a delegated agent's requests as its own.
    subagent_split: Literal["reported", "not_applicable", "not_reported"]
    compaction_events: Support
    #: The CLI's own before/after sizes for a compaction.
    compaction_sizes: Support
    context_window: Support
    #: Turns whose stored events reported a context window for the main model.
    window_reported_turns: int = Field(ge=0)
    #: The CLI's own account of what a request carries, read without holding
    #: the conversation: OpenCode's and Kilo's server listing at a turn's start
    #: (from this release on), Claude Code's tool and MCP names, nothing else.
    native_composition: Literal["reported", "partly_reported", "names_only", "not_reported"]
    #: Turns with such an account.
    snapshot_turns: int = Field(default=0, ge=0)
    #: No pinned CLI streams its live window occupancy.
    live_occupancy: Literal["not_collected"] = "not_collected"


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
    prompt_tokens: int = Field(ge=0)
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    uncached_input_tokens: int | None = None
    output_tokens: int | None = None
    context_window: int | None = None
    model: str | None = None
    #: Change from the previous request of the conversation; None for the first.
    delta_tokens: int | None = None
    #: A reported compaction lies between the previous request and this one.
    after_compaction: bool = False
    #: Recorded content before this request by ``category_keys`` (estimate);
    #: None when its attempt's profile kept none.
    categories: list[int] | None = None
    #: Event-derived step time: this request's usage event to the next one's in
    #: the same attempt (or the attempt's last event), as the platform received them.
    step_ms: int | None = None
    #: The provider's id for this response where the CLI reported it (Claude
    #: Code): the key a recorded request's timing would join on.
    usage_id: str | None = None


class LatestContext(BaseModel):
    """The latest observed request, and what is known about it."""

    model_config = ConfigDict(extra="forbid")

    point: ContextPoint
    #: Share of the reported window; None without one.
    window_share: float | None = None
    #: A compaction the CLI reported after this request: the observation is older.
    compacted_after: bool
    #: The conversation's latest turn is still running.
    turn_active: bool


class ContextTurn(BaseModel):
    """One turn: the requests its attempts made and how the context moved."""

    model_config = ConfigDict(extra="forbid")

    job_id: str
    turn_no: int
    created_at: datetime | None = None
    runtime: str | None = None
    model: str | None = None
    state: str | None = None
    #: A Fork's copy of its source's turn: its requests belong to the source.
    copied: bool = False
    attempts: int = Field(ge=0)
    requests: int = Field(ge=0)
    subagent_requests: int = Field(ge=0)
    first_prompt_tokens: int | None = None
    last_prompt_tokens: int | None = None
    peak_prompt_tokens: int | None = None
    #: Last request of this turn minus last request of the previous observed turn.
    change_tokens: int | None = None
    compactions: int = Field(ge=0)
    context_window: int | None = None
    #: First request index of this turn in ``requests``; None when it has none there.
    first_index: int | None = None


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
    #: The CLI's own sizes; None when it did not say.
    pre_tokens: int | None = None
    post_tokens: int | None = None
    #: None when the stored record cannot say whether it finished.
    completed: bool | None = None
    #: Observed request sizes just before and after it: context, not proof.
    observed_before: int | None = None
    observed_after: int | None = None


class ContextChange(BaseModel):
    """One of the largest request-to-request changes."""

    model_config = ConfigDict(extra="forbid")

    direction: Literal["growth", "drop"]
    delta_tokens: int
    from_index: int = Field(ge=0)
    to_index: int = Field(ge=0)
    #: A reported compaction lies between the two requests. A drop without one
    #: is listed as a drop and nothing more.
    compaction_between: bool


class ContextCoverage(BaseModel):
    """How much of the conversation the numbers above stand on."""

    model_config = ConfigDict(extra="forbid")

    turns: int = Field(ge=0)
    attempts: int = Field(ge=0)
    attempts_observed: int = Field(ge=0)
    main_requests: int = Field(ge=0)
    subagent_requests: int = Field(ge=0)
    compactions: int = Field(ge=0)
    compactions_unknown_outcome: int = Field(ge=0)
    #: Request points left out to keep the response bounded (earliest first).
    points_omitted: int = Field(ge=0)
    #: Stored raw lines that should have carried an observation but were clipped.
    unparsed_raw: int = Field(ge=0)


class ThreadContextView(BaseModel):
    """The Context view of one conversation."""

    model_config = ConfigDict(extra="forbid")

    thread_id: str
    generated_at: datetime
    capabilities: list[RuntimeContextCapability]
    latest: LatestContext | None = None
    peak: ContextPoint | None = None
    turns: list[ContextTurn]
    requests: list[ContextPoint]
    compactions: list[ContextCompaction]
    largest_changes: list[ContextChange]
    coverage: ContextCoverage
    #: Injections, compactions, prunes, model switches and mode changes, in
    #: conversation order (``cloud_agent.context.context_events``), with every kind's
    #: count, what was left out of the list, and what each runtime can show.
    #: The order of every point's ``categories``.
    category_keys: list[str] = Field(default_factory=lambda: list(POINT_CATEGORIES))
    #: The conversation's tokens: recorded content and provider actuals apart.
    tokens: SessionTokens | None = None
    events: list[ContextEvent] = Field(default_factory=list)
    event_counts: dict[str, int] = Field(default_factory=dict)
    events_omitted: int = Field(default=0, ge=0)
    event_capabilities: list[EventCapability] = Field(default_factory=list)


#: What each pinned runtime's stored events can carry, checked against the
#: protocol of the pinned version.
#: ``partly`` marks a fact collected only since context insights shipped.
_RUNTIME_SUPPORT: dict[str, dict[str, str]] = {
    "claude-code": {
        "request_usage": "reported",
        "subagent_split": "reported",
        "compaction_events": "reported",
        "compaction_sizes": "partly_reported",
        "context_window": "partly_reported",
        # Its start-up line names the tools and MCP servers; sizes need a
        # question answered with token-counting calls, which is not asked.
        "native_composition": "names_only",
    },
    "codex": {
        "request_usage": "reported",
        "subagent_split": "reported",
        "compaction_events": "reported",
        "compaction_sizes": "not_reported",
        "context_window": "reported",
        "native_composition": "not_reported",
    },
    "pi": {
        "request_usage": "reported",
        "subagent_split": "not_applicable",
        "compaction_events": "reported",
        "compaction_sizes": "partly_reported",
        "context_window": "partly_reported",
        # Answered only over the conversation's own RPC channel: not asked.
        "native_composition": "not_reported",
    },
    "opencode": {
        "request_usage": "reported",
        "subagent_split": "not_applicable",
        "compaction_events": "reported",
        "compaction_sizes": "not_reported",
        "context_window": "not_reported",
        "native_composition": "partly_reported",
    },
    "kilo": {
        "request_usage": "reported",
        "subagent_split": "not_applicable",
        "compaction_events": "reported",
        "compaction_sizes": "not_reported",
        "context_window": "not_reported",
        "native_composition": "partly_reported",
    },
}
_UNKNOWN_RUNTIME = {
    "request_usage": "not_reported",
    "subagent_split": "not_reported",
    "compaction_events": "not_reported",
    "compaction_sizes": "not_reported",
    "context_window": "not_reported",
    "native_composition": "not_reported",
}


def runtime_capability(
    runtime: str, *, turns: int, window_turns: int, snapshot_turns: int = 0
) -> RuntimeContextCapability:
    """The fixed capability of a runtime, with how many turns reported each fact."""
    support = _RUNTIME_SUPPORT.get(runtime, _UNKNOWN_RUNTIME)
    return RuntimeContextCapability(
        runtime=runtime,
        turns=turns,
        window_reported_turns=window_turns,
        snapshot_turns=snapshot_turns,
        **support,  # type: ignore[arg-type]
    )


@dataclass(frozen=True, slots=True)
class _Owner:
    """The turn and attempt a request's point names, and the content its attempt began with."""

    job_id: str
    turn_no: int
    attempt_id: int
    #: Recorded content before the attempt's first request (``CategoryCarry.attempt_base``).
    base: list[int]


class RequestPoints:
    """A conversation's model requests in view order, kept as stored until one is read.

    The view's turns, peak, compactions and largest changes cover every
    request, but the view lists only the latest ``MAX_VIEW_POINTS``, and DNA
    and a request's composition read only those. So each request stays its
    profile's stored row, and a :class:`ContextPoint` is built only for one
    that is read: building one per request took most of a long
    conversation's poll.
    """

    def __init__(self) -> None:
        self.rows: list[Sequence[Any]] = []
        self.owners: list[_Owner] = []
        #: Each request's size: all the walk's aggregates read.
        self.prompts: list[int] = []
        #: Requests with a reported compaction between them and the one before.
        self.after_compaction: set[int] = set()
        #: Each attempt's last event (ms), for its last request's step time.
        self.attempt_ends: dict[int, int] = {}

    def __len__(self) -> int:
        return len(self.rows)

    @property
    def first_listed(self) -> int:
        """The first request the view lists; it counts the earlier ones as omitted."""
        return max(0, len(self.rows) - MAX_VIEW_POINTS)

    @property
    def peak(self) -> int | None:
        """The first request of the largest size."""
        return self.prompts.index(max(self.prompts)) if self.prompts else None

    def points(self, start: int, stop: int) -> list[ContextPoint]:
        """Requests ``start`` to ``stop - 1`` as points, with their step times."""
        built = [self._point(index) for index in range(start, stop)]
        # The last one's step may end at the request after it.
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
        return ContextPoint(
            index=index,
            job_id=owner.job_id,
            turn_no=owner.turn_no,
            attempt_id=owner.attempt_id,
            delta_tokens=stored["prompt_tokens"] - self.prompts[index - 1] if index else None,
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
        self.coverage = ContextCoverage(
            turns=len(jobs),
            attempts=0,
            attempts_observed=0,
            main_requests=0,
            subagent_requests=0,
            compactions=0,
            compactions_unknown_outcome=0,
            points_omitted=0,
            unparsed_raw=0,
        )
        self.window_turns: dict[str, int] = {}
        self.snapshot_turns: dict[str, int] = {}
        self.last_compaction_index = -1
        self._pending_compaction = False
        self._awaiting_after: list[ContextCompaction] = []
        self.carry = CategoryCarry()

    def add_job(self, job: Mapping[str, Any], attempts: Sequence[Mapping[str, Any]]) -> None:
        turn = ContextTurn(
            job_id=str(job["job_id"]),
            turn_no=int(job.get("turn_no") or 1),
            created_at=job.get("created_at"),
            runtime=job.get("runtime"),
            model=job.get("model"),
            state=job.get("state"),
            copied=bool(job.get("copied")),
            attempts=len(attempts),
            requests=0,
            subagent_requests=0,
            compactions=0,
        )
        self.carry.start_job(job)
        first = len(self.points)
        for attempt in attempts:
            self._add_attempt(turn, attempt)
        self.carry.end_job(attempts[-1] if attempts else None)
        self._settle(turn, first)
        if turn.context_window is not None and turn.runtime:
            self.window_turns[turn.runtime] = self.window_turns.get(turn.runtime, 0) + 1
        if turn.runtime and any(_has_snapshot(attempt) for attempt in attempts):
            self.snapshot_turns[turn.runtime] = self.snapshot_turns.get(turn.runtime, 0) + 1
        previous = next((t for t in reversed(self.turns) if t.last_prompt_tokens is not None), None)
        if previous is not None and turn.last_prompt_tokens is not None:
            turn.change_tokens = turn.last_prompt_tokens - (previous.last_prompt_tokens or 0)
        self.turns.append(turn)

    def _settle(self, turn: ContextTurn, first: int) -> None:
        """The turn's requests, the points from ``first`` on: their count and sizes."""
        sizes = self.points.prompts[first:]
        if not sizes:
            return
        self.coverage.main_requests += len(sizes)
        turn.first_index = first
        turn.requests = len(sizes)
        turn.first_prompt_tokens = sizes[0]
        turn.last_prompt_tokens = sizes[-1]
        turn.peak_prompt_tokens = max(sizes)
        rows = reversed(self.points.rows[first:])
        window = next(filter(None, map(itemgetter(_WINDOW), rows)), None)
        if window is not None:
            turn.context_window = window

    def _add_attempt(self, turn: ContextTurn, attempt: Mapping[str, Any]) -> None:
        self.coverage.attempts += 1
        profile = attempt.get("profile")
        if not isinstance(profile, Mapping) or not profile_is_current(profile):
            return
        attempt_id = int(attempt["attempt_id"])
        summary = profile.get("summary") or {}
        if summary.get("main_requests") or profile.get("compactions"):
            self.coverage.attempts_observed += 1
        self.coverage.points_omitted += int(profile.get("requests_omitted") or 0)
        self.coverage.unparsed_raw += int(profile.get("unparsed_raw") or 0)
        subagent = int(profile.get("subagent_requests") or 0)
        turn.subagent_requests += subagent
        self.coverage.subagent_requests += subagent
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
        self.coverage.compactions += 1
        if completed is None:
            self.coverage.compactions_unknown_outcome += 1
        turn.compactions += 1
        self._pending_compaction = True
        self.last_compaction_index = len(prompts)


def _has_snapshot(attempt: Mapping[str, Any]) -> bool:
    profile = attempt.get("profile")
    if not isinstance(profile, Mapping) or not profile_is_current(profile):
        return False
    return any(
        isinstance(snapshot, Mapping) and snapshot.get("status") == "ok"
        for snapshot in profile.get("snapshots") or []
    )


def _largest_changes(points: RequestPoints) -> list[ContextChange]:
    """The largest growths and drops from one request to the next, from the sizes alone."""
    # ``deltas[i]`` is the change into request ``i + 1``. Taking the largest
    # and smallest of all is the same as sorting each direction stably.
    deltas = [after - before for before, after in pairwise(points.prompts)]
    order = range(len(deltas))
    growth = heapq.nlargest(LARGEST_CHANGES, order, key=deltas.__getitem__)
    drops = heapq.nsmallest(LARGEST_CHANGES, order, key=deltas.__getitem__)
    return [
        ContextChange(
            direction="growth" if deltas[i] > 0 else "drop",
            delta_tokens=deltas[i],
            from_index=i,
            to_index=i + 1,
            compaction_between=i + 1 in points.after_compaction,
        )
        for i in [*(i for i in growth if deltas[i] > 0), *(i for i in drops if deltas[i] < 0)]
    ]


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
    """The conversation's requests as the view walks them, without assembling the view.

    For a read of a few requests the view lists (DNA bands, a request's
    composition): the view's order, indexes and cut, for the cost of the walk.
    """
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
    """Build the Context view from a conversation's jobs and attempt profiles.

    ``jobs`` are in turn order with ``job_id``, ``turn_no``, ``created_at``,
    ``runtime``, ``model``, ``state`` and ``prompt_chars``; ``attempts`` carry
    ``attempt_id``, ``job_id`` and their stored ``profile``, in attempt order.
    """
    by_job = _by_job(attempts)
    assembly = _walk(jobs, by_job)
    points = assembly.points
    listed = points.points(points.first_listed, len(points))
    latest = None
    if len(points):
        latest_point = _named(points, listed, len(points) - 1)
        window = latest_point.context_window
        last_job = jobs[-1] if jobs else {}
        latest = LatestContext(
            point=latest_point,
            window_share=latest_point.prompt_tokens / window if window else None,
            compacted_after=assembly.last_compaction_index > latest_point.index,
            turn_active=str(last_job.get("state") or "") in _ACTIVE_JOB_STATES,
        )
    peak = points.peak
    runtimes: dict[str, int] = {}
    for job in jobs:
        runtime = str(job.get("runtime") or "unknown")
        runtimes[runtime] = runtimes.get(runtime, 0) + 1
    events, event_counts, events_omitted = assemble_context_events(jobs=jobs, by_job=by_job)
    coverage = assembly.coverage
    coverage.points_omitted += points.first_listed
    return ThreadContextView(
        thread_id=thread_id,
        generated_at=generated_at,
        capabilities=[
            runtime_capability(
                name,
                turns=count,
                window_turns=assembly.window_turns.get(name, 0),
                snapshot_turns=assembly.snapshot_turns.get(name, 0),
            )
            for name, count in runtimes.items()
        ],
        latest=latest,
        peak=_named(points, listed, peak) if peak is not None else None,
        turns=assembly.turns,
        requests=listed,
        compactions=assembly.compactions,
        largest_changes=_largest_changes(points),
        coverage=coverage,
        events=events,
        event_counts=event_counts,
        events_omitted=events_omitted,
        event_capabilities=event_capabilities(list(runtimes)),
        tokens=session_tokens(jobs, by_job),
    )
