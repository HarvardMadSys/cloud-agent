"""Sending a waiting message into the live turn, over the real store and routes.

The owner's route, the store, the worker's event and finish routes are real;
only the host's sandbox manager is a stand-in, answering the way the sandbox manager does: the
turn has the message, or it cannot have it and says why. The host's report of
where the turn took it arrives as the runner sends it, a ``user_message`` event.
What these cases pin is what the platform does with each — where the message
ends up, and that it is never sent twice or lost.

The database is required (``-m dbtest``); a missing one fails, never skips.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from tests.integration.servers.test_pending_message_queue import (
    _HOST,
    _IMAGE_DIGEST,
    _OWNER,
    Api,
    api as api,
)
from tests.support.host_calls import AnswersCalls, Asked, answers

from cloud_agent.application.messages import send_now as send_now_delivery
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent_shared.contract.manager_sessions import GIVE_INPUT
from cloud_agent_shared.shared_protocol import (
    SHARED_SANDBOX_CAPABILITY,
    mid_turn_input_capability,
)

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


class _SandboxManager(AnswersCalls):
    """The host's answer to one hand-over, and a record of what it was asked."""

    def __init__(self, answer: Any = None, *, during: Any = None) -> None:
        self.answer = {"accepted": True, "reason": None} if answer is None else answer
        #: Something that happens on the host while the hand-over is in flight.
        self.during = during
        self.calls: list[tuple[str, str, str, str]] = []

    @answers(GIVE_INPUT)
    async def take(self, asked: Asked) -> Any:
        said = asked.request
        self.calls.append((asked.path["thread_id"], said.owner, said.message_id, said.text))
        if self.during is not None:
            await self.during()
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class _ResponseLossSandboxManager(AnswersCalls):
    """A host receipt survives the control plane losing its first response."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.native_steers: list[str] = []
        self._accepted: set[str] = set()

    @answers(GIVE_INPUT)
    async def take(self, asked: Asked) -> dict[str, Any]:
        said = asked.request
        self.calls.append(said.message_id)
        if said.message_id not in self._accepted:
            self._accepted.add(said.message_id)
            self.native_steers.append(f"{said.owner}:{said.message_id}:{said.text}")
            raise SandboxManagerError(503, "response lost after acceptance")
        return {"accepted": True, "reason": None}


def _route_input_to(monkeypatch, sandbox_manager: Any | None) -> None:
    async def resolve(_host_pool: Any, _attempt_id: int) -> Any | None:
        return sandbox_manager

    monkeypatch.setattr(send_now_delivery, "sandbox_manager_for_attempt", resolve)


async def _steerable(api: Api) -> None:
    """The host now says it can hand a message to a running claude-code turn."""
    await api.store.host_pool.record_host_heartbeat(
        host=_HOST,
        capabilities=[SHARED_SANDBOX_CAPABILITY, mid_turn_input_capability("claude-code")],
        sandbox_image_digest=_IMAGE_DIGEST,
    )


async def _send_now(api: Api, thread_id: str, message: dict[str, Any]) -> Any:
    return await api.client.post(
        f"/v1/agent/threads/{thread_id}/messages/{message['id']}/send-now",
        json={"revision": message["revision"]},
    )


async def _report(
    api: Api, turn: dict[str, Any], event_type: str, payload: dict[str, Any], seq: int
) -> Any:
    """An event from the turn's stream, sent the way the runner sends it."""
    return await api.client.post(
        f"/v1/agent/worker/jobs/{turn['job_id']}/events:batch",
        json={"events": [{"event_type": event_type, "payload": payload, "event_seq": seq}]},
        headers={"Authorization": f"Bearer {turn['worker_token']}"},
    )


def _payload(value: Any) -> dict[str, Any]:
    return json.loads(value) if isinstance(value, str) else dict(value)


async def _mid_turn_rows(api: Api, job_id: str) -> tuple[list[dict], list[dict]]:
    async with api.pool.acquire() as conn:
        events = await conn.fetch(
            "SELECT id, attempt_id, seq, payload FROM agent_job_events "
            "WHERE job_id = $1 AND event_type = 'user_message' ORDER BY id",
            job_id,
        )
        rows = await conn.fetch(
            "SELECT role, content, mid_turn, source_event_id FROM agent_thread_messages "
            "WHERE job_id = $1 ORDER BY id",
            job_id,
        )
    return [dict(row) for row in events], [dict(row) for row in rows]


async def _waiting_behind_a_running_turn(api: Api, prompt: str = "also check the docs"):
    job = await api.create()
    thread_id = job["thread_id"]
    running = await api.start(job)
    sent = await api.send(thread_id, prompt)
    assert sent.status_code == 201, sent.text
    return job, thread_id, running, sent.json()["pending"]


async def test_the_turn_takes_it_before_its_next_tool_call_and_it_is_not_sent_again(
    api, monkeypatch
):
    await _steerable(api)
    sandbox_manager = _SandboxManager()
    _route_input_to(monkeypatch, sandbox_manager)
    job, thread_id, running, waiting = await _waiting_behind_a_running_turn(api)
    polled = await api.client.get(f"/v1/agent/threads/{thread_id}/messages")
    assert polled.json()["mid_turn_input_supported"] is True
    assert (await api.client.get(f"/v1/agent/jobs/{job['id']}")).json()[
        "mid_turn_input_supported"
    ] is True

    sent = await _send_now(api, thread_id, waiting)

    assert sent.status_code == 200, sent.text
    body = sent.json()
    # The turn has it; it stays ``sending`` until the turn says where it took it.
    assert (body["pending"]["state"], body["job"], body["not_delivered_reason"]) == (
        "sending",
        None,
        None,
    )
    # Given to the attempt that was running, and to nobody else.
    assert sandbox_manager.calls == [
        (thread_id, f"attempt:{running['attempt_id']}", waiting["id"], "also check the docs")
    ]
    async with api.pool.acquire() as conn:
        marker, handed_off = await conn.fetchrow(
            "SELECT send_now_requested_at, send_now_handed_off "
            "FROM agent_pending_messages WHERE id = $1",
            waiting["id"],
        )
    assert marker is not None
    assert handed_off is True
    assert [row["state"] for row in (await api.queue(thread_id))["messages"]] == ["sending"]
    assert await _mid_turn_rows(api, job["id"]) == (
        [],
        [{"role": "user", "content": "fix it", "mid_turn": False, "source_event_id": None}],
    )

    # The host reports it taken, in the turn's own stream.
    taken = {"text": "also check the docs", "pending_message_id": waiting["id"]}
    reported = await _report(api, running, "user_message", taken, seq=40)
    assert reported.status_code == 201, reported.text

    assert (await api.queue(thread_id))["messages"] == []
    events, rows = await _mid_turn_rows(api, job["id"])
    assert len(events) == 1 and events[0]["attempt_id"] == running["attempt_id"]
    assert _payload(events[0]["payload"]) == taken
    assert [(row["role"], row["content"], row["mid_turn"]) for row in rows] == [
        ("user", "fix it", False),
        ("user", "also check the docs", True),
    ]
    assert rows[1]["source_event_id"] == events[0]["id"]
    # The transcript reads it inside the turn it joined, marked as such.
    messages = (await api.thread(job["id"]))["messages"]
    assert [(message["content"], message["mid_turn"]) for message in messages] == [
        ("fix it", False),
        ("also check the docs", True),
    ]
    # The runner's retry of the same report records nothing more.
    again = await _report(api, running, "user_message", taken, seq=40)
    assert again.status_code == reported.status_code
    assert await _mid_turn_rows(api, job["id"]) == (events, rows)

    # The turn ends: the message was taken, so it is not a turn of its own.
    await api.finish(running)
    assert [turn["task_prompt"] for turn in await api.turns(thread_id)] == ["fix it"]


async def test_a_turn_that_answers_without_taking_it_sends_it_as_the_next_turn(api, monkeypatch):
    await _steerable(api)
    _route_input_to(monkeypatch, _SandboxManager())
    job, thread_id, running, waiting = await _waiting_behind_a_running_turn(api)
    assert (await _send_now(api, thread_id, waiting)).json()["pending"]["state"] == "sending"

    # No tool call came after it: the host never gave it to the model.
    await api.finish(running)

    assert [turn["task_prompt"] for turn in await api.turns(thread_id)] == [
        "fix it",
        "also check the docs",
    ]
    assert await _mid_turn_rows(api, job["id"]) == (
        [],
        [{"role": "user", "content": "fix it", "mid_turn": False, "source_event_id": None}],
    )


@pytest.mark.parametrize(("ending", "paused"), [("cancelled", "stopped"), ("failed", "failed")])
async def test_a_message_the_turn_accepted_and_never_took_is_back_in_the_queue(
    api, monkeypatch, ending, paused
):
    """Codex holds an accepted message while a command runs; a Stop or a crash drops it."""
    await _steerable(api)
    sandbox_manager = _SandboxManager()
    _route_input_to(monkeypatch, sandbox_manager)
    job, thread_id, running, waiting = await _waiting_behind_a_running_turn(api)
    held = (await _send_now(api, thread_id, waiting)).json()["pending"]
    assert held["state"] == "sending"

    # Until the turn takes it, nobody edits, removes or sends it again.
    (held,) = (await api.queue(thread_id))["messages"]
    assert (await api.edit(thread_id, held, prompt="something else")).status_code == 409
    assert (await api.delete(thread_id, held)).status_code == 409
    assert (await _send_now(api, thread_id, held)).status_code == 409
    async with api.pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_pending_messages "
            "SET send_now_requested_at = NOW() - INTERVAL '30 minutes', "
            "updated_at = NOW() - INTERVAL '20 minutes' WHERE id = $1",
            waiting["id"],
        )
    assert await send_now_delivery.recover_handoffs(api.store) == {
        "claimed": 0,
        "accepted": 0,
        "requeued": 0,
    }
    assert len(sandbox_manager.calls) == 1

    if ending == "cancelled":
        await api.client.post(f"/v1/agent/jobs/{job['id']}/cancel")
    await api.finish(running, ending)

    queue = await api.queue(thread_id)
    assert queue["queue_paused_reason"] == paused
    (message,) = queue["messages"]
    assert (message["prompt"], message["state"]) == ("also check the docs", "queued")
    assert "ended before it was known" in message["last_error"]
    assert (await _mid_turn_rows(api, job["id"]))[0] == []
    # The owner continues, and it is sent once.
    assert (await api.resume(thread_id)).status_code == 200
    assert [turn["task_prompt"] for turn in await api.turns(thread_id)] == [
        "fix it",
        "also check the docs",
    ]
    assert (await api.queue(thread_id))["messages"] == []


async def test_a_host_out_of_reach_leaves_it_waiting(api, monkeypatch):
    await _steerable(api)
    _route_input_to(monkeypatch, None)
    _job, thread_id, _running, waiting = await _waiting_behind_a_running_turn(api)

    sent = await _send_now(api, thread_id, waiting)

    assert sent.status_code == 200, sent.text
    assert sent.json()["not_delivered_reason"] == "unreachable"
    # No route means no side effect and can requeue.
    (message,) = (await api.queue(thread_id))["messages"]
    assert (message["state"], message["revision"]) == ("queued", waiting["revision"] + 3)
    assert "host was unreachable" in message["last_error"]

    # Its owner takes it out of the line to edit: held, but not refused.
    taken = await api.edit(thread_id, message, state="held")
    assert taken.status_code == 200, taken.text
    (message,) = (await api.queue(thread_id))["messages"]
    assert (message["state"], message["last_error"]) == ("held", None)


async def test_send_now_with_nothing_running_is_an_ordinary_send(api, monkeypatch):
    await _steerable(api)
    sandbox_manager = _SandboxManager()
    _route_input_to(monkeypatch, sandbox_manager)
    job, thread_id, running, waiting = await _waiting_behind_a_running_turn(api, "after the stop")
    await api.client.post(f"/v1/agent/jobs/{job['id']}/cancel")
    await api.finish(running, "cancelled")
    assert (await api.queue(thread_id))["queue_paused_reason"] == "stopped"

    sent = await _send_now(api, thread_id, waiting)

    assert sent.status_code == 200, sent.text
    body = sent.json()
    # Nothing to steer: it is the next turn, and the owner's "now" lifted the pause.
    assert body["job"]["task_prompt"] == "after the stop"
    assert sandbox_manager.calls == []
    assert (await api.queue(thread_id))["queue_paused_reason"] is None


async def test_a_turn_no_host_has_taken_yet_gets_it_once_one_has(api, monkeypatch):
    monkeypatch.setattr(send_now_delivery, "HAND_OVER_POLL_S", 0.05)
    await _steerable(api)
    sandbox_manager = _SandboxManager()
    _route_input_to(monkeypatch, sandbox_manager)
    first = await api.create()
    thread_id = first["thread_id"]
    await api.run(first)
    second = (await api.send(thread_id, "next step")).json()["job"]
    waiting = (await api.send(thread_id, "and mind the tests")).json()["pending"]

    sent = await _send_now(api, thread_id, waiting)

    # The turn is still waiting for a host: nothing to give it to yet.
    assert sent.status_code == 200, sent.text
    assert sent.json()["pending"]["state"] == "sending"
    await asyncio.sleep(0.2)
    assert sandbox_manager.calls == []

    running = await api.start(second)
    await asyncio.wait_for(asyncio.gather(*list(send_now_delivery._hand_overs)), 10)

    assert sandbox_manager.calls == [
        (thread_id, f"attempt:{running['attempt_id']}", waiting["id"], "and mind the tests")
    ]
    assert [row["state"] for row in (await api.queue(thread_id))["messages"]] == ["sending"]


async def test_restart_recovers_a_handoff_committed_before_the_target_was_claimed(api, monkeypatch):
    await _steerable(api)
    sandbox_manager = _SandboxManager()
    _route_input_to(monkeypatch, sandbox_manager)
    first = await api.create()
    thread_id = first["thread_id"]
    await api.run(first)
    target = (await api.send(thread_id, "next step")).json()["job"]
    waiting = (await api.send(thread_id, "and mind the tests")).json()["pending"]
    began = await api.store.pending_messages.begin_send_now(
        thread_id=thread_id,
        user_id=_OWNER,
        message_id=waiting["id"],
        revision=waiting["revision"],
    )
    assert began["attempt_id"] is None
    # The process that committed begin_send_now disappears here.  No request
    # task survives to observe the later host claim.
    running = await api.start(target)

    recovered = await send_now_delivery.recover_handoffs(api.store)

    assert recovered == {"claimed": 1, "accepted": 1, "requeued": 0}
    assert sandbox_manager.calls == [
        (thread_id, f"attempt:{running['attempt_id']}", waiting["id"], "and mind the tests")
    ]
    async with api.pool.acquire() as conn:
        request_marker, handed_off = await conn.fetchrow(
            "SELECT send_now_requested_at, send_now_handed_off "
            "FROM agent_pending_messages WHERE id = $1",
            waiting["id"],
        )
    assert request_marker is not None
    assert handed_off is True
    assert await send_now_delivery.recover_handoffs(api.store) == {
        "claimed": 0,
        "accepted": 0,
        "requeued": 0,
    }
    assert len(sandbox_manager.calls) == 1


async def test_competing_workers_have_one_revision_lease_winner(api, monkeypatch):
    await _steerable(api)
    sandbox_manager = _SandboxManager()
    _route_input_to(monkeypatch, sandbox_manager)
    _job, thread_id, running, waiting = await _waiting_behind_a_running_turn(api)
    began = await api.store.pending_messages.begin_send_now(
        thread_id=thread_id,
        user_id=_OWNER,
        message_id=waiting["id"],
        revision=waiting["revision"],
    )
    revision = int(began["message"]["revision"])

    outcomes = await asyncio.gather(
        send_now_delivery.deliver_handoff(api.store, message_id=waiting["id"], revision=revision),
        send_now_delivery.deliver_handoff(api.store, message_id=waiting["id"], revision=revision),
    )

    assert sum(outcome.claimed for outcome in outcomes) == 1
    assert sum(outcome.accepted for outcome in outcomes) == 1
    assert sandbox_manager.calls == [
        (thread_id, f"attempt:{running['attempt_id']}", waiting["id"], "also check the docs")
    ]


async def test_late_attempt_owner_cannot_accept_or_refuse_after_the_job_moves(api):
    await _steerable(api)
    _job, thread_id, running, waiting = await _waiting_behind_a_running_turn(api)
    began = await api.store.pending_messages.begin_send_now(
        thread_id=thread_id,
        user_id=_OWNER,
        message_id=waiting["id"],
        revision=waiting["revision"],
    )
    claimed = await api.store.pending_messages.claim_send_now_handoff(
        message_id=waiting["id"],
        revision=int(began["message"]["revision"]),
        lease_seconds=send_now_delivery.HAND_OVER_LEASE_S,
    )
    assert claimed is not None
    claimed_revision = int(claimed["message"]["revision"])
    async with api.pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET state = 'queued', current_attempt_id = NULL WHERE id = $1",
            began["job_id"],
        )

    accepted = await api.store.pending_messages.mark_send_now_handoff_accepted(
        message_id=waiting["id"],
        revision=claimed_revision,
        attempt_id=running["attempt_id"],
    )
    current = await api.store.pending_messages.return_to_queue(
        message_id=waiting["id"],
        revision=claimed_revision,
        last_error="stale refusal",
        attempt_id=running["attempt_id"],
    )

    assert accepted is False
    assert current is not None
    assert current["state"] == "sending"
    assert current["revision"] == claimed_revision
    assert current["send_now_requested_at"] is not None
    assert current["last_error"] is None


async def test_response_loss_replays_the_host_receipt_without_a_second_native_steer(
    api, monkeypatch
):
    await _steerable(api)
    sandbox_manager = _ResponseLossSandboxManager()
    _route_input_to(monkeypatch, sandbox_manager)
    _job, thread_id, _running, waiting = await _waiting_behind_a_running_turn(api)

    sent = await _send_now(api, thread_id, waiting)

    assert sent.status_code == 200, sent.text
    assert sent.json()["not_delivered_reason"] is None
    assert sent.json()["pending"]["state"] == "sending"
    assert len(sandbox_manager.native_steers) == 1
    # A lost sandbox manager response is uncertain: the message stays leased,
    # with no error, until recovery can replay its message ID.
    (message,) = (await api.queue(thread_id))["messages"]
    assert (message["state"], message["revision"]) == ("sending", waiting["revision"] + 2)
    assert message["last_error"] is None
    async with api.pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_pending_messages "
            "SET send_now_requested_at = NOW() - INTERVAL '3 minutes', "
            "updated_at = NOW() - INTERVAL '2 minutes' WHERE id = $1",
            waiting["id"],
        )

    recovered = await send_now_delivery.recover_handoffs(api.store)

    assert recovered == {"claimed": 1, "accepted": 1, "requeued": 0}
    assert sandbox_manager.calls == [waiting["id"], waiting["id"]]
    assert len(sandbox_manager.native_steers) == 1
    async with api.pool.acquire() as conn:
        request_marker, handed_off = await conn.fetchrow(
            "SELECT send_now_requested_at, send_now_handed_off "
            "FROM agent_pending_messages WHERE id = $1",
            waiting["id"],
        )
    assert request_marker is not None
    assert handed_off is True


async def test_recovery_requeues_a_target_that_never_acquired_a_host_with_status(api):
    await _steerable(api)
    first = await api.create()
    thread_id = first["thread_id"]
    await api.run(first)
    _target = (await api.send(thread_id, "next step")).json()["job"]
    waiting = (await api.send(thread_id, "and mind the tests")).json()["pending"]
    began = await api.store.pending_messages.begin_send_now(
        thread_id=thread_id,
        user_id=_OWNER,
        message_id=waiting["id"],
        revision=waiting["revision"],
    )
    assert began["attempt_id"] is None
    async with api.pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_pending_messages "
            "SET send_now_requested_at = NOW() - INTERVAL '11 minutes', "
            "updated_at = NOW() - INTERVAL '11 minutes' WHERE id = $1",
            waiting["id"],
        )

    recovered = await send_now_delivery.recover_handoffs(api.store)

    assert recovered == {"claimed": 0, "accepted": 0, "requeued": 1}
    (message,) = (await api.queue(thread_id))["messages"]
    assert message["state"] == "queued"
    assert message["revision"] == waiting["revision"] + 2
    assert "did not acquire a host within ten minutes" in message["last_error"]


async def _handed_over() -> None:
    """What a request leaves to the background is done."""
    while waiting := [task for task in send_now_delivery._hand_overs if not task.done()]:
        await asyncio.wait_for(asyncio.gather(*waiting), 10)


async def _sent_into_a_starting_turn(api: Api, prompt: str):
    """A claimed turn whose agent has not started, and a message waiting behind it."""
    first = await api.create()
    thread_id = first["thread_id"]
    await api.run(first)
    turn = (await api.send(thread_id, "next step")).json()["job"]
    claim = await api.claim(turn["id"])
    return thread_id, turn, claim, (await api.send(thread_id, prompt)).json()["pending"]


async def _hand_back(api: Api, claim: dict[str, Any], how: str) -> None:
    """The attempt gives its turn back before its agent started, and another may take it."""
    if how == "released":
        response = await api.client.post(
            f"/v1/agent/worker/jobs/{claim['job_id']}/release",
            json={"reason": "sandbox_busy"},
            headers={"Authorization": f"Bearer {claim['worker_token']}"},
        )
        assert response.status_code == 200, response.text
        await api.pool.execute("UPDATE agent_jobs SET claim_retry_at = NULL")
        return
    await api.pool.execute(
        "UPDATE agent_attempts SET lease_expires_at = NOW() - INTERVAL '1 second' WHERE id = $1",
        claim["attempt_id"],
    )
    (action,) = await api.store.attempt_commands.reap_expired()
    assert action["action"] == "queued"


@pytest.mark.parametrize("how", ["released", "lease_expired"])
async def test_a_turn_handed_back_takes_its_message_to_the_next_attempt(api, monkeypatch, how):
    await _steerable(api)
    host = _SandboxManager()
    _route_input_to(monkeypatch, host)
    thread_id, turn, claim, waiting = await _sent_into_a_starting_turn(api, "mind the tests")
    assert (await _send_now(api, thread_id, waiting)).json()["pending"]["state"] == "sending"
    await _handed_over()
    await _hand_back(api, claim, how)
    # No attempt runs the turn, so nothing can take the message yet.
    assert (await send_now_delivery.recover_handoffs(api.store))["claimed"] == 0

    running = await api.start(turn)
    recovered = await send_now_delivery.recover_handoffs(api.store)

    assert recovered == {"claimed": 1, "accepted": 1, "requeued": 0}
    assert [call[1] for call in host.calls] == [
        f"attempt:{claim['attempt_id']}",
        f"attempt:{running['attempt_id']}",
    ]
    assert (await send_now_delivery.recover_handoffs(api.store))["claimed"] == 0
    taken = {"text": waiting["prompt"], "pending_message_id": waiting["id"]}
    assert (await _report(api, running, "user_message", taken, 1)).status_code == 201
    await api.finish(running)
    assert [row["task_prompt"] for row in await api.turns(thread_id)] == ["fix it", "next step"]
    assert (await api.queue(thread_id))["messages"] == []


@pytest.mark.parametrize(
    "late",
    [
        {"accepted": True, "reason": None},
        {"accepted": False, "reason": "turn_ended"},
        SandboxManagerError(503, "answer lost"),
    ],
    ids=["accepted", "refused", "lost"],
)
async def test_a_late_answer_for_the_attempt_before_does_not_count(api, monkeypatch, late):
    await _steerable(api)
    thread_id, turn, claim, waiting = await _sent_into_a_starting_turn(api, "mind the tests")
    host = _SandboxManager(late, during=lambda: _hand_back(api, claim, "released"))
    _route_input_to(monkeypatch, host)

    sent = await _send_now(api, thread_id, waiting)

    assert (sent.status_code, sent.json()["pending"]["state"]) == (200, "sending")
    await _handed_over()
    running = await api.start(turn)
    host = _SandboxManager()
    _route_input_to(monkeypatch, host)
    recovered = await send_now_delivery.recover_handoffs(api.store)
    assert recovered == {"claimed": 1, "accepted": 1, "requeued": 0}
    assert [call[1] for call in host.calls] == [f"attempt:{running['attempt_id']}"]


class _SlowerWithTheFirst(_SandboxManager):
    """Records what arrives, "one" later than what is asked for after it."""

    def __init__(self, lose: str = "") -> None:
        super().__init__(during=self._work)
        self.arrived: list[str] = []
        self.lose = lose

    async def _work(self) -> None:
        text = self.calls[-1][3]
        await asyncio.sleep(0.2 if text == "one" else 0)
        self.arrived.append(text)
        if text == self.lose:
            self.lose = ""
            raise SandboxManagerError(503, "answer lost")


async def _press_both(api: Api, thread_id: str, *, gap: float = 0.05) -> None:
    """Send "one" and then "two" into the turn, the second before the first is delivered."""
    one = (await api.send(thread_id, "one")).json()["pending"]
    two = (await api.send(thread_id, "two")).json()["pending"]
    first = asyncio.create_task(_send_now(api, thread_id, one))
    await asyncio.sleep(gap)
    answers = [await _send_now(api, thread_id, two), await first]
    assert [answer.json()["pending"]["state"] for answer in answers] == ["sending"] * 2


@pytest.mark.parametrize("state", ["running", "waiting_for_a_host"])
async def test_messages_sent_now_reach_the_turn_in_the_order_they_were_sent(
    api, monkeypatch, state
):
    await _steerable(api)
    host = _SlowerWithTheFirst()
    _route_input_to(monkeypatch, host)
    first = await api.create()
    if state == "running":
        await api.start(first)
        await _press_both(api, first["thread_id"])
    else:
        await api.run(first)
        turn = (await api.send(first["thread_id"], "next step")).json()["job"]
        await _press_both(api, first["thread_id"])
        await api.start(turn)
    await _handed_over()

    assert host.arrived == ["one", "two"]


async def test_messages_of_a_turn_handed_back_keep_their_order(api, monkeypatch):
    await _steerable(api)
    host = _SlowerWithTheFirst()
    _route_input_to(monkeypatch, host)
    thread_id, turn, claim, _ = await _sent_into_a_starting_turn(api, "later")
    await _press_both(api, thread_id)
    await _handed_over()
    await _hand_back(api, claim, "released")
    await api.start(turn)

    recovered = await send_now_delivery.recover_handoffs(api.store)

    assert recovered == {"claimed": 2, "accepted": 2, "requeued": 0}
    assert host.arrived == ["one", "two"] * 2


async def test_a_message_waits_for_the_lost_answer_of_the_one_before(api, monkeypatch):
    await _steerable(api)
    host = _SlowerWithTheFirst(lose="one")
    _route_input_to(monkeypatch, host)
    first = await api.create()
    await api.start(first)
    await _press_both(api, first["thread_id"])
    await _handed_over()
    # Another process may still wait for that answer.
    assert (await send_now_delivery.recover_handoffs(api.store))["claimed"] == 0
    assert host.arrived == ["one"]

    await api.pool.execute(
        "UPDATE agent_pending_messages SET updated_at = NOW() - INTERVAL '2 minutes', "
        "send_now_requested_at = send_now_requested_at - INTERVAL '3 minutes'"
    )
    recovered = await send_now_delivery.recover_handoffs(api.store)

    assert recovered == {"claimed": 2, "accepted": 2, "requeued": 0}
    assert host.arrived == ["one", "one", "two"]


@pytest.mark.parametrize(
    ("sent", "given_back", "why"),
    [
        (11, 0, None),
        (30, 11, "did not acquire a host within ten minutes"),
        (61, 1, "no host kept the target turn for an hour"),
    ],
)
async def test_a_message_waits_for_the_next_host_from_when_the_last_gave_the_turn_back(
    api, monkeypatch, sent, given_back, why
):
    await _steerable(api)
    _route_input_to(monkeypatch, _SandboxManager())
    thread_id, turn, claim, waiting = await _sent_into_a_starting_turn(api, "mind the tests")
    assert (await _send_now(api, thread_id, waiting)).json()["pending"]["state"] == "sending"
    await _handed_over()
    await api.pool.execute(
        "UPDATE agent_pending_messages SET send_now_requested_at = NOW() - $1 * INTERVAL '1 minute'",
        sent,
    )
    await _hand_back(api, claim, "released")
    await api.pool.execute(
        "UPDATE agent_attempts SET finished_at = finished_at - $1 * INTERVAL '1 minute' "
        "WHERE id = $2",
        given_back,
        claim["attempt_id"],
    )

    recovered = await send_now_delivery.recover_handoffs(api.store)

    assert recovered == {"claimed": 0, "accepted": 0, "requeued": 1 if why else 0}
    (message,) = (await api.queue(thread_id))["messages"]
    assert message["state"] == ("queued" if why else "sending")
    if why:
        assert why in message["last_error"]
        return
    await api.start(turn)
    assert (await send_now_delivery.recover_handoffs(api.store))["accepted"] == 1


@pytest.mark.parametrize("operation", ["claim", "accept", "return"])
async def test_send_now_authority_rechecks_expiry_after_a_plain_attempt_row_lock(
    api, operation: str
):
    await _steerable(api)
    _job, thread_id, running, waiting = await _waiting_behind_a_running_turn(api)
    began = await api.store.pending_messages.begin_send_now(
        thread_id=thread_id,
        user_id=_OWNER,
        message_id=waiting["id"],
        revision=waiting["revision"],
    )
    revision = int(began["message"]["revision"])
    if operation != "claim":
        claimed = await api.store.pending_messages.claim_send_now_handoff(
            message_id=waiting["id"],
            revision=revision,
            lease_seconds=send_now_delivery.HAND_OVER_LEASE_S,
        )
        assert claimed is not None
        revision = int(claimed["message"]["revision"])
    async with api.pool.acquire() as setup:
        await setup.execute(
            "UPDATE agent_attempts "
            "SET lease_expires_at = clock_timestamp() + INTERVAL '400 milliseconds' "
            "WHERE id = $1",
            running["attempt_id"],
        )

    pending = None
    async with api.pool.acquire() as blocker, blocker.transaction():
        blocker_pid = await blocker.fetchval("SELECT pg_backend_pid()")
        await blocker.fetchval(
            "SELECT id FROM agent_attempts WHERE id = $1 FOR UPDATE",
            running["attempt_id"],
        )
        if operation == "claim":
            pending = asyncio.create_task(
                api.store.pending_messages.claim_send_now_handoff(
                    message_id=waiting["id"],
                    revision=revision,
                    lease_seconds=send_now_delivery.HAND_OVER_LEASE_S,
                )
            )
        elif operation == "accept":
            pending = asyncio.create_task(
                api.store.pending_messages.mark_send_now_handoff_accepted(
                    message_id=waiting["id"],
                    revision=revision,
                    attempt_id=running["attempt_id"],
                )
            )
        else:
            pending = asyncio.create_task(
                api.store.pending_messages.return_to_queue(
                    message_id=waiting["id"],
                    revision=revision,
                    last_error="too late",
                    attempt_id=running["attempt_id"],
                )
            )
        blocked = False
        for _ in range(3000):
            blocked = await blocker.fetchval(
                "SELECT EXISTS (SELECT 1 FROM pg_locks "
                "WHERE NOT granted AND $1 = ANY(pg_blocking_pids(pid)))",
                blocker_pid,
            )
            if blocked:
                break
            await asyncio.sleep(0.01)
        assert blocked, f"send-now {operation} did not wait on the attempt row lock"
        await asyncio.sleep(0.55)

    assert pending is not None
    result = await asyncio.wait_for(pending, timeout=30)
    if operation == "accept":
        assert result is False
    elif operation == "claim":
        assert result is None
    else:
        assert result is not None and result["state"] == "sending"
    current = (await api.queue(thread_id))["messages"][0]
    assert current["state"] == "sending"
    assert current["revision"] == revision
    async with api.pool.acquire() as conn:
        request_marker, handed_off = await conn.fetchrow(
            "SELECT send_now_requested_at, send_now_handed_off "
            "FROM agent_pending_messages WHERE id = $1",
            waiting["id"],
        )
    assert request_marker is not None
    assert handed_off is False


async def test_attempt_expiry_during_sandbox_manager_io_leaves_recovery_the_receipt(
    api, monkeypatch
):
    """A sandbox manager answer after attempt expiry cannot acknowledge durable delivery."""
    await _steerable(api)
    _job, thread_id, running, waiting = await _waiting_behind_a_running_turn(api)

    async def expire_attempt() -> None:
        async with api.pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_attempts SET lease_expires_at = NOW() - INTERVAL '1 second' "
                "WHERE id = $1",
                running["attempt_id"],
            )

    sandbox_manager = _SandboxManager(during=expire_attempt)
    _route_input_to(monkeypatch, sandbox_manager)

    sent = await _send_now(api, thread_id, waiting)

    assert sent.status_code == 200, sent.text
    assert sent.json()["pending"]["state"] == "sending"
    assert len(sandbox_manager.calls) == 1
    # Neither an accepted nor refused response from an expired attempt is a
    # durable receipt. Once the handoff lease is reclaimable, recovery does not
    # replay to that attempt, and leaves the message until its turn has ended.
    async with api.pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_pending_messages "
            "SET updated_at = NOW() - INTERVAL '2 minutes' WHERE id = $1",
            waiting["id"],
        )
    recovered = await send_now_delivery.recover_handoffs(api.store)

    assert recovered == {"claimed": 0, "accepted": 0, "requeued": 0}
    (message,) = (await api.queue(thread_id))["messages"]
    assert message["state"] == "sending"

    (reaped,) = await api.store.attempt_commands.reap_expired()
    assert reaped["action"] == "failed"
    recovered = await send_now_delivery.recover_handoffs(api.store)

    assert recovered == {"claimed": 0, "accepted": 0, "requeued": 1}
    assert len(sandbox_manager.calls) == 1
    (message,) = (await api.queue(thread_id))["messages"]
    assert message["state"] == "queued"
    assert "target turn ended" in message["last_error"]


@pytest.mark.parametrize(
    ("turn", "message", "deleted", "joins"),
    [
        ([], ["notes"], [], False),
        (["notes"], [], [], False),
        (["notes"], ["notes", "style"], [], False),
        (["notes", "style"], ["style", "notes"], [], True),
        (["notes"], None, [], True),
        # The web app leaves a deleted skill out, since a message can no longer name it.
        (["notes", "style"], ["style"], ["notes"], True),
        (["notes", "style"], [], ["notes"], False),
    ],
    ids=["chosen", "dropped", "added", "same", "not-named", "deleted-since", "dropped-another"],
)
async def test_a_message_never_steers_into_a_turn_without_its_skills(
    api, monkeypatch, turn, message, deleted, joins
):
    """The turn got its skills with its prompt, so others would be dropped without a word."""
    await _steerable(api)
    sandbox_manager = _SandboxManager()
    _route_input_to(monkeypatch, sandbox_manager)
    skills = {
        name: (
            await api.store.skills.create_skill(
                user_id=_OWNER,
                values={
                    "name": name,
                    "description": name,
                    "instructions": f"Use {name}.",
                    "source": "created",
                },
            )
        )["id"]
        for name in ("notes", "style")
    }
    job = await api.create(skill_ids=[skills[name] for name in turn])
    running = await api.start(job)
    for name in deleted:
        await api.store.skills.delete_skill(user_id=_OWNER, skill_id=skills[name], revision=1)
    chosen = {} if message is None else {"skill_ids": [skills[name] for name in message]}
    waiting = (await api.send(job["thread_id"], "and this", **chosen)).json()["pending"]

    sent = await _send_now(api, job["thread_id"], waiting)

    if joins:
        assert sent.status_code == 200, sent.text
        assert len(sandbox_manager.calls) == 1
        return
    assert sent.status_code == 409, sent.text
    assert sent.json()["detail"]["error"]["type"] == "send_now_skill_mismatch"
    assert sandbox_manager.calls == []
    # It runs next, as a turn of its own with the skills it chose.
    await api.finish(running)
    following = (await api.turns(job["thread_id"]))[-1]
    assert following["task_prompt"] == "and this"
    snapshots = await api.pool.fetchval(
        "SELECT skills::text FROM agent_jobs WHERE id = $1", following["id"]
    )
    assert {skill["name"] for skill in json.loads(snapshots)} == set(message)


async def test_send_now_refuses_what_it_cannot_do_and_leaves_the_message_as_it_was(
    api, monkeypatch
):
    sandbox_manager = _SandboxManager()
    _route_input_to(monkeypatch, sandbox_manager)

    # A live turn whose host cannot take a message mid-turn.
    job = await api.create()
    thread_id = job["thread_id"]
    early = (await api.send(thread_id, "too early")).json()["pending"]
    refused = await _send_now(api, thread_id, early)
    assert refused.status_code == 409
    assert refused.json()["detail"]["error"]["type"] == "mid_turn_input_unsupported"

    await api.start(job)
    await _steerable(api)
    # Uploads start a turn of their own.
    upload = await api.store.attachments.create_attachment(
        user_id=_OWNER, path="notes.txt", content=b"notes", content_type="text/plain"
    )
    with_file = (await api.send(thread_id, "read this", attachment_ids=[upload["id"]])).json()[
        "pending"
    ]
    refused = await _send_now(api, thread_id, with_file)
    assert refused.status_code == 409
    assert refused.json()["detail"]["error"]["type"] == "send_now_has_attachments"

    # A stale revision gets the message as it is now.
    stale = await _send_now(api, thread_id, {**early, "revision": early["revision"] + 5})
    assert stale.status_code == 409
    assert stale.json()["detail"]["error"]["type"] == "revision_conflict"
    assert stale.json()["detail"]["error"]["current"]["id"] == early["id"]

    # A message being edited is the owner's to save first.
    held = (await api.edit(thread_id, early, state="held")).json()["pending"]
    refused = await _send_now(api, thread_id, held)
    assert refused.status_code == 409
    assert refused.json()["detail"]["error"]["type"] == "not_editable"

    # A turn being stopped takes nothing more.
    later = (await api.send(thread_id, "while it stops")).json()["pending"]
    polled = await api.client.get(f"/v1/agent/threads/{thread_id}/messages")
    assert polled.json()["mid_turn_input_supported"] is True
    await api.client.post(f"/v1/agent/jobs/{job['id']}/cancel")
    polled = await api.client.get(f"/v1/agent/threads/{thread_id}/messages")
    assert polled.json()["mid_turn_input_supported"] is False
    refused = await _send_now(api, thread_id, later)
    assert refused.status_code == 409
    assert refused.json()["detail"]["error"]["type"] == "not_running"

    assert sandbox_manager.calls == []
    queue = await api.queue(thread_id)
    assert [(row["prompt"], row["state"]) for row in queue["messages"]] == [
        ("too early", "held"),
        ("read this", "queued"),
        ("while it stops", "queued"),
    ]


async def test_a_turn_ending_while_the_message_is_handed_over_sends_it_next_once(api, monkeypatch):
    await _steerable(api)
    job, thread_id, running, waiting = await _waiting_behind_a_running_turn(api)
    # The turn ends on the host while the hand-over is in flight, without
    # having taken it: its ending's settlement puts it back in line and sends it.
    sandbox_manager = _SandboxManager(during=lambda: api.finish(running))
    _route_input_to(monkeypatch, sandbox_manager)

    sent = await _send_now(api, thread_id, waiting)

    assert sent.status_code == 200, sent.text
    assert [turn["task_prompt"] for turn in await api.turns(thread_id)] == [
        "fix it",
        "also check the docs",
    ]
    assert (await api.queue(thread_id))["messages"] == []
    _events, rows = await _mid_turn_rows(api, job["id"])
    assert [row["content"] for row in rows] == ["fix it"]


async def test_a_message_taken_before_the_target_finishes_is_never_dispatched_again(
    api, monkeypatch
):
    await _steerable(api)
    job, thread_id, running, waiting = await _waiting_behind_a_running_turn(api)

    async def take_then_finish() -> None:
        taken = {
            "text": "also check the docs",
            "pending_message_id": waiting["id"],
        }
        reported = await _report(api, running, "user_message", taken, seq=40)
        assert reported.status_code == 201, reported.text
        await api.finish(running)

    sandbox_manager = _SandboxManager(during=take_then_finish)
    _route_input_to(monkeypatch, sandbox_manager)

    sent = await _send_now(api, thread_id, waiting)

    assert sent.status_code == 200, sent.text
    assert sent.json()["pending"] is None
    assert [turn["task_prompt"] for turn in await api.turns(thread_id)] == ["fix it"]
    assert (await api.queue(thread_id))["messages"] == []
    events, rows = await _mid_turn_rows(api, job["id"])
    assert len(events) == 1
    assert [(row["content"], row["mid_turn"]) for row in rows] == [
        ("fix it", False),
        ("also check the docs", True),
    ]
    assert sandbox_manager.calls == [
        (thread_id, f"attempt:{running['attempt_id']}", waiting["id"], "also check the docs")
    ]


async def test_a_turn_that_ended_before_taking_it_sends_it_next_at_once(api, monkeypatch):
    await _steerable(api)
    _job, thread_id, running, waiting = await _waiting_behind_a_running_turn(api)
    _route_input_to(
        monkeypatch,
        _SandboxManager(
            {"accepted": False, "reason": "turn_ended"}, during=lambda: api.finish(running)
        ),
    )

    sent = await _send_now(api, thread_id, waiting)

    assert sent.status_code == 200, sent.text
    assert sent.json()["not_delivered_reason"] == "turn_ended"
    # Back in line with nothing running: it is the next turn, now.
    assert [turn["task_prompt"] for turn in await api.turns(thread_id)] == [
        "fix it",
        "also check the docs",
    ]


_CONN_A = "mconn_" + "a" * 32


@pytest.mark.parametrize(
    ("message", "live", "steers"),
    [
        # No model named: it inherits the live turn's, whatever its source.
        ((None, None), ("glm-5.1", _CONN_A), True),
        # The same model from the same source.
        (("glm-5.1", _CONN_A), ("glm-5.1", _CONN_A), True),
        # The same id from another source is another choice, billed elsewhere.
        (("glm-5.1", _CONN_A), ("glm-5.1", None), False),
        # Another model from the same source.
        (("glm-4.6", None), ("glm-5.1", None), False),
    ],
)
async def test_a_message_never_steers_into_a_turn_on_another_model_or_source(
    api, monkeypatch, message, live, steers
):
    """F3: the storage boundary refuses it; the message waits for its own turn."""
    await _steerable(api)
    sandbox_manager = _SandboxManager()
    _route_input_to(monkeypatch, sandbox_manager)
    job, thread_id, _running, waiting = await _waiting_behind_a_running_turn(api)
    async with api.pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET model = $2, model_connection_id = $3 WHERE id = $1",
            job["id"],
            *live,
        )
        revision = await conn.fetchval(
            "UPDATE agent_pending_messages SET model = $2, model_connection_id = $3 "
            "WHERE id = $1 RETURNING revision",
            waiting["id"],
            *message,
        )

    sent = await _send_now(api, thread_id, {**waiting, "revision": revision})

    if steers:
        assert sent.status_code == 200, sent.text
        assert len(sandbox_manager.calls) == 1
        return
    assert sent.status_code == 409, sent.text
    assert sent.json()["detail"]["error"]["type"] == "send_now_model_mismatch"
    assert sandbox_manager.calls == []
    async with api.pool.acquire() as conn:
        kept = await conn.fetchrow(
            "SELECT state, model, model_connection_id, send_now_job_id "
            "FROM agent_pending_messages WHERE id = $1",
            waiting["id"],
        )
    # Still waiting for its own turn, on its own model and source.
    assert tuple(kept) == ("queued", *message, None)
