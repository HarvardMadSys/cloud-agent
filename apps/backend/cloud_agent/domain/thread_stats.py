"""Derive a thread's aggregate statistics from its stored event ledger.

A tool's window runs from its ``tool_use`` event to its ``tool_result``, so it includes
what the harness did in between: it is not execution time. A number the runtime did not
report is ``None``, never zero.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from itertools import pairwise
from typing import Any

from pydantic import BaseModel, Field

from cloud_agent.domain.attempt_rollup_state import (
    CACHE_READ_KEY,
    CACHE_WRITE_KEY,
    INPUT_KEY,
    MAX_OPEN_TOOLS,
    OUTPUT_KEY,
    REASONING_KEY,
    ResponseUsage,
    ToolTime,
    UsageTally,
    decode_time,
    encode_time,
)
from cloud_agent_shared.runtime_catalog import runtimes_with
from cloud_agent_shared.trajectory.stages import STAGE

# The runner's normalized event kinds (``cloud_agent_host.runtimes``) read here.
_TOOL_USE = "tool_use"
_TOOL_RESULT = "tool_result"
_MESSAGE = "message"
_THINKING = "thinking"
_USAGE = "usage"
_LIFECYCLE = "lifecycle"
_ERROR = "error"
#: The kinds whose ``payload.usage`` counts.
_USAGE_KINDS = frozenset({_USAGE, _MESSAGE, _THINKING, _TOOL_USE, _LIFECYCLE, _ERROR})
#: Events that prove the model has started producing this turn's answer. Each arrives
#: once its whole block is complete, so its timestamp is not the first token's.
_FIRST_OUTPUT_KINDS = frozenset({_MESSAGE, _THINKING, _TOOL_USE})

#: Token-count key spellings across runtimes: Claude reports the first, pi and Codex the second.
_INPUT_KEYS = (INPUT_KEY, "input_token_count", "prompt_tokens")
_OUTPUT_KEYS = (OUTPUT_KEY, "output_token_count", "completion_tokens")
_CACHE_READ_KEYS = (CACHE_READ_KEY, "cache_read_tokens", "cached_tokens")
_CACHE_WRITE_KEYS = (CACHE_WRITE_KEY, "cache_write_tokens")
#: Part of output, never added to it. Claude Code and pi report none.
_REASONING_KEYS = (REASONING_KEY,)
#: Runtimes that report uncached input, cache reads and cache writes as disjoint counters.
DISJOINT_INPUT_RUNTIMES = runtimes_with(lambda entry: entry.input_counts == "disjoint")
#: Runtimes whose input counter already includes cache reads and writes.
INCLUSIVE_INPUT_RUNTIMES = runtimes_with(lambda entry: entry.input_counts == "inclusive")
TOKEN_KEY_GROUPS = (
    _INPUT_KEYS,
    _OUTPUT_KEYS,
    _CACHE_READ_KEYS,
    _CACHE_WRITE_KEYS,
    _REASONING_KEYS,
)

#: Every payload key the summaries here read. A usage read sends these, and assistant text
#: only as the flag ``has_text``.
SUMMARY_PAYLOAD_KEYS = (
    "usage",
    "usage_id",
    "usage_scope",
    "id",
    "tool_use_id",
    "is_error",
    *(key for group in TOKEN_KEY_GROUPS for key in group),
)


@dataclass(frozen=True)
class ThreadStats:
    """One thread's aggregate numbers, ready for display."""

    #: Turns the user actually sent (jobs in the thread).
    turns: int
    tool_calls: int
    failed_tool_calls: int
    #: First to last event of each attempt, summed: the wait before a retry is not counted.
    wall_seconds: float
    #: Union of tool windows, so parallel calls cannot push tool time past wall time.
    tool_seconds: float
    #: ``wall_seconds`` minus ``tool_seconds``: the harness and the model together.
    model_seconds: float
    #: Mean time from a turn's first attempt starting to its first completed output event,
    #: sandbox and CLI startup included. Not time to first token.
    first_output_seconds: float | None
    #: The runtime's raw input counter. Codex's includes the cache; the others' do not.
    input_tokens: int | None
    output_tokens: int | None
    cache_read_tokens: int | None
    #: Codex reports a missing count as ``0``.
    cache_write_tokens: int | None
    #: ``None`` unless every turn that reported usage can be split by its runtime.
    uncached_input_tokens: int | None
    #: ``cache_read_tokens`` over all input, from ``0.0`` to ``1.0``.
    cache_hit_ratio: float | None
    #: Over the attempts that have both a believable output count and model time.
    output_tokens_per_second: float | None
    #: ``"runtime"`` when a runtime reported usage, else ``"unavailable"``.
    tokens_source: str


#: Bump when stored rollups must change: the next page that reads an attempt then reduces it
#: again from its first event, about 10 ms for 300 events and minutes for a page of 10,000 runs.
#: A state of another shape is reduced again without a bump.
ATTEMPT_ROLLUP_VERSION = 4


@dataclass(frozen=True)
class AttemptStatsRollup:
    """The additive and ordering facts one attempt contributes to a thread."""

    attempt_id: int
    job_id: str
    tool_calls: int
    failed_tool_calls: int
    wall_seconds: float
    tool_seconds: float
    first_output_at: datetime | None
    input_tokens: int | None
    output_tokens: int | None
    cache_read_tokens: int | None
    cache_write_tokens: int | None
    reasoning_tokens: int | None
    saw_usage: bool
    produced_text: bool
    rate_tokens: int
    rate_seconds: float
    #: Input, cache reads and cache writes of every model call (Claude's and pi's
    #: convention); ``None`` when a call lacks one of them or none reported usage.
    disjoint_input_tokens: int | None
    #: The input of every model call (Codex's convention); ``None`` likewise.
    inclusive_input_tokens: int | None


class AttemptStatsAccumulator:
    """Reduce one attempt from event pages in ledger sequence order.

    :meth:`state` is what a stored rollup keeps, and :meth:`resume` continues from it. A
    resumed reduction's :meth:`add` raises ``RollupRebuildRequired`` for an event its state
    cannot reduce exactly; the attempt is then reduced again from its first event.
    """

    def __init__(self, *, attempt_id: int, job_id: str) -> None:
        self.attempt_id = attempt_id
        self.job_id = job_id
        self.tool_calls = 0
        self.failed_tool_calls = 0
        self.first_output_at: datetime | None = None
        self.produced_text = False
        self._first_timestamp: datetime | None = None
        self._last_timestamp: datetime | None = None
        self._opened_tools: dict[str, datetime] = {}
        self._tool_time = ToolTime()
        self._provisional_usage = UsageTally()
        self._responses = ResponseUsage()
        #: What the attempt's results reported; the two above hold the calls since the last one.
        self._result_usage = UsageTally()

    def add(self, event: Mapping[str, Any]) -> None:
        """Fold one next-sequence event into the attempt state.

        The stages of a startup are not in it: an attempt's time begins once its sandbox is there.
        """
        event_type = event.get("event_type")
        if event_type == STAGE:
            return
        payload = _payload(event)
        timestamp = _timestamp(event)
        self._record_timestamp(event_type, timestamp)
        self._record_tool(event_type, payload, timestamp)

        if event_type == _MESSAGE and (
            payload.get("has_text") is True or bool(str(payload.get("text") or "").strip())
        ):
            self.produced_text = True
        self._record_usage(event)

    def _record_timestamp(self, event_type: Any, timestamp: datetime | None) -> None:
        if timestamp is not None:
            if self._first_timestamp is None:
                self._first_timestamp = timestamp
            self._last_timestamp = timestamp
            if self.first_output_at is None and event_type in _FIRST_OUTPUT_KINDS:
                self.first_output_at = timestamp

    def _record_tool(
        self, event_type: Any, payload: Mapping[str, Any], timestamp: datetime | None
    ) -> None:
        if event_type == _TOOL_USE:
            self.tool_calls += 1
            call_id = payload.get("id")
            if timestamp is not None and call_id is not None:
                self._opened_tools[str(call_id)] = timestamp
        elif event_type == _TOOL_RESULT:
            if payload.get("is_error"):
                self.failed_tool_calls += 1
            call_id = payload.get("tool_use_id")
            started = (
                self._opened_tools.pop(str(call_id), None)
                if timestamp is not None and call_id is not None
                else None
            )
            if started is not None and timestamp is not None and timestamp >= started:
                self._tool_time.add(started, timestamp)

    def _record_usage(self, event: Mapping[str, Any]) -> None:
        record = _normalized_usage(event)
        if record is None:
            return
        usage_payload, usage = record
        if usage_payload.get("usage_scope") == "attempt":
            # A result covers every call since the one before it; a turn that waits for a
            # background agent has several.
            self._result_usage.add(usage)
            self._provisional_usage = UsageTally()
            self._responses = ResponseUsage()
            return
        response_id = usage_payload.get("usage_id")
        if not isinstance(response_id, str) or not response_id:
            self._provisional_usage.add(usage)
            return
        self._responses.add(response_id, usage)

    def extend(self, events: Iterable[Mapping[str, Any]]) -> None:
        """Fold an ordered page without retaining it."""
        for event in events:
            self.add(event)

    def finish(self) -> AttemptStatsRollup:
        """Return the exact rollup for all events added so far."""
        usage = self._responses.tally()
        usage.merge(self._provisional_usage)
        usage.merge(self._result_usage)
        counts = usage.sums
        span = (
            (self._last_timestamp - self._first_timestamp).total_seconds()
            if self._first_timestamp is not None and self._last_timestamp is not None
            else 0.0
        )
        in_tools = self._tool_time.seconds()
        output = counts.get(OUTPUT_KEY)
        model = max(0.0, span - in_tools)
        rated = output is not None and model > 0 and not (output == 0 and self.produced_text)
        return AttemptStatsRollup(
            attempt_id=self.attempt_id,
            job_id=self.job_id,
            tool_calls=self.tool_calls,
            failed_tool_calls=self.failed_tool_calls,
            wall_seconds=span,
            tool_seconds=in_tools,
            first_output_at=self.first_output_at,
            input_tokens=counts.get(INPUT_KEY),
            output_tokens=output,
            cache_read_tokens=counts.get(CACHE_READ_KEY),
            cache_write_tokens=counts.get(CACHE_WRITE_KEY),
            reasoning_tokens=counts.get(REASONING_KEY),
            saw_usage=bool(counts),
            produced_text=self.produced_text,
            rate_tokens=output if rated and output is not None else 0,
            rate_seconds=model if rated else 0.0,
            disjoint_input_tokens=usage.disjoint if counts else None,
            inclusive_input_tokens=usage.inclusive if counts else None,
        )

    def state(self, *, event_seq: int) -> dict[str, Any] | None:
        """What a stored rollup keeps to resume this reduction after ``event_seq``.

        JSON-ready, and bounded except for one 4-byte fingerprint per folded model call.
        ``None`` when more tool calls are open than a state stores.
        """
        if len(self._opened_tools) > MAX_OPEN_TOOLS:
            return None
        return {
            "reducer_version": ATTEMPT_ROLLUP_VERSION,
            "event_seq": event_seq,
            "tool_calls": self.tool_calls,
            "failed_tool_calls": self.failed_tool_calls,
            "first_output_at": encode_time(self.first_output_at),
            "produced_text": self.produced_text,
            "first_timestamp": encode_time(self._first_timestamp),
            "last_timestamp": encode_time(self._last_timestamp),
            "open_tools": {key: encode_time(at) for key, at in self._opened_tools.items()},
            "tool_time": self._tool_time.stored(
                open_since=min(self._opened_tools.values(), default=None)
            ),
            "provisional_usage": self._provisional_usage.stored(),
            "responses": self._responses.stored(),
            "result_usage": self._result_usage.stored(),
        }

    @classmethod
    def resume(
        cls, *, attempt_id: int, job_id: str, state: Mapping[str, Any]
    ) -> tuple[AttemptStatsAccumulator, int]:
        """Continue a reduction :meth:`state` stored; also return its ``event_seq``."""
        if state["reducer_version"] != ATTEMPT_ROLLUP_VERSION:
            raise ValueError("stored state is another reducer version's")
        accumulator = cls(attempt_id=attempt_id, job_id=job_id)
        accumulator.tool_calls = state["tool_calls"]
        accumulator.failed_tool_calls = state["failed_tool_calls"]
        accumulator.first_output_at = decode_time(state["first_output_at"])
        accumulator.produced_text = state["produced_text"]
        accumulator._first_timestamp = decode_time(state["first_timestamp"])
        accumulator._last_timestamp = decode_time(state["last_timestamp"])
        accumulator._opened_tools = {
            key: datetime.fromisoformat(at) for key, at in state["open_tools"].items()
        }
        accumulator._tool_time = ToolTime.from_stored(state["tool_time"])
        accumulator._provisional_usage = UsageTally.from_stored(state["provisional_usage"])
        accumulator._responses = ResponseUsage.from_stored(state["responses"])
        accumulator._result_usage = UsageTally.from_stored(state["result_usage"])
        return accumulator, state["event_seq"]


def reduce_attempts(events: Iterable[Mapping[str, Any]]) -> list[AttemptStatsRollup]:
    """Reduce events, given in any order, to one rollup per attempt."""
    reducers: dict[tuple[str, int], AttemptStatsAccumulator] = {}
    for event in sorted(events, key=_event_sort_key):
        job_id, attempt_id = str(event.get("job_id")), _as_int(event.get("attempt_id"))
        reducer = reducers.get((job_id, attempt_id))
        if reducer is None:
            reducer = AttemptStatsAccumulator(attempt_id=attempt_id, job_id=job_id)
            reducers[job_id, attempt_id] = reducer
        reducer.add(event)
    return [reducer.finish() for reducer in reducers.values()]


def summarize_thread_rollups(
    *,
    job_ids: Sequence[str],
    attempts: Iterable[Mapping[str, Any]],
    rollups: Iterable[AttemptStatsRollup],
    runtimes: Mapping[str, str | None] | None = None,
) -> ThreadStats:
    """Combine attempt rollups into the thread's statistics.

    ``runtimes`` names each job's runtime, which decides how its input splits by cache.
    """
    by_job: dict[str, list[AttemptStatsRollup]] = {job_id: [] for job_id in job_ids}
    for rollup in sorted(rollups, key=lambda item: item.attempt_id):
        by_job.setdefault(rollup.job_id, []).append(rollup)
    ordered = [item for job_rollups in by_job.values() for item in job_rollups]
    first_attempt_start = _earliest_attempt_start_per_job(attempts)
    first_output_samples: list[float] = []
    for job_id, job_rollups in by_job.items():
        started_at = first_attempt_start.get(job_id)
        first_output = next(
            (item.first_output_at for item in job_rollups if item.first_output_at), None
        )
        # The two clocks may disagree; a negative delta is meaningless rather than fast.
        if started_at is not None and first_output is not None and first_output >= started_at:
            first_output_samples.append((first_output - started_at).total_seconds())

    tokens = rollup_token_totals(ordered)
    output_tokens = tokens["output_tokens"]
    if output_tokens == 0 and any(item.produced_text for item in ordered):
        # Some CLIs report zero when the model's response carries no usage they can read.
        output_tokens = None
    uncached, hit_ratio = _input_split(by_job, runtimes or {})
    wall_seconds = sum((item.wall_seconds for item in ordered), 0.0)
    tool_seconds = sum((item.tool_seconds for item in ordered), 0.0)
    rate_seconds = sum(item.rate_seconds for item in ordered)
    return ThreadStats(
        turns=len(job_ids),
        tool_calls=sum(item.tool_calls for item in ordered),
        failed_tool_calls=sum(item.failed_tool_calls for item in ordered),
        wall_seconds=wall_seconds,
        tool_seconds=tool_seconds,
        model_seconds=max(0.0, wall_seconds - tool_seconds),
        first_output_seconds=_mean(first_output_samples),
        input_tokens=tokens["input_tokens"],
        output_tokens=output_tokens,
        cache_read_tokens=tokens["cache_read_tokens"],
        cache_write_tokens=tokens["cache_write_tokens"],
        uncached_input_tokens=uncached,
        cache_hit_ratio=hit_ratio,
        output_tokens_per_second=(
            sum(item.rate_tokens for item in ordered) / rate_seconds
            if output_tokens is not None and rate_seconds > 0
            else None
        ),
        tokens_source="runtime" if any(item.saw_usage for item in ordered) else "unavailable",
    )


def summarize_thread(
    *,
    job_ids: Sequence[str],
    attempts: Iterable[Mapping[str, Any]],
    events: Iterable[Mapping[str, Any]],
    runtimes: Mapping[str, str | None] | None = None,
) -> ThreadStats:
    """Summarize one thread from its jobs, attempts and events, given in any order."""
    return summarize_thread_rollups(
        job_ids=job_ids, attempts=attempts, rollups=reduce_attempts(events), runtimes=runtimes
    )


def attempt_rollup_payload(rollup: AttemptStatsRollup) -> dict[str, Any]:
    """Encode one rollup as versioned cache data, excluding relational ids."""
    payload = asdict(rollup)
    del payload["attempt_id"], payload["job_id"]
    return {**payload, "first_output_at": encode_time(rollup.first_output_at)}


def attempt_rollup_from_payload(
    *, attempt_id: int, job_id: str, payload: Mapping[str, Any]
) -> AttemptStatsRollup:
    """The rollup :func:`attempt_rollup_payload` encoded."""
    first_output_at = decode_time(payload["first_output_at"])
    return AttemptStatsRollup(
        attempt_id=attempt_id, job_id=job_id, **{**payload, "first_output_at": first_output_at}
    )


def _reported_sum(values: Iterable[int | None]) -> int | None:
    """The sum of the counts reported; ``None`` when none was."""
    reported = [value for value in values if value is not None]
    return sum(reported) if reported else None


def rollup_token_totals(rollups: Sequence[AttemptStatsRollup]) -> dict[str, int | None]:
    """The counters these attempts reported, each model call counted once."""
    return {
        "input_tokens": _reported_sum(item.input_tokens for item in rollups),
        "output_tokens": _reported_sum(item.output_tokens for item in rollups),
        "cache_read_tokens": _reported_sum(item.cache_read_tokens for item in rollups),
        "cache_write_tokens": _reported_sum(item.cache_write_tokens for item in rollups),
        "reasoning_tokens": _reported_sum(item.reasoning_tokens for item in rollups),
    }


def rollup_normalized_input_tokens(
    *, runtime: str | None, rollups: Iterable[AttemptStatsRollup]
) -> int | None:
    """One job's cache-inclusive input, where its runtime's counters establish it.

    An attempt that reported no usage adds nothing; one whose calls lack a counter the
    runtime's convention needs leaves the whole unknown, never assumed zero.
    """
    reported = [item for item in rollups if item.saw_usage]
    if runtime in DISJOINT_INPUT_RUNTIMES:
        values = [item.disjoint_input_tokens for item in reported]
    elif runtime in INCLUSIVE_INPUT_RUNTIMES:
        values = [item.inclusive_input_tokens for item in reported]
    else:
        return None
    return None if None in values else _reported_sum(values)


def _input_split(
    by_job: Mapping[str, Sequence[AttemptStatsRollup]], runtimes: Mapping[str, str | None]
) -> tuple[int | None, float | None]:
    """A thread's uncached input and cache hit ratio.

    Both are ``None`` when any turn that reported usage cannot be split.
    """
    inclusive = cached = uncached = 0
    split = False
    for job_id, rollups in by_job.items():
        if not any(item.saw_usage for item in rollups):
            continue
        total = rollup_normalized_input_tokens(runtime=runtimes.get(job_id), rollups=rollups)
        read = _reported_sum(item.cache_read_tokens for item in rollups)
        written = _reported_sum(item.cache_write_tokens for item in rollups) or 0
        if total is None or read is None or read + written > total:
            return None, None
        split = True
        inclusive += total
        cached += read
        uncached += total - read - written
    if not split:
        return None, None
    return uncached, cached / inclusive if inclusive else None


def _normalized_usage(
    event: Mapping[str, Any],
) -> tuple[Mapping[str, Any], dict[str, int]] | None:
    """An event's payload and its usage under the canonical keys, if it carries any.

    Claude attaches usage to an assistant event; pi and Codex emit a ``usage`` event per
    model call, which may hold the counters at its top level.
    """
    payload = _payload(event)
    usage = payload.get("usage")
    if not isinstance(usage, Mapping):
        usage = payload if event.get("event_type") == _USAGE else {}
    elif event.get("event_type") not in _USAGE_KINDS:
        return None
    normalized = {
        keys[0]: value
        for keys in TOKEN_KEY_GROUPS
        if (value := _first_int(usage, keys)) is not None
    }
    return (payload, normalized) if normalized else None


def _earliest_attempt_start_per_job(
    attempts: Iterable[Mapping[str, Any]],
) -> dict[str, datetime]:
    """When each job's first attempt began: a retried turn's owner waited from there."""
    starts: dict[str, datetime] = {}
    for attempt in attempts:
        job_id = str(attempt.get("job_id"))
        started_at = attempt.get("started_at")
        if not isinstance(started_at, datetime):
            continue
        current = starts.get(job_id)
        if current is None or started_at < current:
            starts[job_id] = started_at
    return starts


def _payload(event: Mapping[str, Any]) -> Mapping[str, Any]:
    payload = event.get("payload")
    return payload if isinstance(payload, Mapping) else {}


def _timestamp(event: Mapping[str, Any]) -> datetime | None:
    created_at = event.get("created_at")
    return created_at if isinstance(created_at, datetime) else None


def _event_sort_key(event: Mapping[str, Any]) -> tuple[int, int]:
    """Order events by the store's own sequence, not by wall clock."""
    return (_as_int(event.get("attempt_id")), _as_int(event.get("seq")))


def _as_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _first_int(usage: Mapping[str, Any], keys: Sequence[str]) -> int | None:
    """Read the first key present with a non-negative integer value."""
    for key in keys:
        value = usage.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, int) and value >= 0:
            return value
        if isinstance(value, float) and value >= 0 and value.is_integer():
            return int(value)
    return None


def _mean(samples: Sequence[float]) -> float | None:
    return sum(samples) / len(samples) if samples else None


class SessionStatistics(BaseModel):
    """Run performance estimates, with unavailable measurements left absent."""

    model_seconds: float | None = Field(None, ge=0)
    tool_seconds: float | None = Field(None, ge=0)
    #: Attempt start to first completed output, startup included; not time to first token.
    first_output_seconds: float | None = Field(None, ge=0)
    output_tokens_per_second: float | None = Field(None, ge=0)


def summarize_session_statistics(
    *,
    job_ids: Sequence[str],
    attempts: Iterable[Mapping[str, Any]],
    events: Iterable[Mapping[str, Any]],
) -> SessionStatistics:
    """Summarize a run without pairing events or charging idle time across retries.

    The total times need valid event spans and complete tool pairs in every attempt; first
    output and the rate use only the attempts that have their measurements.
    """
    allowed_jobs = set(job_ids)
    by_attempt: dict[tuple[str, Any], list[Mapping[str, Any]]] = {}
    attempt_rows: dict[tuple[str, Any], Mapping[str, Any]] = {}
    for candidate in attempts:
        job_id = str(candidate.get("job_id"))
        if job_id not in allowed_jobs or candidate.get("attempt_id") is None:
            continue
        key = (job_id, candidate["attempt_id"])
        attempt_rows[key] = candidate
        by_attempt[key] = []

    missing_identity = False
    for event in events:
        job_id = str(event.get("job_id"))
        if job_id not in allowed_jobs:
            continue
        if event.get("attempt_id") is None:
            missing_identity = True
            continue
        by_attempt.setdefault((job_id, event["attempt_id"]), []).append(event)

    complete_timing = bool(by_attempt) and not missing_identity
    model_seconds = tool_seconds = rate_seconds = 0.0
    rate_tokens = 0
    first_output_samples: list[float] = []
    for key, execution_events in by_attempt.items():
        ordered = sorted(execution_events, key=_event_sort_key)
        attempt = attempt_rows.get(key)
        stats = summarize_thread(
            job_ids=[key[0]],
            attempts=[attempt] if attempt is not None else [],
            events=ordered,
        )
        if stats.first_output_seconds is not None:
            first_output_samples.append(stats.first_output_seconds)
        if not _has_complete_timing(ordered):
            complete_timing = False
            continue
        model_seconds += stats.model_seconds
        tool_seconds += stats.tool_seconds
        if stats.output_tokens is not None and stats.model_seconds > 0:
            rate_tokens += stats.output_tokens
            rate_seconds += stats.model_seconds

    return SessionStatistics(
        model_seconds=model_seconds if complete_timing else None,
        tool_seconds=tool_seconds if complete_timing else None,
        first_output_seconds=_mean(first_output_samples),
        output_tokens_per_second=rate_tokens / rate_seconds if rate_seconds > 0 else None,
    )


def _has_complete_timing(ordered: Sequence[Mapping[str, Any]]) -> bool:
    """Require an observed event span and unambiguous, fully paired tool windows."""
    ordered = [event for event in ordered if event.get("event_type") != STAGE]
    observed = [event.get("created_at") for event in ordered]
    if len(observed) < 2 or any(not isinstance(ts, datetime) for ts in observed):
        return False
    timestamps = [ts for ts in observed if isinstance(ts, datetime)]
    if timestamps[-1] <= timestamps[0] or any(right < left for left, right in pairwise(timestamps)):
        return False
    if not any(event.get("event_type") in _FIRST_OUTPUT_KINDS for event in ordered):
        return False

    opened: set[str] = set()
    for event in ordered:
        kind = event.get("event_type")
        if kind not in {"tool_use", "tool_result"}:
            continue
        call_id = _payload(event).get("id" if kind == "tool_use" else "tool_use_id")
        if not isinstance(call_id, str) or not call_id:
            return False
        if kind == "tool_use":
            if call_id in opened:
                return False
            opened.add(call_id)
        elif call_id not in opened:
            return False
        else:
            opened.remove(call_id)
    return not opened
