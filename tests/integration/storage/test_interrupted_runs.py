"""A turn whose agent was cut short keeps its chat, once an earlier turn left it a session.

Its prompt is never sent again: the turn counts as settled whatever happens to its runner next.
"""

from __future__ import annotations

from typing import Any

import pytest
from tests.integration.storage.test_lost_prompt_numbers import _SANDBOX, _numbers, _settle
from tests.integration.storage.test_unadmitted_turn_sandbox import (
    HOST,
    IDLE_TIMEOUT_S,
    _claim,
    _fence,
    _finish,
    _first_turn,
)
from tests.support import sandbox_restores as restores
from tests.support.agent_jobs import expire_attempt
from tests.support.follow_ups import append_follow_up
from tests.support.session_forks import fork_of, materialized

from cloud_agent.application.turns.session_fork import _numbers_to_count
from cloud_agent.domain.session_fork import ForkRefused
from cloud_agent_shared.interrupted_runs import (
    MAX_INTERRUPTED_IN_A_ROW,
    MESSAGE_NOT_SENT_GUIDANCE,
    RUN_INTERRUPTED,
    RUN_INTERRUPTED_GUIDANCE,
)
from cloud_agent_shared.shared_protocol import FORK_HELPER, SHARED_SANDBOX_HELPER_PINS

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _next_turn(pool: Any, store: Any, parent: Any, sandbox: Any) -> tuple[Any, Any, Any]:
    """The chat's next message, claimed and admitted: its turn, claim and sandbox."""
    queued = await append_follow_up(
        pool, parent_job_id=parent["id"], user_id=parent["user_id"], prompt="next"
    )
    claim = await _claim(store)
    assert claim is not None and claim["id"] == queued["id"]
    reserved = await store.sandbox.reserve_thread_sandbox(
        thread_id=parent["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host=HOST,
        **{column: sandbox[column] for column in _SANDBOX},
    )
    assert reserved is not None
    return queued, claim, reserved


async def _admit(store: Any, job: Any, claim: Any, sandbox: Any) -> None:
    assert await store.sandbox.admit_thread_sandbox_turn(
        **_fence(job, claim, sandbox),
        residency_generation=sandbox["residency_generation"],
        job_id=job["id"],
    )


async def _running_second_turn(pool: Any, store: Any) -> tuple[Any, Any, Any, Any]:
    first, claim, sandbox = await _first_turn(store)
    await _settle(store, first, claim, sandbox, lost=False)
    job, claim, sandbox = await _next_turn(pool, store, first, sandbox)
    await _admit(store, job, claim, sandbox)
    return first, job, claim, sandbox


async def _detail(pool: Any, job: Any) -> str | None:
    async with pool.acquire() as conn:
        return await conn.fetchval("SELECT detail FROM agent_jobs WHERE id = $1", job["id"])


async def _fork_helper(pool: Any) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET fork_helper_version = $1",
            SHARED_SANDBOX_HELPER_PINS[FORK_HELPER],
        )


async def _fork(pool: Any, store: Any, job: Any) -> Any:
    await _fork_helper(pool)
    return await store.session_fork.prepare_session_fork(
        source_job_id=job["id"], user_id=job["user_id"], idempotency_key=f"at-{job['id']}"
    )


async def _interrupt(
    store: Any, job: Any, claim: Any, sandbox: Any, session: str | None = None
) -> Any:
    return await store.sandbox.abandon_thread_sandbox(
        **_fence(job, claim, sandbox),
        native_session_id=session,
        lost=True,
        interrupted=True,
        detail=RUN_INTERRUPTED_GUIDANCE,
        idle_timeout_seconds=IDLE_TIMEOUT_S,
    )


async def test_an_interrupted_turn_leaves_the_chat_to_go_on(job_pool, job_store):
    first, job, claim, sandbox = await _running_second_turn(job_pool, job_store)

    # Twice, as a runner does that lost the first answer.
    for _ in range(2):
        left = await _interrupt(job_store, job, claim, sandbox)
        assert (left["context_status"], left["native_session_id"]) == ("restored", "native-1")
        assert left["state"] == "running"
    await _finish(job_store, job, claim, "failed")

    assert await _numbers(job_pool, first) == [1, 2]
    after, claim, sandbox = await _next_turn(job_pool, job_store, job, sandbox)
    assert sandbox["native_session_id"] == "native-1"
    await _settle(job_store, after, claim, sandbox, lost=False)
    assert await _numbers(job_pool, first) == [1, 2, 3]


async def test_a_runner_that_dies_after_the_report_sends_no_prompt_again(job_pool, job_store):
    first, job, claim, sandbox = await _running_second_turn(job_pool, job_store)
    assert await _interrupt(job_store, job, claim, sandbox)

    await expire_attempt(job_pool, job_store, claim["attempt_id"])
    actions = await job_store.attempt_commands.reap_expired(max_attempts=3)

    assert [action["action"] for action in actions] == ["failed"]
    assert await _claim(job_store) is None
    kept = await job_store.sandbox.thread_sandbox(thread_id=first["thread_id"])
    assert kept is not None and kept["context_status"] == "restored"
    # The owner is told, and a Fork has the prompts counted, though the reaper ended the turn.
    assert await _detail(job_pool, job) == RUN_INTERRUPTED_GUIDANCE
    operation = await _fork(job_pool, job_store, first)
    assert (operation["interrupted_to"], operation["interrupted_after"]) == (0, 1)


async def test_too_many_interrupted_runs_in_a_row_give_the_chat_up(job_pool, job_store):
    _first, job, claim, sandbox = await _running_second_turn(job_pool, job_store)
    for _ in range(MAX_INTERRUPTED_IN_A_ROW):
        assert (await _interrupt(job_store, job, claim, sandbox))["context_status"] == "restored"
        await _finish(job_store, job, claim, "failed")
        job, claim, sandbox = await _next_turn(job_pool, job_store, job, sandbox)
        await _admit(job_store, job, claim, sandbox)

    assert (await _interrupt(job_store, job, claim, sandbox))["context_status"] == "lost"
    await _finish(job_store, job, claim, "failed")
    assert RUN_INTERRUPTED not in str(await _detail(job_pool, job))


async def test_a_settled_run_starts_the_count_again(job_pool, job_store):
    _first, job, claim, sandbox = await _running_second_turn(job_pool, job_store)
    for at in range(MAX_INTERRUPTED_IN_A_ROW + 1):
        assert (await _interrupt(job_store, job, claim, sandbox))["context_status"] == "restored"
        await _finish(job_store, job, claim, "failed")
        job, claim, sandbox = await _next_turn(job_pool, job_store, job, sandbox)
        if at == 0:
            await _settle(job_store, job, claim, sandbox, lost=False)
            job, claim, sandbox = await _next_turn(job_pool, job_store, job, sandbox)
        await _admit(job_store, job, claim, sandbox)


async def _running_first_turn(store: Any) -> tuple[Any, Any, Any]:
    job, claim, sandbox = await _first_turn(store)
    await _admit(store, job, claim, sandbox)
    return job, claim, sandbox


@pytest.mark.parametrize("session", [None, " "])
async def test_a_first_turn_that_saved_no_session_loses_the_chat(job_pool, job_store, session):
    job, claim, sandbox = await _running_first_turn(job_store)

    left = await _interrupt(job_store, job, claim, sandbox, session)

    assert left["context_status"] == "lost"


async def test_a_first_turn_goes_on_from_the_session_its_agent_had_saved(job_pool, job_store):
    job, claim, sandbox = await _running_first_turn(job_store)

    # Twice, as a runner does that lost the first answer.
    for _ in range(2):
        left = await _interrupt(job_store, job, claim, sandbox, "native-1")
        assert (left["context_status"], left["native_session_id"]) == ("restored", "native-1")
        assert (left["native_state"], left["last_settled_job_id"]) == ("ready", job["id"])
        assert left["state"] == "running"
    await _finish(job_store, job, claim, "failed")

    # Nobody sends the prompt again, and the next message is a follow-up in that session.
    assert await _claim(job_store) is None
    after, claim, sandbox = await _next_turn(job_pool, job_store, job, sandbox)
    assert (sandbox["native_session_id"], sandbox["context_status"]) == ("native-1", "restored")
    await _settle(job_store, after, claim, sandbox, lost=False)
    assert await _numbers(job_pool, job) == [1, 2]


async def test_a_runner_that_dies_after_it_reported_a_first_turn(job_pool, job_store):
    job, claim, sandbox = await _running_first_turn(job_store)
    assert await _interrupt(job_store, job, claim, sandbox, "native-1")

    await expire_attempt(job_pool, job_store, claim["attempt_id"])
    actions = await job_store.attempt_commands.reap_expired(max_attempts=3)

    assert [action["action"] for action in actions] == ["failed"]
    assert await _claim(job_store) is None
    assert await _detail(job_pool, job) == RUN_INTERRUPTED_GUIDANCE
    kept = await job_store.sandbox.thread_sandbox(thread_id=job["thread_id"])
    assert (kept["context_status"], kept["native_session_id"]) == ("restored", "native-1")


async def test_a_chat_with_no_settled_turn_is_given_up_after_as_many_runs(job_pool, job_store):
    job, claim, sandbox = await _running_first_turn(job_store)
    for _ in range(MAX_INTERRUPTED_IN_A_ROW):
        left = await _interrupt(job_store, job, claim, sandbox, "native-1")
        assert left["context_status"] == "restored"
        await _finish(job_store, job, claim, "failed")
        job, claim, sandbox = await _next_turn(job_pool, job_store, job, sandbox)
        await _admit(job_store, job, claim, sandbox)

    left = await _interrupt(job_store, job, claim, sandbox, "native-1")
    assert left["context_status"] == "lost"


async def test_a_later_turn_cannot_replace_the_chats_session(job_pool, job_store):
    _first, job, claim, sandbox = await _running_second_turn(job_pool, job_store)

    left = await _interrupt(job_store, job, claim, sandbox, "native-other")

    assert (left["context_status"], left["native_session_id"]) == ("restored", "native-1")


async def test_a_chat_with_no_settled_turn_has_no_message_to_fork_at(job_pool, job_store):
    job, claim, sandbox = await _running_first_turn(job_store)
    assert await _interrupt(job_store, job, claim, sandbox, "native-1")
    await _finish(job_store, job, claim, "failed")

    with pytest.raises(ForkRefused) as refused:
        await _fork(job_pool, job_store, job)
    assert refused.value.code == "anchor_not_settled"

    # It can be forked at the first message that was answered, whose place the Fork is told.
    after, claim, sandbox = await _next_turn(job_pool, job_store, job, sandbox)
    await _settle(job_store, after, claim, sandbox, lost=False)
    operation = await _fork(job_pool, job_store, after)
    assert (operation["interrupted_to"], operation["interrupted_after"]) == (1, 0)
    assert operation["latest_native_turn_no"] == 2


async def test_a_chat_with_no_settled_turn_is_archived_and_opened_again(job_pool, job_store):
    job, claim, sandbox = await _running_first_turn(job_store)
    assert await _interrupt(job_store, job, claim, sandbox, "native-1")
    await _finish(job_store, job, claim, "failed")
    for archived in (True, False):
        await job_store.conversation_commands.set_sessions_archived(
            thread_ids=[job["thread_id"]], user_id=job["user_id"], archived=archived
        )

    _after, _claimed, sandbox = await _next_turn(job_pool, job_store, job, sandbox)

    assert sandbox["native_session_id"] == "native-1"


async def _abandon_unheard(store: Any, job: Any, claim: Any, sandbox: Any) -> Any:
    """What a runner reports that sent no prompt, as it never heard of the turn's admission."""
    return await store.sandbox.abandon_thread_sandbox(
        **_fence(job, claim, sandbox),
        lost=False,
        interrupted=True,
        detail=MESSAGE_NOT_SENT_GUIDANCE,
        idle_timeout_seconds=IDLE_TIMEOUT_S,
    )


async def _release(store: Any, job: Any, claim: Any) -> bool:
    return await store.attempt_commands.release_claim(
        job_id=job["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        reason="control_plane_unavailable",
        retry_after_seconds=0,
    )


async def test_a_chat_goes_on_when_its_runner_never_heard_of_the_admission(job_pool, job_store):
    first, job, claim, sandbox = await _running_second_turn(job_pool, job_store)

    for _ in range(2):
        left = await _abandon_unheard(job_store, job, claim, sandbox)
        assert (left["context_status"], left["last_settled_job_id"]) == ("restored", job["id"])
    # An admitted turn is never run again, whatever its runner says.
    assert not await _release(job_store, job, claim)
    await _finish(job_store, job, claim, "failed")

    after, claim, sandbox = await _next_turn(job_pool, job_store, job, sandbox)
    assert sandbox["native_session_id"] == "native-1"
    await _settle(job_store, after, claim, sandbox, lost=False)
    # The agent's history has no place for a prompt that was never sent.
    assert await _numbers(job_pool, first) == [1, None, 2]
    operation = await _fork(job_pool, job_store, after)
    assert (operation["source_native_turn_no"], operation["latest_native_turn_no"]) == (2, 2)
    assert operation["interrupted_run"] is True


async def test_a_turn_that_was_not_admitted_goes_back_to_the_queue(job_pool, job_store):
    first, claim, sandbox = await _first_turn(job_store)
    await _settle(job_store, first, claim, sandbox, lost=False)
    job, claim, sandbox = await _next_turn(job_pool, job_store, first, sandbox)

    left = await _abandon_unheard(job_store, job, claim, sandbox)

    assert left["context_status"] != "lost"
    assert left["last_settled_job_id"] == first["id"]
    assert await _release(job_store, job, claim)
    again = await _claim(job_store)
    assert again is not None and again["id"] == job["id"]


@pytest.mark.parametrize("why", ["expired", "container gone", "not admitted"])
async def test_a_chat_is_lost_when_nothing_vouches_for_its_session(job_pool, job_store, why):
    first, claim, sandbox = await _first_turn(job_store)
    await _settle(job_store, first, claim, sandbox, lost=False)
    job, claim, sandbox = await _next_turn(job_pool, job_store, first, sandbox)
    if why != "not admitted":
        await _admit(job_store, job, claim, sandbox)
    async with job_pool.acquire() as conn:
        if why == "expired":
            await conn.execute(
                "UPDATE agent_attempts SET lease_expires_at = NOW() - INTERVAL '1 second' "
                "WHERE id = $1",
                claim["attempt_id"],
            )
        elif why == "container gone":
            await conn.execute("UPDATE agent_sandboxes SET container_id = NULL")

    left = await _interrupt(job_store, job, claim, sandbox)

    assert left["context_status"] == "lost"


async def test_a_turn_the_platform_stopped_says_both(job_pool, job_store):
    _first, job, claim, sandbox = await _running_second_turn(job_pool, job_store)
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET stop_reason = 'Your model was removed.' WHERE id = $1", job["id"]
        )
    assert await _interrupt(job_store, job, claim, sandbox)
    await _finish(job_store, job, claim, "cancelled")

    assert await _detail(job_pool, job) == f"Your model was removed. {RUN_INTERRUPTED_GUIDANCE}"


@pytest.mark.parametrize("interrupted", [True, False])
async def test_a_fork_is_told_of_an_interrupted_run(job_pool, job_store, interrupted):
    first, job, claim, sandbox = await _running_second_turn(job_pool, job_store)
    if interrupted:
        assert await _interrupt(job_store, job, claim, sandbox)
        await job_store.attempt_commands.transition(
            job_id=job["id"],
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            to_state="failed",
            detail=f"{RUN_INTERRUPTED} And so on.",
        )
    else:
        await job_store.sandbox.settle_thread_sandbox(
            **_fence(job, claim, sandbox),
            residency_generation=sandbox["residency_generation"],
            job_id=job["id"],
            context_status="live",
            native_session_id="native-1",
            idle_timeout_seconds=IDLE_TIMEOUT_S,
            base_sha=job["base_sha"],
        )
        await _finish(job_store, job, claim, "succeeded")

    operation = await _fork(job_pool, job_store, first)

    assert operation is not None
    assert (operation["interrupted_to"], operation["interrupted_after"]) == (0, int(interrupted))
    assert operation["latest_native_turn_no"] == 2


async def _answered(pool: Any, store: Any, parent: Any, sandbox: Any) -> tuple[Any, Any]:
    job, claim, sandbox = await _next_turn(pool, store, parent, sandbox)
    return await _settle(store, job, claim, sandbox, lost=False), sandbox


async def test_a_fork_is_told_on_which_side_of_its_message_runs_were_interrupted(
    job_pool, job_store
):
    first, cut, claim, sandbox = await _running_second_turn(job_pool, job_store)
    assert await _interrupt(job_store, cut, claim, sandbox)
    await _finish(job_store, cut, claim, "failed")
    third, sandbox = await _answered(job_pool, job_store, cut, sandbox)
    cut, claim, sandbox = await _next_turn(job_pool, job_store, third, sandbox)
    await _admit(job_store, cut, claim, sandbox)
    assert await _interrupt(job_store, cut, claim, sandbox)
    await _finish(job_store, cut, claim, "failed")
    last, _sandbox = await _answered(job_pool, job_store, cut, sandbox)

    told = []
    for job in (first, third, last):
        operation = await _fork(job_pool, job_store, job)
        told.append(_numbers_to_count(operation))
        assert await job_store.session_fork.fail_unstarted_session_fork(
            operation_id=operation["id"], error="not made in this test"
        )
    assert told == [(5, 0, 2), (5, 1, 1), (5, 2, 0)]


async def test_an_interrupted_run_without_a_number_still_has_the_history_counted(
    job_pool, job_store
):
    first, job, claim, sandbox = await _running_second_turn(job_pool, job_store)
    assert await _interrupt(job_store, job, claim, sandbox)
    await _finish(job_store, job, claim, "failed")
    async with job_pool.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET native_turn_no = NULL WHERE id = $1", job["id"])

    assert _numbers_to_count(await _fork(job_pool, job_store, first)) == (1, 0, 0)


async def test_a_fork_of_a_fork_is_told_of_the_runs_interrupted_before_both(
    job_pool, job_store, monkeypatch
):
    """The child's history lacks the same prompt, and its copies of the turns keep their numbers."""
    first, cut, claim, sandbox = await _running_second_turn(job_pool, job_store)
    assert await _interrupt(job_store, cut, claim, sandbox)
    await _finish(job_store, cut, claim, "failed")
    third, sandbox = await _answered(job_pool, job_store, cut, sandbox)
    await _answered(job_pool, job_store, third, sandbox)
    await _fork_helper(job_pool)
    operation = await fork_of(
        job_store, monkeypatch, third, target="athr_child", idempotency_key="of-the-chat"
    )
    await materialized(job_store, operation)
    assert await job_store.session_fork.finalize_session_fork(operation_id=operation["id"])
    async with job_pool.acquire() as conn:
        copies = await conn.fetch(
            "SELECT id, native_turn_no FROM agent_jobs WHERE thread_id = 'athr_child' "
            "ORDER BY turn_no"
        )
    assert [copy["native_turn_no"] for copy in copies] == [1, 2, 3]

    copy = {"id": copies[-1]["id"], "user_id": first["user_id"]}
    operation = await fork_of(
        job_store, monkeypatch, copy, target="athr_grandchild", idempotency_key="of-the-fork"
    )

    assert operation["source_native_turn_no"] == 3
    assert _numbers_to_count(operation) == (3, 1, 0)


async def _run_on_a_movable_group(pool: Any, store: Any, parent: Any) -> tuple[Any, Any, Any]:
    """The next turn of a chat on ``runner-a``, admitted in its container: turn, claim, sandbox."""
    job = await append_follow_up(pool, parent_job_id=parent["id"], user_id="user-1", prompt="go")
    claim = await restores.claim_on_host(store, "runner-a", restores.ARCHIVE_HOST)
    assert claim is not None and claim["id"] == job["id"]
    sandbox = await restores.reserve(store, parent, claim, "runner-a")
    residency = await store.residency.establish_residency(
        thread_id=job["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host="runner-a",
        sandbox_id=sandbox["sandbox_id"],
        ttl_seconds=1800,
    )
    assert await store.sandbox.mark_thread_sandbox_running(
        **_fence(job, claim, sandbox), container_id="container-aa", context_status="restored"
    )
    await _admit(store, job, claim, {**sandbox, "residency_generation": residency["generation"]})
    return job, claim, sandbox


async def _first_run_on_a_movable_group(pool: Any, store: Any) -> tuple[Any, Any, Any]:
    """A chat's first turn, admitted in its new container on ``runner-a``: turn, claim, sandbox."""
    await restores.enable_archives(store)
    await restores.enrol_host(store, "runner-a", restores.ARCHIVE_HOST)
    job = await restores._create_job(store)
    claim = await restores.claim_on_host(store, "runner-a", restores.ARCHIVE_HOST)
    sandbox = await restores.reserve(store, job, claim, "runner-a", "asbx_restore")
    residency = await store.residency.establish_residency(
        thread_id=job["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host="runner-a",
        sandbox_id=sandbox["sandbox_id"],
        ttl_seconds=1800,
    )
    assert await store.sandbox.mark_thread_sandbox_running(
        **_fence(job, claim, sandbox), container_id="container-aa", context_status="new"
    )
    await _admit(store, job, claim, {**sandbox, "residency_generation": residency["generation"]})
    return job, claim, sandbox


async def test_a_chat_with_no_settled_turn_moves_to_another_host(job_pool, job_store):
    job, claim, sandbox = await _first_run_on_a_movable_group(job_pool, job_store)
    left = await _interrupt(job_store, job, claim, sandbox, "native-restore")
    assert left["context_status"] == "restored"
    await _finish(job_store, job, claim, "failed")
    await _stopped_with_a_checkpoint(job_pool, job_store, job, job)
    after = await append_follow_up(job_pool, parent_job_id=job["id"], user_id="user-1", prompt="on")
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    await restores.enrol_host(job_store, "runner-c", restores.RESTORE_HOST)

    moved = await restores.claim_on_host(job_store, "runner-c", restores.RESTORE_HOST)

    assert moved is not None and moved["id"] == after["id"]
    assert moved["thread_sandbox"]["state"] == "restoring"
    assert moved["thread_sandbox"]["native_session_id"] == "native-restore"


async def _stopped_with_a_checkpoint(pool: Any, store: Any, first: Any, job: Any) -> None:
    """The sandbox stops, and its manager names ``job`` as settled, which the runner told it."""
    async with pool.acquire() as conn:
        await conn.execute("UPDATE agent_sandboxes SET state = 'stopped', idle_deadline = NULL")
    group = await store.sandbox.thread_sandbox(thread_id=job["thread_id"])
    receipt = restores.receipt(group, first)
    receipt["members"][0]["last_settled_job_id"] = job["id"]
    assert await store.sandbox.record_sandbox_checkpoint(
        host="runner-a", thread_id=job["thread_id"], checkpoint=receipt
    )


async def test_a_chat_with_an_interrupted_run_moves_to_another_host(job_pool, job_store):
    first, _group = await restores.settled_stopped_group(job_pool, job_store)
    job, claim, sandbox = await _run_on_a_movable_group(job_pool, job_store, first)
    assert (await _interrupt(job_store, job, claim, sandbox))["context_status"] == "restored"
    await _finish(job_store, job, claim, "failed")
    await _stopped_with_a_checkpoint(job_pool, job_store, first, job)
    after = await append_follow_up(job_pool, parent_job_id=job["id"], user_id="user-1", prompt="on")
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    await restores.enrol_host(job_store, "runner-c", restores.RESTORE_HOST)

    moved = await restores.claim_on_host(job_store, "runner-c", restores.RESTORE_HOST)

    assert moved is not None and moved["id"] == after["id"]
    assert moved["thread_sandbox"]["state"] == "restoring"
    assert moved["thread_sandbox"]["native_session_id"] == "native-restore"


@pytest.mark.parametrize("why", ["too many", "late report", "no report", "older control plane"])
async def test_a_chat_given_up_after_an_interrupted_run_does_not_hold_its_sandbox(
    job_pool, job_store, why
):
    """The runner told the sandbox manager of the run before the control plane gave the chat up."""
    first, _group = await restores.settled_stopped_group(job_pool, job_store)
    job, claim, sandbox = await _run_on_a_movable_group(job_pool, job_store, first)
    if why == "too many":
        for _ in range(MAX_INTERRUPTED_IN_A_ROW):
            left = await _interrupt(job_store, job, claim, sandbox)
            assert left["context_status"] == "restored"
            await _finish(job_store, job, claim, "failed")
            job, claim, sandbox = await _run_on_a_movable_group(job_pool, job_store, job)
    if why in ("late report", "no report"):
        await expire_attempt(job_pool, job_store, claim["attempt_id"])
    if why == "older control plane":
        # It does not know the word, so it takes the report as that of a lost run.
        await job_store.sandbox.abandon_thread_sandbox(
            **_fence(job, claim, sandbox),
            lost=True,
            detail="cut short",
            idle_timeout_seconds=IDLE_TIMEOUT_S,
        )
    elif why != "no report":
        await _interrupt(job_store, job, claim, sandbox)
    if why in ("late report", "no report"):
        await job_store.attempt_commands.reap_expired(max_attempts=3)
    else:
        await _finish(job_store, job, claim, "failed")
    kept = await job_store.sandbox.thread_sandbox(thread_id=first["thread_id"])
    assert (kept["context_status"], kept["native_session_id"]) == ("lost", "native-restore")
    await _stopped_with_a_checkpoint(job_pool, job_store, first, job)

    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"

    group = await job_store.sandbox.thread_sandbox(thread_id=first["thread_id"])
    assert group["state"] == "cold"


async def test_a_chat_with_an_interrupted_run_is_archived_and_opened_again(job_pool, job_store):
    first, job, claim, sandbox = await _running_second_turn(job_pool, job_store)
    assert await _interrupt(job_store, job, claim, sandbox)
    await _finish(job_store, job, claim, "failed")
    for archived in (True, False):
        await job_store.conversation_commands.set_sessions_archived(
            thread_ids=[first["thread_id"]], user_id=first["user_id"], archived=archived
        )

    _after, _claimed, sandbox = await _next_turn(job_pool, job_store, job, sandbox)

    assert sandbox["native_session_id"] == "native-1"


async def test_a_message_sent_into_a_run_that_is_cut_short_waits_again(job_pool, job_store):
    """The agent never took it, so it is neither lost nor sent by itself a second time."""
    first, job, claim, sandbox = await _running_second_turn(job_pool, job_store)
    messages = job_store.pending_messages
    owner = {"thread_id": first["thread_id"], "user_id": first["user_id"]}
    async with job_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_pending_messages (id, thread_id, user_id, position, state, prompt) "
            "VALUES ('apm_1', $1, $2, 1, 'queued', 'also this')",
            *owner.values(),
        )
    begun = await messages.begin_send_now(**owner, message_id="apm_1", revision=1)
    taken = await messages.claim_send_now_handoff(
        message_id="apm_1", revision=begun["message"]["revision"], lease_seconds=30
    )
    assert await messages.mark_send_now_handoff_accepted(
        message_id="apm_1", revision=taken["message"]["revision"], attempt_id=claim["attempt_id"]
    )

    assert await _interrupt(job_store, job, claim, sandbox)
    await _finish(job_store, job, claim, "failed")
    await messages.settle_queue(thread_id=first["thread_id"])

    waiting = await messages.queue_state(**owner)
    assert [(m["prompt"], m["state"]) for m in waiting["messages"]] == [("also this", "queued")]
    assert waiting["queue_paused_reason"] is not None
    assert await _claim(job_store) is None
