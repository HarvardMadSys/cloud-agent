"""Random steps on several chats, their shared sandboxes and two hosts, many at the same time.

`test_queue_random_steps.py` follows one chat closely. Here several steps run at once, on chats that
were forked from each other and share a sandbox: the owner sends, stops, forks, archives and
deletes, hosts claim, run, crash and enroll again, answers get lost, and the control plane makes
its passes. After each round no two writers may have contradicted each other. Once everything has
come to rest, each accepted message is there once, and nothing is held for good.

A seed repeats the choices and not the timing, so a failure may need a few runs to come back.
A fault in what a Fork or a deleted chat holds meanwhile shows only in a few of many seeds.
"""

from __future__ import annotations

import asyncio
import os
import random
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import pytest
from fastapi import Header
from tests.integration.servers.test_pending_message_queue import (
    _HOST,
    _HOST_CREDENTIAL,
    _IMAGE_DIGEST,
    _OWNER,
    Api,
    _claim_body,
    api as api,
)

from cloud_agent import settings
from cloud_agent.api import worker
from cloud_agent.application import send_now as send_now_delivery, session_fork
from cloud_agent.application.goals.controller import run_goal_wakeups
from cloud_agent.application.pending_messages import settle_waiting_queues
from cloud_agent.application.residency import finish_ended_residencies
from cloud_agent.domain.conversation_refusals import (
    SelectedSessionForking,
    SelectedSessionsNotFound,
)
from cloud_agent.domain.reservation_refusals import ReservationDeferred
from cloud_agent.ports.errors import StorageConflict
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent_shared.interrupted_runs import RUN_INTERRUPTED_GUIDANCE
from cloud_agent_shared.shared_protocol import (
    FORK_HELPER,
    INPUT_TURN_ENDED,
    SHARED_SANDBOX_CAPABILITY,
    SHARED_SANDBOX_HELPER_PINS,
    mid_turn_input_capability,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Iterable

    import httpx

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

#: A few, to keep this short. Run more after a change to turns, sandboxes, Forks or goals:
#: ``SHARED_STEPS_SEEDS=200 pytest -n 8 tests/integration/servers/test_shared_sandbox_random_steps.py``
_SEEDS = int(os.environ.get("SHARED_STEPS_SEEDS", "4"))
_ROUNDS = 45
_AT_ONCE = 6
_MOST_CHATS = 7
_RUNNING_CAP = 3
_HOSTS = (_HOST, "runner-two")
_SLOTS = 2
_CAPABILITIES = [
    SHARED_SANDBOX_CAPABILITY,
    "workspace-copy-v1",
    mid_turn_input_capability("claude-code"),
]
_REPORT = '\n```cloud-agent-goal-report\n{"version":1,"outcome":"%s","reason":"r"}\n```'

#: How often each step is picked, by its method's name.
STEPS = {
    "create": 0.7,
    "send": 5,
    "send_to_idle": 1.5,
    "send_now": 2,
    "edit": 2,
    "withdraw": 0.7,
    "resume": 1,
    "stop": 0.8,
    "write_goal": 3,
    "archive": 0.4,
    "delete": 0.4,
    "fork": 2,
    "open_side_chat": 2.5,
    "claim": 7,
    "work": 26,
    "sign_in": 2,
    "report_containers": 1.5,
    "enroll": 0.25,
    "drain_host": 0.5,
    "reap": 1.5,
    "let_time_pass": 1.5,
    "run_passes": 3,
}

#: What no round may leave behind, and the query that finds it.
CONTRADICTIONS = {
    "a chat with two turns running or two queued": """
        SELECT thread_id FROM agent_jobs WHERE state IN ('queued', 'running')
        GROUP BY thread_id, state HAVING count(*) > 1""",
    "a turn that disagrees with its run": """
        SELECT j.id FROM agent_jobs j LEFT JOIN agent_attempts a ON a.id = j.current_attempt_id
        WHERE (j.state = 'running') <> COALESCE(a.status = 'running', FALSE)""",
    "a chat held by a run that is over": """
        SELECT m.thread_id FROM agent_thread_sandbox_memberships m
        JOIN agent_attempts a ON a.id = m.active_attempt_id WHERE a.status <> 'running'""",
    "a run whose place in the sandbox was given out": """
        SELECT m.thread_id FROM agent_thread_sandbox_memberships m
        JOIN agent_attempts a ON a.id = m.active_attempt_id
        WHERE a.status = 'running' AND m.resident_slot_id IS NULL""",
    "a Fork under way that does not hold its sandbox": """
        SELECT f.id FROM agent_session_forks f JOIN agent_sandboxes g ON g.id = f.sandbox_id
        WHERE f.state IN ('preparing', 'materialized') AND g.active_operation_count = 0""",
    "a Fork still leased after its request": """
        SELECT id FROM agent_session_forks WHERE state = 'preparing' AND end_due_at IS NULL
          AND coordinator_lease_expires_at > NOW()""",
    "a stopped turn that still waits": """
        SELECT id FROM agent_jobs WHERE state = 'queued' AND cancel_requested""",
    "a host whose slots were counted wrong": """
        SELECT host FROM (
            SELECT h.host, h.slots_used, h.slots_total, (
                SELECT count(*) FROM agent_attempts a
                WHERE a.host_id = h.host AND a.status = 'running') AS running
            FROM agent_runner_hosts h) counted
        WHERE slots_used <> running OR slots_used > slots_total""",
    "more turns at once than the one owner may run": f"""
        SELECT count(*) FROM agent_jobs WHERE state = 'running'
        HAVING count(*) > {_RUNNING_CAP}""",
}

#: The same for what may not outlast the work.
LEFTOVERS = {
    "a Fork that is never over": """
        SELECT id, state FROM agent_session_forks WHERE state NOT IN ('ready', 'failed')""",
    "a chat of a Fork that failed": """
        SELECT f.id FROM agent_session_forks f JOIN agent_threads t ON t.id = f.target_thread_id
        WHERE f.state = 'failed' AND t.deleted_at IS NULL""",
    "a sandbox held for good": """
        SELECT id FROM agent_sandboxes WHERE active_operation_count <> 0""",
    "a goal past its limit": """
        SELECT t.id FROM agent_threads t WHERE t.goal_max_rounds < (
            SELECT count(*) FROM agent_jobs j
            WHERE j.thread_id = t.id AND j.turn_source = 'goal' AND j.goal_id = t.goal_id
              AND EXISTS (SELECT 1 FROM agent_attempts a
                          WHERE a.job_id = j.id AND a.status <> 'aborted'))""",
    "an active goal that nothing continues": """
        SELECT t.id FROM agent_threads t
        WHERE t.goal_state = 'active' AND t.deleted_at IS NULL AND t.archived_at IS NULL
          AND NOT EXISTS (SELECT 1 FROM agent_goal_wakeups w
                          WHERE w.thread_id = t.id AND w.state = 'pending')
          AND NOT EXISTS (SELECT 1 FROM agent_pending_messages p WHERE p.thread_id = t.id)""",
}


@dataclass
class _Run:
    """One attempt on a host, and how far it is."""

    host: str
    claim: dict[str, Any]
    phase: str = "claimed"
    fence: dict[str, Any] = field(default_factory=dict)
    sandbox: dict[str, Any] = field(default_factory=dict)
    residency: int = 0
    events: int = 0
    #: One request of it is out.
    busy: bool = False
    inbox: list[tuple[str, str]] = field(default_factory=list)

    @property
    def attempt_id(self) -> int:
        return self.claim["attempt_id"]

    @property
    def thread_id(self) -> str:
        return self.claim["thread_id"]

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.claim['worker_token']}", "X-Host": self.host}


class _Manager:
    """Both hosts' sandbox managers, which refuse some requests and lose some answers."""

    def __init__(self, world: _World) -> None:
        self._world, self._rng, self._pool = world, world.rng, world.pool
        self._receipts: dict[str, dict[str, Any]] = {}
        self._ended: set[str] = set()

    async def _work(self, most: float = 0.01) -> None:
        await asyncio.sleep(self._rng.random() * most)

    def with_start_seq(self, _start_seq: int) -> _Manager:
        return self

    async def inject_shared_input(
        self, _thread_id: str, *, owner: str, message_id: str, text: str
    ) -> dict[str, Any]:
        await self._work()
        run = self._world.runs.get(int(owner.removeprefix("attempt:")))
        if run is None or run.phase != "admitted":
            return {"accepted": False, "reason": INPUT_TURN_ENDED}
        if message_id not in [held for held, _ in run.inbox]:
            run.inbox.append((message_id, text))
        if self._rng.random() < 0.1:
            raise SandboxManagerError(503, "lost after acceptance")
        return {"accepted": True, "reason": None}

    async def stop_shared_turn(self, _thread_id: str, *, owner: str) -> None:
        await self._work()

    async def shared_residency_lost(self, _thread_id: str, *, generation: int) -> dict[str, Any]:
        await self._work()
        return {"residency_generation": 0, "busy": False, "terminal_count": 0}

    async def register_shared_sandbox(self, _group: Any) -> None:
        await self._work()
        if self._rng.random() < 0.15:
            raise SandboxManagerError(502, "no route", answered=False)

    async def fork_shared_session(
        self, source_thread_id: str, *, operation_id: str, **request: Any
    ) -> dict[str, Any]:
        await self._work(0.03)
        if operation_id in self._ended:
            raise SandboxManagerError(409, "this Fork has ended", answered=True)
        if self._rng.random() < 0.08:
            raise SandboxManagerError(409, "the CLI did not fork", answered=True)
        row = await self._pool.fetchrow(
            "SELECT f.*, g.host FROM agent_session_forks f "
            "JOIN agent_sandboxes g ON g.id = f.sandbox_id WHERE f.id = $1",
            operation_id,
        )
        target = request["target_thread_id"]
        recorded = (
            "sandbox_id",
            "sandbox_generation",
            "container_id",
            "runtime_id",
            "runtime_version",
            "source_thread_id",
            "target_thread_id",
        )
        # A repeated request finds the child that the first one made.
        made = self._receipts.setdefault(
            operation_id,
            {
                **{name: row[name] for name in recorded},
                "operation_id": operation_id,
                "source_native_session_id": request["source_native_session_id"],
                "target_native_session_id": f"native-{target}",
                "target_resident_slot_id": request["target_slot_id"],
                "source_process_generation": 1 + len(self._receipts),
                "target_process_generation": 1,
            },
        )
        receipt = {
            **made,
            "source_residency_generation": request["source_launch"]["residency_generation"],
            "target_residency_generation": request["target_launch"]["residency_generation"],
        }
        if (copy := request["copy_to"]) is not None:
            own = copy["sandbox_id"]
            receipt["copy"] = {
                "sandbox_id": own,
                "container_id": f"container-{own}",
                "files": "now",
            }
            self._world.containers[own] = _container(row["host"], own, target)
        if self._rng.random() < 0.1:
            raise SandboxManagerError(504, "the answer was lost", answered=False)
        return receipt

    async def end_shared_fork(
        self, _source_thread_id: str, *, operation_id: str, target_thread_id: str
    ) -> bool:
        await self._work()
        if self._rng.random() < 0.3:
            raise SandboxManagerError(504, "no answer", answered=False)
        self._ended.add(operation_id)
        for sandbox_id, container in list(self._world.containers.items()):
            if container["thread_id"] == target_thread_id:
                del self._world.containers[sandbox_id]
        return True


async def _all(requests: Iterable[Awaitable[Any]]) -> list[Any]:
    """Every result, once all have ended: a failure leaves none at work behind it."""
    results = await asyncio.gather(*requests, return_exceptions=True)
    for result in results:
        if isinstance(result, BaseException):
            raise result
    return results


def _container(host: str, sandbox_id: str, origin: str, generation: int = 1) -> dict[str, Any]:
    return {
        "host": host,
        "sandbox_id": sandbox_id,
        "container_id": f"container-{sandbox_id}",
        "thread_id": origin,
        "sandbox_generation": generation,
        "running": True,
    }


class _World:
    """Everyone who takes a step, and what the owner was promised."""

    def __init__(self, api: Api, rng: random.Random) -> None:
        self.api, self.rng, self.store, self.pool = api, rng, api.store, api.pool
        self.log: list[str] = []
        self.runs: dict[int, _Run] = {}
        self.containers: dict[str, dict[str, Any]] = {}
        self.manager = _Manager(self)
        self._names = 0
        self._chats: list[str] = []
        self._deleted: set[str] = set()
        #: Each message: its chat, and whether it has to be there in the end.
        self._messages: dict[str, tuple[str, bool]] = {}
        self._taken: dict[str, int] = {}
        #: The chats whose sandbox or native session a step took away since their last saved turn.
        self._may_be_lost: set[str] = set()
        #: The turns whose run was cut after the agent had its prompt.
        self._cut_turns: set[str] = set()
        self._cut_in_a_row: dict[str, int] = {}
        #: The unfinished Forks that a check has seen, whose requests are over.
        self._unfinished_forks: list[str] = []

    def _say(self, *what: Any) -> None:
        self.log.append(" ".join(str(part) for part in what))

    def _name(self) -> str:
        self._names += 1
        return f"m{self._names}."

    def _kept(self) -> list[str]:
        return [chat for chat in self._chats if chat not in self._deleted]

    def _chat(self) -> str | None:
        return self.rng.choice(kept) if (kept := self._kept()) else None

    async def _twice(self, request: Any) -> list[httpx.Response]:
        """What `request` answers, sent once or, as by two tabs or a double click, twice at once."""
        times = 2 if self.rng.random() < 0.5 else 1
        return await _all(request() for _ in range(times))

    def _answered(self, step: str, answers: list[httpx.Response]) -> list[httpx.Response]:
        """The answers that accepted the request. No request may fail inside the service."""
        self._say(step, [answer.status_code for answer in answers])
        assert all(a.status_code < 500 for a in answers), [a.text for a in answers]
        return [answer for answer in answers if answer.is_success]

    # The owner ----------------------------------------------------------------------------------

    async def create(self) -> None:
        if len(self._kept()) >= _MOST_CHATS:
            return
        prompt = self._name()
        body = {
            "repo": "owner/name",
            "task_prompt": prompt,
            "model": "glm-5.1",
            "model_connection_id": self.api.connection["id"],
            "base_sha": "a" * 40,
        }
        if self.rng.random() < 0.3:
            body["goal"] = {"objective": "o", "max_rounds": 2}
        key = {"Idempotency-Key": f"create-{prompt}-{self.rng.random()}"}
        answers = await self._twice(
            lambda: self.api.client.post("/v1/agent/jobs", json=body, headers=key)
        )
        made = self._answered(f"create {prompt}", answers)
        assert made, "no answer accepted a new chat"
        assert len({answer.json()["id"] for answer in made}) == 1, "one key made two chats"
        thread_id = made[0].json()["thread_id"]
        self._chats.append(thread_id)
        self._messages[prompt] = (thread_id, True)

    async def send(self) -> None:
        if (thread_id := self._chat()) is None:
            return
        prompt = self._name()
        key = f"send-{prompt}-{self.rng.random()}"
        answers = await self._twice(lambda: self.api.send(thread_id, prompt, key=key))
        self._messages[prompt] = (thread_id, bool(self._answered(f"send {prompt}", answers)))

    async def send_to_idle(self) -> None:
        """A page that saw the chat idle sends, and may be wrong by then."""
        if (thread_id := self._chat()) is None or not (turns := await self.api.turns(thread_id)):
            return
        prompt = self._name()
        fields = {
            "key": f"idle-{prompt}-{self.rng.random()}",
            "require_idle": True,
            "expected_latest_job_id": turns[-1]["id"],
            "model": "glm-5.1",
        }
        answers = await self._twice(lambda: self.api.send(thread_id, prompt, **fields))
        accepted = self._answered(f"send to idle {prompt}", answers)
        assert all(a.json()["job"] for a in accepted), "a message for an idle chat only waits"
        self._messages[prompt] = (thread_id, bool(accepted))

    async def _waiting(self, thread_id: str) -> dict[str, Any] | None:
        answer = await self.api.client.get(f"/v1/agent/threads/{thread_id}/messages")
        if answer.status_code != 200:
            return None
        # One whose own request is still out is not on the owner's page yet.
        known = [m for m in answer.json()["pending_messages"] if m["prompt"] in self._messages]
        return self.rng.choice(known) if known else None

    async def send_now(self) -> None:
        if (thread_id := self._chat()) is None or (
            message := await self._waiting(thread_id)
        ) is None:
            return
        url = f"/v1/agent/threads/{thread_id}/messages/{message['id']}/send-now"
        body = {"revision": message["revision"]}
        answers = await self._twice(lambda: self.api.client.post(url, json=body))
        self._answered(f"send now {message['prompt']}", answers)

    async def edit(self) -> None:
        if (thread_id := self._chat()) is None or (
            message := await self._waiting(thread_id)
        ) is None:
            return
        new = self._name()
        change = self.rng.choice(
            [{"prompt": new}, {"prompt": new}, {"state": "held"}, {"state": "queued"}]
        )
        url = f"/v1/agent/threads/{thread_id}/messages/{message['id']}"
        body = {"revision": message["revision"], **change}
        answers = await self._twice(lambda: self.api.client.patch(url, json=body))
        changed = self._answered(f"edit {message['prompt']} {change}", answers)
        if "prompt" in change and changed:
            assert len(changed) == 1, "two tabs changed the same revision"
            self._messages[message["prompt"]] = (thread_id, False)
            self._messages[new] = (thread_id, True)

    async def withdraw(self) -> None:
        if (thread_id := self._chat()) is None or (
            message := await self._waiting(thread_id)
        ) is None:
            return
        answers = await self._twice(lambda: self.api.delete(thread_id, message))
        if withdrawn := self._answered(f"withdraw {message['prompt']}", answers):
            assert len(withdrawn) == 1, "one message was withdrawn twice"
            self._messages[message["prompt"]] = (thread_id, False)

    async def resume(self) -> None:
        if (thread_id := self._chat()) is not None:
            self._answered("resume", [await self.api.resume(thread_id)])

    async def stop(self) -> None:
        if (thread_id := self._chat()) is None or not (turns := await self.api.turns(thread_id)):
            return
        url = f"/v1/agent/jobs/{turns[-1]['id']}/cancel"
        self._answered("stop", await self._twice(lambda: self.api.client.post(url)))

    async def write_goal(self) -> None:
        if (thread_id := self._chat()) is None:
            return
        url = f"/v1/agent/threads/{thread_id}/goal"
        what = self.rng.choice(["set", "pause", "resume", "clear"])
        if what == "set":
            goal = {"objective": self._name(), "max_rounds": 2}
            answer = await self.api.client.put(url, json={"goal": goal})
        elif what == "clear":
            answer = await self.api.client.delete(url)
        else:
            answer = await self.api.client.post(f"{url}/{what}")
        self._answered(f"goal {what}", [answer])

    async def archive(self) -> None:
        if (thread_id := self._chat()) is None or not (turns := await self.api.turns(thread_id)):
            return
        method = self.rng.choice(["POST", "DELETE", "DELETE"])
        url = f"/v1/agent/jobs/{turns[-1]['id']}/archive"
        self._answered(f"archive {method}", [await self.api.client.request(method, url)])

    async def delete(self) -> None:
        """A chat takes its side chats along. A side chat takes nothing."""
        running = [run.thread_id for run in self.runs.values() if run.thread_id in self._kept()]
        thread_id = (
            self.rng.choice(running) if self.rng.random() < 0.5 and running else self._chat()
        )
        if thread_id is None:
            return
        side_chats = await self._threads("side_chat_of = $1 AND deleted_at IS NULL", thread_id)
        self._deleted.add(thread_id)
        try:
            await self.store.conversation_commands.delete_sessions(
                thread_ids=[thread_id], user_id=_OWNER
            )
        except (SelectedSessionForking, SelectedSessionsNotFound):
            if not await self._threads("id = $1 AND deleted_at IS NOT NULL", thread_id):
                self._deleted.discard(thread_id)
            return
        deleted = await self._threads("deleted_at IS NOT NULL")
        assert side_chats <= deleted, "a side chat outlived its conversation"
        self._deleted |= deleted
        self._say("deleted", thread_id[-4:])
        # A new chat beside it asks for a place at once, when its run may still go on.
        beside = await self.pool.fetch(
            "SELECT m.thread_id FROM agent_thread_sandbox_memberships m "
            "JOIN agent_thread_sandbox_memberships d USING (sandbox_id) WHERE d.thread_id = $1",
            thread_id,
        )
        if left := [row["thread_id"] for row in beside if row["thread_id"] in self._kept()]:
            await self._fork({"side_chat": True}, of=self.rng.choice(left))

    async def _threads(self, where: str, *args: Any) -> set[str]:
        rows = await self.pool.fetch(f"SELECT id FROM agent_threads WHERE {where}", *args)
        return {row["id"] for row in rows}

    async def fork(self) -> None:
        kinds: list[dict[str, Any]] = [
            {"workspace": "own"},
            {"workspace": "own", "rewind": True},
            {},
        ]
        await self._fork(self.rng.choice(kinds))

    async def open_side_chat(self) -> None:
        await self._fork({"side_chat": True})

    async def _fork(self, body: dict[str, Any], *, of: str | None = None) -> None:
        if (thread_id := of or self._chat()) is None or len(self._kept()) >= _MOST_CHATS:
            return
        done = [t for t in await self.api.turns(thread_id) if t["state"] == "succeeded"]
        if not done:
            return
        url = f"/v1/agent/jobs/{self.rng.choice(done[-2:])['id']}/fork"
        key = {"Idempotency-Key": f"fork-{self._name()}-{self.rng.random()}"}
        answers = await self._twice(lambda: self.api.client.post(url, json=body, headers=key))
        self._say(f"fork {body}", [answer.status_code for answer in answers])
        # The host's manager may be out of reach.
        assert all(a.status_code < 500 or a.status_code in (502, 503, 504) for a in answers), [
            a.text for a in answers
        ]
        made = {a.json()["thread_id"] for a in answers if a.is_success}
        assert len(made) <= 1, "one key made two chats"
        self._chats += [chat for chat in made if chat not in self._chats]

    # The hosts ----------------------------------------------------------------------------------

    async def claim(self) -> None:
        host = self.rng.choice(_HOSTS)
        answer = await self.api.client.post(
            "/v1/agent/worker/claim", json=_claim_body("w"), headers={"X-Host": host}
        )
        assert answer.status_code == 200, answer.text
        if (claim := answer.json()) is None:
            return
        assert claim["job_id"] not in self._cut_turns, "an interrupted prompt was sent again"
        claim["lease_generation"] = await self.pool.fetchval(
            "SELECT lease_generation FROM agent_attempts WHERE id = $1", claim["attempt_id"]
        )
        self.runs[claim["attempt_id"]] = _Run(host, claim)
        self._say("claim", host, claim["thread_id"][-4:], claim["turn_no"])

    async def work(self, *, to_the_end: bool = False) -> None:
        if not (idle := [run for run in self.runs.values() if not run.busy]):
            return
        run = self.rng.choice(idle)
        run.busy = True
        try:
            if not to_the_end and self.rng.random() < 0.04:
                await self._crash(run)
            elif run.phase != "admitted":
                await self._prepare(run, may_hand_back=not to_the_end)
            elif run.inbox and self.rng.random() < 0.6:
                await self._take_message(run)
            elif to_the_end or self.rng.random() < 0.5:
                await self._finish(run)
        finally:
            run.busy = False

    async def _crash(self, run: _Run) -> None:
        self._may_be_lost.add(run.thread_id)
        self.runs.pop(run.attempt_id, None)
        await self._expire_lease(run)
        self._say("crash", run.thread_id[-4:], run.phase)

    async def _expire_lease(self, run: _Run) -> None:
        await self.pool.execute(
            "UPDATE agent_attempts SET lease_expires_at = NOW() - INTERVAL '1 second' "
            "WHERE id = $1",
            run.attempt_id,
        )

    async def _post(self, run: _Run, path: str, body: dict[str, Any]) -> httpx.Response:
        url = f"/v1/agent/worker/jobs/{run.claim['job_id']}/{path}"
        return await self.api.client.post(url, json=body, headers=run.headers)

    async def _prepare(self, run: _Run, *, may_hand_back: bool) -> None:
        beat = await self._post(run, "heartbeat", {"lease_ttl_seconds": 60})
        if beat.status_code == 409:
            self.runs.pop(run.attempt_id, None)
            return
        assert beat.status_code == 200, beat.text
        if beat.json().get("cancel_requested"):
            await self._give_up(run, "cancelled")
        elif run.phase in ("claimed", "reserved") and may_hand_back and self.rng.random() < 0.1:
            self.runs.pop(run.attempt_id, None)
            released = await self._post(run, "release", {"reason": "sandbox_busy"})
            self._answered("hand back", [released])
        elif not await getattr(self, f"_from_{run.phase}")(run):
            await self._give_up(run, "failed")

    async def _from_claimed(self, run: _Run) -> bool:
        row = await self.store.sandbox.thread_sandbox(thread_id=run.thread_id)
        known: dict[str, Any] = (
            dict(row)
            if row
            else {
                "sandbox_id": f"asbx_{run.thread_id}",
                "container_name": f"chat-{run.thread_id}",
            }
        )
        lease = {
            "attempt_id": run.attempt_id,
            "lease_generation": run.claim["lease_generation"],
        }
        try:
            reserved = await self.store.sandbox.reserve_thread_sandbox(
                thread_id=run.thread_id,
                **lease,
                host=run.host,
                sandbox_id=known["sandbox_id"],
                container_name=known["container_name"],
                runtime_id="claude-code",
                runtime_version=run.claim.get("runtime_version"),
                sandbox_image_digest=_IMAGE_DIGEST,
                execution_profile=run.claim["execution_profile"],
                fork_helper_version=SHARED_SANDBOX_HELPER_PINS[FORK_HELPER],
            )
        except ReservationDeferred as exc:
            self.runs.pop(run.attempt_id, None)
            await self.store.attempt_commands.release_claim(
                job_id=run.claim["job_id"], **lease, reason=exc.type
            )
            self._say("deferred", run.thread_id[-4:], exc.type)
            return True
        if reserved is None:
            return False
        run.sandbox = dict(reserved)
        run.fence = {
            "thread_id": run.thread_id,
            **lease,
            "sandbox_generation": reserved["generation"],
            "activation_generation": reserved["activation_generation"],
        }
        run.phase = "reserved"
        return True

    async def _from_reserved(self, run: _Run) -> bool:
        sandbox_id = run.sandbox["sandbox_id"]
        container = _container(
            run.host, sandbox_id, run.sandbox["origin_thread_id"], run.sandbox["generation"]
        )
        running = await self.store.sandbox.mark_thread_sandbox_running(
            **run.fence,
            container_id=run.sandbox.get("container_id") or container["container_id"],
            context_status="live" if run.sandbox.get("last_settled_job_id") else "new",
        )
        if running is None:
            return False
        self.containers[sandbox_id] = container
        residency = await self.store.residency.establish_residency(
            thread_id=run.thread_id,
            attempt_id=run.attempt_id,
            lease_generation=run.claim["lease_generation"],
            host=run.host,
            sandbox_id=sandbox_id,
            ttl_seconds=1800,
        )
        if residency is None:
            return False
        run.residency = residency["generation"]
        run.phase = "resident"
        return True

    async def _from_resident(self, run: _Run) -> bool:
        admitted = await self.store.sandbox.admit_thread_sandbox_turn(
            **run.fence, residency_generation=run.residency, job_id=run.claim["job_id"]
        )
        if not admitted:
            return False
        run.phase = "admitted"
        self._say("admitted", run.thread_id[-4:])
        return True

    async def _event(self, run: _Run, kind: str, payload: dict[str, Any]) -> bool:
        """Reports one event. Its answer may get lost, and the host then sends it again."""
        run.events += 1
        event = {"event_type": kind, "payload": payload, "event_seq": run.events}
        times = 2 if self.rng.random() < 0.3 else 1
        answers = await _all(
            self._post(run, "events:batch", {"events": [event]}) for _ in range(times)
        )
        assert all(a.status_code in (201, 409) for a in answers), [a.text for a in answers]
        return any(answer.status_code == 201 for answer in answers)

    async def sign_in(self) -> None:
        """The CLI waits for its owner's sign-in, which arrives."""
        waiting = [r for r in self.runs.values() if r.phase == "claimed" and not r.busy]
        if not waiting:
            return
        run = self.rng.choice(waiting)
        run.busy = True
        try:
            for phase in ("subscription_sign_in_waiting", "subscription_signed_in"):
                payload = {"phase": phase, "runtime": "claude-code", "expires_at": "x"}
                heard = await self._event(run, "lifecycle", payload)
            assert not heard or not await self.pool.fetchval(
                "SELECT waiting_for_sign_in FROM agent_attempts WHERE id = $1", run.attempt_id
            ), "a run still waits for a sign-in that arrived"
        finally:
            run.busy = False

    async def _take_message(self, run: _Run) -> None:
        message_id, text = run.inbox[0]
        payload = {"pending_message_id": message_id, "text": text}
        if await self._event(run, "user_message", payload):
            run.inbox.pop(0)
            assert message_id not in self._taken, f"{text} was taken twice"
            self._taken[message_id] = run.attempt_id

    async def _give_up(self, run: _Run, state: str) -> None:
        run.phase = "ending"
        if run.fence:
            await self.store.sandbox.abandon_thread_sandbox(
                **run.fence, lost=False, detail="gave up", idle_timeout_seconds=1800
            )
        ended = await self._post(run, "finish", {"state": state, "detail": "gave up"})
        self.runs.pop(run.attempt_id, None)
        self._answered(f"gave up {run.thread_id[-4:]}", [ended])

    async def _finish(self, run: _Run) -> None:
        run.phase = "ending"
        stopped = await self.pool.fetchval(
            "SELECT cancel_requested FROM agent_jobs WHERE id = $1", run.claim["job_id"]
        )
        state = "cancelled" if stopped else self.rng.choice(["succeeded"] * 7 + ["failed"])
        report = self.rng.choices(["", _REPORT % "complete", _REPORT % "needs_input"], [7, 2, 1])
        if not await self._event(run, "message", {"text": f"an answer{report[0]}"}):
            self.runs.pop(run.attempt_id, None)
            return
        if self.rng.random() < (0.15 if state == "succeeded" else 0.66):
            await self._cut_short(run, "failed" if state == "succeeded" else state)
            return
        settled = await self.store.sandbox.settle_thread_sandbox(
            **run.fence,
            residency_generation=run.residency,
            job_id=run.claim["job_id"],
            context_status="live",
            native_session_id=f"native-{run.thread_id}",
            idle_timeout_seconds=1800,
            base_sha=run.claim.get("base_sha"),
        )
        detail = None if state == "succeeded" else state
        ended = await self._post(run, "finish", {"state": state, "detail": detail})
        self.runs.pop(run.attempt_id, None)
        self._say("finish", run.thread_id[-4:], state, bool(settled), ended.status_code)
        if settled:
            self._cut_in_a_row[run.thread_id] = 0
            self._may_be_lost.discard(run.thread_id)
        assert ended.status_code in (200, 409), ended.text

    async def _cut_short(self, run: _Run, state: str) -> None:
        """The CLI goes away inside a turn. The chat goes on from the turn before it, if any."""
        chat = run.thread_id
        self._cut_turns.add(run.claim["job_id"])
        earlier = await self.pool.fetchval(
            "SELECT last_settled_job_id FROM agent_thread_sandbox_memberships WHERE thread_id = $1",
            chat,
        )
        left = []
        for _ in range(self.rng.choice([1, 1, 2])):  # Its answer may get lost as well.
            row = await self.store.sandbox.abandon_thread_sandbox(
                **run.fence,
                lost=True,
                interrupted=True,
                detail=RUN_INTERRUPTED_GUIDANCE,
                idle_timeout_seconds=1800,
            )
            left.append(row and row["context_status"])
        self._say("cut short", chat[-4:], left)
        in_a_row = self._cut_in_a_row.get(chat, 0)
        if left[0] == "restored":
            # A host that enrolled again meanwhile ended the run, and nothing answers it then.
            assert set(left) <= {"restored", None}, left
            assert in_a_row < 3, "a chat was restored without an end"
            self._cut_in_a_row[chat] = in_a_row + 1
        else:
            known = left[0] is None or chat in self._may_be_lost or in_a_row >= 3
            assert not earlier or known, "earlier turns were given up"
            self._may_be_lost.add(chat)
        self.runs.pop(run.attempt_id, None)
        if self.rng.random() < 0.4:
            await self._expire_lease(run)
            return
        self._answered(
            "cut", [await self._post(run, "finish", {"state": state, "detail": "ended"})]
        )

    async def report_containers(self) -> None:
        """One host's census, and the stops of idle sandboxes that follow from it."""
        host = self.rng.choice(_HOSTS)
        in_use = {run.sandbox.get("sandbox_id") for run in self.runs.values()}
        seen = [
            {
                **{name: value for name, value in container.items() if name != "host"},
                "terminal_count": 0,
                "activity_active": sandbox_id in in_use,
                "idle_remaining_seconds": None if sandbox_id in in_use else 0.0,
                "members": [],
            }
            for sandbox_id, container in self.containers.items()
            if container["host"] == host
        ]
        if not seen:
            return
        sandboxes = self.store.sandbox
        await sandboxes.reconcile_thread_sandbox_observations(host=host, observations=seen)
        due = await sandboxes.due_thread_sandbox_stops(host=host, observations=seen)
        in_use = {run.sandbox.get("sandbox_id") for run in self.runs.values()}
        for container, stop in zip(seen, due, strict=True):
            sandbox_id = container["sandbox_id"]
            # The host refuses to stop a container with a turn in it.
            if stop is not None and sandbox_id not in in_use and sandbox_id in self.containers:
                self.containers[sandbox_id]["running"] = False
                self._say("idle stop", sandbox_id[-4:])

    async def enroll(self) -> None:
        """A new machine takes a host's name, and has none of its containers' runs."""
        host = self.rng.choice(_HOSTS)
        old = [run for run in self.runs.values() if run.host == host]
        cut = {run.thread_id for run in old}
        # Before the host is known again: a run that ends meanwhile may find its chat lost already.
        newly = cut - self._may_be_lost
        self._may_be_lost |= cut
        try:
            await _register(self.api, host)
        except StorageConflict:
            self._may_be_lost -= newly
            return
        self._say("enrolled", host)
        self._may_be_lost |= {run.thread_id for run in self.runs.values() if run.host == host}
        for run in old:
            beat = await self._post(run, "heartbeat", {"lease_ttl_seconds": 60})
            assert beat.status_code == 409, "a replaced machine goes on with its run"

    async def drain_host(self) -> None:
        await self.pool.execute(
            "UPDATE agent_runner_hosts SET status = $2 WHERE host = $1",
            self.rng.choice(_HOSTS),
            self.rng.choice(["online", "draining"]),
        )

    # The control plane's passes -----------------------------------------------------------------

    async def reap(self) -> None:
        await self.store.residency.reap_expired_residencies()
        await self.store.attempt_commands.reap_expired()
        forks = self.store.session_fork
        for operation in await forks.reap_stalled_session_forks(stall_seconds=1):
            if operation["recovery_action"] == "finalize":
                await forks.finalize_session_fork(operation_id=operation["id"])

    async def let_time_pass(self) -> None:
        await self.pool.execute(
            "UPDATE agent_jobs SET claim_retry_at = NULL WHERE claim_retry_at IS NOT NULL"
        )
        await self.pool.execute(
            "UPDATE agent_session_forks SET updated_at = NOW() - INTERVAL '1 hour', "
            "coordinator_lease_expires_at = NOW() - INTERVAL '1 hour' "
            "WHERE state IN ('preparing', 'materialized') AND id = ANY($1)",
            # A newer one may have its request still at work, and no check has seen its lease.
            self._unfinished_forks,
        )

    async def run_passes(self) -> None:
        await self.rng.choice(self._passes())()

    def _passes(self) -> list[Any]:
        return [
            self._start_goal_rounds,
            self._settle_queues,
            self._recover_hand_overs,
            self._sweep,
            lambda: finish_ended_residencies(self.store),
            lambda: session_fork.end_given_up_forks(self.store),
        ]

    async def _start_goal_rounds(self) -> None:
        await self.pool.execute("UPDATE agent_goal_wakeups SET not_before = NOW()")
        await run_goal_wakeups(store=self.store, owners=self.api.owners)

    async def _settle_queues(self) -> None:
        await settle_waiting_queues(self.store, owners=self.api.owners, github_app=None)

    async def _recover_hand_overs(self) -> None:
        await self.pool.execute(
            "UPDATE agent_pending_messages SET updated_at = updated_at - INTERVAL '61 seconds', "
            "send_now_requested_at = send_now_requested_at - INTERVAL '61 seconds' "
            "WHERE state = 'sending'"
        )
        await send_now_delivery.recover_handoffs(self.store)

    async def _sweep(self) -> None:
        await self.store.attempt_commands.sweep_queued_follow_ups()
        await self.store.goals.sweep_goal_scheduling(
            arm_after_seconds=60, stalled_after_seconds=3600
        )

    # What must hold -----------------------------------------------------------------------------

    async def check(self, queries: dict[str, str]) -> None:
        # One snapshot, for the hand-overs go on meanwhile.
        async with self.pool.acquire() as conn, conn.transaction(isolation="repeatable_read"):
            for what, query in queries.items():
                rows = await conn.fetch(query)
                assert not rows, f"{what}: {[dict(row) for row in rows]}"
            unfinished = await conn.fetch(
                "SELECT id FROM agent_session_forks WHERE state NOT IN ('ready', 'failed')"
            )
        self._unfinished_forks = [row["id"] for row in unfinished]

    async def come_to_rest(self) -> None:
        self._say("come to rest")
        await self.pool.execute("UPDATE agent_runner_hosts SET status = 'online'")
        for _ in range(80):
            await self.let_time_pass()
            await self.reap()
            for _ in range(4):
                await self.claim()
            await _all(self.work(to_the_end=True) for _ in range(4))
            for run_pass in self._passes():
                await run_pass()
            await self.report_containers()
            if not self.runs and not await self.pool.fetchval(
                """SELECT EXISTS (SELECT 1 FROM agent_jobs WHERE state IN ('queued', 'running'))
                OR EXISTS (SELECT 1 FROM agent_session_forks WHERE state NOT IN ('ready', 'failed'))
                OR EXISTS (SELECT 1 FROM agent_pending_messages WHERE state = 'sending')
                """
            ):
                return
        left = await self.pool.fetch(
            """SELECT thread_id AS id, state FROM agent_jobs WHERE state IN ('queued', 'running')
            UNION ALL SELECT id, state FROM agent_session_forks
            WHERE state NOT IN ('ready', 'failed')
            UNION ALL SELECT id::text, state FROM agent_pending_messages WHERE state = 'sending'"""
        )
        raise AssertionError(f"the work never came to an end: {[tuple(row) for row in left]}")

    async def check_chats(self) -> None:
        for thread_id in self._kept():
            await self._check_chat(thread_id)

    async def _check_chat(self, thread_id: str) -> None:
        # One snapshot, or a message handed over in between would be there twice.
        async with self.pool.acquire() as conn, conn.transaction(isolation="repeatable_read"):
            chat = await conn.fetchrow(
                "SELECT t.archived_at, t.queue_paused_reason, m.context_status, m.native_state "
                "FROM agent_threads t LEFT JOIN agent_thread_sandbox_memberships m "
                "ON m.thread_id = t.id WHERE t.id = $1",
                thread_id,
            )
            waiting = await conn.fetch(
                "SELECT prompt, state FROM agent_pending_messages WHERE thread_id = $1 "
                "ORDER BY position",
                thread_id,
            )
            said = await conn.fetch(
                "SELECT content FROM agent_thread_messages WHERE thread_id = $1 AND role = 'user'",
                thread_id,
            )
        if waiting:
            assert (
                chat["queue_paused_reason"] or chat["archived_at"] or waiting[0]["state"] == "held"
            ), f"{thread_id[-4:]} stands still for no reason"
        if "lost" in (chat["context_status"], chat["native_state"]):
            assert thread_id in self._may_be_lost, f"{thread_id[-4:]} was lost for no reason"
        there = [row["content"] for row in said] + [message["prompt"] for message in waiting]
        for prompt, (chat_id, accepted) in self._messages.items():
            if chat_id == thread_id:
                times = there.count(prompt)
                assert times == accepted, f"{prompt} is there {times} times, not {int(accepted)}"


async def _register(api: Api, host: str) -> None:
    await api.store.host_pool.register_host(
        host=host,
        credential_hash=_HOST_CREDENTIAL,
        capabilities=_CAPABILITIES,
        slots_total=_SLOTS,
    )
    await api.store.host_pool.record_host_heartbeat(
        host=host, capabilities=_CAPABILITIES, sandbox_image_digest=_IMAGE_DIGEST
    )


@asynccontextmanager
async def _explained(world: _World) -> AsyncIterator[None]:
    """Prints what led to a failure, and ends the hand-overs still under way."""
    try:
        yield
    finally:
        await send_now_delivery.close_send_now_handovers()
        print(*world.log, sep="\n")


@pytest.mark.parametrize("seed", range(_SEEDS))
async def test_random_steps_on_shared_sandboxes_contradict_nothing(
    api: Api, monkeypatch: pytest.MonkeyPatch, seed: int
) -> None:
    world = _World(api, random.Random(seed))

    async def reach_host(*_args: Any, **_kwargs: Any) -> _Manager:
        return world.manager

    def named_host(x_host: str = Header(_HOST)) -> dict[str, str]:
        return {"host": x_host, "credential_hash": _HOST_CREDENTIAL}

    known = settings.get_setting
    monkeypatch.setattr(
        settings,
        "get_setting",
        lambda key, *args: (
            _RUNNING_CAP if key == "turns.max_running_per_user" else known(key, *args)
        ),
    )
    monkeypatch.setattr(session_fork, "sandbox_manager_for_job", reach_host)
    monkeypatch.setattr(send_now_delivery, "sandbox_manager_for_attempt", reach_host)
    monkeypatch.setattr(
        sandbox_manager_routing, "sandbox_manager_for_host", lambda _row: world.manager
    )
    api.app.dependency_overrides[worker.authenticate_host] = named_host
    for host in _HOSTS:
        await _register(api, host)
    await api.pool.execute("UPDATE agent_runner_hosts SET slots_total = $1", _SLOTS)

    async with _explained(world):
        await world.create()
        await world.create()
        for _ in range(_ROUNDS):
            count = world.rng.randint(1, _AT_ONCE)
            steps = world.rng.choices(list(STEPS), list(STEPS.values()), k=count)
            await _all(getattr(world, step)() for step in steps)
            await world.check(CONTRADICTIONS)
        await world.come_to_rest()
        await world.check(CONTRADICTIONS | LEFTOVERS)
        await world.check_chats()
