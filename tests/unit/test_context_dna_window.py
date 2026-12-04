"""DNA bands come from runs of each attempt's sorted rows, and answer as before.

A window's bands are built from one read. Each carried attempt's content rows
are put in sequence order once, with running token totals, so a request's
items, counts and folded tokens come from its run of each attempt instead of a
pass over every row the window read. The seeded conversation below is reduced
by the real profile reducer, its requests are located as the reads locate
them, and its rows are read as ``_REQUEST_EVENTS_SQL`` reads them; each window
must give the bands recorded before the rewrite
(``tests/fixtures/context_dna_bands.json``, written by :func:`record`), with
``MAX_DNA_ITEMS`` lowered to ``FOLD_AT`` so the fixture stays small and most
windows fold.
"""

from __future__ import annotations

import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cloud_agent.context import context_dna
from cloud_agent.context.context_dna import DnaBands, bands_for, prepare_rows
from cloud_agent.context.context_profile import ContextProfileAccumulator
from cloud_agent.context.context_request import locate_request
from cloud_agent.context.context_view import request_points
from cloud_agent.storage.repositories.context_queries import MAX_REQUEST_EVENTS

if TYPE_CHECKING:
    import pytest

    from cloud_agent.context.context_request import LocatedRequest

T0 = datetime(2026, 11, 2, tzinfo=UTC)
REPO_ROOT = Path(__file__).resolve().parents[2]
RECORDED = REPO_ROOT / "tests/fixtures/context_dna_bands.json"
#: Items a request lists in the recorded windows (``MAX_DNA_ITEMS`` there).
FOLD_AT = 12
#: What ``_CONTENT_EVENTS_SQL`` reads: these kinds, and these lifecycle phases.
_CONTENT_KINDS = {"message", "thinking", "tool_use", "tool_result", "user_message"}
_CONTENT_PHASES = {"compaction_summary", "compact_boundary", "context_injection"}


class _Attempt:
    """One attempt's stored events, its reduced profile and its content rows as read."""

    def __init__(self, rng: random.Random, attempt_id: int, job_id: str) -> None:
        self.rng = rng
        self.attempt_id = attempt_id
        self.job_id = job_id
        self.events: list[dict[str, Any]] = []
        self._codex_total = 0

    def event(self, kind: str, payload: dict[str, Any]) -> None:
        seq = len(self.events) + 1
        self.events.append(
            {
                "id": self.attempt_id * 1_000 + seq,
                "seq": seq,
                "event_type": kind,
                "created_at": T0 + timedelta(hours=self.attempt_id, seconds=seq),
                "payload": payload,
            }
        )

    def _text(self) -> dict[str, int]:
        return {"chars": self.rng.randint(10, 6_000)}

    def claude(self, prompt: int) -> None:
        """One response: reasoning and a tool call reported with its usage, then the result."""
        usage_id = f"msg_{self.attempt_id}_{len(self.events)}"
        usage = {
            "input_tokens": 5,
            "cache_read_input_tokens": prompt,
            "cache_creation_input_tokens": 100,
            "output_tokens": self.rng.randint(5, 900),
        }
        reported = {"usage": usage, "usage_id": usage_id}
        self.event("thinking", {**reported, **self._text()})
        self.event("tool_use", {**reported, "tool_id": usage_id, "tool_name": "Bash"})
        self.event("tool_result", {"tool_id": usage_id, **self._text()})

    def codex(self, prompt: int) -> None:
        """One Codex response: its content first, then the usage report that measured it."""
        self.event("thinking", self._text())
        self.event("message", self._text())
        self.event("tool_use", {"tool_name": "shell", **self._text()})
        self.event("tool_result", self._text())
        self._codex_total += prompt
        last = {"inputTokens": prompt, "cachedInputTokens": prompt - 50, "outputTokens": 70}
        usage = {"last": last, "total": {"inputTokens": self._codex_total}}
        notification = {"method": "thread/tokenUsage/updated", "params": {"tokenUsage": usage}}
        self.event("raw", {"notification": notification})

    def subagent(self) -> None:
        """A delegated agent's own answer: content, but never the conversation's."""
        self.event("message", {"parent_tool_use_id": "toolu_x", **self._text()})

    def compaction(self) -> None:
        self.event("lifecycle", {"phase": "compact_boundary", "compaction": {"trigger": "auto"}})
        self.event("lifecycle", {"phase": "compaction_summary", "text_chars": 1_500})

    def stored(self) -> dict[str, Any]:
        accumulator = ContextProfileAccumulator(attempt_id=self.attempt_id, job_id=self.job_id)
        accumulator.extend(self.events)
        profile = json.loads(json.dumps(accumulator.finish(), default=str))
        return {"attempt_id": self.attempt_id, "job_id": self.job_id, "profile": profile}

    def rows(self) -> list[dict[str, Any]]:
        """The attempt's content rows, in the columns ``_REQUEST_EVENTS_SQL`` reads."""
        rows = []
        for event in self.events:
            payload, kind = event["payload"], event["event_type"]
            phase = payload.get("phase")
            if kind not in _CONTENT_KINDS and not (
                kind == "lifecycle" and phase in _CONTENT_PHASES
            ):
                continue
            chars = int(payload.get("chars") or payload.get("text_chars") or 0)
            rows.append(
                {
                    "id": event["id"],
                    "attempt_id": self.attempt_id,
                    "seq": event["seq"],
                    "event_type": kind,
                    "phase": phase,
                    "usage_id": payload.get("usage_id"),
                    "subagent": bool(payload.get("parent_tool_use_id")),
                    "name": payload.get("tool_name"),
                    "chars": chars,
                    "cjk": chars // 9,
                    "ascii": chars - chars // 9,
                }
            )
        return rows


def _job(turn_no: int, **extra: Any) -> dict[str, Any]:
    return {
        "job_id": f"j{turn_no}",
        "turn_no": turn_no,
        "created_at": T0 + timedelta(hours=turn_no),
        "runtime": "claude-code",
        "model": "m",
        "state": "succeeded",
        "copied": False,
        "prompt_chars": 300 + turn_no,
        "prompt_tokens": 80 + turn_no,
        **extra,
    }


def _conversation() -> tuple[list[dict[str, Any]], list[_Attempt]]:
    """Five turns, 165 requests: see each window in ``WINDOWS`` for what it holds.

    Turn 1 starts with a request that carries only its prompt. Turn 2 is
    tried twice: the first attempt is superseded, the kept one compacts and
    has a delegated agent's answer. Turn 3 is a Fork's copy. Turn 4 runs on
    Codex, whose reports follow the answers they measure. Turn 5 is long
    enough that its requests carry more than ``MAX_DNA_ITEMS`` items.
    """
    rng = random.Random(20261204)
    jobs = [_job(1), _job(2), _job(3, copied=True), _job(4, runtime="codex"), _job(5)]
    first = _Attempt(rng, 1, "j1")
    for size in range(10_000, 15_000, 1_000):
        first.claude(size)
    superseded = _Attempt(rng, 2, "j2")
    superseded.claude(20_000)
    superseded.claude(21_000)
    kept = _Attempt(rng, 3, "j2")
    kept.claude(22_000)
    kept.subagent()
    kept.claude(23_000)
    kept.compaction()
    kept.claude(4_000)
    kept.claude(5_000)
    copied = _Attempt(rng, 4, "j3")
    copied.claude(6_000)
    codex = _Attempt(rng, 5, "j4")
    for size in (7_000, 8_000, 9_000):
        codex.codex(size)
    long = _Attempt(rng, 6, "j5")
    for size in range(10_000, 10_000 + 150 * 500, 500):
        long.claude(size)
    return jobs, [first, superseded, kept, copied, codex, long]


#: Each window, ``(first, last)`` in view indexes, with what it holds.
WINDOWS: dict[str, tuple[int, int]] = {
    # The first request carries its prompt alone; its reasoning is its own output.
    "prompt only": (0, 0),
    "tool calls": (1, 4),
    # The superseded attempt, then the kept one across its compaction.
    "carried attempts": (5, 10),
    # Through the Fork's copy into Codex, whose answers before each report are its own.
    "reports after answers": (10, 14),
    # The last requests, each carrying more than MAX_DNA_ITEMS items.
    "folded": (153, 164),
    "out of range": (500, 510),
}
#: The ``folded`` window read again, stopped early as a capped read stops.
CAPPED_READ = 120


#: One window: its located requests, its read's rows and prompts, and whether
#: the read stopped at its bound.
_Case = tuple[list["LocatedRequest"], list[dict[str, Any]], list[dict[str, Any]], bool]


def _cases() -> dict[str, _Case]:
    """Each window as ``dna_bands`` reads it: located, then the carried rows newest first."""
    jobs, attempts = _conversation()
    stored = [attempt.stored() for attempt in attempts]
    points = request_points(jobs=jobs, attempts=stored)
    content = [row for attempt in attempts for row in attempt.rows()]
    content.sort(key=lambda row: -row["id"])
    cases: dict[str, _Case] = {}
    for name, (first, last, limit) in {
        **{name: (first, last, MAX_REQUEST_EVENTS) for name, (first, last) in WINDOWS.items()},
        "capped": (*WINDOWS["folded"], CAPPED_READ),
    }.items():
        located = [
            locate_request(point=point, jobs=jobs, attempts=stored)
            for point in points.listed(first, last)[: context_dna.MAX_DNA_REQUESTS]
        ]
        if not located:
            cases[name] = (located, [], [], False)
            continue
        carried = {key for item in located for key in item.carried_attempts}
        end = located[-1].point
        rows = [
            row
            for row in content
            if row["attempt_id"] in carried
            and (row["attempt_id"] != end.attempt_id or row["seq"] < end.seq)
        ][:limit]
        turns = {job for item in located for job in item.carried_jobs}
        prompts = [
            {
                "job_id": job["job_id"],
                "turn_no": job["turn_no"],
                "ascii": 40 * job["turn_no"],
                "cjk": 3,
            }
            for job in jobs
            if job["job_id"] in turns
        ]
        cases[name] = (located, rows, prompts, len(rows) >= limit)
    return cases


def _recorded_way(case: _Case) -> DnaBands:
    """The bands as ``dna_bands`` built them when they were recorded."""
    located, events, prompts, capped = case
    if not located:
        return DnaBands(requests=[])
    rows = prepare_rows(events)
    return DnaBands(
        requests=[bands_for(item, prompts=prompts, rows=rows) for item in located],
        events_capped=capped,
    )


def _lines(bands: DnaBands) -> str:
    """A window's bands as JSON, a line per request."""
    fields = json.loads(bands.model_dump_json())
    requests = ",\n".join(f"   {json.dumps(r)}" for r in fields.pop("requests"))
    rest = "".join(f", {json.dumps(key)}: {json.dumps(value)}" for key, value in fields.items())
    return f'{{"requests": [\n{requests}\n  ]{rest}}}' if requests else f'{{"requests": []{rest}}}'


def record() -> None:
    """Write each window's bands to the fixture, a line per request.

    ``uv run python -c "from tests.unit.test_context_dna_window import record; record()"``
    """
    limit, context_dna.MAX_DNA_ITEMS = context_dna.MAX_DNA_ITEMS, FOLD_AT
    try:
        lines = [
            f" {json.dumps(name)}: {_lines(_recorded_way(case))}" for name, case in _cases().items()
        ]
    finally:
        context_dna.MAX_DNA_ITEMS = limit
    RECORDED.write_text("{\n" + ",\n".join(lines) + "\n}\n")


def _bands(case: _Case) -> DnaBands:
    """The bands as the read now builds them."""
    located, events, prompts, capped = case
    if not located:
        return DnaBands(requests=[])
    return context_dna.window_bands(located, prompts=prompts, events=events, events_capped=capped)


def test_each_window_gives_the_bands_recorded_before_runs(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(context_dna, "MAX_DNA_ITEMS", FOLD_AT)
    recorded = json.loads(RECORDED.read_text())
    for name, case in _cases().items():
        assert json.loads(_bands(case).model_dump_json()) == recorded[name], (
            f"window {name!r} no longer matches {RECORDED.relative_to(REPO_ROOT)}. If the change "
            "is intended, run record() and say in the pull request what moved."
        )


def test_the_windows_keep_the_cases_runs_could_get_wrong():
    bands = {name: _bands(case) for name, case in _cases().items()}
    [alone] = bands["prompt only"].requests
    assert [key for key, _, _ in alone.items] == ["pj1"]
    # A Claude request's own reasoning is left out, the one before it kept.
    second = bands["tool calls"].requests[0]
    assert [key for key, _, _ in second.items] == ["pj1", "e1001", "e1002", "e1003"]
    # The superseded attempt's rows are carried by its own later request only;
    # after the kept attempt's compaction, only the summary and what followed.
    carried = [[key for key, _, _ in r.items] for r in bands["carried attempts"].requests]
    assert {"e2001", "e2002", "e2003"} <= set(carried[1])
    assert not [key for keys in carried[2:] for key in keys if key.startswith("e2")]
    assert carried[-1] == ["e3009", "e3010", "e3011", "e3012"]
    # The delegated agent's answer is no request's.
    assert "e3004" not in {key for keys in carried for key in keys}
    # Codex: the answer before a report is that request's own; its tool result is not.
    codex = bands["reports after answers"].requests[-1]
    keys = [key for key, _, _ in codex.items]
    assert "e5014" in keys and not {"e5011", "e5012", "e5013"} & set(keys)
    folded = bands["folded"].requests
    assert len(folded) == 12
    assert all(len(r.items) == context_dna.MAX_DNA_ITEMS and r.folded_items for r in folded)
    assert bands["capped"].events_capped and bands["capped"] != bands["folded"]
    assert bands["out of range"] == DnaBands(requests=[])


def test_a_window_asks_row_reason_only_about_rows_that_may_be_a_requests_own(
    monkeypatch: pytest.MonkeyPatch,
):
    """A regression to a pass over every read row per request fails here, at any scale."""
    asked: list[int] = []
    reason = context_dna.row_reason

    def counted(row, key, scope):
        asked.append(int(row["id"]))
        return reason(row, key, scope)

    monkeypatch.setattr(context_dna, "row_reason", counted)
    case = _cases()["folded"]
    bands = _bands(case)

    # At most the reasoning row each Claude request's usage id is reported on
    # (the window's last one's is not read), never every row read.
    assert len(case[1]) > 300 and 0 < len(asked) <= len(bands.requests)
