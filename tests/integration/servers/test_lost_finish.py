"""A chat whose host settled the turn and was never heard of again, or whose finish was lost.

The host's calls go through the worker's routes as its runner sends them, and what follows an
expired lease through the platform's own loops. Which rows change is recorded in
``tests/integration/storage/test_turn_endings.py``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from tests.integration.servers.test_pending_message_queue import api as api
from tests.integration.servers.test_pending_message_send_now import (
    _report,
    _ResponseLossSandboxManager,
    _route_input_to,
    _SandboxManager,
    _send_now,
    _steerable,
    _waiting_behind_a_running_turn,
)

from cloud_agent.application import send_now as send_now_delivery
from cloud_agent.application.goals.controller import run_goal_wakeups
from cloud_agent.application.pending_messages import settle_waiting_queues

if TYPE_CHECKING:
    from tests.integration.servers.test_pending_message_queue import Api

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_SUCCESS = {"state": "succeeded", "detail": "agent completed (shared workspace)"}
_NOT_DECIDED = (
    "Agent CLI context settled, but job finalization expired; the prompt was not replayed"
)


async def _post(api: Api, turn: dict[str, Any], path: str, body: dict[str, Any]) -> Any:
    return await api.client.post(
        f"/v1/agent/worker/jobs/{turn['job_id']}/{path}",
        json=body,
        headers={"Authorization": f"Bearer {turn['worker_token']}"},
    )


async def _settle(api: Api, turn: dict[str, Any], **outcome: Any) -> None:
    """Settle a started turn, as a runner of the release before does without an outcome."""
    settled = await _post(
        api,
        turn,
        "sandbox/settle",
        {
            "sandbox_generation": turn["fence"]["sandbox_generation"],
            "activation_generation": turn["fence"]["activation_generation"],
            "residency_generation": turn["residency_generation"],
            "context_status": "live",
            "native_session_id": f"native-{turn['thread_id']}",
            "base_sha": turn.get("base_sha"),
            "idle_timeout_seconds": 1800,
            "prompt_lost": False,
            **outcome,
        },
    )
    assert settled.status_code == 200, settled.text
    assert settled.json()["last_settled_job_id"] == turn["job_id"]


async def _lease_ends(api: Api, turn: dict[str, Any]) -> None:
    await api.pool.execute(
        "UPDATE agent_attempts SET lease_expires_at = NOW() - INTERVAL '1 second' WHERE id = $1",
        turn["attempt_id"],
    )


async def _recover(api: Api) -> dict[str, int]:
    """The pass over messages sent into a turn, once their own waits are over."""
    await api.pool.execute(
        "UPDATE agent_pending_messages SET updated_at = updated_at - INTERVAL '2 minutes', "
        "send_now_requested_at = send_now_requested_at - INTERVAL '3 minutes' "
        "WHERE state = 'sending'"
    )
    return await send_now_delivery.recover_handoffs(api.store)


async def _reap(api: Api, action: str) -> None:
    reaped = await api.store.attempt_commands.reap_expired()
    assert [taken["action"] for taken in reaped] == [action]


async def _go_on(api: Api) -> None:
    """The loops that follow the end of a turn."""
    await _recover(api)
    await settle_waiting_queues(api.store, owners=api.owners, github_app=None)
    await run_goal_wakeups(store=api.store, owners=api.owners)


async def test_a_lost_finish_ends_the_turn_as_decided_and_the_chat_goes_on(api: Api) -> None:
    job = await api.create()
    turn = await api.start(job)
    assert (await api.send(job["thread_id"], "and the docs")).status_code == 201
    await _settle(api, turn, outcome=_SUCCESS)
    await _lease_ends(api, turn)

    await _reap(api, "succeeded")
    # The answer to the finish was all that was lost: sent again, it finds no lease.
    assert (await _post(api, turn, "finish", _SUCCESS)).status_code == 409
    await _go_on(api)

    ended = (await api.client.get(f"/v1/agent/jobs/{job['id']}")).json()
    assert (ended["state"], ended["detail"]) == ("succeeded", _SUCCESS["detail"])
    following = (await api.turns(job["thread_id"]))[-1]
    assert (following["task_prompt"], following["state"]) == ("and the docs", "queued")
    # The next turn takes up the session of the one before.
    chat = await api.store.sandbox.thread_sandbox(thread_id=job["thread_id"])
    assert chat is not None
    assert (chat["native_state"], chat["context_status"]) == ("ready", "live")
    assert chat["native_session_id"] == f"native-{job['thread_id']}"
    await api.run(following)
    assert [t["state"] for t in await api.turns(job["thread_id"])] == ["succeeded"] * 2


async def test_a_host_lost_while_it_uploads_ends_the_turn_as_decided(api: Api) -> None:
    job = await api.create()
    turn = await api.start(job)
    await _settle(api, turn, outcome=_SUCCESS)
    stored = await _report(api, turn, "message", {"text": "Fixed."}, seq=1)
    assert stored.status_code == 201, stored.text
    await _lease_ends(api, turn)
    late = {"phase": "shared_workspace_settled"}
    assert (await _report(api, turn, "lifecycle", late, seq=2)).status_code == 409

    await _reap(api, "succeeded")
    await _go_on(api)

    assert [t["state"] for t in await api.turns(job["thread_id"])] == ["succeeded"]
    messages = (await api.thread(job["id"]))["messages"]
    assert [message["content"] for message in messages] == ["fix it", "Fixed."]
    sent = await api.send(job["thread_id"], "and the docs")
    assert sent.status_code == 201, sent.text
    await api.run(sent.json()["job"])


@pytest.mark.parametrize("recovery_first", [False, True])
@pytest.mark.parametrize("host", [_SandboxManager, _ResponseLossSandboxManager])
async def test_a_message_the_turn_took_is_not_sent_again(
    api: Api, monkeypatch: pytest.MonkeyPatch, host: Any, recovery_first: bool
) -> None:
    """The agent took it, and the event that says so was lost with the host.

    The host's answer had come, or was lost too, and the pass over such messages comes before the
    turn's end or after it.
    """
    await _steerable(api)
    _route_input_to(monkeypatch, host())
    job, thread_id, turn, waiting = await _waiting_behind_a_running_turn(api)
    await _send_now(api, thread_id, waiting)
    assert (await api.send(thread_id, "and the docs")).status_code == 201
    await _settle(api, turn, outcome=_SUCCESS)
    await _lease_ends(api, turn)

    if recovery_first:
        assert await _recover(api) == {"claimed": 0, "accepted": 0, "requeued": 0}
        assert (await api.queue(thread_id))["messages"][0]["state"] == "sending"
    await _reap(api, "succeeded")
    for _ in range(2):
        await _go_on(api)

    # Only its owner can tell whether to send it again, and what waits behind it waits too.
    assert [t["id"] for t in await api.turns(thread_id)] == [job["id"]]
    queue = await api.queue(thread_id)
    assert queue["queue_paused_reason"] == "failed"
    assert [(m["prompt"], m["state"]) for m in queue["messages"]] == [
        ("also check the docs", "queued"),
        ("and the docs", "queued"),
    ]
    assert "before it was known whether it took" in queue["messages"][0]["last_error"]
    assert (await api.resume(thread_id)).status_code == 200
    assert (await api.turns(thread_id))[-1]["task_prompt"] == "also check the docs"


async def test_a_message_the_turn_was_seen_to_take_does_not_stop_the_queue(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _steerable(api)
    _route_input_to(monkeypatch, _SandboxManager())
    _, thread_id, turn, waiting = await _waiting_behind_a_running_turn(api)
    await _send_now(api, thread_id, waiting)
    assert (await api.send(thread_id, "and the changelog")).status_code == 201
    taken = {"text": "also check the docs", "pending_message_id": waiting["id"]}
    assert (await _report(api, turn, "user_message", taken, seq=1)).status_code == 201
    await _settle(api, turn, outcome=_SUCCESS)
    await _lease_ends(api, turn)

    await _reap(api, "succeeded")
    await _go_on(api)

    assert [t["task_prompt"] for t in await api.turns(thread_id)] == ["fix it", "and the changelog"]


async def test_a_goal_does_not_go_on_from_a_round_whose_report_may_be_missing(api: Api) -> None:
    job = await api.create(prompt="ship the export", goal={"objective": "the export works"})
    await api.run(job)
    round_ = (await api.turns(job["thread_id"]))[-1]
    assert round_["turn_source"] == "goal"
    turn = await api.start(round_)
    await _settle(api, turn, outcome=_SUCCESS)
    await _lease_ends(api, turn)

    await _reap(api, "succeeded")
    await _go_on(api)

    assert (await api.turns(job["thread_id"]))[-1]["id"] == round_["id"]
    goal = await api.store.goals.get_goal(thread_id=job["thread_id"])
    assert goal is not None
    assert (goal["state"], goal["pause_reason"]) == ("paused", "report_unavailable")


@pytest.mark.parametrize(
    "outcome",
    [
        # A runner of the release before, and what a later one may say.
        {},
        {"outcome": None},
        {"outcome": {"state": "paused"}},
        {"outcome": {"state": "succeeded", "detail": 7}},
        {"outcome": "succeeded"},
    ],
)
async def test_without_an_outcome_that_can_be_read_a_lost_finish_fails_the_turn(
    api: Api, outcome: dict[str, Any]
) -> None:
    job = await api.create()
    turn = await api.start(job)
    await _settle(api, turn, **outcome)
    await _lease_ends(api, turn)
    await _reap(api, "failed")
    ended = (await api.client.get(f"/v1/agent/jobs/{job['id']}")).json()
    assert (ended["state"], ended["detail"]) == ("failed", _NOT_DECIDED)


async def test_the_text_of_an_outcome_is_read_as_that_of_a_finish(api: Api) -> None:
    job = await api.create()
    turn = await api.start(job)
    await _settle(api, turn, outcome={"state": "failed", "detail": "one\x00two " + "x" * 5000})
    await _lease_ends(api, turn)
    await _reap(api, "failed")
    ended = (await api.client.get(f"/v1/agent/jobs/{job['id']}")).json()
    assert ended["detail"].startswith("one\ufffdtwo x")
    assert len(ended["detail"]) == 4000
