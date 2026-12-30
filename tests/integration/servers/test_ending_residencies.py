"""A change that ends a residency stops its turn first, so that the chat goes on afterwards."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio
from tests.integration.servers.test_pending_message_queue import _OWNER, Api, api as api
from tests.support.agent_jobs import expire_attempt
from tests.support.host_calls import AnswersCalls, Asked, answers, member_state

from cloud_agent.application.models.model_connections import (
    connection_residency_credential,
    invalidate_connection,
)
from cloud_agent.application.models.operator_models import invalidate_operator_connection
from cloud_agent.application.residency import (
    close_released_residencies,
    finish_ended_residencies,
)
from cloud_agent.domain.operator_models import ModelPrices
from cloud_agent.storage._sql.residency_ends import ACCESS_ENDED, CONNECTION_CHANGED
from cloud_agent_shared.contract.manager_members import RESIDENCY_LOST
from cloud_agent_shared.contract.manager_sessions import STOP_TURN

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_PROVIDED = "oconn_" + "a" * 32


class _Host(AnswersCalls):
    """The sandbox manager of the one host: it notes what it is asked, or is away."""

    def __init__(self) -> None:
        self.interrupted: list[str] = []
        self.closed: list[tuple[str, int]] = []
        self.away = False

    @answers(STOP_TURN)
    async def stop(self, asked: Asked) -> dict[str, Any]:
        if self.away:
            raise ConnectionError("host away")
        self.interrupted.append(asked.request.owner)
        return {"interrupted": True}

    @answers(RESIDENCY_LOST)
    async def close(self, asked: Asked) -> dict[str, Any]:
        if self.away:
            raise ConnectionError("host away")
        self.closed.append((asked.path["thread_id"], asked.request.generation))
        return member_state()


@pytest.fixture
def host(monkeypatch) -> _Host:
    host = _Host()
    monkeypatch.setattr(
        "cloud_agent.sandbox_manager.sandbox_manager_routing.sandbox_manager_for_host",
        lambda _row: host,
    )
    return host


@pytest_asyncio.fixture
async def turn(api: Api) -> dict[str, Any]:
    """The second turn of a chat, running on its owner's connection, with a message waiting."""
    job = await api.create()
    await api.run(job)
    second = (await api.send(job["thread_id"], "and now the tests")).json()["job"]
    turn = await api.start(second)
    await _bind(api, turn)
    assert (await api.send(job["thread_id"], "after that")).status_code == 201
    return turn


async def _bind(api: Api, turn: dict[str, Any]) -> None:
    row = await api.pool.fetchrow("SELECT * FROM agent_jobs WHERE id = $1", turn["job_id"])
    generation = turn["residency_generation"]
    await connection_residency_credential(
        api.store, dict(row), row={"thread_id": turn["thread_id"], "generation": generation}
    )


async def _new_key(api: Api) -> None:
    await api.pool.execute(
        "UPDATE agent_model_connections SET credential_revision = credential_revision + 1 "
        "WHERE id = $1",
        api.connection["id"],
    )


async def _change(api: Api) -> None:
    await _new_key(api)
    await invalidate_connection(api.store, user_id=_OWNER, connection_id=api.connection["id"])


async def _end_access(api: Api) -> None:
    ended = await api.store.owner_work.end_owner_work(_OWNER)
    await close_released_residencies(
        api.store, ended["released_residencies"], ended["stopping_turns"]
    )


async def _disable_provided(api: Api) -> None:
    models = api.store.operator_models
    await models.create_operator_connection(
        values={
            "id": _PROVIDED,
            "name": "Provided",
            "base_url": "https://provider.example/v1",
            "models": ["m1"],
            "api_key_ciphertext": "ciphertext",
            "model_checks": {"m1": {"protocols": {"chat_completions": {"status": "supported"}}}},
        }
    )
    await models.set_operator_prices(
        connection_id=_PROVIDED, prices={"m1": ModelPrices(input=1, output=1)}
    )
    row = await models.update_operator_connection(
        connection_id=_PROVIDED, changes={"enabled": True}
    )
    await api.pool.execute("DELETE FROM agent_model_connection_residencies")
    member = await api.pool.fetchrow(
        "SELECT thread_id, residency_generation FROM agent_thread_sandbox_memberships"
    )
    assert await api.store.model_connections.bind_operator_residency(
        user_id=_OWNER,
        connection_id=_PROVIDED,
        revision=row["credential_revision"],
        thread_id=member["thread_id"],
        generation=member["residency_generation"],
    )
    await models.update_operator_connection(connection_id=_PROVIDED, changes={"enabled": False})
    await invalidate_operator_connection(api.store, connection_id=_PROVIDED)


async def _job(api: Api, turn: dict[str, Any]) -> tuple[str, bool, str | None]:
    row = await api.pool.fetchrow(
        "SELECT state, cancel_requested, detail FROM agent_jobs WHERE id = $1", turn["job_id"]
    )
    return tuple(row)


async def _member(api: Api, turn: dict[str, Any]) -> dict[str, Any]:
    row = await api.pool.fetchrow(
        "SELECT * FROM agent_thread_sandbox_memberships WHERE thread_id = $1", turn["thread_id"]
    )
    return dict(row)


async def _time_is_up(api: Api) -> None:
    await api.pool.execute(
        "UPDATE agent_thread_sandbox_memberships SET residency_ends_at = NOW() "
        "WHERE residency_ends_at IS NOT NULL"
    )


async def _goes_on(api: Api, turn: dict[str, Any]) -> None:
    """The waiting message runs next when its owner resumes the queue, on a new process."""
    queue = await api.queue(turn["thread_id"])
    assert queue["queue_paused_reason"] == "stopped"
    assert (await api.resume(turn["thread_id"])).status_code == 200
    latest = (await api.turns(turn["thread_id"]))[-1]
    assert (latest["task_prompt"], latest["state"]) == ("after that", "queued")
    started = await api.start(latest)
    assert started["residency_generation"] > turn["residency_generation"]
    await api.finish(started)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (_change, CONNECTION_CHANGED),
        (_disable_provided, CONNECTION_CHANGED),
        (_end_access, ACCESS_ENDED),
    ],
    ids=["new-key", "provided-connection-disabled", "access-ended"],
)
async def test_the_chat_goes_on_after_a_change_during_its_turn(
    api: Api, host: _Host, turn, change: Callable[[Api], Awaitable[None]], reason: str
):
    await change(api)

    # The agent is interrupted at once, and its process stays until the turn has ended.
    assert host.interrupted == [f"attempt:{turn['attempt_id']}"] and host.closed == []
    assert (await _job(api, turn))[:2] == ("running", True)

    await api.finish(turn, "cancelled")

    assert host.closed == [(turn["thread_id"], turn["residency_generation"])]
    member = await _member(api, turn)
    assert (member["residency_status"], member["context_status"]) == ("none", "live")
    assert member["residency_ends_at"] is None
    assert await _job(api, turn) == ("cancelled", True, reason)
    await _goes_on(api, turn)


async def test_the_context_of_a_turn_settles_after_its_chat_was_deleted(
    api: Api, host: _Host, turn
):
    """Refused, the turn would count as running until its lease ran out."""
    deleted = await api.store.conversation_commands.delete_sessions(
        thread_ids=[turn["thread_id"]], user_id=_OWNER
    )
    assert deleted["released_residencies"] == []
    [stopping] = deleted["stopping_turns"]
    assert stopping["attempt_id"] == turn["attempt_id"]

    await api.finish(turn, "cancelled")

    assert host.closed == [(turn["thread_id"], turn["residency_generation"])]
    running = await api.pool.fetchval("SELECT count(*) FROM agent_jobs WHERE state = 'running'")
    assert running == 0
    assert await api.pool.fetchval("SELECT slots_used FROM agent_runner_hosts") == 0


async def test_a_chat_deleted_while_its_turn_starts_does_not_blame_the_connection(
    api: Api, host: _Host, monkeypatch
):
    """The residency is gone between being opened and being bound to the connection."""
    job = await api.create()
    claim = await api.claim(job["id"])
    opening, bind = (
        api.store.residency.establish_residency,
        api.store.model_connections.bind_residency,
    )
    answers: list[Any] = []

    async def deleted_first(**binding: Any) -> bool:
        await api.store.conversation_commands.delete_sessions(
            thread_ids=[job["thread_id"]], user_id=_OWNER
        )
        return await bind(**binding)

    async def through_the_route(*, sandbox_id: str, **_fence: Any) -> None:
        monkeypatch.setattr(api.store.residency, "establish_residency", opening)
        monkeypatch.setattr(api.store.model_connections, "bind_residency", deleted_first)
        answers.append(
            await api.client.post(
                f"/v1/agent/worker/jobs/{job['id']}/sandbox/residency",
                json={"sandbox_id": sandbox_id},
                headers={"Authorization": f"Bearer {claim['worker_token']}"},
            )
        )

    async def claimed(_job_id: str) -> dict[str, Any]:
        return claim

    monkeypatch.setattr(api, "claim", claimed)
    monkeypatch.setattr(api.store.residency, "establish_residency", through_the_route)
    with pytest.raises(AssertionError):
        await api.start(job)

    [refused] = answers
    assert (refused.status_code, refused.json()["detail"]["error"]["type"]) == (409, "lease_lost")
    # The turn is still its host's to end, which learns of the deletion when it renews its lease.
    assert await _job(api, claim) == ("running", True, None)
    beat = await api.store.attempt_commands.heartbeat(
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        lease_ttl_seconds=60,
    )
    assert beat["ok"] is True and beat["cancel_requested"] is True


async def test_a_turn_that_does_not_end_in_time_loses_its_residency(api: Api, host: _Host, turn):
    """Nothing may spend on the old key for longer, even if the chat is lost for it."""
    await _change(api)
    await finish_ended_residencies(api.store)
    assert host.closed == []

    await _time_is_up(api)
    await finish_ended_residencies(api.store)

    assert host.closed == [(turn["thread_id"], turn["residency_generation"])]
    member = await _member(api, turn)
    assert (member["residency_status"], member["residency_ends_at"]) == ("none", None)
    assert not await api.store.sandbox.settle_thread_sandbox(
        **turn["fence"],
        residency_generation=turn["residency_generation"],
        job_id=turn["job_id"],
        context_status="live",
        native_session_id="native",
        idle_timeout_seconds=1800,
    )


@pytest.mark.parametrize("ended_by", ["runner", "reaper"])
async def test_the_owner_reads_that_the_chat_is_lost_too(api: Api, host: _Host, turn, ended_by):
    await _change(api)
    if ended_by == "runner":
        await api.store.attempt_commands.transition(
            job_id=turn["job_id"],
            attempt_id=turn["attempt_id"],
            lease_generation=turn["lease_generation"],
            to_state="cancelled",
            detail="cancelled by owner",
        )
    else:
        await expire_attempt(api.pool, api.store, turn["attempt_id"])
        await api.store.attempt_commands.reap_expired()

    assert (await _member(api, turn))["context_status"] == "lost"
    state, _, detail = await _job(api, turn)
    assert (state, detail) == (
        "cancelled",
        f"{CONNECTION_CHANGED} The agent did not end its turn properly, so this chat cannot go on. "
        "Start a new task.",
    )


async def test_a_mark_left_behind_does_not_end_the_next_process(api: Api, host: _Host, turn):
    """A control plane of the release before gives a chat its next residency and keeps the mark."""
    await _change(api)
    left = await _member(api, turn)
    assert left["residency_ends_generation"] == turn["residency_generation"]
    await api.finish(turn, "cancelled")
    host.closed.clear()
    assert (await api.resume(turn["thread_id"])).status_code == 200
    following = await api.start((await api.turns(turn["thread_id"]))[-1])
    await api.pool.execute(
        "UPDATE agent_thread_sandbox_memberships "
        "SET residency_ends_at = $1::timestamptz - INTERVAL '1 hour', residency_ends_generation = $2",
        left["residency_ends_at"],
        left["residency_ends_generation"],
    )

    key = (turn["thread_id"], following["residency_generation"])
    beat = await api.store.residency.heartbeat_residencies(residencies=[key], ttl_seconds=1800)
    await finish_ended_residencies(api.store)

    assert beat == {key}
    member = await _member(api, turn)
    assert (member["residency_status"], member["residency_generation"]) == ("hot", key[1])
    # The process it was about is closed, and the mark gone.
    assert host.closed == [(turn["thread_id"], turn["residency_generation"])]
    assert member["residency_ends_at"] is None
    await api.finish(following)


async def test_a_change_ends_every_residency_on_the_connection(api: Api, host: _Host, turn):
    """However many there are: a turn left for later would fail on the refused key instead."""
    other = await api.start(await api.create("another chat"))
    await _bind(api, other)
    await _new_key(api)

    ended = await api.store.residency.end_stale_residencies(
        connection_id=api.connection["id"], batch_size=1
    )

    assert {row["thread_id"] for row in ended.stopping} == {turn["thread_id"], other["thread_id"]}


async def test_the_pass_finishes_a_change_its_process_did_not(api: Api, host: _Host, turn):
    """The control plane may die after any step; each pass takes up what is left."""
    await _new_key(api)
    # Died before it ended the residencies.
    host.away = True
    await finish_ended_residencies(api.store)
    assert (await _member(api, turn))["residency_ends_at"] is not None
    # Died, or the host was away, before it was asked to interrupt the turn.
    host.away = False
    await finish_ended_residencies(api.store)
    assert host.interrupted == [f"attempt:{turn['attempt_id']}"]

    # Died before it closed the process: the turn's own end released the residency.
    await api.store.sandbox.settle_thread_sandbox(
        **turn["fence"],
        residency_generation=turn["residency_generation"],
        job_id=turn["job_id"],
        context_status="live",
        native_session_id="native",
        idle_timeout_seconds=1800,
        base_sha=turn.get("base_sha"),
    )
    await expire_attempt(api.pool, api.store, turn["attempt_id"])
    await api.store.attempt_commands.reap_expired()
    assert (await _member(api, turn))["residency_status"] == "none"
    await finish_ended_residencies(api.store)
    assert host.closed == [(turn["thread_id"], turn["residency_generation"])]
    await finish_ended_residencies(api.store)
    assert len(host.closed) == 1
    await _goes_on(api, turn)


async def test_a_second_change_gives_the_turn_no_more_time(api: Api, host: _Host, turn):
    await _change(api)
    first = (await _member(api, turn))["residency_ends_at"]
    await _change(api)
    await _end_access(api)
    assert (await _member(api, turn))["residency_ends_at"] == first

    await api.finish(turn, "cancelled")
    assert await _job(api, turn) == ("cancelled", True, CONNECTION_CHANGED)
    await _goes_on(api, turn)


async def test_the_owners_own_stop_keeps_its_reason(api: Api, host: _Host, turn):
    assert (await api.client.post(f"/v1/agent/jobs/{turn['job_id']}/cancel")).status_code == 200
    await _change(api)
    await api.finish(turn, "cancelled")
    assert await _job(api, turn) == ("cancelled", True, "ended cancelled")
    await _goes_on(api, turn)


async def test_a_turn_that_is_only_starting_runs_on_the_new_key(api: Api, host: _Host):
    """It has said nothing yet, so there is no turn to stop: it is refused, and claimed again."""
    job = await api.create()
    claim = await api.claim(job["id"])
    real = api.store.sandbox.admit_thread_sandbox_turn
    refused: dict[str, Any] = {}

    async def changed_before_admission(**fence: Any) -> bool:
        refused.update(fence)
        row = {"thread_id": job["thread_id"], "residency_generation": fence["residency_generation"]}
        await _bind(api, {**claim, **row})
        await _change(api)
        return await real(**fence)

    async def claimed(_job_id: str) -> dict[str, Any]:
        return claim

    claiming, api.claim = api.claim, claimed  # type: ignore[method-assign]
    api.store.sandbox.admit_thread_sandbox_turn = changed_before_admission  # type: ignore[method-assign]
    with pytest.raises(AssertionError):
        await api.start(job)
    assert host.interrupted == []
    assert (await _job(api, claim))[:2] == ("running", False)

    # Its runner gives the activation up, and the next claim brings the new key.
    api.claim = claiming  # type: ignore[method-assign]
    api.store.sandbox.admit_thread_sandbox_turn = real  # type: ignore[method-assign]
    del refused["residency_generation"], refused["job_id"]
    await api.store.sandbox.abandon_thread_sandbox(
        **refused, lost=False, detail="refused", idle_timeout_seconds=1800
    )
    await expire_attempt(api.pool, api.store, claim["attempt_id"])
    await api.store.attempt_commands.reap_expired()
    await api.pool.execute("UPDATE agent_jobs SET claim_retry_at = NULL")
    await api.run(job)
    assert (await api.turns(job["thread_id"]))[-1]["state"] == "succeeded"


async def test_queued_turns_and_idle_chats_are_not_stopped(api: Api, host: _Host):
    idle = await api.create()
    turn = await api.start(idle)
    await _bind(api, turn)
    await api.finish(turn)
    queued = await api.create("later")

    await _change(api)

    assert host.closed == [(idle["thread_id"], turn["residency_generation"])]
    assert host.interrupted == []
    assert (await _job(api, {"job_id": queued["id"]}))[:2] == ("queued", False)
    assert (await api.send(idle["thread_id"], "go on")).status_code == 201
