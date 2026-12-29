"""One conversation's figures on every page, for agents that report usage by step.

Chats of OpenCode and Kilo hold a step as a ``usage`` event, or as the server's raw line when
they are from before the host counted them. Neither form may be missing on a page or count twice.
"""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

import pytest
from tests.support.attempt_ledger import read_events
from tests.support.conversations import (
    BASE,
    OWNER,
    claude,
    events,
    ranking,
    thread,
    view_of,
)

from cloud_agent.domain.attempt_totals import sum_tokens
from cloud_agent.ports.admin_queries import UsageSelection
from cloud_agent_shared.step_usage import step_usage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]
WINDOW = {"since": BASE - timedelta(days=1), "until": BASE + timedelta(days=1)}


def _part(part_id: str, uncached: int, read: int, output: int, reasoning: int) -> dict[str, Any]:
    tokens = {"input": uncached, "output": output, "reasoning": reasoning}
    return {
        "id": part_id,
        "type": "step-finish",
        "tokens": {**tokens, "cache": {"read": read, "write": 0}},
    }


#: Input 10,000, 10,100 and 9,000; output, reasoning included, 700, 300 and 900.
PARTS = [
    _part("p1", 10_000, 0, 500, 200),
    _part("p2", 1_100, 9_000, 200, 100),
    _part("p3", 8_000, 1_000, 800, 100),
]
CHILD = {**(step_usage(_part("c1", 2_900, 100, 50, 10)) or {}), "parent_tool_use_id": "call-1"}


def _raw(part: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    event = {"type": "message.part.updated", "properties": {"part": part}}
    line = json.dumps({"bridge": "event", "event": event}, separators=(",", ":"))
    return "raw", {"text": line}


async def _figures(store, job: str) -> dict[str, Any]:
    await read_events(store)
    run = await store.trajectories.own_turn(job, user_id=OWNER)
    admin_run = await store.trajectories.turn(job)
    mine = await store.admin_usage.sums(
        UsageSelection(user_id=OWNER, **WINDOW), by=("bucket", "model")
    )
    everyone = await store.admin_usage.sums(UsageSelection(**WINDOW), by=("user_id",))
    view = await view_of(store, job)
    return {
        **{
            name: (tokens.prompt_tokens, tokens.output_tokens)
            for name, tokens in (
                ("run", sum_tokens(run.attempts)),
                ("admin run", sum_tokens(admin_run)),
            )
        },
        **{
            name: (usage.total.totals.tokens_in, usage.total.totals.tokens_out)
            for name, usage in (("owner", mine), ("admin", everyone))
        },
        "requests": [(point.prompt_tokens, point.output_tokens) for point in view.requests],
    }


@pytest.mark.parametrize("runtime", ["opencode", "kilo"])
@pytest.mark.parametrize("form", ["counted", "stored before"])
async def test_each_request_counts_once_on_every_page(ledger_db, ledger_store, runtime, form):
    [job] = await thread(ledger_db, ledger_store, "athr_step")
    await ledger_db.execute("UPDATE agent_jobs SET runtime = $1", runtime)
    rows = [_raw(part) for part in PARTS]
    if form == "counted":
        rows = [("usage", step_usage(part) or {}) for part in PARTS]
    # A server may send a part's end again.
    await events(ledger_db, job, [*rows, rows[-1]])

    total = (29_100, 1_900)
    assert await _figures(ledger_store, job) == {
        **dict.fromkeys(("run", "admin run", "owner", "admin"), total),
        "requests": [(10_000, 700), (10_100, 300), (9_000, 900)],
    }


async def test_a_subagents_requests_are_in_the_totals_and_not_the_conversations_own(
    ledger_db, ledger_store
):
    [job] = await thread(ledger_db, ledger_store, "athr_step")
    await ledger_db.execute("UPDATE agent_jobs SET runtime = 'opencode'")
    await events(ledger_db, job, [("usage", step_usage(PARTS[0]) or {}), ("usage", CHILD)])

    figures = await _figures(ledger_store, job)
    assert figures["owner"] == figures["run"] == (13_000, 760)
    assert figures["requests"] == [(10_000, 700)]
    [ranked] = (await ranking(ledger_store)).conversations
    assert (ranked.main_requests, ranked.subagent_requests) == (1, 1)


async def test_another_agents_raw_record_is_no_usage(ledger_db, ledger_store):
    [job] = await thread(ledger_db, ledger_store, "athr_step")
    await ledger_db.execute("UPDATE agent_jobs SET runtime = 'claude-code'")
    await events(ledger_db, job, [claude("m1", 100), _raw(PARTS[0])])

    # The input and the cached part of ``m1`` alone.
    assert (await _figures(ledger_store, job))["run"] == (110, 5)
