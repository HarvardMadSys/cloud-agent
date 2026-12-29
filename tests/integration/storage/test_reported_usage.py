"""From what an agent reported in its turns to what the pages show of it."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.agent_jobs import claim_job, create_job
from tests.support.follow_ups import append_follow_up
from tests.support.owners import CONNECTION_ID, use_session_secret
from tests.support.usage import reported_tokens
from tests.unit.test_codex_usage import _completed, _run, _session, _spawn, _usage

from cloud_agent.api import admin_usage, owner_usage, usage
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import get_storage
from cloud_agent.domain.attempt_totals import sum_tokens, thread_stats
from cloud_agent.domain.execution import ReportedEvent

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

ADMIN = {"Authorization": "Bearer reported-usage-test"}
TURNS = sorted((Path(__file__).parents[2] / "fixtures" / "trajectory_events").glob("*.json"))


def _message(usage_id: str, *cached: int, uncached: int = 20, output: int = 10) -> ReportedEvent:
    """A model's answer as Claude Code reports it: ``cached`` input is beside the uncached."""
    names = ("cache_read_input_tokens", "cache_creation_input_tokens")
    counts = {"input_tokens": uncached, "output_tokens": output}
    counts |= zip(names, cached, strict=False)
    return ReportedEvent("message", {"text": "Working.", "usage_id": usage_id, "usage": counts})


async def _turn(
    store: Storage, job: dict[str, Any], events: Sequence[Any], *, ended: bool = True
) -> None:
    """Run the turn as a host does: it uploads the agent's ``events`` and ends the turn.

    The turn fails, because a turn without a sandbox cannot be followed by another if it succeeds.
    """
    claim = await claim_job(store, worker_id="w1", lease_ttl_seconds=600)
    assert claim is not None and claim["id"] == job["id"]
    fence = {name: claim[name] for name in ("attempt_id", "lease_generation")}
    now = datetime.now(UTC)
    await store.attempt_commands.append_events(
        **fence,
        events=[
            ReportedEvent(event.event_type, event.payload, seq, now + timedelta(seconds=seq))
            for seq, event in enumerate(events, start=1)
        ],
    )
    if ended:
        assert await store.attempt_commands.transition(
            job_id=job["id"], **fence, from_states=("running",), to_state="failed"
        )


async def _follow_up(pool, job: dict[str, Any]) -> dict[str, Any]:
    follow_up = await append_follow_up(
        pool, parent_job_id=job["id"], user_id=job["user_id"], prompt="and the docs"
    )
    assert follow_up is not None and "error" not in follow_up
    return follow_up


async def _pages(store: Storage, *, owner: str, job_id: str) -> tuple[dict[str, Any], ...]:
    """What the turn, its owner's Usage page and the administrators' Usage page answer."""
    app = FastAPI()
    for module in (admin_usage, owner_usage, usage):
        app.include_router(module.router)
    app.dependency_overrides[get_storage] = lambda: store
    app.dependency_overrides[require_agent_owner] = lambda: {"user_id": owner}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        read = [
            await client.get(path, headers=ADMIN)
            for path in (
                f"/v1/agent/jobs/{job_id}/usage",
                "/v1/agent/usage/tokens?range=7d",
                "/admin/agent/usage",
            )
        ]
    assert [response.status_code for response in read] == [200, 200, 200]
    return tuple(response.json() for response in read)


@pytest.fixture(autouse=True)
def _admin(monkeypatch) -> None:
    monkeypatch.setenv("ADMIN_TOKEN", "reported-usage-test")
    use_session_secret(monkeypatch)


async def test_claude_codes_calls_count_once_each_on_every_page(job_pool, job_store) -> None:
    """Every block of an answer repeats its usage, and a resumed session can repeat its ids."""
    first = await create_job(job_store, model_connection_id=CONNECTION_ID)
    call = {**_message("msg_1", 80, 0).payload, "name": "Edit", "id": "call-1"}
    second = _message("msg_2", 100, 20, uncached=5, output=9)
    await _turn(
        job_store,
        first,
        [_message("msg_1", 80, 0), ReportedEvent("tool_use", call), second],
    )
    follow_up = await _follow_up(job_pool, first)
    await _turn(job_store, follow_up, [_message("msg_2", 80, 0, output=1)])

    turn, mine, everyones = await _pages(job_store, owner="user-1", job_id=first["id"])

    assert turn["runtime"] == {
        "prompt_tokens": 100 + 125,
        "input_tokens": 25,
        "output_tokens": 19,
        "cache_read_tokens": 180,
        "cache_write_tokens": 20,
        # Claude Code does not report it.
        "reasoning_tokens": None,
    }
    assert mine["summary"]["run_count"] == 2
    assert mine["summary"]["totals"] == {
        "tokens_in": 100 + 125 + 100,
        "tokens_out": 20,
        "cache_read": 260,
        "cache_write": 20,
        "reasoning": None,
    }
    [model] = mine["by_model"]["groups"]
    assert model["usage"] == mine["summary"] == everyones["summary"]
    conversation = await job_store.trajectories.conversation(first["id"], user_id="user-1")
    stats = thread_stats(list(conversation.values()))
    assert (stats.turns, stats.prompt_tokens, stats.output_tokens) == (2, 325, 20)


async def test_codexs_calls_count_once_each_in_the_turn_they_ran_in(
    job_pool, job_store, tmp_path
) -> None:
    """As its driver reads two turns on one resident thread: a repeated report and a subagent."""
    process, session = _session(tmp_path)
    first_events = _run(
        process,
        session,
        "turn-a",
        _usage("thread-a", "turn-a", last=(1000, 800, 50, 20), total=(1000, 800, 50, 20)),
        _usage("thread-a", "turn-a", last=(1000, 800, 50, 20), total=(1000, 800, 50, 20)),
        _spawn("thread-a", "child-t"),
        _usage("child-t", "child-turn", last=(300, 0, 40, 10), total=(300, 0, 40, 10)),
        _completed("thread-a", "turn-a"),
    )
    second_events = _run(
        process,
        session,
        "turn-b",
        _usage("thread-a", "turn-b", last=(1500, 1400, 70, 30), total=(2500, 2200, 120, 50)),
        _completed("thread-a", "turn-b"),
    )
    first = await create_job(job_store, runtime="codex", model_connection_id=CONNECTION_ID)
    await _turn(job_store, first, first_events)
    await _turn(job_store, await _follow_up(job_pool, first), second_events)

    turn, mine, everyones = await _pages(job_store, owner="user-1", job_id=first["id"])

    # Codex counts cached input as input, and reasoning as output.
    assert turn["runtime"] == {
        "prompt_tokens": 1000 + 300,
        "input_tokens": 1000 + 300,
        "output_tokens": 50 + 40,
        "cache_read_tokens": 800,
        "cache_write_tokens": 0,
        "reasoning_tokens": 20 + 10,
    }
    assert mine["summary"]["totals"] == {
        "tokens_in": 1000 + 300 + 1500,
        "tokens_out": 50 + 40 + 70,
        "cache_read": 800 + 1400,
        "cache_write": 0,
        "reasoning": 20 + 10 + 30,
    }
    assert mine["summary"]["unknown_rows"]["reasoning"] == 0
    assert everyones["summary"] == mine["summary"]


async def test_a_call_without_its_cache_counts_leaves_the_input_unknown_on_every_page(
    job_store,
) -> None:
    job = await create_job(job_store)
    await _turn(job_store, job, [_message("msg_1"), _message("msg_2", 80, 0, output=9)])

    turn, *pages = await _pages(job_store, owner="user-1", job_id=job["id"])

    assert (turn["runtime"]["prompt_tokens"], turn["runtime"]["output_tokens"]) == (None, 19)
    for page in pages:
        totals = page["summary"]["totals"]
        assert (totals["tokens_in"], totals["tokens_out"]) == (None, 19)
        assert page["summary"]["unknown_rows"]["tokens_in"] == 1


async def test_a_running_turn_counts_what_it_reported_so_far(job_store) -> None:
    job = await create_job(job_store)
    await _turn(job_store, job, [_message("msg_1", 80, 0)], ended=False)

    turn, mine, everyones = await _pages(job_store, owner="user-1", job_id=job["id"])

    assert (turn["runtime"]["prompt_tokens"], turn["runtime"]["output_tokens"]) == (100, 10)
    assert mine["summary"]["totals"]["tokens_out"] == 10
    assert (mine["summary"]["run_count"], mine["summary"]["active_runs"]) == (1, 1)
    assert everyones["summary"] == mine["summary"]


async def test_another_owners_turns_are_not_in_mine(job_store) -> None:
    for output, owner in enumerate(("user-1", "user-2"), start=1):
        job = await create_job(job_store, user_id=owner)
        await _turn(job_store, job, [_message("msg_1", 80, 0, output=output)])

    _, mine, everyones = await _pages(job_store, owner="user-2", job_id=job["id"])

    assert (mine["summary"]["run_count"], mine["summary"]["totals"]["tokens_out"]) == (1, 2)
    owners = [group["key"] for group in everyones["by_user"]["groups"]]
    assert (owners, everyones["summary"]["totals"]["tokens_out"]) == (["user-2", "user-1"], 3)


@pytest.mark.parametrize("path", TURNS, ids=lambda path: path.stem)
async def test_the_tests_without_a_database_count_as_the_database_does(job_store, path) -> None:
    turn = json.loads(path.read_text())
    events = [ReportedEvent(event["event_type"], event["payload"]) for event in turn["events"]]
    job = await create_job(job_store, runtime=turn["runtime"])
    await _turn(job_store, job, events)
    counted = sum_tokens(await job_store.trajectories.turn(job["id"]))
    assert reported_tokens(turn["runtime"], events) == counted
