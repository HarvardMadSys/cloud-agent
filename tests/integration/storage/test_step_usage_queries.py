"""One conversation's figures on every page, for agents that report usage by step.

Chats of OpenCode and Kilo hold a step as a ``usage`` event, or as the server's raw line when
they are from before the host counted them. Neither form may be missing on a page or count twice.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from tests.support.context_queries import BASE, OWNER, claude, events, thread

from cloud_agent.context.context_view import assemble_thread_context
from cloud_agent.domain.thread_stats import reduce_attempts
from cloud_agent.usage.turn_report import summarize_job_rollups
from cloud_agent.usage.usage_batches import owner_usage, window_usage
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


async def _figures(store, job: str, runtime: str) -> dict[str, Any]:
    reads = await store.ledger.job_usage_reads(job_id=job, user_id=OWNER)
    run = summarize_job_rollups(rollups=reads["rollups"], runtime=runtime).runtime
    inputs = await store.admin_runs.usage_inputs(job)
    admin_run = summarize_job_rollups(
        rollups=reduce_attempts(inputs["events"]), runtime=runtime
    ).runtime
    mine = await owner_usage(store.admin_usage, user_id=OWNER, size="day", **WINDOW)
    everyone = await window_usage(store.admin_usage, **WINDOW)
    read = await store.context_queries.thread_context(job_id=job, user_id=OWNER)
    view = assemble_thread_context(
        thread_id=read["thread_id"],
        generated_at=datetime.now(UTC),
        jobs=read["jobs"],
        attempts=read["attempts"],
    )
    return {
        **{
            name: (figures.normalized_input_tokens, figures.output_tokens)
            for name, figures in (("run", run), ("admin run", admin_run))
        },
        **{
            name: (usage.summary.totals.tokens_in, usage.summary.totals.tokens_out)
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
    assert await _figures(ledger_store, job, runtime) == {
        **dict.fromkeys(("run", "admin run", "owner", "admin"), total),
        "requests": [(10_000, 700), (10_100, 300), (9_000, 900)],
    }


async def test_a_subagents_requests_are_in_the_totals_and_not_the_conversations_own(
    ledger_db, ledger_store
):
    [job] = await thread(ledger_db, ledger_store, "athr_step")
    await ledger_db.execute("UPDATE agent_jobs SET runtime = 'opencode'")
    await events(ledger_db, job, [("usage", step_usage(PARTS[0]) or {}), ("usage", CHILD)])

    figures = await _figures(ledger_store, job, "opencode")
    assert figures["owner"] == figures["run"] == (13_000, 760)
    assert figures["requests"] == [(10_000, 700)]
    page = await _insights(ledger_store)
    assert (page["main_requests"], page["subagent_requests"]) == (1, 1)


async def test_another_agents_raw_record_is_no_usage(ledger_db, ledger_store):
    [job] = await thread(ledger_db, ledger_store, "athr_step")
    await ledger_db.execute("UPDATE agent_jobs SET runtime = 'claude-code'")
    await events(ledger_db, job, [claude("m1", 100), _raw(PARTS[0])])

    reads = await ledger_store.ledger.job_usage_reads(job_id=job, user_id=OWNER)
    run = summarize_job_rollups(rollups=reads["rollups"], runtime="claude-code").runtime
    assert run.normalized_input_tokens < 10_000


async def _insights(store) -> dict[str, Any]:
    page = await store.context_queries.insights_page(
        user_id=OWNER,
        **WINDOW,
        sort="recent",
        cursor=None,
        limit=25,
        pending_cap=100,
        refresh_attempts=0,
        refresh_events=0,
    )
    [row] = page["page"]
    return row


async def test_the_insights_window_is_the_newest_requests(ledger_db, ledger_store):
    jobs = await thread(ledger_db, ledger_store, "athr_window", turns=2)
    for job, model, window, size in (
        (jobs[0], "large", 1_000_000, 20_000),
        (jobs[1], "small", 32_000, 30_000),
    ):
        await events(
            ledger_db,
            job,
            [
                ("lifecycle", {"phase": "init", "model": model}),
                claude(f"m-{model}", size),
                ("lifecycle", {"phase": "result", "context_windows": {model: window}}),
            ],
        )
    for job in jobs:
        await ledger_store.context_queries.thread_context(job_id=job, user_id=OWNER)

    assert (await _insights(ledger_store))["context_window"] == 32_000


@pytest.mark.parametrize(("model", "window"), [("m", 200_000), ("other", None)])
async def test_a_running_turn_keeps_the_window_its_model_last_reported(
    ledger_db, ledger_store, model, window
):
    jobs = await thread(ledger_db, ledger_store, "athr_window", turns=2)
    await events(
        ledger_db,
        jobs[0],
        [
            claude("m-1", 20_000),
            ("lifecycle", {"phase": "result", "context_windows": {"m": 200_000}}),
        ],
    )
    await events(ledger_db, jobs[1], [claude("m-2", 30_000)])
    for job, ran in zip(jobs, ("m", model), strict=True):
        await ledger_db.execute("UPDATE agent_jobs SET model = $2 WHERE id = $1", job, ran)
        await ledger_store.context_queries.thread_context(job_id=job, user_id=OWNER)

    page = await _insights(ledger_store)
    assert (page["latest_prompt_tokens"], page["context_window"]) == (30_010, window)
