"""The Context view builds a model only for the points it returns, and answers as before.

A conversation's view walks every request of every attempt: its turns, peak,
compactions and largest changes cover them all. It returns only the latest
``MAX_VIEW_POINTS`` requests, so a model is built only for those, its peak and
its latest. The seeded conversation below is reduced by the real profile
reducer; its view must assemble to the JSON recorded before the view stopped
building a model per request (``tests/fixtures/context_view_points.json``,
written by :func:`record`).
"""

from __future__ import annotations

import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from cloud_agent.context import context_view
from cloud_agent.context.context_dna import MAX_DNA_REQUESTS
from cloud_agent.context.context_profile import CONTEXT_PROFILE_VERSION, ContextProfileAccumulator
from cloud_agent.context.context_view import ContextPoint, assemble_thread_context, request_points

if TYPE_CHECKING:
    import pytest

T0 = datetime(2026, 10, 1, tzinfo=UTC)
REPO_ROOT = Path(__file__).resolve().parents[2]
RECORDED = REPO_ROOT / "tests/fixtures/context_view_points.json"
#: A cut for the conversation's 27 requests that falls inside turn 5's attempt.
CUT = 6


class _Attempt:
    """One attempt's stored events in Claude Code's shapes, and its reduced profile."""

    def __init__(self, rng: random.Random, attempt_id: int, job_id: str, start: datetime) -> None:
        self.rng = rng
        self.attempt_id = attempt_id
        self.job_id = job_id
        self.at = start
        self.rows: list[dict[str, Any]] = []

    def event(self, kind: str, payload: dict[str, Any], *, dated: bool = True) -> None:
        self.at += timedelta(milliseconds=self.rng.randint(300, 9_000))
        self.rows.append(
            {
                "id": self.attempt_id * 1_000 + len(self.rows) + 1,
                "seq": len(self.rows) + 1,
                "event_type": kind,
                "created_at": self.at if dated else None,
                "payload": payload,
            }
        )

    def started(self) -> None:
        """The platform's wrapping of the prompt: skills, counted into every request."""
        injection = {"producer": "skills", "items": 2, "names": ["a"], "chars": 900}
        self.event("lifecycle", {"phase": "started", "context_injections": [injection]})

    def init(self) -> None:
        """The start-up line: a permission mode and the tool menu, a native account."""
        snapshot = {"source": "claude_init", "status": "ok"}
        self.event(
            "lifecycle",
            {"phase": "init", "model": "m", "permission_mode": "default", "snapshot": snapshot},
        )

    def _usage(self, prompt: int) -> dict[str, int]:
        uncached = self.rng.randint(1, 40)
        written = self.rng.randint(0, 300)
        return {
            "input_tokens": uncached,
            "cache_read_input_tokens": prompt - uncached - written,
            "cache_creation_input_tokens": written,
            "output_tokens": self.rng.randint(5, 900),
        }

    def request(self, prompt: int, *, dated: bool = True) -> None:
        """One response of ``prompt`` input tokens: reasoning and a tool call, then its result."""
        usage_id = f"msg_{self.attempt_id}_{len(self.rows)}"
        usage = self._usage(prompt)
        chars = self.rng.randint(10, 4_000)
        self.event("thinking", {"usage": usage, "usage_id": usage_id, "chars": chars}, dated=dated)
        self.event(
            "tool_use",
            {"usage": usage, "usage_id": usage_id, "tool_id": usage_id, "tool_name": "Bash"},
        )
        self.event("tool_result", {"tool_id": usage_id, "chars": 3 * chars})

    def subagent(self, prompt: int) -> None:
        """A delegated agent's own request: counted apart, never a point."""
        usage = {"usage": self._usage(prompt), "usage_id": f"sub_{len(self.rows)}"}
        self.event("message", {**usage, "parent_tool_use_id": "toolu_x", "chars": 50})

    def compaction(self, completed: bool) -> None:
        if completed is False:
            self.event("lifecycle", {"phase": "compact_boundary", "completed": False})
            return
        sizes = {"trigger": "auto", "pre_tokens": self.rng.randint(90_000, 160_000)}
        self.event("lifecycle", {"phase": "compact_boundary", "compaction": sizes})
        self.event("lifecycle", {"phase": "compaction_summary", "text_chars": 1_200})

    def pi_compaction(self) -> None:
        """pi's own report of a compaction that happened, which states no sizes."""
        report = {"trigger": "overflow"}
        self.event(
            "lifecycle", {"phase": "compact_boundary", "compaction": report, "completed": True}
        )

    def window(self) -> None:
        self.event("lifecycle", {"phase": "result", "context_windows": {"m": 200_000}})

    def stored(self, *, version: int = CONTEXT_PROFILE_VERSION) -> dict[str, Any]:
        accumulator = ContextProfileAccumulator(attempt_id=self.attempt_id, job_id=self.job_id)
        accumulator.extend(self.rows)
        profile = {**accumulator.finish(), "v": version}
        # As the jsonb column hands it back.
        stored = json.loads(json.dumps(profile, default=str))
        return {"attempt_id": self.attempt_id, "job_id": self.job_id, "profile": stored}


def _job(turn_no: int, **extra: Any) -> dict[str, Any]:
    return {
        "job_id": f"j{turn_no}",
        "turn_no": turn_no,
        "created_at": T0 + timedelta(hours=turn_no),
        "runtime": "claude-code",
        "model": "m",
        "state": "succeeded",
        "copied": False,
        "prompt_chars": 400,
        "prompt_tokens": 100 + turn_no,
        **extra,
    }


def _grow(rng: random.Random, size: int, requests: int) -> list[int]:
    sizes = []
    for _ in range(requests):
        size += rng.randint(400, 6_000)
        sizes.append(size)
    return sizes


def _conversation() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Seven turns: retries, completed and aborted compactions, a Fork's copy, and a queued turn.

    27 requests. The peak (index 7) ends a superseded attempt, so its step
    runs to that attempt's last event; with ``CUT`` the view's cut falls at
    index 21, inside turn 5's attempt, and the peak, the largest changes and
    most compactions lie before it.
    """
    rng = random.Random(20261203)
    jobs = [
        _job(1),
        _job(2),
        _job(3, copied=True),
        _job(4, runtime="codex", model="m2"),
        _job(5),
        _job(6),
        _job(7, state="queued"),
    ]
    attempts = []
    start = iter(T0 + timedelta(hours=hour, minutes=1) for hour in range(1, 20))

    first = _Attempt(rng, 1, "j1", next(start))
    first.started()
    first.init()
    for size in _grow(rng, 12_000, 5):
        first.request(size)
    first.window()
    attempts.append(first.stored())

    # Turn 2: tried three times. The first ends on the conversation's peak;
    # the second kept no profile; the third compacts and carries on.
    tried = _Attempt(rng, 2, "j2", next(start))
    tried.init()
    for size in [*_grow(rng, 40_000, 2), 150_000]:
        tried.request(size)
    attempts.append(tried.stored())
    attempts.append({"attempt_id": 3, "job_id": "j2", "profile": None})
    kept = _Attempt(rng, 4, "j2", next(start))
    kept.init()
    kept.request(61_000)
    kept.compaction(True)
    kept.request(9_000)  # a drop with a compaction between
    kept.compaction(False)  # aborted: not a compaction
    for size in _grow(rng, 9_000, 2):
        kept.request(size)
    kept.window()
    attempts.append(kept.stored())

    copied = _Attempt(rng, 5, "j3", next(start))
    copied.request(5_000)
    copied.request(4_000)
    attempts.append(copied.stored())

    # Turn 4, on another runtime without snapshots: a stale profile first,
    # then requests around pi's report of a compaction, one undated.
    attempts.append(_Attempt(rng, 6, "j4", next(start)).stored(version=CONTEXT_PROFILE_VERSION - 1))
    other = _Attempt(rng, 7, "j4", next(start))
    other.request(30_000)
    other.subagent(4_000)
    other.request(31_000, dated=False)
    other.pi_compaction()
    other.request(18_000)  # a drop after a compaction that stated no sizes
    other.request(24_000)
    attempts.append(other.stored())

    # Turn 5: equal growths at the fifth largest, an unchanged size, a tie with the peak.
    tied = _Attempt(rng, 8, "j5", next(start))
    for size in [40_000, 58_000, 76_000, 76_000, 150_000, 20_000]:
        tied.request(size)
    tied.window()
    attempts.append(tied.stored())

    # Turn 6 compacts after its last request: the latest observation is older.
    last = _Attempt(rng, 9, "j6", next(start))
    last.init()
    for size in _grow(rng, 22_000, 3):
        last.request(size)
    last.compaction(True)
    attempts.append(last.stored())
    return jobs, attempts


def _view(monkeypatch: pytest.MonkeyPatch, cut: int | None) -> context_view.ThreadContextView:
    if cut is not None:
        monkeypatch.setattr(context_view, "MAX_VIEW_POINTS", cut)
    jobs, attempts = _conversation()
    return assemble_thread_context(thread_id="th", generated_at=T0, jobs=jobs, attempts=attempts)


def record() -> None:
    """Write the conversation's view to the fixture: a line per field and per list item.

    ``uv run python -c "from tests.unit.test_context_view_points import record; record()"``
    """
    jobs, attempts = _conversation()
    view = assemble_thread_context(thread_id="th", generated_at=T0, jobs=jobs, attempts=attempts)
    fields = []
    for key, value in json.loads(view.model_dump_json()).items():
        if isinstance(value, list) and value:
            items = ",\n".join(f"  {json.dumps(item, ensure_ascii=False)}" for item in value)
            value_text = f"[\n{items}\n ]"
        else:
            value_text = json.dumps(value, ensure_ascii=False)
        fields.append(f" {json.dumps(key)}: {value_text}")
    RECORDED.write_text("{\n" + ",\n".join(fields) + "\n}\n")


def _recorded() -> dict[str, Any]:
    return json.loads(RECORDED.read_text())


def test_the_whole_view_is_the_json_recorded_before_points_were_built_lazily(monkeypatch):
    """Every field of every point, turn, compaction and change, as recorded."""
    view = _view(monkeypatch, None)

    assert json.loads(view.model_dump_json()) == _recorded(), (
        f"the view no longer matches {RECORDED.relative_to(REPO_ROOT)}. If the change is "
        "intended, run record() and say in the pull request what moved."
    )


def test_a_cut_view_lists_the_latest_points_and_keeps_everything_else(monkeypatch):
    """With the cut inside an attempt, only the list and its omitted count change."""
    view = _view(monkeypatch, CUT)
    recorded = _recorded()
    omitted = len(recorded["requests"]) - CUT

    assert json.loads(view.model_dump_json()) == {
        **recorded,
        "requests": recorded["requests"][omitted:],
        "coverage": {**recorded["coverage"], "points_omitted": omitted},
    }


def test_the_conversation_keeps_the_cases_a_lazy_build_could_get_wrong(monkeypatch):
    view = _view(monkeypatch, CUT)
    assert view.coverage.main_requests == 27
    assert [point.index for point in view.requests] == list(range(21, 27))
    # The peak ends a superseded attempt before the cut; index 22 ties it.
    assert view.peak is not None and view.peak.index == 7 and view.peak.step_ms is not None
    assert view.requests[1].prompt_tokens == view.peak.prompt_tokens
    changes = [(c.direction, c.from_index) for c in view.largest_changes]
    # Equal fifth-largest growths keep the earlier; six drops keep five.
    assert ("growth", 18) in changes and ("growth", 19) not in changes
    assert [direction for direction, _ in changes].count("drop") == 5
    assert min(index for _, index in changes) < 21
    assert view.latest is not None and view.latest.compacted_after is True
    assert [c.completed for c in view.compactions] == [True, True, True]
    whole = _view(monkeypatch, 10_000)
    # After each completed compaction that a request followed, not the aborted one.
    assert [p.index for p in whole.requests if p.after_compaction] == [9, 16]
    # The undated request, and the one before it, whose step would end at it.
    assert [p.index for p in whole.requests if p.step_ms is None] == [14, 15]


class _Counted(ContextPoint):
    """A ``ContextPoint`` that counts the models built, by any constructor."""

    built: ClassVar[int] = 0

    def model_post_init(self, context: Any, /) -> None:
        type(self).built += 1


def test_the_view_builds_only_the_points_it_returns(monkeypatch):
    """A regression to one model per request fails here, whatever the scale."""
    monkeypatch.setattr(context_view, "ContextPoint", _Counted)
    monkeypatch.setattr(_Counted, "built", 0)
    view = _view(monkeypatch, CUT)

    # The returned points, and the peak outside them with the request after
    # it, whose time ends the peak's step.
    assert len(view.requests) <= _Counted.built <= len(view.requests) + 2


def test_reads_get_the_points_the_view_lists_and_nothing_before_its_cut(monkeypatch):
    """A composition and DNA find requests without the view, and find the same points."""
    every = _view(monkeypatch, 10_000).requests
    view = _view(monkeypatch, CUT)
    jobs, attempts = _conversation()
    points = request_points(jobs=jobs, attempts=attempts)
    listed = {point.event_id: point for point in view.requests}

    # Every request by the event that reported it: the view's own point, step
    # time and all, or none before the cut.
    reported = [p.event_id for p in every if p.event_id is not None]
    assert [points.find(event) for event in reported] == [listed.get(e) for e in reported]
    # DNA's ranges across the cut, selected as DNA selected from the view.
    for first, last in [(0, 22), (20, 20), (21, 21), (25, 40), (0, 100)]:
        expected = [
            p for p in view.requests if first <= p.index <= last and p.event_id is not None
        ][:MAX_DNA_REQUESTS]
        assert points.listed(first, last)[:MAX_DNA_REQUESTS] == expected
