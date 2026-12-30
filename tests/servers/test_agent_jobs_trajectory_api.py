"""What owners read of their turns: a conversation's statistics, and the spans of an attempt."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

# Imported pytest fixtures are intentionally named by test parameters.
# ruff: noqa: F811
import pytest
from tests.support.fake_storage import _OTHER, FakeStorage
from tests.support.jobs import (  # noqa: F401 - shared pytest fixtures
    _api_key_secret,
    _create_job,
    client,
    store,
)
from tests.support.trajectories import NOON, totals, trajectory_of

from cloud_agent_shared.trajectory.spans import Span

if TYPE_CHECKING:
    from httpx import AsyncClient

pytestmark = pytest.mark.asyncio


async def test_a_conversations_statistics_are_its_tokens_and_how_fast_they_were_written(
    client: AsyncClient, store: FakeStorage
):
    job_id = await _create_job(client)
    ran = totals(
        prompt_tokens=100,
        input_tokens=20,
        output_tokens=30,
        cache_read_tokens=80,
        cache_write_tokens=0,
        recorded_ms=2_000,
        tools_ms=500,
        tool_calls=1,
    )
    store.attempt_trajectories[job_id] = [trajectory_of(totals=ran), trajectory_of(id=101, no=2)]

    response = await client.get(f"/v1/agent/jobs/{job_id}/thread/stats")

    assert response.status_code == 200, response.text
    assert response.json() == {
        "turns": 1,
        "prompt_tokens": 100,
        "input_tokens": 20,
        "uncached_input_tokens": 20,
        "output_tokens": 30,
        "cache_read_tokens": 80,
        "cache_write_tokens": 0,
        "reasoning_tokens": None,
        "cache_hit_ratio": 0.8,
        "output_tokens_per_second": 20,
    }


async def test_an_attempts_spans_have_what_was_measured_and_leave_out_what_was_not(
    client: AsyncClient, store: FakeStorage
):
    """A retry's measurements are never shown for the attempt before it."""
    job_id = await _create_job(client)
    measured = Span(
        no=1,
        kind="tool",
        name="Bash",
        state="done",
        started_at=NOON,
        duration_ms=9_523,
        clock="exact",
        facts={"call_id": "toolu_long", "cpu_usec": 15_000, "io_read_bytes": 0},
        opened=1,
        ended=2,
    )
    process = Span(
        no=2,
        kind="process",
        name="tiny",
        parent=1,
        started_at=None,
        clock="exact",
        facts={"pid": 42, "executable": "/bin/tiny"},
        opened=3,
    )
    text = Span(no=3, kind="text", opened=4)
    retried = Span(no=1, kind="tool", facts={"cpu_usec": 7}, opened=1)
    store.attempt_trajectories[job_id] = [
        trajectory_of(
            measured,
            process,
            text,
            totals=totals(tool_calls=1, tools_ms=9_523, tools_exact=True),
        ),
        trajectory_of(retried, id=101, no=2),
    ]

    response = await client.get(
        f"/v1/agent/jobs/{job_id}/attempts/100/trajectory?kind=tool&kind=process"
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "attempt_id": 100,
        "attempt_no": 1,
        "status": "finished",
        "continuity_mode": None,
        "context_status": "new",
        "started_at": NOON.isoformat(),
        "duration_ms": 1_000,
        "whole": True,
        "tool_time_ms": 9_523,
        "tool_timing_exact": True,
        "spans": [
            {
                "no": 1,
                "kind": "tool",
                "name": "Bash",
                "parent": 0,
                "agent": None,
                "state": "done",
                "started_at": "2026-12-29T12:00:00Z",
                "duration_ms": 9_523,
                "clock": "exact",
                "facts": {"call_id": "toolu_long", "cpu_usec": 15_000, "io_read_bytes": 0},
            },
            {
                "no": 2,
                "kind": "process",
                "name": "tiny",
                "parent": 1,
                "agent": None,
                "state": "open",
                "started_at": None,
                "duration_ms": None,
                "clock": "exact",
                "facts": {"pid": 42, "executable": "/bin/tiny"},
            },
        ],
        "spans_cut": False,
    }


async def test_an_attempts_spans_are_fenced_to_the_owned_job(
    client: AsyncClient, store: FakeStorage
):
    job_id = await _create_job(client)
    another = await _create_job(client)
    store.attempt_trajectories[another] = [trajectory_of(id=999)]

    async def status(of: str) -> int:
        path = f"/v1/agent/jobs/{of}/attempts/999/trajectory?kind=tool"
        return (await client.get(path)).status_code

    assert await status(another) == 200
    assert await status(job_id) == 404
    store.jobs[another]["user_id"] = _OTHER
    assert await status(another) == 404


@pytest.mark.parametrize(
    "asked",
    ["100/trajectory", "100/trajectory?kind=prompt", f"{2**63}/trajectory?kind=tool"],
    ids=["no kind", "unknown kind", "no such number"],
)
async def test_spans_of_no_known_kind_or_attempt_are_not_read(
    client: AsyncClient, store: FakeStorage, monkeypatch: pytest.MonkeyPatch, asked: str
):
    job_id = await _create_job(client)
    read = AsyncMock()
    monkeypatch.setattr(store, "attempt", read)

    response = await client.get(f"/v1/agent/jobs/{job_id}/attempts/{asked}")

    assert response.status_code == 422
    read.assert_not_awaited()
