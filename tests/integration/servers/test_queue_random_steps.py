"""Random owner, host and maintenance steps, held against what the owner was promised.

A run picks steps from a fixed seed and drives them through the real routes and store. After every
step nothing may contradict itself; at the end each accepted message ran once, in order, and every
conversation takes and runs another one. A failure prints the steps before it, and its seed
repeats them.
"""

from __future__ import annotations

import asyncio
import random
from typing import Any

import pytest
from tests.integration.servers.test_pending_message_queue import (
    _HOST,
    _IMAGE_DIGEST,
    Api,
    _claim_body,
    api as api,
)
from tests.support.due_chats import advance_due
from tests.support.host_calls import AnswersCalls, Asked, answers

from cloud_agent.application.detached_work import finish_detached_work
from cloud_agent.application.messages import send_now as send_now_delivery
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent_shared.contract.manager_sessions import GIVE_INPUT, STOP_TURN
from cloud_agent_shared.shared_protocol import (
    FORK_HELPER,
    SHARED_SANDBOX_CAPABILITY,
    SHARED_SANDBOX_HELPER_PINS,
    mid_turn_input_capability,
)

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

#: How often each step is picked, by its method's name.
STEPS = {
    "create": 3,
    "send": 14,
    "edit": 6,
    "delete": 4,
    "send_now": 10,
    "resume": 4,
    "stop": 7,
    "archive": 2,
    "write_goal": 7,
    "claim": 16,
    "start_agent": 8,
    "finish": 9,
    "hand_back": 8,
    "lose_lease": 1,
    "agent_takes": 22,
    "agent_reports": 7,
    "maintain": 10,
}

#: Steps after which another turn may follow a Stop: the owner asked for one.
OWNER_ASKS = {"create", "send", "send_now", "resume", "write_goal"}

#: What no step may leave behind, and the query that finds it.
CONTRADICTIONS = {
    "a pause with nothing waiting": """
        SELECT id FROM agent_threads t WHERE queue_paused_reason IS NOT NULL
        AND NOT EXISTS (SELECT 1 FROM agent_pending_messages p WHERE p.thread_id = t.id)""",
    "a message handed over to an attempt that is not running its turn": """
        SELECT p.id FROM agent_pending_messages p JOIN agent_jobs j ON j.id = p.send_now_job_id
        WHERE p.send_now_handed_off AND j.state = 'queued'""",
    "an active goal with nothing to come": """
        SELECT id FROM agent_threads t WHERE goal_state = 'active'
        AND NOT EXISTS (SELECT 1 FROM agent_jobs j
                        WHERE j.thread_id = t.id AND j.state IN ('queued', 'running'))
        AND NOT EXISTS (SELECT 1 FROM agent_goal_wakeups w
                        WHERE w.thread_id = t.id AND w.state = 'pending')""",
}

#: What may not remain once every turn has ended.
LEFTOVERS = {
    "a turn that never ended": "SELECT id FROM agent_jobs WHERE state IN ('queued', 'running')",
    "a message still being handed over": """
        SELECT id FROM agent_pending_messages WHERE state = 'sending'""",
    "a queue that stands still for no reason": """
        SELECT t.id FROM agent_threads t WHERE queue_paused_reason IS NULL AND archived_at IS NULL
        AND (SELECT p.state FROM agent_pending_messages p WHERE p.thread_id = t.id
             ORDER BY p.position LIMIT 1) = 'queued'""",
}
#: What can still move by itself. A wakeup that waits for no turn may be in the hands of another
#: loop, which can start a round between this look and the next.
STILL_MOVING = f"""
    {LEFTOVERS["a turn that never ended"]}
    UNION ALL SELECT id FROM agent_goal_wakeups
    WHERE state = 'pending' AND waiting_job_id IS NULL"""


class _Host(AnswersCalls):
    """Holds a message for the attempt it names until that attempt's agent takes it."""

    def __init__(self, rng: random.Random) -> None:
        self.rng = rng
        self.held: dict[int, dict[str, str]] = {}

    @answers(STOP_TURN)
    async def stop(self, _asked: Asked) -> dict[str, Any]:
        return {"interrupted": True}

    @answers(GIVE_INPUT)
    async def take(self, asked: Asked) -> dict[str, Any]:
        attempt = int(asked.request.owner.removeprefix("attempt:"))
        message_id = asked.request.message_id
        await asyncio.sleep(self.rng.choice([0, 0.01]))
        if message_id in self.held.get(attempt, {}):
            return {"accepted": True, "reason": None}
        roll = self.rng.random()
        if roll < 0.2:
            return {"accepted": False, "reason": self.rng.choice(["turn_ended", "process_gone"])}
        if roll < 0.3:
            raise SandboxManagerError(503, "refused before it arrived")
        self.held.setdefault(attempt, {})[message_id] = asked.request.text
        if roll < 0.45:
            raise SandboxManagerError(503, "answer lost")
        return {"accepted": True, "reason": None}


class _World:
    def __init__(self, api: Api, rng: random.Random, host: _Host) -> None:
        self.api, self.rng, self.host = api, rng, host
        self.names = 0
        self.claims: dict[str, dict[str, Any]] = {}
        #: The conversation and the last accepted text of each message that had to wait.
        self.waited: dict[str, tuple[str, str]] = {}
        #: The same of each that was a turn at once.
        self.direct: list[tuple[str, str]] = []
        self.deleted: set[str] = set()
        #: The newest turn of each conversation the owner stopped, until they ask for more.
        self.stopped: dict[str, str] = {}
        #: When each message was last sent into a turn, and those numbers in the order in which
        #: each attempt's agent took the messages.
        self.pressed: dict[str, int] = {}
        self.taken: dict[int, list[int]] = {}

    def name(self, kind: str) -> str:
        self.names += 1
        return f"{kind}{self.names}"

    async def thread(self) -> str:
        rows = await self.api.pool.fetch("SELECT id FROM agent_threads ORDER BY created_at, id")
        return self.rng.choice(rows)["id"]

    async def message(self) -> dict[str, Any] | None:
        rows = await self.api.pool.fetch(
            "SELECT id, thread_id, revision FROM agent_pending_messages ORDER BY thread_id, position"
        )
        return dict(self.rng.choice(rows)) if rows else None

    async def latest(self, thread_id: str) -> Any:
        return await self.api.pool.fetchrow(
            "SELECT id, state FROM agent_jobs WHERE thread_id = $1 ORDER BY turn_no DESC LIMIT 1",
            thread_id,
        )

    def claimed(self, *, admitted: bool | None = None) -> dict[str, Any] | None:
        found = [
            claim for claim in self.claims.values() if admitted in (None, bool(claim["admitted"]))
        ]
        return self.rng.choice(found) if found else None

    @staticmethod
    def answered(response: Any, *refusals: int) -> bool:
        """Whether a request was granted; one of ``refusals`` is an answer too."""
        assert response.status_code in (200, 201, *refusals), response.text
        return response.status_code in (200, 201)

    # -- the owner

    async def create(self) -> None:
        goal = {"objective": "it works", "max_rounds": 2}
        fields = {"goal": goal} if self.rng.random() < 0.4 else {}
        await self.api.create(self.name("task "), **fields)

    async def send(self) -> None:
        thread_id, prompt = await self.thread(), self.name("message ")
        times = 2 if self.rng.random() < 0.15 else 1
        for _ in range(times):  # a repeat under the same key is the same message
            response = await self.api.send(thread_id, prompt, key=prompt)
            if not self.answered(response, 409):
                return
        if times == 1 and response.json()["pending"]:
            self.waited[response.json()["pending"]["id"]] = (thread_id, prompt)
        elif times == 1:
            self.direct.append((thread_id, prompt))
        else:
            waiting = (await self.api.queue(thread_id))["messages"]
            here = [row["id"] for row in waiting if row["prompt"] == prompt]
            assert len(here) <= 1, "a repeated send waits twice"
            if here:
                self.waited[here[0]] = (thread_id, prompt)
            else:
                self.direct.append((thread_id, prompt))
        self.stopped.pop(thread_id, None)

    async def edit(self) -> None:
        if message := await self.message():
            text = self.name("edited ")
            changes = self.rng.choice(
                [{"state": "held"}, {"state": "queued"}, {"state": "queued", "prompt": text}]
            )
            response = await self.api.edit(message["thread_id"], message, **changes)
            if self.answered(response, 404, 409) and "prompt" in changes:
                self.waited[message["id"]] = (message["thread_id"], text)

    async def delete(self) -> None:
        if message := await self.message():
            response = await self.api.delete(message["thread_id"], message)
            if self.answered(response, 404, 409):
                self.deleted.add(message["id"])

    async def send_now(self) -> None:
        message = await self.message()
        if message is None:
            return
        await self._press(message)
        if self.rng.random() < 0.4:
            for another in (await self.api.queue(message["thread_id"]))["messages"]:
                if another["state"] == "queued":
                    await self._press(another | {"thread_id": message["thread_id"]})

    async def _press(self, message: dict[str, Any]) -> None:
        if (await self.latest(message["thread_id"]))["state"] == "queued":
            return  # The route waits for a host then; test_pending_message_send_now.py has that.
        response = await self.api.client.post(
            f"/v1/tasks/{message['thread_id']}/messages/{message['id']}/send-now",
            json={"revision": message["revision"]},
        )
        if self.answered(response, 404, 409):
            # With nothing running, it also ends the pause that a Stop left.
            self.stopped.pop(message["thread_id"], None)
            self.names += 1
            self.pressed[message["id"]] = self.names

    async def resume(self) -> None:
        thread_id = await self.thread()
        if self.answered(await self.api.resume(thread_id), 409):
            self.stopped.pop(thread_id, None)

    async def stop(self) -> None:
        thread_id = await self.thread()
        turn = await self.latest(thread_id)
        self.answered(await self.api.client.post(f"/v1/turns/{turn['id']}/cancel"))
        if turn["state"] in ("queued", "running"):
            self.stopped[thread_id] = turn["id"]

    async def archive(self) -> None:
        turn = await self.latest(await self.thread())
        archived = self.rng.choice([True, False, False])
        response = await self.api.client.patch(
            f"/v1/tasks/{turn['id']}", json={"archived": archived}
        )
        self.answered(response, 409)

    async def write_goal(self) -> None:
        thread_id = await self.thread()
        step = self.rng.choice(["put", "pause", "resume", "clear"])
        url = f"/v1/tasks/{thread_id}/goal"
        if step == "put":
            goal = {"objective": self.rng.choice(["a", "b"]), "max_rounds": self.rng.choice([1, 3])}
            response = await self.api.client.put(url, json={"goal": goal})
        elif step == "clear":
            response = await self.api.client.delete(url)
        else:
            response = await self.api.client.post(f"{url}/{step}")
        if self.answered(response, 404, 409) and step in ("put", "resume"):
            self.stopped.pop(thread_id, None)

    # -- the host

    async def _worker(self, claim: dict[str, Any], path: str, body: dict[str, Any]) -> bool:
        """What the runner sends; 409 once the attempt is no longer the turn's."""
        response = await self.api.client.post(
            f"/v1/agent/worker/jobs/{claim['job_id']}/{path}",
            json=body,
            headers={"Authorization": f"Bearer {claim['worker_token']}"},
        )
        return self.answered(response, 401, 409)

    async def claim(self) -> None:
        response = await self.api.client.post("/v1/agent/worker/claim", json=_claim_body("w"))
        assert self.answered(response)
        if claim := response.json():
            self.claims[claim["job_id"]] = claim | {"started": False, "admitted": False}

    async def start_agent(self) -> None:
        waiting = [claim for claim in self.claims.values() if not claim["started"]]
        if waiting:
            await self._prepare(self.rng.choice(waiting))

    async def _prepare(self, claim: dict[str, Any]) -> None:
        """Give the agent its prompt, unless the store refuses the attempt on the way."""
        claim["started"] = True
        store, thread_id = self.api.store, claim["thread_id"]
        known = await store.sandbox.thread_sandbox(thread_id=thread_id)
        attempt = {
            "thread_id": thread_id,
            "attempt_id": claim["attempt_id"],
            "lease_generation": await self.api.pool.fetchval(
                "SELECT lease_generation FROM agent_attempts WHERE id = $1", claim["attempt_id"]
            ),
        }
        reserved = await store.sandbox.reserve_thread_sandbox(
            **attempt,
            host=_HOST,
            sandbox_id=known["sandbox_id"] if known else f"asbx_{thread_id}",
            container_name=known["container_name"] if known else f"chat-{thread_id}",
            runtime_id="claude-code",
            runtime_version=claim.get("runtime_version"),
            sandbox_image_digest=_IMAGE_DIGEST,
            execution_profile=claim["execution_profile"],
            fork_helper_version=SHARED_SANDBOX_HELPER_PINS[FORK_HELPER],
        )
        if reserved is None:
            return
        claim["fence"] = attempt | {
            "sandbox_generation": reserved["generation"],
            "activation_generation": reserved["activation_generation"],
        }
        running = await store.sandbox.mark_thread_sandbox_running(
            **claim["fence"],
            container_id=reserved.get("container_id") or f"container-{thread_id}",
            context_status="live" if known and known.get("container_id") else "new",
        )
        residency = running and await store.residency.establish_residency(
            **attempt, host=_HOST, sandbox_id=reserved["sandbox_id"], ttl_seconds=1800
        )
        if residency:
            claim["residency_generation"] = residency["generation"]
            claim["admitted"] = await store.sandbox.admit_thread_sandbox_turn(
                **claim["fence"],
                residency_generation=residency["generation"],
                job_id=claim["job_id"],
            )

    async def finish(self) -> None:
        if claim := self.claimed():
            await self._finish(claim, self.rng.choices(["succeeded", "failed"], [4, 1])[0])

    async def _finish(self, claim: dict[str, Any], state: str) -> None:
        stopped = await self.api.pool.fetchval(
            "SELECT cancel_requested FROM agent_jobs WHERE id = $1", claim["job_id"]
        )
        if claim["admitted"]:
            settled = await self.api.store.sandbox.settle_thread_sandbox(
                **claim["fence"],
                residency_generation=claim["residency_generation"],
                job_id=claim["job_id"],
                context_status="live",
                native_session_id=f"native-{claim['thread_id']}",
                idle_timeout_seconds=1800,
                base_sha=claim.get("base_sha"),
            )
            state = "cancelled" if stopped else state if settled else "failed"
        else:
            await self._leave_sandbox(claim)
            state = "cancelled" if stopped else "failed"
        await self._worker(claim, "finish", {"state": state, "detail": f"ended {state}"})
        self.claims.pop(claim["job_id"], None)

    async def _leave_sandbox(self, claim: dict[str, Any]) -> None:
        if "fence" in claim:
            await self.api.store.sandbox.abandon_thread_sandbox(
                **claim["fence"], lost=False, detail="not started", idle_timeout_seconds=1800
            )

    async def hand_back(self) -> None:
        if claim := self.claimed(admitted=False):
            await self._leave_sandbox(claim)
            if await self._worker(claim, "release", {"reason": "host_busy"}):
                self.claims.pop(claim["job_id"], None)

    async def lose_lease(self) -> None:
        if claim := self.claimed():
            await self.api.pool.execute(
                "UPDATE agent_attempts SET lease_expires_at = NOW() - INTERVAL '1 second' "
                "WHERE id = $1",
                claim["attempt_id"],
            )
            if self.rng.random() < 0.7:  # Or the host goes on, and answers late.
                self.claims.pop(claim["job_id"], None)

    async def _event(self, claim: dict[str, Any], kind: str, payload: dict[str, Any]) -> bool:
        claim["events"] = claim.get("events", 0) + 1
        event = {"event_type": kind, "event_seq": claim["events"], "payload": payload}
        return await self._worker(claim, "events:batch", {"events": [event]})

    async def agent_takes(self) -> None:
        claim = self.claimed(admitted=True)
        if claim and (held := self.host.held.get(claim["attempt_id"])):
            message_id = next(iter(held))
            taken = {"text": held.pop(message_id), "pending_message_id": message_id}
            if await self._event(claim, "user_message", taken):
                order = self.taken.setdefault(claim["attempt_id"], [])
                order.append(self.pressed.get(message_id, 0))

    async def agent_reports(self) -> None:
        if claim := self.claimed(admitted=True):
            await self._report(claim, self.rng.choice(["complete", "needs_input"]))

    async def _report(self, claim: dict[str, Any], outcome: str) -> None:
        report = f'{{"version":1,"outcome":"{outcome}","reason":"r"}}'
        text = f"Done.\n```cloud-agent-goal-report\n{report}\n```"
        await self._event(claim, "message", {"text": text})

    # -- the platform's own loops, whose waits are over

    async def maintain(self) -> None:
        store, pool = self.api.store, self.api.pool
        await pool.execute("UPDATE agent_jobs SET claim_retry_at = NULL")
        await pool.execute("UPDATE agent_goal_wakeups SET not_before = NOW()")
        await pool.execute(
            "UPDATE agent_pending_messages SET updated_at = updated_at - INTERVAL '2 minutes', "
            "send_now_requested_at = send_now_requested_at - INTERVAL '3 minutes' "
            "WHERE state = 'sending'"
        )
        await store.attempt_commands.reap_expired(max_attempts=3)
        await send_now_delivery.recover_handoffs(store)
        await store.goals.sweep_goal_scheduling(arm_after_seconds=0, stalled_after_seconds=86400)
        await store.attempt_commands.sweep_queued_follow_ups()
        await advance_due(store, owners=self.api.owners)

    # -- what must hold

    async def check_step(self, step: str) -> None:
        for what, query in CONTRADICTIONS.items():
            assert not await self.api.pool.fetch(query), what
        for thread_id, turn in list(self.stopped.items()):
            if (await self.latest(thread_id))["id"] != turn:
                assert step in OWNER_ASKS, "a turn followed a Stop by itself"
                del self.stopped[thread_id]

    async def drain(self) -> None:
        """Let every host answer and every loop run until nothing moves."""
        for round_no in range(60):
            for claim in list(self.claims.values()):
                if round_no >= 20 and claim["admitted"]:
                    await self._report(claim, "complete")  # A goal may have no limit of rounds.
                await self._finish(claim, "succeeded")
            await self.maintain()
            await self.claim()
            for claim in list(self.claims.values()):
                if not claim["started"]:
                    await self._prepare(claim)
            if not self.claims and not await self.api.pool.fetch(STILL_MOVING):
                break
        for what, query in LEFTOVERS.items():
            assert not await self.api.pool.fetch(query), what

    async def check_deliveries(self, *, in_order: bool) -> None:
        """Each accepted message is one turn, one input to a turn, still waiting, or deleted."""
        turns = await self.api.pool.fetch(
            "SELECT thread_id, turn_no, task_prompt AS text FROM agent_jobs "
            "WHERE turn_source = 'human' ORDER BY turn_no"
        )
        inputs = await self.api.pool.fetch(
            "SELECT thread_id, content AS text FROM agent_thread_messages WHERE mid_turn"
        )
        waiting = {
            row["id"] for row in await self.api.pool.fetch("SELECT id FROM agent_pending_messages")
        }
        ran: dict[str, list[int]] = {}
        for message_id, (thread_id, text) in self.waited.items():
            here = [t["turn_no"] for t in turns if (t["thread_id"], t["text"]) == (thread_id, text)]
            taken = [i for i in inputs if (i["thread_id"], i["text"]) == (thread_id, text)]
            times = len(here) + len(taken) + (message_id in waiting)
            assert times == (message_id not in self.deleted), f"{text} was delivered {times} times"
            ran.setdefault(thread_id, []).extend(here)
        for thread_id, text in self.direct:
            assert [(t["thread_id"], t["text"]) for t in turns].count((thread_id, text)) == 1, text
        if in_order:
            assert all(numbers == sorted(numbers) for numbers in ran.values()), ran
            assert all(order == sorted(order) for order in self.taken.values()), self.taken

    async def check_every_conversation_goes_on(self) -> None:
        for row in await self.api.pool.fetch("SELECT id FROM agent_threads"):
            thread_id = row["id"]
            turn = await self.latest(thread_id)
            await self.api.client.patch(f"/v1/tasks/{turn['id']}", json={"archived": False})
            box = await self.api.store.sandbox.thread_sandbox(thread_id=thread_id)
            sent = await self.api.send(thread_id, "one more")
            if box is not None and "lost" in (box["context_status"], box["state"]):
                assert sent.status_code == 409, sent.text
                continue
            assert sent.status_code == 201, sent.text
            for _ in range(10):
                for message in (await self.api.queue(thread_id))["messages"]:
                    if message["state"] == "held":
                        await self.api.edit(thread_id, message, state="queued")
                await self.api.resume(thread_id)
                await self.drain()
                if (await self.latest(thread_id))["state"] == "succeeded" and not (
                    await self.api.queue(thread_id)
                )["messages"]:
                    break
            prompts = [turn["task_prompt"] for turn in await self.api.turns(thread_id)]
            assert prompts.count("one more") == 1, prompts


# One step at a time finds what a sequence breaks; several at once find what two writers break. The
# seeds are few to keep this short: run more of them after a change to the queue, turns or goals.
@pytest.mark.parametrize(("seed", "at_once"), [(2, 1), (75, 1), (239, 1), (56, 4)])
async def test_random_steps_keep_what_the_owner_was_promised(
    api: Api, monkeypatch, seed: int, at_once: int
):
    rng = random.Random(seed)
    host = _Host(rng)

    async def reach_host(_host_pool: Any, _attempt_id: int) -> _Host:
        return host

    monkeypatch.setattr(send_now_delivery, "sandbox_manager_for_attempt", reach_host)
    monkeypatch.setattr(send_now_delivery, "_hand_overs", set())
    await api.store.host_pool.record_host_heartbeat(
        host=_HOST,
        capabilities=[SHARED_SANDBOX_CAPABILITY, mid_turn_input_capability("claude-code")],
        sandbox_image_digest=_IMAGE_DIGEST,
    )
    world = _World(api, rng, host)
    await world.create()
    for _ in range(120 // at_once):
        steps = rng.choices(list(STEPS), list(STEPS.values()), k=at_once)
        print(*steps)
        await asyncio.gather(*(getattr(world, step)() for step in steps))
        if at_once == 1:
            while handing_over := [t for t in send_now_delivery._hand_overs if not t.done()]:
                await asyncio.gather(*handing_over)
            await finish_detached_work(30)
            await world.check_step(steps[0])
    await world.drain()
    await world.check_deliveries(in_order=at_once == 1)
    await world.check_every_conversation_goes_on()
    # Steps taken at once can leave one that waits for a host.
    await send_now_delivery.close_send_now_handovers()
