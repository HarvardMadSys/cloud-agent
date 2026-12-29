"""The numbers by which a Fork finds a turn in the CLI's own history.

Kilo keeps no prompt of a first run that ended before it started. Such a turn took a number
all the same, so every later one was one ahead of the history.
"""

from __future__ import annotations

import pytest
from tests.integration.storage.test_unadmitted_turn_sandbox import (
    HOST,
    IDLE_TIMEOUT_S,
    _claim,
    _fence,
    _finish,
    _first_turn,
)
from tests.support.follow_ups import append_follow_up
from tests.support.session_forks import refused_fork

from cloud_agent_shared.interrupted_runs import RUN_INTERRUPTED
from cloud_agent_shared.shared_protocol import FORK_HELPER, SHARED_SANDBOX_HELPER_PINS

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_SANDBOX = (
    "sandbox_id",
    "container_name",
    "runtime_id",
    "runtime_version",
    "sandbox_image_digest",
    "execution_profile",
)


async def _settle(store, job, claim, sandbox, *, lost):
    """Run one turn to its end; a lost one is settled as failed. Its row, read again."""
    turn = {
        **_fence(job, claim, sandbox),
        "residency_generation": sandbox["residency_generation"],
        "job_id": job["id"],
    }
    assert await store.sandbox.admit_thread_sandbox_turn(**turn)
    # Twice, as a runner does that lost the first answer.
    for _ in range(2):
        assert await store.sandbox.settle_thread_sandbox(
            **turn,
            context_status="live",
            native_session_id="native-1",
            idle_timeout_seconds=IDLE_TIMEOUT_S,
            base_sha=job["base_sha"],
            **({"prompt_lost": True} if lost else {}),
        )
    await _finish(store, job, claim, "failed" if lost else "succeeded")
    return job


async def _chat(pool, store, lost):
    """A chat with one turn for each of ``lost``, which says whether its prompt was lost."""
    job, claim, sandbox = await _first_turn(store)
    jobs = [await _settle(store, job, claim, sandbox, lost=lost[0])]
    for is_lost in lost[1:]:
        queued = await append_follow_up(
            pool, parent_job_id=jobs[-1]["id"], user_id=job["user_id"], prompt="next"
        )
        claim = await _claim(store)
        assert claim is not None and claim["id"] == queued["id"]
        reserved = await store.sandbox.reserve_thread_sandbox(
            thread_id=job["thread_id"],
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            host=HOST,
            **{column: sandbox[column] for column in _SANDBOX},
        )
        assert reserved is not None
        jobs.append(await _settle(store, queued, claim, reserved, lost=is_lost))
    return jobs


async def _numbers(pool, job):
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT native_turn_no FROM agent_jobs WHERE thread_id = $1 ORDER BY turn_no",
            job["thread_id"],
        )
    return [row["native_turn_no"] for row in rows]


@pytest.mark.parametrize(
    ("lost", "numbers"),
    [
        ([True, False, False], [None, 1, 2]),
        ([False, True, False], [1, None, 2]),
        ([False, False, True], [1, 2, None]),
    ],
)
async def test_a_turn_whose_prompt_the_cli_lost_takes_no_number(job_pool, job_store, lost, numbers):
    jobs = await _chat(job_pool, job_store, lost)
    assert await _numbers(job_pool, jobs[0]) == numbers


async def test_a_chat_is_forked_at_the_turn_before_a_lost_one(job_pool, job_store):
    """The last settled turn has no number, which says nothing about the ones before it."""
    first, last = await _chat(job_pool, job_store, [False, True])
    assert await refused_fork(job_store, last, "at-the-lost-turn") == "anchor_not_settled"
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET fork_helper_version = $1",
            SHARED_SANDBOX_HELPER_PINS[FORK_HELPER],
        )
    operation = await job_store.session_fork.prepare_session_fork(
        source_job_id=first["id"], user_id=first["user_id"], idempotency_key="before-the-lost-turn"
    )
    assert operation is not None and operation["source_native_turn_no"] == 1
    assert operation["latest_native_turn_no"] == 1


async def test_a_fork_names_the_highest_number_of_its_chat(job_pool, job_store):
    """The host compares it with the CLI's own history."""
    first, *_later = await _chat(job_pool, job_store, [False, True, False])
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET fork_helper_version = $1",
            SHARED_SANDBOX_HELPER_PINS[FORK_HELPER],
        )
    operation = await job_store.session_fork.prepare_session_fork(
        source_job_id=first["id"], user_id=first["user_id"], idempotency_key="at-the-first-turn"
    )
    assert operation is not None
    assert (operation["source_native_turn_no"], operation["latest_native_turn_no"]) == (1, 2)


@pytest.mark.parametrize(
    ("prompts", "alike"),
    [
        (["go on\u00a0", "go on\v", "\u2028go on\f", "go  on"], 3),
        (["/init\nx  y", "/init   x  y\u00a0", "/init x  y", "/initx  y"], 3),
        (["/init\n", "/init", "please\n/init", "/init x"], 3),
        (["/x", "x", "/", "y"], 1),
    ],
    ids=["space at the end", "space in a command", "no arguments", "shorter ones"],
)
async def test_a_fork_compares_prompts_as_its_helper_does(job_pool, job_store, prompts, alike):
    jobs = await _chat(job_pool, job_store, [False] * len(prompts))
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET fork_helper_version = $1",
            SHARED_SANDBOX_HELPER_PINS[FORK_HELPER],
        )
        for job, prompt in zip(jobs, prompts, strict=True):
            await conn.execute(
                "UPDATE agent_jobs SET task_prompt = $2 WHERE id = $1", job["id"], prompt
            )
    operation = await job_store.session_fork.prepare_session_fork(
        source_job_id=jobs[0]["id"], user_id=jobs[0]["user_id"], idempotency_key="alike"
    )
    assert operation is not None
    assert (operation["prompt_nth"], operation["prompt_of"]) == (1, alike)


async def test_a_fork_counts_the_turns_whose_prompts_end_alike(job_pool, job_store):
    """A prompt in the agent's history may have more before it, never after it."""
    jobs = await _chat(job_pool, job_store, [False, False, True, False, False])
    prompts = ["go on", "/plan go  on", "go on", "go on \n", "please go on"]
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET fork_helper_version = $1",
            SHARED_SANDBOX_HELPER_PINS[FORK_HELPER],
        )
        for job, prompt in zip(jobs, prompts, strict=True):
            await conn.execute(
                "UPDATE agent_jobs SET task_prompt = $2 WHERE id = $1", job["id"], prompt
            )
        for job in (jobs[0], jobs[1], jobs[4]):
            await conn.execute(
                "UPDATE agent_jobs SET detail = $2 WHERE id = $1", job["id"], RUN_INTERRUPTED
            )
    operation = await job_store.session_fork.prepare_session_fork(
        source_job_id=jobs[3]["id"], user_id=jobs[3]["user_id"], idempotency_key="alike"
    )
    # The third prompt never reached the history, and the second is another text.
    assert operation is not None
    assert (operation["prompt_nth"], operation["prompt_of"]) == (2, 3)
    assert (operation["prompt_interrupted_to"], operation["prompt_interrupted_after"]) == (1, 1)
