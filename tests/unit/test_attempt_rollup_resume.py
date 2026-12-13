"""A stored attempt rollup resumes to exactly what reducing from the first event gives.

Thread statistics and the owner's usage push are served from per-attempt
rollups that are reduced once and afterwards only from the events they have
not seen (``AttemptStatsAccumulator.state`` and ``.resume``). These tests hold
every resumed read to the full reduction of the same events, bit for bit, over
seeded random event streams: the stream is cut anywhere, each state crosses
the JSON boundary the Postgres cache uses, and the streams include what a
stored state cannot reduce exactly (a model call reporting again after it was
folded, a tool window reaching back past the intervals kept whole). Those make
the reduction start again from the first event; the tests check that they do,
and that a turn shaped like a real one never needs to.
"""

from __future__ import annotations

import json
import logging
import random
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from cloud_agent.domain import attempt_rollup_state
from cloud_agent.domain.attempt_rollup_state import (
    MAX_OPEN_TOOLS,
    RECENT_RESPONSES,
    RECENT_TOOL_INTERVALS,
    RESPONSE_FOLDED,
    TOOL_WINDOW_FOLDED,
    RollupRebuildRequired,
)
from cloud_agent.domain.thread_stats import (
    ATTEMPT_ROLLUP_VERSION,
    AttemptStatsAccumulator,
    AttemptStatsRollup,
    attempt_rollup_from_payload,
    attempt_rollup_payload,
    normalized_runtime_input_tokens,
    reported_token_totals,
    reported_usage,
    summarize_thread,
    summarize_thread_rollups,
)
from cloud_agent.storage._sql import attempt_rollups
from cloud_agent.usage.turn_report import summarize_job_rollups, summarize_job_usage

_T0 = datetime(2026, 8, 19, 12, tzinfo=UTC)
_GROUPS = (
    ("input_tokens", "input_token_count", "prompt_tokens"),
    ("output_tokens", "output_token_count", "completion_tokens"),
    ("cache_read_input_tokens", "cache_read_tokens", "cached_tokens"),
    ("cache_creation_input_tokens", "cache_write_tokens"),
    ("reasoning_output_tokens",),
)
_KINDS = ("tool_use", "tool_result", "thinking", "message", "usage", "lifecycle", "error", "raw")
_WEIGHTS = (17, 18, 14, 12, 12, 8, 3, 16)


def _usage(rng: random.Random) -> dict[str, object]:
    """Counters in any runtime's spelling, now and then one no reducer may count."""
    usage: dict[str, object] = {}
    for group in _GROUPS:
        roll = rng.random()
        if roll < 0.7:
            usage[rng.choice(group)] = rng.randrange(0, 50_000)
        elif roll < 0.75:
            usage[rng.choice(group)] = rng.choice([True, -3, 12.0, 12.5, "9", None])
    return usage


class _Stream:
    """One attempt's events, mostly as the runtimes emit them and sometimes not."""

    def __init__(self, rng: random.Random, *, job_id: str, attempt_id: int) -> None:
        self.rng = rng
        self.job_id = job_id
        self.attempt_id = attempt_id
        self.clock = 0.0
        self.calls = 0
        self.open_calls: list[object] = []
        self.responses: list[str] = []

    def usage_id(self) -> str | None:
        roll = self.rng.random()
        if roll < 0.12:
            return None
        if roll < 0.15:
            return ""
        if self.responses and roll < 0.5:
            return self.responses[-1]
        if self.responses and roll < 0.6:
            return self.rng.choice(self.responses[-6:])
        if self.responses and roll < 0.61:
            # A call long past reports again: it may have been folded.
            return self.rng.choice(self.responses)
        self.responses.append(f"msg_{self.attempt_id}_{len(self.responses)}")
        return self.responses[-1]

    def with_usage(self, payload: dict[str, Any], chance: float) -> dict[str, Any]:
        if self.rng.random() < chance:
            payload["usage"] = _usage(self.rng)
            usage_id = self.usage_id()
            if usage_id is not None:
                payload["usage_id"] = usage_id
        return payload

    def tool_use(self) -> dict[str, Any]:
        roll = self.rng.random()
        call_id: object
        if roll < 0.95:
            self.calls += 1
            # Legacy rows sometimes carried an integer id; results echo it.
            call_id = f"call_{self.attempt_id}_{self.calls}" if roll < 0.9 else self.calls
            self.open_calls.append(call_id)
        elif roll < 0.97 and self.open_calls:
            call_id = self.rng.choice(self.open_calls)
        else:
            call_id = None
        return self.with_usage({"id": call_id, "name": "Bash"}, 0.6)

    def tool_result(self) -> dict[str, Any]:
        roll = self.rng.random()
        call_id: object
        if self.open_calls and roll < 0.97:
            # Mostly the oldest open call; sometimes a later one, so a call can
            # stay open across many others.
            index = self.rng.randrange(len(self.open_calls)) if self.rng.random() < 0.3 else 0
            call_id = self.open_calls.pop(index)
        elif roll < 0.99:
            call_id = f"unknown_{self.calls}"
        else:
            call_id = None
        return {"tool_use_id": call_id, "is_error": self.rng.random() < 0.2}

    def payload(self, kind: str) -> object:
        rng = self.rng
        if rng.random() < 0.01:
            return "legacy-not-an-object"
        if kind == "tool_use":
            return self.tool_use()
        if kind == "tool_result":
            return self.tool_result()
        if kind == "message":
            text = rng.choice([{"text": ""}, {"text": "  "}, {"text": "Done."}, {"has_text": True}])
            return self.with_usage(dict(text), 0.7)
        if kind in {"thinking", "error"}:
            return self.with_usage({"text": "..."}, 0.7)
        if kind == "usage":
            payload = {"usage": _usage(rng)} if rng.random() < 0.3 else _usage(rng)
            usage_id = self.usage_id()
            if usage_id is not None:
                payload["usage_id"] = usage_id
            return payload
        if kind == "lifecycle":
            if rng.random() < 0.004:
                return {"phase": "result", "usage_scope": "attempt", "usage": _usage(rng)}
            return self.with_usage({"phase": "turn_started"}, 0.2)
        return {"unknown": [1, 2]}

    def late_call(self) -> list[tuple[str, object, float]]:
        """A call stamped by a clock that went back, and its result right after."""
        self.calls += 1
        call_id = f"late_{self.attempt_id}_{self.calls}"
        return [
            ("tool_use", {"id": call_id}, self.clock - self.rng.choice((30.0, 7_200.0))),
            ("tool_result", {"tool_use_id": call_id}, self.clock),
        ]

    def call(self) -> list[tuple[str, object, float]]:
        """A call and its result, the way most tools run: one after another."""
        self.calls += 1
        call_id = f"seq_{self.attempt_id}_{self.calls}"
        started = self.clock
        self.clock += self.rng.choice((0.0, 0.05, 1.5, 9.0))
        return [
            ("tool_use", self.with_usage({"id": call_id}, 0.8), started),
            ("tool_result", {"tool_use_id": call_id, "is_error": False}, self.clock),
        ]

    def events(self, length: int, *, first_seq: int = 1) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        while len(events) < length:
            self.clock += self.rng.choice((0.0, 0.001, 0.2, 1.0, 4.0))
            roll = self.rng.random()
            if roll < 0.006:
                planned = self.late_call()
            elif roll < 0.2:
                planned = self.call()
            else:
                kind = self.rng.choices(_KINDS, weights=_WEIGHTS)[0]
                at = self.clock
                if self.rng.random() < 0.02:
                    at -= self.rng.choice((0.5, 60.0, 7_200.0))
                planned = [(kind, self.payload(kind), at)]
            for kind, payload, at in planned[: length - len(events)]:
                events.append(
                    {
                        "job_id": self.job_id,
                        "attempt_id": self.attempt_id,
                        "seq": first_seq + len(events),
                        "event_type": kind,
                        "payload": payload,
                        "created_at": (
                            None if self.rng.random() < 0.02 else _T0 + timedelta(seconds=at)
                        ),
                    }
                )
        return events


def _full(events: list[dict[str, Any]], *, job_id: str, attempt_id: int) -> AttemptStatsRollup:
    accumulator = AttemptStatsAccumulator(attempt_id=attempt_id, job_id=job_id)
    accumulator.extend(events)
    return accumulator.finish()


def _stored(accumulator: AttemptStatsAccumulator, event_seq: int) -> dict[str, Any] | None:
    state = accumulator.state(event_seq=event_seq)
    return None if state is None else json.loads(json.dumps(state))


class _Reads:
    """Reads of one attempt at chosen points, each resuming the last stored state."""

    def __init__(self, *, job_id: str, attempt_id: int) -> None:
        self.job_id = job_id
        self.attempt_id = attempt_id
        self.stored: dict[str, Any] | None = None
        self.resumed = 0
        self.rebuilt = 0
        self.causes: list[str] = []

    def read(self, events: list[dict[str, Any]]) -> AttemptStatsRollup:
        """The rollup through ``events``, which extend those of earlier reads."""
        accumulator = None
        if self.stored is not None:
            accumulator, event_seq = AttemptStatsAccumulator.resume(
                attempt_id=self.attempt_id, job_id=self.job_id, state=self.stored
            )
            try:
                accumulator.extend(events[event_seq:])
                self.resumed += 1
            except RollupRebuildRequired as exc:
                accumulator = None
                self.rebuilt += 1
                self.causes.append(exc.cause)
        if accumulator is None:
            accumulator = AttemptStatsAccumulator(attempt_id=self.attempt_id, job_id=self.job_id)
            accumulator.extend(events)
        self.stored = _stored(accumulator, len(events))
        return accumulator.finish()


def _cuts(rng: random.Random, length: int) -> list[int]:
    return sorted(rng.randrange(0, length + 1) for _ in range(rng.randrange(1, 25)))


def test_resumed_reads_equal_the_full_reduction_for_random_streams() -> None:
    """Every read, wherever the stream is cut, is the full reduction of what it saw."""
    rng = random.Random(20261201)
    resumed = rebuilt = 0
    for stream_no in range(80):
        stream = _Stream(rng, job_id="job-1", attempt_id=stream_no + 1)
        events = stream.events(rng.randrange(1, 700))
        reads = _Reads(job_id="job-1", attempt_id=stream_no + 1)
        for cut in [*_cuts(rng, len(events)), len(events)]:
            assert reads.read(events[:cut]) == _full(
                events[:cut], job_id="job-1", attempt_id=stream_no + 1
            ), f"stream {stream_no}, read through {cut}"
        resumed += reads.resumed
        rebuilt += reads.rebuilt
    # Both paths ran: most reads resumed, and the streams' late reports and
    # backward clocks sent some back to the first event.
    assert resumed > 10 * rebuilt > 0


def test_a_rollup_stored_after_resuming_round_trips_through_the_cache_payload() -> None:
    rng = random.Random(7)
    stream = _Stream(rng, job_id="job-1", attempt_id=3)
    events = stream.events(400)
    reads = _Reads(job_id="job-1", attempt_id=3)
    for cut in (100, 250, 400):
        rollup = reads.read(events[:cut])
        payload = json.loads(json.dumps(attempt_rollup_payload(rollup)))
        assert attempt_rollup_from_payload(attempt_id=3, job_id="job-1", payload=payload) == rollup


def _job(rng: random.Random, job_id: str, attempts: int) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for attempt_id in range(1, attempts + 1):
        stream = _Stream(rng, job_id=job_id, attempt_id=attempt_id * 100 + len(job_id))
        events.extend(stream.events(rng.randrange(0, 300)))
    return events


def _resumed_rollups(rng: random.Random, events: list[dict[str, Any]]) -> list[AttemptStatsRollup]:
    by_attempt: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for event in events:
        by_attempt.setdefault((event["job_id"], event["attempt_id"]), []).append(event)
    rollups = []
    for (job_id, attempt_id), attempt_events in by_attempt.items():
        reads = _Reads(job_id=job_id, attempt_id=attempt_id)
        for cut in _cuts(rng, len(attempt_events)):
            reads.read(attempt_events[:cut])
        rollups.append(reads.read(attempt_events))
    return rollups


@pytest.mark.parametrize("runtime", ["claude-code", "pi", "codex", "opencode", None])
def test_usage_from_resumed_rollups_equals_usage_from_events(runtime) -> None:
    """The usage push answers from rollups what the events answer, for every runtime."""
    rng = random.Random(f"usage-{runtime}")
    for _ in range(40):
        events = _job(rng, "job-1", rng.randrange(1, 4))
        assert summarize_job_rollups(
            rollups=_resumed_rollups(rng, events), runtime=runtime
        ) == summarize_job_usage(runtime_inputs={"events": events}, runtime=runtime)


@pytest.mark.parametrize("runtime", ["claude-code", "pi", "codex", "opencode", None])
def test_usage_read_in_one_pass_equals_each_figure_read_alone(runtime) -> None:
    """Both figures come from one ordered, deduplicated pass, in any event order."""
    rng = random.Random(f"one-pass-{runtime}")
    for _ in range(60):
        events = _job(rng, "job-1", rng.randrange(1, 4))
        rng.shuffle(events)
        expected = (
            reported_token_totals(events),
            normalized_runtime_input_tokens(runtime=runtime, events=events),
        )
        assert reported_usage(runtime=runtime, events=events) == expected
        # One pass: even events that can be read only once give the same answer.
        assert summarize_job_usage(
            runtime_inputs={"events": iter(events)}, runtime=runtime
        ) == summarize_job_usage(runtime_inputs={"events": events}, runtime=runtime)


def test_usage_conventions_hold_when_every_call_reports_its_cache() -> None:
    """Streams where the input conventions resolve, not only the unknown answer."""
    rng = random.Random(11)
    for runtime in ("claude-code", "pi", "codex"):
        events = []
        for seq in range(1, 200):
            events.append(
                {
                    "job_id": "job-1",
                    "attempt_id": 1 + seq // 120,
                    "seq": seq,
                    "event_type": "usage",
                    "created_at": _T0 + timedelta(seconds=seq),
                    "payload": {
                        "input_tokens": rng.randrange(1, 100),
                        "cache_read_tokens": rng.randrange(0, 1_000),
                        "cache_write_tokens": rng.randrange(0, 50),
                        "output_tokens": rng.randrange(0, 100),
                        "usage_id": f"call-{seq // 3}",
                    },
                }
            )
        expected = summarize_job_usage(runtime_inputs={"events": events}, runtime=runtime)
        assert expected.runtime.normalized_input_tokens is not None
        assert (
            summarize_job_rollups(rollups=_resumed_rollups(rng, events), runtime=runtime)
            == expected
        )


def _small_job() -> list[dict[str, Any]]:
    """Two attempts whose usage is worked out by hand in the test below.

    Attempt 1 has no attempt total. Its first response is reported twice, its
    output growing, and counts once at its largest counters; its second uses
    the other key spellings. Attempt 2 reports its attempt total twice; the
    later one replaces the earlier one and its responses, so a read given the
    events newest first counts the wrong total unless it orders them itself.
    """
    first = {"input_tokens": 10, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 5}
    rows: list[tuple[int, str, dict[str, Any]]] = [
        (1, "message", {"usage_id": "r1", "usage": {**first, "output_tokens": 3}}),
        (1, "tool_use", {"usage_id": "r1", "id": "t1", "usage": {**first, "output_tokens": 7}}),
        (1, "tool_result", {"tool_use_id": "t1", "is_error": False}),
        (
            1,
            "usage",
            {
                "usage_id": "r2",
                "input_token_count": 20,
                "cache_read_tokens": 200,
                "cache_write_tokens": 0,
                "output_token_count": 11,
            },
        ),
        (
            2,
            "message",
            {
                "usage_id": "r3",
                "usage": {
                    "input_tokens": 30,
                    "cache_read_input_tokens": 300,
                    "cache_creation_input_tokens": 7,
                    "output_tokens": 13,
                },
            },
        ),
        (
            2,
            "lifecycle",
            {
                "phase": "result",
                "usage_scope": "attempt",
                "usage": {
                    "input_tokens": 30,
                    "cache_read_input_tokens": 300,
                    "cache_creation_input_tokens": 7,
                    "output_tokens": 13,
                },
            },
        ),
        (
            2,
            "lifecycle",
            {
                "phase": "result",
                "usage_scope": "attempt",
                "usage": {
                    "input_tokens": 40,
                    "cache_read_input_tokens": 400,
                    "cache_creation_input_tokens": 9,
                    "output_tokens": 17,
                    "reasoning_output_tokens": 4,
                },
            },
        ),
    ]
    return [
        {
            "job_id": "job-1",
            "attempt_id": attempt_id,
            "seq": seq,
            "event_type": kind,
            "payload": payload,
            "created_at": _T0 + timedelta(seconds=seq),
        }
        for seq, (attempt_id, kind, payload) in enumerate(rows, start=1)
    ]


#: Attempt 1's responses (10 + 20 input) and attempt 2's last total (40 input).
_SMALL_JOB_TOTALS = {
    "input_tokens": 70,
    "output_tokens": 35,
    "cache_read_tokens": 700,
    "cache_write_tokens": 14,
    "reasoning_tokens": 4,
}


@pytest.mark.parametrize(
    ("runtime", "normalized"),
    [
        # Disjoint counters: (10 + 100 + 5) + (20 + 200 + 0) + (40 + 400 + 9).
        ("claude-code", 784),
        ("pi", 784),
        # Input already includes cache hits: 10 + 20 + 40.
        ("codex", 70),
        ("opencode", None),
        (None, None),
    ],
)
def test_usage_of_a_small_job_matches_its_hand_worked_figures(runtime, normalized) -> None:
    """Pinned figures, so a bug in a helper both paths share cannot pass on both.

    Both event reads get the events newest first, so a read that doesn't order
    them counts attempt 2's superseded total and fails.
    """
    events = _small_job()
    newest_first = list(reversed(events))
    assert reported_usage(runtime=runtime, events=newest_first) == (_SMALL_JOB_TOTALS, normalized)
    expected = {"source": "runtime", **_SMALL_JOB_TOTALS, "normalized_input_tokens": normalized}
    from_events = summarize_job_usage(runtime_inputs={"events": newest_first}, runtime=runtime)
    from_rollups = summarize_job_rollups(
        rollups=_resumed_rollups(random.Random(5), events), runtime=runtime
    )
    assert from_events.runtime.model_dump() == expected
    assert from_rollups.runtime.model_dump() == expected


def test_thread_stats_from_resumed_rollups_equal_the_legacy_reducer() -> None:
    rng = random.Random(23)
    for _ in range(25):
        events = _job(rng, "job-1", 2) + _job(rng, "job-2", 1)
        attempts = [
            {"job_id": event["job_id"], "started_at": _T0 + timedelta(seconds=event["seq"])}
            for event in events[:3]
        ]
        legacy = summarize_thread(job_ids=["job-1", "job-2"], attempts=attempts, events=events)
        assert (
            summarize_thread_rollups(
                job_ids=["job-1", "job-2"],
                attempts=attempts,
                rollups=_resumed_rollups(rng, events),
            )
            == legacy
        )


def _turn(calls: int, *, first: int = 0) -> list[dict[str, Any]]:
    """A turn shaped like the performance review's: think, call a tool, read its result."""
    events = []
    for call in range(first, first + calls):
        usage = {"input_tokens": 5, "cache_read_input_tokens": 20_000 + call, "output_tokens": 50}
        for offset, kind, payload in (
            (0.9, "thinking", {"usage": usage, "usage_id": f"msg_{call}", "text": "..."}),
            (1.2, "tool_use", {"usage": usage, "usage_id": f"msg_{call}", "id": f"toolu_{call}"}),
            (2.7, "tool_result", {"tool_use_id": f"toolu_{call}", "is_error": False}),
        ):
            events.append(
                {
                    "job_id": "job-1",
                    "attempt_id": 1,
                    "seq": len(events) + 3 * first + 1,
                    "event_type": kind,
                    "payload": payload,
                    "created_at": _T0 + timedelta(seconds=call * 2.7 + offset),
                }
            )
    return events


def test_a_realistic_turn_always_resumes_and_its_state_stays_small() -> None:
    """Folding keeps a fingerprint per old call, and nothing else grows."""
    # Thirty times the recent window: enough folded calls that even a doubled
    # fingerprint would exceed the bound's fixed allowance.
    calls = 1_000
    events = _turn(calls)
    reads = _Reads(job_id="job-1", attempt_id=1)
    for cut in range(0, len(events) + 1, 50):
        assert reads.read(events[:cut]) == _full(events[:cut], job_id="job-1", attempt_id=1)
    assert reads.rebuilt == 0
    assert reads.stored is not None
    size = len(json.dumps(reads.stored))
    folded_calls = calls - RECENT_RESPONSES
    # Base64 of four bytes per folded call, plus a small fixed part.
    assert size < 8_000 + folded_calls * 4 * 4 // 3


def test_a_folded_model_call_reporting_again_rebuilds_from_the_first_event() -> None:
    events = _turn(RECENT_RESPONSES + 8)
    reads = _Reads(job_id="job-1", attempt_id=1)
    reads.read(events)
    late = {
        "job_id": "job-1",
        "attempt_id": 1,
        "seq": len(events) + 1,
        "event_type": "usage",
        "payload": {"usage": {"output_tokens": 900}, "usage_id": "msg_0"},
        "created_at": events[-1]["created_at"],
    }
    rollup = reads.read([*events, late])
    assert reads.causes == [RESPONSE_FOLDED]
    assert rollup == _full([*events, late], job_id="job-1", attempt_id=1)
    assert rollup.output_tokens == 50 * (RECENT_RESPONSES + 7) + 900


def test_another_id_sharing_a_folded_fingerprint_also_rebuilds(monkeypatch) -> None:
    """A fingerprint collision costs a rebuild, never a count."""
    monkeypatch.setattr(attempt_rollup_state, "fingerprint", lambda _name: 7)
    events = _turn(RECENT_RESPONSES + 3)
    more = _turn(2, first=RECENT_RESPONSES + 3)
    reads = _Reads(job_id="job-1", attempt_id=1)
    reads.read(events)
    assert reads.read(events + more) == _full(events + more, job_id="job-1", attempt_id=1)
    assert reads.causes == [RESPONSE_FOLDED]


def test_a_window_reaching_into_folded_tool_time_rebuilds_from_the_first_event() -> None:
    events = _turn(RECENT_TOOL_INTERVALS + 10)
    reads = _Reads(job_id="job-1", attempt_id=1)
    reads.read(events)
    # A call whose start the clock put before the newest windows kept whole.
    back = _T0 + timedelta(seconds=2.0)
    late = [
        {
            "job_id": "job-1",
            "attempt_id": 1,
            "seq": len(events) + 1,
            "event_type": "tool_use",
            "payload": {"id": "late"},
            "created_at": back,
        },
        {
            "job_id": "job-1",
            "attempt_id": 1,
            "seq": len(events) + 2,
            "event_type": "tool_result",
            "payload": {"tool_use_id": "late"},
            "created_at": back + timedelta(seconds=500),
        },
    ]
    rollup = reads.read(events + late)
    assert reads.causes == [TOOL_WINDOW_FOLDED]
    assert rollup == _full(events + late, job_id="job-1", attempt_id=1)


def test_a_call_open_across_many_others_closes_without_a_rebuild() -> None:
    """A subagent's long call keeps every window it will cover whole."""
    task = {
        "job_id": "job-1",
        "attempt_id": 1,
        "seq": 1,
        "event_type": "tool_use",
        "payload": {"id": "task"},
        "created_at": _T0,
    }
    inner = _turn(200, first=1)
    for event in inner:
        event["seq"] += 1
    done = {
        "job_id": "job-1",
        "attempt_id": 1,
        "seq": len(inner) + 2,
        "event_type": "tool_result",
        "payload": {"tool_use_id": "task"},
        "created_at": inner[-1]["created_at"] + timedelta(seconds=1),
    }
    events = [task, *inner, done]
    reads = _Reads(job_id="job-1", attempt_id=1)
    for cut in range(1, len(events) + 1, 30):
        reads.read(events[:cut])
    assert reads.read(events) == _full(events, job_id="job-1", attempt_id=1)
    assert reads.rebuilt == 0


def test_too_many_open_calls_are_not_stored() -> None:
    accumulator = AttemptStatsAccumulator(attempt_id=1, job_id="job-1")
    accumulator.extend(
        {
            "seq": seq,
            "event_type": "tool_use",
            "payload": {"id": f"open-{seq}"},
            "created_at": _T0 + timedelta(seconds=seq),
        }
        for seq in range(1, MAX_OPEN_TOOLS + 2)
    )
    assert accumulator.state(event_seq=MAX_OPEN_TOOLS + 1) is None


def _corrupted(state: dict[str, Any]) -> list[dict[str, Any]]:
    copies = []
    for key, value in (
        ("reducer_version", ATTEMPT_ROLLUP_VERSION - 1),
        ("event_seq", -1),
        ("tool_calls", True),
        ("first_output_at", 17),
        ("open_tools", []),
        ("open_tools", {"call": "not a time"}),
        ("tool_time", {"folded_seconds": -1.0, "folded_end": None, "intervals": []}),
        ("tool_time", {"folded_seconds": 0.0, "folded_end": None, "intervals": [["x"]]}),
        ("provisional_usage", {"sums": {"input_tokens": -4}, "disjoint": 0, "inclusive": 0}),
        ("provisional_usage", {"sums": {"tokens": 4}, "disjoint": 0, "inclusive": 0}),
        ("responses", {"recent": [], "folded": {}, "fingerprints": "not base64!"}),
        ("responses", {"recent": [[1, {}]], "folded": {}, "fingerprints": ""}),
        ("attempt_usage", {"output_tokens": "9"}),
    ):
        copies.append({**state, key: value})
    copies.append({key: value for key, value in state.items() if key != "responses"})
    return copies


def test_a_malformed_or_older_state_is_refused() -> None:
    """The cache can only be trusted to resume what this reducer stored."""
    rng = random.Random(3)
    events = _Stream(rng, job_id="job-1", attempt_id=1).events(200)
    reads = _Reads(job_id="job-1", attempt_id=1)
    reads.read(events)
    assert reads.stored is not None
    for corrupted in _corrupted(reads.stored):
        with pytest.raises(ValueError):
            AttemptStatsAccumulator.resume(attempt_id=1, job_id="job-1", state=corrupted)


def test_a_stored_state_that_cannot_be_resumed_is_logged_with_its_cause(caplog) -> None:
    """Each read that reduces from the first event despite a stored state says why."""
    rng = random.Random(4)
    events = _Stream(rng, job_id="job-1", attempt_id=1).events(200)
    reads = _Reads(job_id="job-1", attempt_id=1)
    reads.read(events)
    state = reads.stored
    assert state is not None
    cases = [
        (None, None),
        (state, None),
        ([state], "state_malformed"),
        ({**state, "reducer_version": ATTEMPT_ROLLUP_VERSION - 1}, "state_reducer_version"),
        ({**state, "tool_calls": True}, "state_malformed"),
        ({**state, "event_seq": len(events) + 1}, "state_ahead"),
    ]
    for stored, cause in cases:
        caplog.clear()
        target = {"attempt_id": 1, "job_id": "job-1", "event_seq": len(events), "resume": stored}
        with caplog.at_level(logging.DEBUG, logger=attempt_rollups.__name__):
            resumed = attempt_rollups._resume(target)
        assert (resumed is None) == (cause is not None or stored is None)
        assert [
            record.cause
            for record in caplog.records
            if record.getMessage() == "agent_thread_stats_rollup_rebuilt"
        ] == ([] if cause is None else [cause])
